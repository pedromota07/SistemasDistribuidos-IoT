"""Sincronizador independente: associação ambiental das fotografias → InfluxDB de metadados.

Consistência eventual com outbox transacional (PostgreSQL e InfluxDB não compartilham transação):
1. a confirmação do armazenamento da foto cria a linha em app.associacoes_temporais (mesma
   transação) — e a reconciliação periódica cria as que faltarem (fotos anteriores à etapa);
2. o sincronizador reclama a linha (reserva com expiração, SKIP LOCKED), espera a janela de
   estabilização, consulta as leituras BRUTAS de sensores (credencial somente leitura) e calcula
   a associação;
3. o snapshot é guardado no PostgreSQL ANTES de qualquer escrita externa (imutável);
4. o snapshot é gravado no bucket de metadados (credencial própria) e lido de volta;
5. só então a linha vira `sincronizado`.

Semântica: ao menos uma vez, com efeito lógico idempotente — reenviar o mesmo snapshot grava os
mesmos pontos (mesma identidade no InfluxDB). Falhas externas mantêm a linha pendente com código
identificável e nova tentativa com espera crescente; a foto e o arquivo nunca são afetados.

Uso: python -B -m auth_service.sincronizacao_metadados [--uma-vez]
"""
import argparse
from dataclasses import replace
from datetime import timedelta
import logging
from pathlib import Path
import signal
import socket
import time
import uuid

import psycopg
from psycopg.types.json import Jsonb

from auth_service.associacao_ambiental import calcular_associacao
from auth_service.banco_dados import conectar_banco
from auth_service.cliente_influxdb import ClienteInfluxLeitura, ConfiguracaoLeitura
from auth_service.consulta_sensores import FalhaConsulta, IntervaloConsulta
from auth_service.destino_metadados_influx import FalhaDestino, conferir, obter_destino
from auth_service.historico_integrado import nanos_de_datetime
from auth_service.politica_temporal import (
    GRANDEZAS, PoliticaTemporal, agora_utc, disponivel_para_calculo, instante_referencia,
)

registro_log = logging.getLogger("sincronizacao_metadados")
ARQUIVO_VIVO = Path("/tmp/sincronizador-vivo")
ESPERA_MAXIMA = 3600
ESPERA_DESTINO_NAO_CONFIGURADO = 300
CODIGOS_SEM_CREDENCIAL = ("destino_nao_configurado", "leitura_confirmacao_nao_configurada")


def espera_apos_falha(tentativas):
    return min(30 * 2 ** max(tentativas - 1, 0), ESPERA_MAXIMA)


class RepositorioAssociacoes:
    def __init__(self, conexao=conectar_banco):
        self.conexao = conexao

    @staticmethod
    def enfileirar(conexao, foto_id, versao_politica):
        """Chamado dentro da transação que confirma o armazenamento (outbox transacional)."""
        conexao.execute(
            "INSERT INTO app.associacoes_temporais(foto_id, versao_politica) "
            "SELECT foto_id, %s FROM app.fotografias WHERE foto_id=%s AND estado_armazenamento='armazenado' "
            "ON CONFLICT (foto_id, versao_politica) DO NOTHING", (versao_politica, foto_id))

    def reconciliar(self, versao_politica, limite=500):
        with self.conexao() as conexao:
            return conexao.execute(
                "INSERT INTO app.associacoes_temporais(foto_id, versao_politica) "
                "SELECT f.foto_id, %s FROM app.fotografias f WHERE f.estado_armazenamento='armazenado' "
                "AND NOT EXISTS (SELECT 1 FROM app.associacoes_temporais a WHERE a.foto_id=f.foto_id "
                "AND a.versao_politica=%s) ORDER BY f.armazenado_em LIMIT %s "
                "ON CONFLICT (foto_id, versao_politica) DO NOTHING",
                (versao_politica, versao_politica, limite)).rowcount

    def liberar_reservas_expiradas(self):
        with self.conexao() as conexao:
            return conexao.execute(
                "UPDATE app.associacoes_temporais SET estado='pendente', dono_reserva=NULL, reserva_expira_em=NULL, "
                "erro_codigo='reserva_expirada' WHERE estado='processando' AND reserva_expira_em < now()").rowcount

    def reclamar(self, dono, duracao_reserva, versao_politica):
        with self.conexao() as conexao:
            tarefa = conexao.execute(
                "WITH alvo AS (SELECT associacao_id FROM app.associacoes_temporais WHERE estado='pendente' "
                "AND versao_politica=%s AND proxima_execucao <= now() ORDER BY proxima_execucao "
                "LIMIT 1 FOR UPDATE SKIP LOCKED) "
                "UPDATE app.associacoes_temporais a SET estado='processando', dono_reserva=%s, "
                "reserva_expira_em=now() + make_interval(secs => %s), tentativas=a.tentativas + 1 "
                "FROM alvo WHERE a.associacao_id=alvo.associacao_id RETURNING a.*",
                (versao_politica, dono, duracao_reserva)).fetchone()
            if tarefa is None:
                return None
            foto = conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (tarefa["foto_id"],)).fetchone()
            return tarefa, foto

    def salvar_snapshot(self, tarefa, resultado):
        with self.conexao() as conexao:
            linha = conexao.execute(
                "UPDATE app.associacoes_temporais SET resultado=%s, calculado_em=now() WHERE associacao_id=%s "
                "AND dono_reserva=%s AND estado='processando' AND calculado_em IS NULL RETURNING *",
                (Jsonb(resultado), tarefa["associacao_id"], tarefa["dono_reserva"])).fetchone()
            if linha is None:
                # Outro processo já congelou o snapshot (ou a reserva expirou): vale o que está gravado.
                linha = conexao.execute("SELECT * FROM app.associacoes_temporais WHERE associacao_id=%s "
                                        "AND dono_reserva=%s AND estado='processando'",
                                        (tarefa["associacao_id"], tarefa["dono_reserva"])).fetchone()
            return linha

    def _liberar(self, tarefa, estado, proxima, codigo, descontar_tentativa=False):
        with self.conexao() as conexao:
            return conexao.execute(
                "UPDATE app.associacoes_temporais SET estado=%s, dono_reserva=NULL, reserva_expira_em=NULL, "
                "proxima_execucao=%s, erro_codigo=%s, tentativas=tentativas - %s "
                "WHERE associacao_id=%s AND dono_reserva=%s AND estado='processando' RETURNING *",
                (estado, proxima, codigo, 1 if descontar_tentativa else 0,
                 tarefa["associacao_id"], tarefa["dono_reserva"])).fetchone()

    def adiar(self, tarefa, quando):
        # Esperar a janela de estabilização não é tentativa nem erro.
        return self._liberar(tarefa, "pendente", quando, None, descontar_tentativa=True)

    def falhar(self, tarefa, codigo, quando, permanente=False):
        return self._liberar(tarefa, "erro" if permanente else "pendente", quando, codigo)

    def concluir(self, tarefa):
        with self.conexao() as conexao:
            return conexao.execute(
                "UPDATE app.associacoes_temporais SET estado='sincronizado', sincronizado_em=now(), "
                "dono_reserva=NULL, reserva_expira_em=NULL, erro_codigo=NULL "
                "WHERE associacao_id=%s AND dono_reserva=%s AND estado='processando' AND calculado_em IS NOT NULL "
                "RETURNING *", (tarefa["associacao_id"], tarefa["dono_reserva"])).fetchone()

    def obter(self, foto_id):
        with self.conexao() as conexao:
            return conexao.execute("SELECT * FROM app.associacoes_temporais WHERE foto_id=%s ORDER BY criado_em",
                                   (foto_id,)).fetchall()

    def estados(self, foto_ids, versao_politica):
        if not foto_ids:
            return {}
        with self.conexao() as conexao:
            linhas = conexao.execute(
                "SELECT foto_id, estado, erro_codigo, calculado_em IS NOT NULL AS calculada, "
                "resultado->>'estado' AS estado_associacao FROM app.associacoes_temporais "
                "WHERE versao_politica=%s AND foto_id = ANY(%s)", (versao_politica, list(foto_ids))).fetchall()
        return {str(linha["foto_id"]): linha for linha in linhas}


def ler_sensores_brutos(instante, tolerancia_segundos):
    """Leituras brutas de temperatura, umidade e pressão em [t − tol, t + tol] (credencial de leitura)."""
    configuracao = ConfiguracaoLeitura.ambiente()
    configuracao = replace(configuracao, campos=tuple(GRANDEZAS), limite=10000)
    alvo = nanos_de_datetime(instante)
    margem = tolerancia_segundos * 1_000_000_000
    leituras = ClienteInfluxLeitura(configuracao).consultar_medicoes(IntervaloConsulta(alvo - margem, alvo + margem + 1))
    return leituras, configuracao.origem


class SincronizadorMetadados:
    def __init__(self, repositorio, politica, ler_sensores=ler_sensores_brutos, destino=obter_destino,
                 relogio=agora_utc, dono=None, duracao_reserva=120):
        self.repositorio = repositorio
        self.politica = politica
        self.ler_sensores = ler_sensores
        self.destino = destino
        self.relogio = relogio
        self.dono = dono or f"sinc:{socket.gethostname()[:40]}:{uuid.uuid4().hex[:8]}"
        self.duracao_reserva = duracao_reserva
        self.parar = False

    def processar_proxima(self):
        """Processa no máximo uma associação; devolve o estado final ou None se a fila estava vazia."""
        self.repositorio.liberar_reservas_expiradas()
        reclamada = self.repositorio.reclamar(self.dono, self.duracao_reserva, self.politica.versao)
        if reclamada is None:
            return None
        tarefa, foto = reclamada
        agora = self.relogio()
        try:
            if foto is None or foto["estado_armazenamento"] != "armazenado":
                self.repositorio.falhar(tarefa, "fotografia_nao_armazenada", agora, permanente=True)
                return self._registrar(tarefa, "erro", "fotografia_nao_armazenada")
            snapshot = tarefa["resultado"]
            if snapshot is None:
                referencia = instante_referencia(foto, self.politica)
                pronto = disponivel_para_calculo(referencia, self.politica, agora)
                if pronto > agora:
                    self.repositorio.adiar(tarefa, pronto)
                    return self._registrar(tarefa, "aguardando_janela", None)
                leituras, origem = [], None
                if referencia.utilizavel:
                    leituras, origem = self.ler_sensores(referencia.instante_utc, self.politica.tolerancia_segundos)
                linha = self.repositorio.salvar_snapshot(tarefa, calcular_associacao(foto, self.politica, leituras, origem))
                if linha is None:
                    return self._registrar(tarefa, "reserva_perdida", None)
                snapshot = linha["resultado"]
            destino = self.destino()
            destino.gravar(snapshot)
            # HTTP 204 não comprova persistência: só a leitura (credencial própria) conclui a tarefa.
            if not conferir(snapshot, destino.ler(
                    snapshot["foto"]["foto_id"], snapshot["versao_politica"], int(snapshot["instante_ponto_ns"]))):
                raise FalhaDestino("verificacao_divergente")
            final = "sincronizado" if self.repositorio.concluir(tarefa) else "reserva_perdida"
            return self._registrar(tarefa, final, None)
        except FalhaConsulta as falha:
            # Falha ao LER sensores não equivale a "sem leituras": nada é calculado, tenta depois.
            codigo = f"sensores_{falha.codigo}"[:64]
            self.repositorio.falhar(tarefa, codigo, agora + timedelta(seconds=espera_apos_falha(tarefa["tentativas"])))
            return self._registrar(tarefa, "pendente", codigo)
        except FalhaDestino as falha:
            # Sem credencial (escrita ou leitura de confirmação) não adianta insistir logo; a gravação
            # já aceita é reenviada depois (idempotente) e só é concluída quando puder ser conferida.
            espera = (ESPERA_DESTINO_NAO_CONFIGURADO if falha.codigo in CODIGOS_SEM_CREDENCIAL
                      else espera_apos_falha(tarefa["tentativas"]))
            self.repositorio.falhar(tarefa, falha.codigo, agora + timedelta(seconds=espera))
            return self._registrar(tarefa, "pendente", falha.codigo)
        except psycopg.Error:
            # Banco indisponível no meio: a reserva expira e outra execução retoma.
            return self._registrar(tarefa, "banco_indisponivel", "banco_indisponivel")

    def _registrar(self, tarefa, estado, codigo):
        # Somente identificadores e códigos: sem valores, URLs ou credenciais.
        registro_log.info("associacao foto=%s versao=%s tentativa=%s estado=%s codigo=%s",
                          tarefa["foto_id"], tarefa["versao_politica"], tarefa["tentativas"], estado, codigo or "-")
        return estado

    def executar(self, uma_vez=False, intervalo_ocioso=5, intervalo_reconciliacao=60, dormir=time.sleep):
        processadas, ultima_reconciliacao = 0, None
        while not self.parar:
            try:
                ARQUIVO_VIVO.touch()
            except OSError:
                pass
            try:
                instante = time.monotonic()
                if ultima_reconciliacao is None or instante - ultima_reconciliacao >= intervalo_reconciliacao:
                    criadas = self.repositorio.reconciliar(self.politica.versao)
                    ultima_reconciliacao = instante
                    if criadas:
                        registro_log.info("reconciliacao associacoes_criadas=%d", criadas)
                estado = self.processar_proxima()
            except psycopg.Error:
                registro_log.warning("banco_indisponivel; nova tentativa após espera")
                if uma_vez:
                    raise
                estado = None
            if estado is None:
                if uma_vez:
                    return processadas
                dormir(intervalo_ocioso)
            else:
                processadas += 1
        return processadas


def main(argumentos=None):
    opcoes = argparse.ArgumentParser(description="Sincroniza a associação ambiental das fotografias com o InfluxDB.")
    opcoes.add_argument("--uma-vez", action="store_true", help="Esvazia a fila disponível e termina.")
    argumentos = opcoes.parse_args(argumentos)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    politica = PoliticaTemporal.ambiente()
    sincronizador = SincronizadorMetadados(RepositorioAssociacoes(), politica)

    def encerrar(_sinal, _quadro):
        sincronizador.parar = True

    signal.signal(signal.SIGTERM, encerrar)
    registro_log.info("sincronizador iniciado versao_politica=%s", politica.versao)
    processadas = sincronizador.executar(uma_vez=argumentos.uma_vez)
    if argumentos.uma_vez:
        print('{"processadas": %d, "versao_politica": "%s"}' % (processadas, politica.versao), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
