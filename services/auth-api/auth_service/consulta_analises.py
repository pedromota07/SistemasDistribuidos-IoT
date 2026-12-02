"""Leitura dos resultados persistidos da análise. A API nunca executa YOLO/OCR."""
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, field_serializer

from auth_service.banco_dados import conectar_banco
from auth_service.repositorio_fotografias import versao_pipeline_configurada

EstadoOcr = Literal["nao_executado", "texto_encontrado", "sem_texto", "erro"]
# Por que o OCR não foi executado (somente quando estado_ocr = nao_executado). Derivado de
# invariantes do worker: a imagem inteira só fica sem OCR quando o YOLO não encontrou classe
# de interesse e o worker roda com OCR_SEM_DETECCAO=0; uma
# região só fica sem OCR quando excede MAXIMO_REGIOES_OCR.
MotivoOcr = Literal["sem_deteccao_relevante", "limite_regioes_ocr"]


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
    motivo_ocr: MotivoOcr | None = None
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
    motivo_ocr: MotivoOcr | None = None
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
    # Versões com tarefa registrada para a foto (mais recente primeiro), para alternar a consulta.
    versoes_disponiveis: list[str] = []


class RepositorioConsultaAnalises:
    def __init__(self, conexao=conectar_banco, versao_pipeline=None):
        self.conexao = conexao
        self.versao_pipeline = versao_pipeline or versao_pipeline_configurada()

    def obter(self, foto_id, versao_pipeline=None):
        """Devolve None se a fotografia não existe; sem colunas internas (chave S3, dono da reserva)."""
        versao = versao_pipeline or self.versao_pipeline
        with self.conexao() as conexao:
            # O worker pode concluir entre os SELECTs de tarefa, resultado e detecções.
            conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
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
                (foto_id, versao)).fetchone()
            resultado = conexao.execute(
                "SELECT modelo, modelo_sha256, limiar_confianca, tamanho_inferencia, classes_interesse, largura, altura, "
                "estado_ocr, texto_ocr, idiomas_ocr, versao_tesseract, duracao_ms, concluido_em "
                "FROM app.resultados_analise WHERE foto_id=%s AND versao_pipeline=%s",
                (foto_id, versao)).fetchone()
            deteccoes = []
            if resultado:
                deteccoes = conexao.execute(
                    "SELECT indice, classe, confianca, x_min, y_min, x_max, y_max, estado_ocr, texto_ocr "
                    "FROM app.deteccoes_analise WHERE foto_id=%s AND versao_pipeline=%s ORDER BY indice",
                    (foto_id, versao)).fetchall()
            versoes = [linha["versao_pipeline"] for linha in conexao.execute(
                "SELECT versao_pipeline FROM app.tarefas_analise WHERE foto_id=%s ORDER BY criado_em DESC",
                (foto_id,)).fetchall()]
        return montar_analise(foto, tarefa, resultado, deteccoes, versao, versoes)


def montar_analise(foto, tarefa, resultado, deteccoes, versao_pipeline, versoes_disponiveis=()):
    publico = None
    if resultado:
        publico = ResultadoPublico(
            **dict(resultado),
            motivo_ocr="sem_deteccao_relevante" if resultado["estado_ocr"] == "nao_executado" else None,
            deteccoes=[DeteccaoPublica(
                indice=d["indice"], classe=d["classe"], confianca=round(float(d["confianca"]), 4),
                caixa=Caixa(x_min=d["x_min"], y_min=d["y_min"], x_max=d["x_max"], y_max=d["y_max"]),
                estado_ocr=d["estado_ocr"], texto_ocr=d["texto_ocr"],
                motivo_ocr="limite_regioes_ocr" if d["estado_ocr"] == "nao_executado" else None) for d in deteccoes])
    # fotografias.estado_analise acompanha a tarefa alterada por último, de QUALQUER versão.
    # A resposta descreve a versão consultada: vale o estado da tarefa dela; foto armazenada
    # armazenada sem tarefa desta versão é apresentada como pendente, com tarefa nula.
    if tarefa:
        estado_analise = tarefa["estado"]
    elif foto["estado_armazenamento"] == "armazenado":
        estado_analise = "pendente"
    else:
        estado_analise = foto["estado_analise"]
    return AnalisePublica(foto_id=foto["foto_id"], estado_analise=estado_analise,
                          estado_armazenamento=foto["estado_armazenamento"], versao_pipeline=versao_pipeline,
                          tarefa=TarefaPublica(**dict(tarefa)) if tarefa else None, resultado=publico,
                          versoes_disponiveis=list(versoes_disponiveis))


@lru_cache
def obter_repositorio_analises():
    return RepositorioConsultaAnalises()
