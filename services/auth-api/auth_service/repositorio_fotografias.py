"""Persistência de metadados em app.fotografias; a conta da API não exclui linhas."""
from functools import lru_cache
import os
import re

import psycopg

from auth_service.banco_dados import conectar_banco

COLUNAS_RESERVA = (
    "foto_id", "usuario_id", "chave_objeto", "mime", "tamanho_bytes", "sha256", "largura", "altura",
    "enviada_em", "fonte_horario", "capturada_em_local", "offset_captura", "capturada_em_utc",
    "chave_idempotencia",
)


PADRAO_VERSAO_PIPELINE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
VERSAO_PIPELINE_PADRAO = "yolov8s-coco-tesseract-v3"


def versao_pipeline_configurada():
    versao = os.getenv("VERSAO_PIPELINE_ANALISE", VERSAO_PIPELINE_PADRAO)
    if not PADRAO_VERSAO_PIPELINE.fullmatch(versao):
        raise ValueError("VERSAO_PIPELINE_ANALISE inválida.")
    return versao


def maximo_tentativas_configurado():
    try:
        maximo = int(os.getenv("MAXIMO_TENTATIVAS_ANALISE", "3"))
        if not 1 <= maximo <= 10:
            raise ValueError()
        return maximo
    except ValueError:
        raise ValueError("MAXIMO_TENTATIVAS_ANALISE deve estar entre 1 e 10.") from None


class ReservaDuplicada(Exception):
    """Mesma chave de idempotência do mesmo usuário já reservada (corrida entre envios)."""


class RepositorioFotografias:
    def __init__(self, conexao=conectar_banco, versao_pipeline=None):
        self.conexao = conexao
        self.versao_pipeline = versao_pipeline or versao_pipeline_configurada()
        self.maximo_tentativas = maximo_tentativas_configurado()

    def reservar(self, registro):
        colunas = ",".join(COLUNAS_RESERVA)
        marcadores = ",".join(["%s"] * len(COLUNAS_RESERVA))
        try:
            with self.conexao() as conexao:
                return conexao.execute(
                    f"INSERT INTO app.fotografias({colunas}) VALUES ({marcadores}) RETURNING *",
                    tuple(registro[coluna] for coluna in COLUNAS_RESERVA),
                ).fetchone()
        except psycopg.errors.UniqueViolation:
            if registro.get("chave_idempotencia"):
                raise ReservaDuplicada() from None
            raise

    def obter(self, foto_id):
        with self.conexao() as conexao:
            return conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()

    def obter_por_idempotencia(self, usuario_id, chave_idempotencia):
        with self.conexao() as conexao:
            return conexao.execute(
                "SELECT * FROM app.fotografias WHERE usuario_id=%s AND chave_idempotencia=%s",
                (usuario_id, chave_idempotencia),
            ).fetchone()

    def marcar_armazenada(self, foto_id):
        # Uma única transação (o contexto da conexão faz COMMIT no fim ou ROLLBACK em erro):
        # confirmar o armazenamento e enfileirar a análise são indivisíveis. Se o INSERT
        # da tarefa falhar, a foto continua pendente e a retomada/reconciliação repete tudo.
        with self.conexao() as conexao:
            # Idempotente: repetir sobre uma linha já armazenada só a devolve.
            conexao.execute(
                "UPDATE app.fotografias SET estado_armazenamento='armazenado', armazenado_em=now(), "
                "erro_armazenamento=NULL WHERE foto_id=%s AND estado_armazenamento IN ('reservado','erro')",
                (foto_id,),
            )
            conexao.execute(
                "INSERT INTO app.tarefas_analise(foto_id, versao_pipeline, maximo_tentativas) "
                "SELECT foto_id, %s, %s FROM app.fotografias WHERE foto_id=%s AND estado_armazenamento='armazenado' "
                "ON CONFLICT (foto_id, versao_pipeline) DO NOTHING",
                (self.versao_pipeline, self.maximo_tentativas, foto_id),
            )
            return conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()

    def marcar_erro(self, foto_id, codigo):
        with self.conexao() as conexao:
            conexao.execute(
                "UPDATE app.fotografias SET estado_armazenamento='erro', erro_armazenamento=%s "
                "WHERE foto_id=%s AND estado_armazenamento <> 'armazenado'",
                (codigo, foto_id),
            )

    def listar_pendentes(self, idade_minima_segundos=60, limite=100):
        with self.conexao() as conexao:
            return conexao.execute(
                "SELECT * FROM app.fotografias WHERE estado_armazenamento <> 'armazenado' "
                "AND criado_em < now() - make_interval(secs => %s) ORDER BY criado_em LIMIT %s",
                (idade_minima_segundos, limite),
            ).fetchall()


@lru_cache
def obter_repositorio_fotografias():
    return RepositorioFotografias()
