"""Coordena PostgreSQL e SeaweedFS sem transação distribuída.

Protocolo (cada passo é idempotente e nada é apagado em caso de falha):
1. INSERT da linha em `reservado` com foto_id, chave, tamanho e SHA-256;
2. PUT condicional (`If-None-Match: *`) dos bytes originais: nunca sobrescreve;
3. GET confere metadados e SHA-256. Para um bucket protegido, usa a versão retornada pelo PUT
   e verifica a retenção COMPLIANCE.
4. Confirma o armazenamento e enfileira a análise na mesma transação.

Falha em 2 ou 3 → linha `erro` (ou `reservado`, se o banco também falhar).
Após falha em 4, a reconciliação de uma reserva protegida seleciona uma única versão íntegra.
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
from auth_service.horario_captura import (
    HorarioDeclaradoInvalido, combinar_horario, interpretar_horario_declarado, verificar_plausibilidade,
)
from auth_service.repositorio_fotografias import ReferenciaDivergente, ReservaDuplicada, obter_repositorio_fotografias

registro_log = logging.getLogger("uvicorn.error")


class ServicoFotografias:
    def __init__(self, repositorio, armazenamento, relogio=lambda: datetime.now(timezone.utc)):
        self.repositorio = repositorio
        self.armazenamento = armazenamento
        self.relogio = relogio

    def enviar(self, usuario, envio, chave_idempotencia=None, horario_declarado=None):
        """Devolve (registro, criado). `criado=False` indica repetição idempotente.

        `horario_declarado`: texto RFC 3339 opcional informado pelo navegador para um quadro
        capturado pela câmera. É validado aqui e nunca substitui um horário EXIF.
        """
        chave_idempotencia = validar_chave_idempotencia(chave_idempotencia)
        imagem = validar_imagem(envio)
        try:
            declarado = None if horario_declarado is None else interpretar_horario_declarado(horario_declarado)
            horario = combinar_horario(imagem.horario, declarado)
        except HorarioDeclaradoInvalido as falha:
            raise FalhaFotografia(falha.codigo, 422) from None
        conteudo = envio.conteudo
        resumo = hashlib.sha256(conteudo).hexdigest()
        usuario_id = str(usuario["identificador"])
        if chave_idempotencia:
            existente = self.repositorio.obter_por_idempotencia(usuario_id, chave_idempotencia)
            if existente:
                return self._repetir(existente, conteudo, resumo, horario), False
        recebido_em = self.relogio()
        if declarado is not None:
            try:
                verificar_plausibilidade(declarado, recebido_em)
            except HorarioDeclaradoInvalido as falha:
                raise FalhaFotografia(falha.codigo, 422) from None
        foto_id = str(uuid.uuid4())
        registro = {
            "foto_id": foto_id, "usuario_id": usuario_id,
            "chave_objeto": self.armazenamento.montar_chave(usuario_id, foto_id, imagem.extensao),
            "mime": imagem.mime, "tamanho_bytes": len(conteudo), "sha256": resumo,
            "largura": imagem.largura, "altura": imagem.altura,
            # Instante de recebimento pelo servidor; NUNCA usado como horário de captura.
            "enviada_em": recebido_em,
            "fonte_horario": horario.fonte_horario, "capturada_em_local": horario.capturada_em_local,
            "offset_captura": horario.offset_captura, "capturada_em_utc": horario.capturada_em_utc,
            "captura_declarada_utc": horario.captura_declarada_utc,
            "offset_captura_declarada": horario.offset_captura_declarada,
            "chave_idempotencia": chave_idempotencia,
            "bucket_objeto": self.armazenamento.configuracao.bucket_protegido,
        }
        try:
            reservado = self.repositorio.reservar(registro)
        except ReservaDuplicada:
            existente = self.repositorio.obter_por_idempotencia(usuario_id, chave_idempotencia)
            if existente is None:
                raise FalhaFotografia("inconsistencia_interna", 500) from None
            return self._repetir(existente, conteudo, resumo, horario), False
        return self._armazenar(reservado, conteudo), True

    def _repetir(self, existente, conteudo, resumo, horario):
        if existente["sha256"] != resumo or existente["tamanho_bytes"] != len(conteudo):
            raise FalhaFotografia("idempotencia_conflitante", 409, foto_id=existente["foto_id"])
        # Mesmos bytes, mas outra informação temporal: o registro original prevalece e a
        # divergência é recusada em vez de ignorada (os metadados de origem são imutáveis).
        if (existente["fonte_horario"], existente.get("captura_declarada_utc"), existente.get("offset_captura_declarada")) != (
                horario.fonte_horario, horario.captura_declarada_utc, horario.offset_captura_declarada):
            raise FalhaFotografia("idempotencia_conflitante", 409, foto_id=existente["foto_id"])
        if existente["estado_armazenamento"] == "armazenado":
            return self._validar_armazenada(existente)
        return self._armazenar(existente, conteudo)   # retomada de envio anterior incompleto

    def _conferir(self, registro, versao, *, exigir_retencao=False):
        return self.armazenamento.conferir(
            registro["chave_objeto"], registro["tamanho_bytes"], registro["sha256"],
            bucket=registro.get("bucket_objeto"), versao=versao, foto_id=registro["foto_id"],
            retencao_desde=registro["enviada_em"] if exigir_retencao else None,
        )

    def _validar_armazenada(self, registro):
        if not self._conferir(registro, registro.get("versao_objeto")):
            raise FalhaFotografia("inconsistencia_armazenamento", 500, foto_id=str(registro["foto_id"]))
        return registro

    def _armazenar(self, registro, conteudo):
        foto_id = str(registro["foto_id"])
        bucket = registro.get("bucket_objeto")
        versao = None
        try:
            if bucket is not None and bucket != self.armazenamento.configuracao.bucket_protegido:
                raise FalhaFotografia("registro_pendente", 503)
            if bucket is not None or self.armazenamento.configuracao.bucket_protegido is None:
                try:
                    versao = self.armazenamento.gravar(registro["chave_objeto"], conteudo, registro["mime"],
                                                      foto_id, registro["sha256"], bucket=bucket)
                except ObjetoExistente:
                    if bucket is not None:
                        atual = self.obter(foto_id)
                        if atual["estado_armazenamento"] == "armazenado":
                            return self._validar_armazenada(atual)
                        raise FalhaFotografia("registro_pendente", 503) from None
            confere = self._conferir(registro, versao, exigir_retencao=bucket is not None)
        except FalhaFotografia as falha:
            if falha.codigo != "registro_pendente":
                self._registrar_erro(foto_id, falha.codigo)
            raise FalhaFotografia(falha.codigo, falha.estado_http, foto_id=foto_id) from None
        except psycopg.Error:
            raise FalhaFotografia("registro_pendente", 503, foto_id=foto_id) from None
        if not confere:
            # Objeto ausente após PUT aceito, ou conteúdo diferente na mesma chave: não sobrescrever.
            self._registrar_erro(foto_id, "inconsistencia_armazenamento")
            raise FalhaFotografia("inconsistencia_armazenamento", 500, foto_id=foto_id)
        try:
            return self.repositorio.marcar_armazenada(foto_id, versao)
        except (psycopg.Error, ReferenciaDivergente):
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
        conteudo = self.armazenamento.ler(registro["chave_objeto"], registro["tamanho_bytes"],
                                        bucket=registro.get("bucket_objeto"), versao=registro.get("versao_objeto"))
        # Conferência na saída: comprimento e hash iguais aos registrados no recebimento.
        if len(conteudo) != registro["tamanho_bytes"] or hashlib.sha256(conteudo).hexdigest() != registro["sha256"]:
            registro_log.error("fotografia_objeto_divergente foto_id=%s", foto_id)
            raise FalhaFotografia("inconsistencia_armazenamento", 500, foto_id=str(foto_id))
        return registro, conteudo

    def reconciliar_pendentes(self, idade_minima_segundos=60, limite=100, *, catalogo=None, foto_id=None):
        """Conclui linhas cujo objeto já está íntegro no S3. Nunca apaga linha nem objeto."""
        resumo = {"concluidas": 0, "sem_objeto": 0, "falhas": 0}
        if foto_id is None:
            pendentes = self.repositorio.listar_pendentes(idade_minima_segundos, limite)
        else:
            registro = self.obter(foto_id)
            pendentes = [registro] if registro["estado_armazenamento"] != "armazenado" else []
        for registro in pendentes:
            try:
                versao = None
                if registro.get("bucket_objeto") is not None:
                    if catalogo is None:
                        resumo["falhas"] += 1
                        continue
                    versao = self.armazenamento.recuperar_versao(registro, catalogo)
                    confere = versao is not None
                else:
                    confere = self._conferir(registro, None)
                if confere:
                    self.repositorio.marcar_armazenada(registro["foto_id"], versao)
                    resumo["concluidas"] += 1
                else:
                    resumo["sem_objeto"] += 1   # cliente precisa reenviar com a mesma Idempotency-Key
            except (FalhaFotografia, psycopg.Error, ReferenciaDivergente):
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
