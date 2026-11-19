"""Coordena PostgreSQL e SeaweedFS sem transação distribuída.

Protocolo (cada passo é idempotente e nada é apagado em caso de falha):
1. INSERT da linha em `reservado` com foto_id, chave, tamanho e SHA-256;
2. PUT condicional (`If-None-Match: *`) dos bytes originais: nunca sobrescreve;
3. HEAD com a identidade de leitura: confere tamanho e SHA-256 do objeto;
4. UPDATE para `armazenado`.

Falha em 2 ou 3 → linha `erro` (ou `reservado`, se o banco também falhar).
Falha em 4 → objeto existe e linha continua pendente: repetir o envio com a
mesma Idempotency-Key, ou executar a reconciliação, conclui o registro.
"""
from datetime import datetime, timezone
import hashlib
import logging
import uuid

import psycopg

from auth_service.armazenamento_fotografias import (
    ArmazenamentoFotografias, ConfiguracaoArmazenamento, ObjetoExistente,
)
from auth_service.fotografias import FalhaFotografia, validar_chave_idempotencia, validar_imagem
from auth_service.repositorio_fotografias import ReservaDuplicada, obter_repositorio_fotografias

registro_log = logging.getLogger("uvicorn.error")


class ServicoFotografias:
    def __init__(self, repositorio, armazenamento, relogio=lambda: datetime.now(timezone.utc)):
        self.repositorio = repositorio
        self.armazenamento = armazenamento
        self.relogio = relogio

    def enviar(self, usuario, envio, chave_idempotencia=None):
        """Devolve (registro, criado). `criado=False` indica repetição idempotente."""
        chave_idempotencia = validar_chave_idempotencia(chave_idempotencia)
        imagem = validar_imagem(envio)
        conteudo = envio.conteudo
        resumo = hashlib.sha256(conteudo).hexdigest()
        usuario_id = str(usuario["identificador"])
        if chave_idempotencia:
            existente = self.repositorio.obter_por_idempotencia(usuario_id, chave_idempotencia)
            if existente:
                return self._repetir(existente, conteudo, resumo), False
        foto_id = str(uuid.uuid4())
        horario = imagem.horario
        registro = {
            "foto_id": foto_id, "usuario_id": usuario_id,
            "chave_objeto": self.armazenamento.montar_chave(usuario_id, foto_id, imagem.extensao),
            "mime": imagem.mime, "tamanho_bytes": len(conteudo), "sha256": resumo,
            "largura": imagem.largura, "altura": imagem.altura,
            # Instante de recebimento pelo servidor; NUNCA usado como horário de captura.
            "enviada_em": self.relogio(),
            "fonte_horario": horario.fonte_horario, "capturada_em_local": horario.capturada_em_local,
            "offset_captura": horario.offset_captura, "capturada_em_utc": horario.capturada_em_utc,
            "chave_idempotencia": chave_idempotencia,
        }
        try:
            reservado = self.repositorio.reservar(registro)
        except ReservaDuplicada:
            existente = self.repositorio.obter_por_idempotencia(usuario_id, chave_idempotencia)
            if existente is None:
                raise FalhaFotografia("inconsistencia_interna", 500) from None
            return self._repetir(existente, conteudo, resumo), False
        return self._armazenar(reservado, conteudo), True

    def _repetir(self, existente, conteudo, resumo):
        if existente["sha256"] != resumo or existente["tamanho_bytes"] != len(conteudo):
            raise FalhaFotografia("idempotencia_conflitante", 409, foto_id=existente["foto_id"])
        if existente["estado_armazenamento"] == "armazenado":
            return existente
        return self._armazenar(existente, conteudo)   # retomada de envio anterior incompleto

    def _armazenar(self, registro, conteudo):
        foto_id = str(registro["foto_id"])
        try:
            try:
                self.armazenamento.gravar(registro["chave_objeto"], conteudo, registro["mime"],
                                          foto_id, registro["sha256"])
            except ObjetoExistente:
                pass   # tentativa anterior gravou; a conferência abaixo decide
            confere = self.armazenamento.conferir(registro["chave_objeto"], registro["tamanho_bytes"],
                                                  registro["sha256"])
        except FalhaFotografia as falha:
            self._registrar_erro(foto_id, falha.codigo)
            raise FalhaFotografia(falha.codigo, falha.estado_http, foto_id=foto_id) from None
        if not confere:
            # Objeto ausente após PUT aceito, ou conteúdo diferente na mesma chave: não sobrescrever.
            self._registrar_erro(foto_id, "inconsistencia_armazenamento")
            raise FalhaFotografia("inconsistencia_armazenamento", 500, foto_id=foto_id)
        try:
            return self.repositorio.marcar_armazenada(foto_id)
        except psycopg.Error:
            registro_log.warning("fotografia_registro_pendente foto_id=%s", foto_id)
            raise FalhaFotografia("registro_pendente", 503, foto_id=foto_id) from None

    def _registrar_erro(self, foto_id, codigo):
        try:
            self.repositorio.marcar_erro(foto_id, codigo)
        except psycopg.Error:
            # Linha permanece `reservado`; a reconciliação continua possível.
            registro_log.warning("fotografia_estado_nao_atualizado foto_id=%s", foto_id)

    def obter(self, foto_id):
        registro = self.repositorio.obter(foto_id)
        if registro is None:
            raise FalhaFotografia("fotografia_inexistente", 404)
        return registro

    def ler_arquivo(self, foto_id):
        registro = self.obter(foto_id)
        if registro["estado_armazenamento"] != "armazenado":
            raise FalhaFotografia("armazenamento_pendente", 409, foto_id=str(foto_id))
        conteudo = self.armazenamento.ler(registro["chave_objeto"], registro["tamanho_bytes"])
        # Conferência na saída: comprimento e hash iguais aos registrados no recebimento.
        if len(conteudo) != registro["tamanho_bytes"] or hashlib.sha256(conteudo).hexdigest() != registro["sha256"]:
            registro_log.error("fotografia_objeto_divergente foto_id=%s", foto_id)
            raise FalhaFotografia("inconsistencia_armazenamento", 500, foto_id=str(foto_id))
        return registro, conteudo

    def reconciliar_pendentes(self, idade_minima_segundos=60, limite=100):
        """Conclui linhas cujo objeto já está íntegro no S3. Nunca apaga linha nem objeto."""
        resumo = {"concluidas": 0, "sem_objeto": 0, "falhas": 0}
        for registro in self.repositorio.listar_pendentes(idade_minima_segundos, limite):
            try:
                if self.armazenamento.conferir(registro["chave_objeto"], registro["tamanho_bytes"], registro["sha256"]):
                    self.repositorio.marcar_armazenada(registro["foto_id"])
                    resumo["concluidas"] += 1
                else:
                    resumo["sem_objeto"] += 1   # cliente precisa reenviar com a mesma Idempotency-Key
            except (FalhaFotografia, psycopg.Error):
                resumo["falhas"] += 1
        return resumo


_servico = None


def obter_servico_fotografias():
    global _servico
    if _servico is None:
        configuracao = ConfiguracaoArmazenamento.ambiente()
        _servico = ServicoFotografias(obter_repositorio_fotografias(), ArmazenamentoFotografias(configuracao))
    return _servico


if __name__ == "__main__":
    # Uso: docker compose --profile infra-v2 exec auth-api python -B -m auth_service.servico_fotografias
    import json
    try:
        print(json.dumps(obter_servico_fotografias().reconciliar_pendentes()))
    except Exception:
        raise SystemExit("Reconciliação não concluída; detalhes omitidos para proteger configuração.") from None
