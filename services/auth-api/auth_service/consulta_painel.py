"""Consultas somente leitura usadas pela interface web: galeria, resumo e histórico.

Nenhuma consulta devolve chave S3, bucket, hash, chave de idempotência ou dono de reserva.
O estado da análise é sempre o da versão de pipeline consultada (mesma regra de montar_analise).
"""
import base64
import binascii
from datetime import datetime, timezone
from functools import lru_cache
import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, field_serializer

from auth_service.banco_dados import conectar_banco
from auth_service.fotografias import CAMPOS_HORARIO_DECLARADO, FonteHorario
from auth_service.repositorio_fotografias import versao_pipeline_configurada

EstadoArmazenamento = Literal["reservado", "armazenado", "erro"]
EstadoAnalise = Literal["pendente", "processando", "concluido", "erro"]
OrdenacaoFotografias = Literal["enviada_em", "capturada_em_utc"]
LIMITE_FOTOS_HISTORICO = 200

# Estado da análise na versão consultada: tarefa da versão; sem tarefa, foto armazenada é pendente.
ESTADO_ANALISE_VERSAO = (
    "COALESCE(t.estado, CASE WHEN f.estado_armazenamento='armazenado' THEN 'pendente' ELSE f.estado_analise END)"
)
COLUNAS_PUBLICAS = (
    "f.foto_id, f.usuario_id, f.mime, f.tamanho_bytes, f.largura, f.altura, f.enviada_em, f.fonte_horario, "
    "f.capturada_em_local, f.offset_captura, f.capturada_em_utc, f.captura_declarada_utc, f.offset_captura_declarada, "
    "f.estado_armazenamento"
)


class CursorInvalido(ValueError):
    """Cursor adulterado ou de outra ordenação."""


def utc_texto(valor):
    return None if valor is None else valor.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def codificar_cursor(ordenacao, valor, foto_id):
    dados = json.dumps({"o": ordenacao, "v": valor.astimezone(timezone.utc).isoformat(), "id": str(foto_id)},
                       separators=(",", ":"))
    return base64.urlsafe_b64encode(dados.encode()).decode().rstrip("=")


def decodificar_cursor(cursor, ordenacao):
    try:
        dados = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if dados["o"] != ordenacao:
            raise ValueError()
        valor = datetime.fromisoformat(dados["v"])
        if valor.tzinfo is None:
            raise ValueError()
        return valor, UUID(dados["id"])
    except (ValueError, KeyError, TypeError, binascii.Error, UnicodeError):
        raise CursorInvalido() from None


class ItemFotografia(BaseModel):
    foto_id: UUID
    usuario_id: UUID
    mime: Literal["image/jpeg", "image/png"]
    tamanho_bytes: int
    largura: int
    altura: int
    enviada_em: datetime
    fonte_horario: FonteHorario
    capturada_em_local: datetime | None
    offset_captura: str | None
    capturada_em_utc: datetime | None
    captura_declarada_utc: datetime | None = None
    offset_captura_declarada: str | None = None
    estado_armazenamento: EstadoArmazenamento
    estado_analise: EstadoAnalise
    quantidade_deteccoes: int | None
    texto_ocr_encontrado: bool | None
    versoes_disponiveis: list[str]
    arquivo: str

    @field_serializer("enviada_em", "capturada_em_utc", "captura_declarada_utc")
    def serializar_utc(self, valor):
        return utc_texto(valor)

    @field_serializer("capturada_em_local")
    def serializar_local(self, valor):
        return None if valor is None else valor.isoformat()


class PaginaFotografias(BaseModel):
    itens: list[ItemFotografia]
    proximo_cursor: str | None
    limite: int
    ordenacao: OrdenacaoFotografias
    versao_pipeline: str


def item_de_linha(linha):
    return ItemFotografia(**{chave: linha[chave] for chave in ItemFotografia.model_fields
                             if chave != "arquivo" and chave not in CAMPOS_HORARIO_DECLARADO},
                          **{chave: linha.get(chave) for chave in CAMPOS_HORARIO_DECLARADO},
                          arquivo=f"/api/fotografias/{linha['foto_id']}/arquivo")


class RepositorioPainel:
    def __init__(self, conexao=conectar_banco, versao_pipeline=None):
        self.conexao = conexao
        self.versao_pipeline = versao_pipeline or versao_pipeline_configurada()

    def _base(self):
        # Uma consulta por página: junções por (foto_id, versao_pipeline), sem N+1.
        return (
            f"SELECT {COLUNAS_PUBLICAS}, {ESTADO_ANALISE_VERSAO} AS estado_analise, "
            "CASE WHEN r.foto_id IS NULL THEN NULL ELSE (SELECT count(*) FROM app.deteccoes_analise d "
            "  WHERE d.foto_id=f.foto_id AND d.versao_pipeline=%(versao)s) END AS quantidade_deteccoes, "
            "CASE WHEN r.foto_id IS NULL THEN NULL ELSE (r.estado_ocr='texto_encontrado' OR EXISTS ("
            "  SELECT 1 FROM app.deteccoes_analise d WHERE d.foto_id=f.foto_id AND d.versao_pipeline=%(versao)s "
            "  AND d.estado_ocr='texto_encontrado')) END AS texto_ocr_encontrado, "
            "ARRAY(SELECT ra.versao_pipeline FROM app.resultados_analise ra WHERE ra.foto_id=f.foto_id "
            "  ORDER BY ra.concluido_em DESC) AS versoes_disponiveis "
            "FROM app.fotografias f "
            "LEFT JOIN app.tarefas_analise t ON t.foto_id=f.foto_id AND t.versao_pipeline=%(versao)s "
            "LEFT JOIN app.resultados_analise r ON r.foto_id=f.foto_id AND r.versao_pipeline=%(versao)s"
        )

    def listar_fotografias(self, limite=24, cursor=None, ordenacao="enviada_em", estado_armazenamento=None,
                           estado_analise=None, inicio=None, fim=None):
        coluna = {"enviada_em": "enviada_em", "capturada_em_utc": "capturada_em_utc"}[ordenacao]
        filtros, parametros = [], {"versao": self.versao_pipeline, "limite": limite + 1}
        if coluna == "capturada_em_utc":
            # Só fotos com horário de captura confiável (EXIF com fuso) entram nessa ordenação.
            filtros.append("capturada_em_utc IS NOT NULL")
        if estado_armazenamento:
            filtros.append("estado_armazenamento = %(armazenamento)s")
            parametros["armazenamento"] = estado_armazenamento
        if estado_analise:
            filtros.append("estado_analise = %(analise)s")
            parametros["analise"] = estado_analise
        if inicio is not None:
            filtros.append(f"{coluna} >= %(inicio)s")
            parametros["inicio"] = inicio
        if fim is not None:
            filtros.append(f"{coluna} < %(fim)s")
            parametros["fim"] = fim
        if cursor:
            valor, foto_id = decodificar_cursor(cursor, ordenacao)
            filtros.append(f"({coluna}, foto_id) < (%(cursor_valor)s, %(cursor_id)s)")
            parametros.update(cursor_valor=valor, cursor_id=foto_id)
        onde = (" WHERE " + " AND ".join(filtros)) if filtros else ""
        consulta = (f"SELECT * FROM ({self._base()}) AS fotos{onde} "
                    f"ORDER BY {coluna} DESC, foto_id DESC LIMIT %(limite)s")
        with self.conexao() as conexao:
            conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            linhas = conexao.execute(consulta, parametros).fetchall()
        proximo = None
        if len(linhas) > limite:
            linhas = linhas[:limite]
            ultima = linhas[-1]
            proximo = codificar_cursor(ordenacao, ultima[coluna], ultima["foto_id"])
        return PaginaFotografias(itens=[item_de_linha(linha) for linha in linhas], proximo_cursor=proximo,
                                 limite=limite, ordenacao=ordenacao, versao_pipeline=self.versao_pipeline)

    def fotografias_no_periodo(self, inicio, fim, limite=LIMITE_FOTOS_HISTORICO, correlacionar_navegador=False):
        """Fotos com instante de captura utilizável no período e as demais enviadas no período.

        Utilizável = EXIF com fuso; e, se a política permitir, o horário declarado pelo navegador
        (identificado como tal). As demais são listadas pelo envio, sem correlação.
        """
        base = self._base()
        parametros = {"versao": self.versao_pipeline, "inicio": inicio, "fim": fim, "limite": limite + 1,
                      "navegador": correlacionar_navegador}
        referencia = ("CASE WHEN capturada_em_utc IS NOT NULL THEN capturada_em_utc "
                      "WHEN %(navegador)s AND fonte_horario='navegador_declarado' THEN captura_declarada_utc END")
        with self.conexao() as conexao:
            conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            com_horario = conexao.execute(
                f"SELECT * FROM ({base}) AS fotos WHERE estado_armazenamento='armazenado' "
                f"AND {referencia} >= %(inicio)s AND {referencia} < %(fim)s "
                f"ORDER BY {referencia}, foto_id LIMIT %(limite)s", parametros).fetchall()
            sem_horario = conexao.execute(
                f"SELECT * FROM ({base}) AS fotos WHERE estado_armazenamento='armazenado' "
                f"AND ({referencia}) IS NULL AND enviada_em >= %(inicio)s AND enviada_em < %(fim)s "
                "ORDER BY enviada_em, foto_id LIMIT %(limite)s", parametros).fetchall()
        return ([item_de_linha(linha) for linha in com_horario[:limite]], len(com_horario) > limite,
                [item_de_linha(linha) for linha in sem_horario[:limite]], len(sem_horario) > limite)

    def resumo(self):
        parametros = {"versao": self.versao_pipeline}
        with self.conexao() as conexao:
            conexao.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            armazenamento = conexao.execute(
                "SELECT estado_armazenamento AS estado, count(*) AS quantidade FROM app.fotografias GROUP BY 1"
            ).fetchall()
            analise = conexao.execute(
                f"SELECT {ESTADO_ANALISE_VERSAO} AS estado, count(*) AS quantidade FROM app.fotografias f "
                "LEFT JOIN app.tarefas_analise t ON t.foto_id=f.foto_id AND t.versao_pipeline=%(versao)s GROUP BY 1",
                parametros).fetchall()
            horario = conexao.execute(
                "SELECT fonte_horario AS fonte, count(*) AS quantidade FROM app.fotografias GROUP BY 1").fetchall()
            ultimas = conexao.execute(
                "SELECT foto_id, versao_pipeline, estado, tentativas, erro_codigo, criado_em, concluido_em, "
                "GREATEST(criado_em, COALESCE(iniciado_em, criado_em), COALESCE(concluido_em, criado_em)) AS atualizado_em "
                "FROM app.tarefas_analise ORDER BY atualizado_em DESC, foto_id LIMIT 10").fetchall()
            ultima_foto = conexao.execute("SELECT max(enviada_em) AS instante FROM app.fotografias").fetchone()
        return {"armazenamento": {l["estado"]: l["quantidade"] for l in armazenamento},
                "analise": {l["estado"]: l["quantidade"] for l in analise},
                "fonte_horario": {l["fonte"]: l["quantidade"] for l in horario},
                "ultimas_tarefas": ultimas, "ultima_fotografia_enviada_em": ultima_foto["instante"]}

    def verificar_banco(self):
        with self.conexao() as conexao:
            conexao.execute("SELECT 1").fetchone()

    def ultima_conclusao(self):
        with self.conexao() as conexao:
            linha = conexao.execute(
                "SELECT max(concluido_em) AS concluido, count(*) FILTER (WHERE estado IN ('pendente','processando')) AS fila, "
                "count(*) FILTER (WHERE estado='erro') AS erros FROM app.tarefas_analise WHERE versao_pipeline=%s",
                (self.versao_pipeline,)).fetchone()
            ultima = conexao.execute(
                "SELECT chave_objeto, bucket_objeto, versao_objeto FROM app.fotografias "
                "WHERE estado_armazenamento='armazenado' ORDER BY armazenado_em DESC LIMIT 1").fetchone()
        return linha, ultima


@lru_cache
def obter_repositorio_painel():
    return RepositorioPainel()
