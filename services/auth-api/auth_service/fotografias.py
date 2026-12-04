"""Recepção multipart limitada, validação pelos bytes reais e contrato público.

Por que não usar `UploadFile`/`File()` do FastAPI: o Starlette entrega o
arquivo só depois de o parser multipart consumir o corpo inteiro e guardá-lo em
um `SpooledTemporaryFile` (memória até 1 MiB e, depois, disco em /tmp), sem
limite de tamanho para partes de arquivo. O cabeçalho Content-Length também não
protege: pode estar ausente (chunked) ou mentir. Aqui o corpo é lido em blocos
de `requisicao.stream()` e a leitura é interrompida assim que um limite é
ultrapassado; o arquivo fica só em memória (≤ 8 MiB), compatível com o
filesystem somente leitura e o tmpfs do contêiner.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
import re
from typing import Literal
from uuid import UUID

from PIL import Image, UnidentifiedImageError
from auth_service.analise_principal import EstadoAnalise
from pydantic import BaseModel, field_serializer
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import ClientDisconnect

from auth_service.horario_captura import HorarioCaptura, extrair_horario_captura

LIMITE_BYTES_ARQUIVO = 8 * 1024 * 1024          # 8 MiB, mesmo limite da câmera legada
LIMITE_BYTES_CORPO = LIMITE_BYTES_ARQUIVO + 64 * 1024  # folga para cabeçalhos/boundary
LIMITE_BYTES_CABECALHOS_PARTE = 8 * 1024
LIMITE_PIXELS = 40_000_000       # 40 MP: decodificado em RGBA ocupa ~160 MB no pior caso
LIMITE_LADO_PIXELS = 12_000
LIMITE_PROPORCAO = 10            # lado maior / lado menor
CAMPO_ARQUIVO = "arquivo"
TIPOS_PERMITIDOS = {"JPEG": ("image/jpeg", "jpg"), "MPO": ("image/jpeg", "jpg"), "PNG": ("image/png", "png")}
EXTENSOES_POR_MIME = {"image/jpeg": {".jpg", ".jpeg"}, "image/png": {".png"}}
PADRAO_CHAVE_IDEMPOTENCIA = re.compile(r"[A-Za-z0-9_-]{8,128}")


class FalhaFotografia(Exception):
    """Código constante e seguro; nunca carrega texto de exceção do SDK, SQL ou do cliente."""

    def __init__(self, codigo, estado_http, *, foto_id=None):
        self.codigo = codigo
        self.estado_http = estado_http
        self.foto_id = foto_id
        super().__init__(codigo)


MENSAGENS = {
    413: "Arquivo ou corpo acima de 8 MiB.",
    415: "Envie uma fotografia JPEG ou PNG em multipart/form-data, campo 'arquivo'.",
    422: "Envio ou imagem inválidos.",
    404: "Fotografia não encontrada.",
    409: "Estado da fotografia não permite a operação.",
    500: "Inconsistência interna detectada; nenhum dado foi removido.",
    503: "Armazenamento temporariamente indisponível; tente novamente.",
}


@dataclass(frozen=True)
class EnvioRecebido:
    conteudo: bytes
    nome_arquivo: str | None
    tipo_declarado: str | None


@dataclass(frozen=True)
class ImagemValidada:
    mime: str
    extensao: str
    largura: int
    altura: int
    horario: HorarioCaptura


def validar_chave_idempotencia(valor):
    if valor is None:
        return None
    if not PADRAO_CHAVE_IDEMPOTENCIA.fullmatch(valor):
        raise FalhaFotografia("chave_idempotencia_invalida", 422)
    return valor


async def ler_fotografia_multipart(requisicao):
    tipo, opcoes = parse_options_header(requisicao.headers.get("content-type", ""))
    fronteira = opcoes.get(b"boundary")
    if tipo != b"multipart/form-data" or not fronteira or len(fronteira) > 200:
        raise FalhaFotografia("tipo_requisicao_invalido", 415)
    declarado = requisicao.headers.get("content-length")
    # Atalho apenas: a proteção real é a contagem durante a leitura do fluxo.
    if declarado and declarado.isdigit() and int(declarado) > LIMITE_BYTES_CORPO:
        raise FalhaFotografia("arquivo_grande", 413)

    estado = {"partes": [], "atual": None, "campo": bytearray(), "valor": bytearray(),
              "fim": False, "erro": None}

    def iniciar_parte():
        estado["atual"] = {"cabecalhos": {}, "dados": bytearray(), "tamanho_cabecalhos": 0}

    def acumular_cabecalho(chave):
        def receber(dados, inicio, fim):
            estado[chave] += dados[inicio:fim]
            estado["atual"]["tamanho_cabecalhos"] += fim - inicio
            if estado["atual"]["tamanho_cabecalhos"] > LIMITE_BYTES_CABECALHOS_PARTE:
                estado["erro"] = estado["erro"] or FalhaFotografia("multipart_invalido", 422)
        return receber

    def finalizar_cabecalho():
        nome = bytes(estado["campo"]).decode("latin-1").strip().lower()
        estado["atual"]["cabecalhos"][nome] = bytes(estado["valor"]).decode("latin-1").strip()
        estado["campo"], estado["valor"] = bytearray(), bytearray()

    def receber_dados(dados, inicio, fim):
        parte = estado["atual"]["dados"]
        if len(parte) + (fim - inicio) > LIMITE_BYTES_ARQUIVO:
            estado["erro"] = estado["erro"] or FalhaFotografia("arquivo_grande", 413)
            return
        parte += dados[inicio:fim]

    def finalizar_parte():
        estado["partes"].append(estado["atual"])
        if len(estado["partes"]) > 1:
            estado["erro"] = estado["erro"] or FalhaFotografia("multipart_invalido", 422)

    def finalizar():
        estado["fim"] = True

    analisador = MultipartParser(fronteira, {
        "on_part_begin": iniciar_parte, "on_part_data": receber_dados, "on_part_end": finalizar_parte,
        "on_header_field": acumular_cabecalho("campo"), "on_header_value": acumular_cabecalho("valor"),
        "on_header_end": finalizar_cabecalho, "on_end": finalizar,
    })
    recebidos = 0
    try:
        async for bloco in requisicao.stream():
            recebidos += len(bloco)
            if recebidos > LIMITE_BYTES_CORPO:
                raise FalhaFotografia("arquivo_grande", 413)
            analisador.write(bloco)
            if estado["erro"]:
                raise estado["erro"]
        analisador.finalize()
    except ClientDisconnect:
        raise FalhaFotografia("envio_interrompido", 422) from None
    except FalhaFotografia:
        raise
    except Exception:
        # Erros do parser podem conter trechos do corpo; nenhum detalhe é propagado.
        raise FalhaFotografia("multipart_invalido", 422) from None
    if estado["erro"]:
        raise estado["erro"]
    if not estado["fim"] or len(estado["partes"]) != 1:
        raise FalhaFotografia("multipart_invalido", 422)

    parte = estado["partes"][0]
    disposicao, parametros = parse_options_header(parte["cabecalhos"].get("content-disposition", ""))
    if disposicao != b"form-data" or parametros.get(b"name") != CAMPO_ARQUIVO.encode() or b"filename" not in parametros:
        raise FalhaFotografia("multipart_invalido", 422)
    nome_arquivo = parametros[b"filename"].decode("utf-8", "replace")
    tipo_declarado = parte["cabecalhos"].get("content-type") or None
    return EnvioRecebido(bytes(parte["dados"]), nome_arquivo, tipo_declarado)


def extensao_declarada(nome_arquivo):
    """Usada só para checar coerência; o nome nunca compõe chave S3 nem caminho local."""
    if not nome_arquivo:
        return None
    base = re.split(r"[\\/]", nome_arquivo)[-1]
    if "." not in base.strip("."):
        return None
    return "." + base.rsplit(".", 1)[-1].lower()


def validar_imagem(envio):
    conteudo = envio.conteudo
    if not conteudo:
        raise FalhaFotografia("arquivo_vazio", 422)
    if len(conteudo) > LIMITE_BYTES_ARQUIVO:
        raise FalhaFotografia("arquivo_grande", 413)
    try:
        with Image.open(BytesIO(conteudo)) as imagem:
            formato = imagem.format
            largura, altura = imagem.size
    except Image.DecompressionBombError:
        raise FalhaFotografia("dimensoes_nao_permitidas", 422) from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise FalhaFotografia("formato_nao_suportado", 415) from None
    if formato not in TIPOS_PERMITIDOS:
        raise FalhaFotografia("formato_nao_suportado", 415)
    mime, extensao = TIPOS_PERMITIDOS[formato]

    tipo_declarado = (envio.tipo_declarado or "").split(";")[0].strip().lower()
    if tipo_declarado not in ("", "application/octet-stream", mime):
        raise FalhaFotografia("formato_divergente", 415)
    sufixo = extensao_declarada(envio.nome_arquivo)
    if sufixo is not None and sufixo not in EXTENSOES_POR_MIME[mime]:
        raise FalhaFotografia("formato_divergente", 415)

    # Dimensões conferidas pelo cabeçalho ANTES de decodificar pixels.
    if (min(largura, altura) < 1 or max(largura, altura) > LIMITE_LADO_PIXELS
            or largura * altura > LIMITE_PIXELS or max(largura, altura) > LIMITE_PROPORCAO * min(largura, altura)):
        raise FalhaFotografia("dimensoes_nao_permitidas", 422)
    try:
        with Image.open(BytesIO(conteudo)) as imagem:
            imagem.verify()          # estrutura e checksums (PNG CRC)
        with Image.open(BytesIO(conteudo)) as imagem:
            imagem.load()            # decodificação completa: detecta arquivo truncado
            horario = extrair_horario_captura(imagem.getexif())
    except Image.DecompressionBombError:
        raise FalhaFotografia("dimensoes_nao_permitidas", 422) from None
    except Exception:
        raise FalhaFotografia("imagem_corrompida", 422) from None
    return ImagemValidada(mime, extensao, largura, altura, horario)


def utc(valor):
    return None if valor is None else valor.astimezone(timezone.utc)


FonteHorario = Literal["exif_com_fuso", "exif_sem_fuso", "ausente", "invalido", "navegador_declarado"]
CAMPOS_HORARIO_DECLARADO = ("captura_declarada_utc", "offset_captura_declarada")
CABECALHO_HORARIO_DECLARADO = "X-Horario-Captura-Declarado"


class FotografiaPublica(BaseModel):
    foto_id: UUID
    usuario_id: UUID
    mime: Literal["image/jpeg", "image/png"]
    tamanho_bytes: int
    sha256: str
    largura: int
    altura: int
    enviada_em: datetime
    fonte_horario: FonteHorario
    capturada_em_local: datetime | None
    offset_captura: str | None
    capturada_em_utc: datetime | None
    # Instante declarado pelo navegador no momento do quadro (só fonte navegador_declarado).
    captura_declarada_utc: datetime | None = None
    offset_captura_declarada: str | None = None
    estado_armazenamento: Literal["reservado", "armazenado", "erro"]
    estado_analise: EstadoAnalise
    versao_objeto: str | None = None
    arquivo: str

    @field_serializer("enviada_em", "capturada_em_utc", "captura_declarada_utc")
    def serializar_utc(self, valor):
        return None if valor is None else utc(valor).isoformat().replace("+00:00", "Z")

    @field_serializer("capturada_em_local")
    def serializar_local(self, valor):
        # Horário civil sem fuso: serializado SEM sufixo para não sugerir UTC.
        return None if valor is None else valor.replace(tzinfo=None).isoformat()

    @classmethod
    def de_registro(cls, registro):
        opcionais = ("arquivo", "versao_objeto", *CAMPOS_HORARIO_DECLARADO)
        return cls(**{campo: registro[campo] for campo in cls.model_fields if campo not in opcionais},
                   **{campo: registro.get(campo) for campo in ("versao_objeto", *CAMPOS_HORARIO_DECLARADO)},
                   arquivo=f"/api/fotografias/{registro['foto_id']}/arquivo")
