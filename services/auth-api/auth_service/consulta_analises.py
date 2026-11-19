"""Leitura dos resultados persistidos da análise. A API nunca executa YOLO/OCR."""
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, field_serializer

from auth_service.banco_dados import conectar_banco
from auth_service.repositorio_fotografias import versao_pipeline_configurada

EstadoOcr = Literal["nao_executado", "texto_encontrado", "sem_texto", "erro"]


def utc_texto(valor):
    return None if valor is None else valor.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class Caixa(BaseModel):
    x_min: float
    y_min: float
    x_max: float
    y_max: float


class DeteccaoPublica(BaseModel):
    indice: int
    classe: str
    confianca: float
    caixa: Caixa
    estado_ocr: EstadoOcr
    texto_ocr: str | None


class ResultadoPublico(BaseModel):
    modelo: str
    modelo_sha256: str
    limiar_confianca: float
    tamanho_inferencia: int
    classes_interesse: list[str]
    largura: int
    altura: int
    estado_ocr: EstadoOcr
    texto_ocr: str | None
    idiomas_ocr: str | None
    versao_tesseract: str | None
    duracao_ms: int
    concluido_em: datetime
    deteccoes: list[DeteccaoPublica]

    @field_serializer("concluido_em")
    def serializar(self, valor):
        return utc_texto(valor)


class TarefaPublica(BaseModel):
    estado: Literal["pendente", "processando", "concluido", "erro"]
    tentativas: int
    maximo_tentativas: int
    criado_em: datetime
    iniciado_em: datetime | None
    concluido_em: datetime | None
    proxima_execucao: datetime | None
    erro_codigo: str | None
    reserva_expirada: bool

    @field_serializer("criado_em", "iniciado_em", "concluido_em", "proxima_execucao")
    def serializar(self, valor):
        return utc_texto(valor)


class AnalisePublica(BaseModel):
    foto_id: UUID
    estado_analise: Literal["pendente", "processando", "concluido", "erro"]
    estado_armazenamento: Literal["reservado", "armazenado", "erro"]
    versao_pipeline: str
    tarefa: TarefaPublica | None
    resultado: ResultadoPublico | None


class RepositorioConsultaAnalises:
    def __init__(self, conexao=conectar_banco, versao_pipeline=None):
        self.conexao = conexao
        self.versao_pipeline = versao_pipeline or versao_pipeline_configurada()

    def obter(self, foto_id):
        """Devolve None se a fotografia não existe; sem colunas internas (chave S3, dono da reserva)."""
        with self.conexao() as conexao:
            foto = conexao.execute(
                "SELECT foto_id, estado_analise, estado_armazenamento FROM app.fotografias WHERE foto_id=%s",
                (foto_id,)).fetchone()
            if foto is None:
                return None
            tarefa = conexao.execute(
                "SELECT estado, tentativas, maximo_tentativas, criado_em, iniciado_em, concluido_em, "
                "CASE WHEN estado='pendente' THEN proxima_execucao END AS proxima_execucao, erro_codigo, "
                "(estado='processando' AND reserva_expira_em < now()) AS reserva_expirada "
                "FROM app.tarefas_analise WHERE foto_id=%s AND versao_pipeline=%s",
                (foto_id, self.versao_pipeline)).fetchone()
            resultado = conexao.execute(
                "SELECT modelo, modelo_sha256, limiar_confianca, tamanho_inferencia, classes_interesse, largura, altura, "
                "estado_ocr, texto_ocr, idiomas_ocr, versao_tesseract, duracao_ms, concluido_em "
                "FROM app.resultados_analise WHERE foto_id=%s AND versao_pipeline=%s",
                (foto_id, self.versao_pipeline)).fetchone()
            deteccoes = []
            if resultado:
                deteccoes = conexao.execute(
                    "SELECT indice, classe, confianca, x_min, y_min, x_max, y_max, estado_ocr, texto_ocr "
                    "FROM app.deteccoes_analise WHERE foto_id=%s AND versao_pipeline=%s ORDER BY indice",
                    (foto_id, self.versao_pipeline)).fetchall()
        return montar_analise(foto, tarefa, resultado, deteccoes, self.versao_pipeline)


def montar_analise(foto, tarefa, resultado, deteccoes, versao_pipeline):
    publico = None
    if resultado:
        publico = ResultadoPublico(**dict(resultado), deteccoes=[DeteccaoPublica(
            indice=d["indice"], classe=d["classe"], confianca=round(float(d["confianca"]), 4),
            caixa=Caixa(x_min=d["x_min"], y_min=d["y_min"], x_max=d["x_max"], y_max=d["y_max"]),
            estado_ocr=d["estado_ocr"], texto_ocr=d["texto_ocr"]) for d in deteccoes])
    return AnalisePublica(foto_id=foto["foto_id"], estado_analise=foto["estado_analise"],
                          estado_armazenamento=foto["estado_armazenamento"], versao_pipeline=versao_pipeline,
                          tarefa=TarefaPublica(**dict(tarefa)) if tarefa else None, resultado=publico)


@lru_cache
def obter_repositorio_analises():
    return RepositorioConsultaAnalises()
