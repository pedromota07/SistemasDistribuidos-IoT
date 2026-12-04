"""Persistência de metadados em app.fotografias; a conta da API não exclui linhas."""
from functools import lru_cache
import os
import re

import psycopg

from auth_service.analise_principal import ESTADO_PRINCIPAL, juntar_analise
from auth_service.banco_dados import conectar_banco
from auth_service.politica_temporal import PoliticaTemporal
from auth_service.sincronizacao_metadados import RepositorioAssociacoes

COLUNAS_RESERVA = (
    "foto_id", "usuario_id", "chave_objeto", "mime", "tamanho_bytes", "sha256", "largura", "altura",
    "enviada_em", "fonte_horario", "capturada_em_local", "offset_captura", "capturada_em_utc",
    "captura_declarada_utc", "offset_captura_declarada",
    "chave_idempotencia", "bucket_objeto",   # bucket_objeto permanece por último (lido com .get em reservar)
)


PADRAO_VERSAO_PIPELINE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
VERSAO_PIPELINE_PADRAO = "yoloworld-s-categorias-r2"
SUFIXOS_OCR = {"0": "-ocr-det", "1": "-ocr-sempre"}


def versao_pipeline_configurada():
    modo_ocr = os.getenv("OCR_SEM_DETECCAO", "0")
    if modo_ocr != "0":
        raise ValueError("OCR_SEM_DETECCAO deve ser 0.")
    versao = os.getenv("VERSAO_PIPELINE_ANALISE", VERSAO_PIPELINE_PADRAO)
    sufixo = SUFIXOS_OCR[modo_ocr]
    if not versao.endswith(tuple(SUFIXOS_OCR.values())):
        versao += sufixo
    if (not PADRAO_VERSAO_PIPELINE.fullmatch(versao) or not versao.endswith(sufixo)
            or versao.removesuffix(sufixo) in ("yolov8s-coco-tesseract-v1", "yolov8s-coco-tesseract-v2")):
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


class ReferenciaDivergente(Exception):
    """Outra confirmação venceu a corrida com um VersionId diferente."""


class RepositorioFotografias:
    def __init__(self, conexao=conectar_banco, versao_pipeline=None, versao_associacao=None):
        self.conexao = conexao
        self.versao_pipeline = versao_pipeline or versao_pipeline_configurada()
        self.maximo_tentativas = maximo_tentativas_configurado()
        self.versao_associacao = versao_associacao or PoliticaTemporal.ambiente().versao

    def reservar(self, registro):
        colunas = ",".join(COLUNAS_RESERVA)
        marcadores = ",".join(["%s"] * len(COLUNAS_RESERVA))
        try:
            with self.conexao() as conexao:
                return conexao.execute(
                    f"INSERT INTO app.fotografias({colunas}) VALUES ({marcadores}) RETURNING *",
                    tuple(registro[coluna] for coluna in COLUNAS_RESERVA[:-1]) + (registro.get("bucket_objeto"),),
                ).fetchone()
        except psycopg.errors.UniqueViolation:
            if registro.get("chave_idempotencia"):
                raise ReservaDuplicada() from None
            raise

    def obter(self, foto_id):
        with self.conexao() as conexao:
            registro = conexao.execute(
                f"SELECT f.*, {ESTADO_PRINCIPAL} AS estado_principal FROM app.fotografias f "
                f"{juntar_analise()} WHERE f.foto_id=%(id)s",
                {"id": foto_id, "versao": self.versao_pipeline}).fetchone()
            if registro:
                registro["estado_analise"] = registro.pop("estado_principal")
            return registro

    def obter_por_idempotencia(self, usuario_id, chave_idempotencia):
        with self.conexao() as conexao:
            return conexao.execute(
                "SELECT * FROM app.fotografias WHERE usuario_id=%s AND chave_idempotencia=%s",
                (usuario_id, chave_idempotencia),
            ).fetchone()

    def marcar_armazenada(self, foto_id, versao_objeto=None):
        # Uma única transação (o contexto da conexão faz COMMIT no fim ou ROLLBACK em erro):
        # confirmar o armazenamento e enfileirar a análise são indivisíveis. Se o INSERT
        # da tarefa falhar, a foto continua pendente e a retomada/reconciliação repete tudo.
        with self.conexao() as conexao:
            # Idempotente: repetir sobre uma linha já armazenada só a devolve.
            registro = conexao.execute(
                "UPDATE app.fotografias SET estado_armazenamento='armazenado', armazenado_em=now(), "
                "erro_armazenamento=NULL, versao_objeto=%s "
                "WHERE foto_id=%s AND estado_armazenamento IN ('reservado','erro') RETURNING *",
                (versao_objeto, foto_id),
            ).fetchone()
            if registro is None:
                atual = conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()
                if atual is None or atual["versao_objeto"] != versao_objeto:
                    raise ReferenciaDivergente()
                return atual
            conexao.execute(
                "INSERT INTO app.tarefas_analise(foto_id, versao_pipeline, maximo_tentativas) "
                "SELECT foto_id, %s, %s FROM app.fotografias WHERE foto_id=%s AND estado_armazenamento='armazenado' "
                "ON CONFLICT (foto_id, versao_pipeline) DO NOTHING",
                (self.versao_pipeline, self.maximo_tentativas, foto_id),
            )
            # Outbox transacional (Etapa 3): a associação ambiental fica pendente na mesma transação.
            RepositorioAssociacoes.enfileirar(conexao, foto_id, self.versao_associacao)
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
