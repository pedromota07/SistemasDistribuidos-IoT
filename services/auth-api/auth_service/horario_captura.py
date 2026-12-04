"""Horário de captura a partir do EXIF, sem inventar fuso nem usar a hora de envio.

Somente três etiquetas do IFD Exif são lidas:
- DateTimeOriginal (0x9003): data/hora civil em que a foto foi tirada;
- OffsetTimeOriginal (0x9011): deslocamento do fuso dessa data/hora (EXIF 2.31);
- SubSecTimeOriginal (0x9291): fração de segundo dessa data/hora.

DateTime (0x0132) registra modificação do arquivo e DateTimeDigitized (0x9004)
registra digitalização; nenhum dos dois é tratado como captura. GPS, modelo,
número de série e demais etiquetas pessoais não são lidos.

Fotografias tiradas pela câmera no navegador (canvas → JPEG) não têm EXIF. Para
elas, o cliente pode declarar o instante do quadro em RFC 3339 com fuso. Esse
valor vem do relógio do dispositivo, é dado não confiável até validado e fica
numa fonte própria (`navegador_declarado`), em colunas separadas das de EXIF:
`capturada_em_*` continua significando exclusivamente horário lido do arquivo.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

ETIQUETA_IFD_EXIF = 0x8769
ETIQUETA_DATA_ORIGINAL = 0x9003
ETIQUETA_OFFSET_ORIGINAL = 0x9011
ETIQUETA_SUBSEGUNDO_ORIGINAL = 0x9291

FONTE_NAVEGADOR = "navegador_declarado"
FONTES_HORARIO = ("exif_com_fuso", "exif_sem_fuso", "ausente", "invalido", FONTE_NAVEGADOR)
PADRAO_DATA = re.compile(r"(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})")
PADRAO_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})")
# RFC 3339 (perfil estrito): data e hora completas, fração opcional e fuso obrigatório.
PADRAO_RFC3339 = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})")
TAMANHO_MAXIMO_DECLARADO = 40
# Plausibilidade em relação ao recebimento: tolera relógio do aparelho um pouco adiantado e
# nova tentativa de envio horas depois, mas não datas arbitrárias.
TOLERANCIA_FUTURO = timedelta(minutes=5)
IDADE_MAXIMA_DECLARADO = timedelta(hours=24)


@dataclass(frozen=True)
class HorarioCaptura:
    fonte_horario: str
    capturada_em_local: datetime | None = None   # horário civil sem fuso, como no EXIF
    offset_captura: str | None = None             # ex.: "-03:00"
    capturada_em_utc: datetime | None = None      # somente quando há offset confiável
    captura_declarada_utc: datetime | None = None  # somente fonte navegador_declarado
    offset_captura_declarada: str | None = None


@dataclass(frozen=True)
class HorarioDeclarado:
    instante_utc: datetime
    offset: str            # sempre "+HH:MM"/"-HH:MM"; "Z" é normalizado para "+00:00"


class HorarioDeclaradoInvalido(ValueError):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(codigo)


def interpretar_horario_declarado(texto):
    """Valida o formato e o fuso do horário informado pelo navegador (sem plausibilidade)."""
    if not isinstance(texto, str) or not texto or len(texto) > TAMANHO_MAXIMO_DECLARADO or not texto.isascii():
        raise HorarioDeclaradoInvalido("horario_declarado_invalido")
    correspondencia = PADRAO_RFC3339.fullmatch(texto)
    if not correspondencia:
        raise HorarioDeclaradoInvalido("horario_declarado_invalido")
    ano, mes, dia, hora, minuto, segundo, fracao, fuso = correspondencia.groups()
    if fuso == "Z":
        offset, deslocamento = "+00:00", timedelta(0)
    else:
        sinal, horas, minutos = fuso[0], int(fuso[1:3]), int(fuso[4:6])
        # "-00:00" significa fuso desconhecido em RFC 3339; minutos fora de 00/15/30/45 não existem
        # em fusos reais; a faixa real vai de -12:00 a +14:00.
        if fuso == "-00:00" or minutos not in (0, 15, 30, 45):
            raise HorarioDeclaradoInvalido("horario_declarado_invalido")
        deslocamento = timedelta(hours=horas, minutes=minutos) * (1 if sinal == "+" else -1)
        if not timedelta(hours=-12) <= deslocamento <= timedelta(hours=14):
            raise HorarioDeclaradoInvalido("horario_declarado_invalido")
        offset = fuso
    try:
        local = datetime(int(ano), int(mes), int(dia), int(hora), int(minuto), int(segundo),
                         int((fracao or "0")[:6].ljust(6, "0")), tzinfo=timezone(deslocamento))
    except ValueError:
        raise HorarioDeclaradoInvalido("horario_declarado_invalido") from None
    return HorarioDeclarado(local.astimezone(timezone.utc), offset)


def verificar_plausibilidade(declarado, recebido_em):
    if not recebido_em - IDADE_MAXIMA_DECLARADO <= declarado.instante_utc <= recebido_em + TOLERANCIA_FUTURO:
        raise HorarioDeclaradoInvalido("horario_declarado_implausivel")


def combinar_horario(exif, declarado):
    """EXIF do arquivo + horário declarado → horário registrado.

    Sem declaração, vale o EXIF (comportamento anterior). Com declaração, o arquivo não pode
    trazer horário EXIF algum: um quadro do canvas não tem EXIF, e aceitar as duas fontes
    obrigaria a escolher uma silenciosamente.
    """
    if declarado is None:
        return exif
    if exif.fonte_horario != "ausente":
        raise HorarioDeclaradoInvalido("horario_captura_contraditorio")
    return HorarioCaptura(FONTE_NAVEGADOR, captura_declarada_utc=declarado.instante_utc,
                          offset_captura_declarada=declarado.offset)


def _texto(valor):
    """EXIF ASCII pode vir como str ou bytes, com NUL e espaços de preenchimento."""
    if valor is None:
        return None
    if isinstance(valor, bytes):
        try:
            valor = valor.decode("ascii")
        except UnicodeDecodeError:
            raise ValueError("Etiqueta EXIF não ASCII.") from None
    if not isinstance(valor, str):
        raise ValueError("Etiqueta EXIF com tipo inesperado.")
    return valor.split("\x00", 1)[0].strip()


def _desconhecido(texto):
    # O padrão EXIF representa data desconhecida com espaços ou zeros.
    return not texto or set(texto) <= set(" :0")


def interpretar_horario(data_original, offset_original=None, subsegundo_original=None):
    """Função pura: recebe os valores brutos das três etiquetas."""
    try:
        data = _texto(data_original)
    except ValueError:
        return HorarioCaptura("invalido")
    if data is None or _desconhecido(data):
        return HorarioCaptura("ausente")
    correspondencia = PADRAO_DATA.fullmatch(data)
    if not correspondencia:
        return HorarioCaptura("invalido")
    try:
        local = datetime(*(int(parte) for parte in correspondencia.groups()))
    except ValueError:
        return HorarioCaptura("invalido")

    # Fração inválida não invalida a data; apenas é ignorada (documentado).
    try:
        subsegundo = _texto(subsegundo_original)
    except ValueError:
        subsegundo = None
    if subsegundo and subsegundo.isdigit() and subsegundo.isascii():
        # PostgreSQL e datetime guardam microssegundos; dígitos além de 6 são truncados.
        local = local.replace(microsecond=int(subsegundo[:6].ljust(6, "0")))

    try:
        offset = _texto(offset_original)
    except ValueError:
        offset = None
    correspondencia_offset = PADRAO_OFFSET.fullmatch(offset or "")
    if correspondencia_offset:
        sinal, horas, minutos = correspondencia_offset.groups()
        if int(horas) <= 14 and int(minutos) <= 59 and not (sinal == "-" and horas == minutos == "00"):
            deslocamento = timedelta(hours=int(horas), minutes=int(minutos)) * (1 if sinal == "+" else -1)
            utc = local.replace(tzinfo=timezone(deslocamento)).astimezone(timezone.utc)
            return HorarioCaptura("exif_com_fuso", local, offset, utc)
    # Sem offset (ou offset ilegível): guarda o horário civil e NÃO converte para UTC.
    return HorarioCaptura("exif_sem_fuso", local)


def extrair_horario_captura(exif):
    """Recebe `Image.Exif` do Pillow (JPEG ou PNG) e lê apenas o IFD Exif."""
    try:
        ifd = exif.get_ifd(ETIQUETA_IFD_EXIF) if exif is not None else {}
    except Exception:
        # Estrutura EXIF corrompida: a imagem pode ser válida, mas o horário não é confiável.
        return HorarioCaptura("invalido")
    if not ifd:
        return HorarioCaptura("ausente")
    return interpretar_horario(ifd.get(ETIQUETA_DATA_ORIGINAL), ifd.get(ETIQUETA_OFFSET_ORIGINAL),
                               ifd.get(ETIQUETA_SUBSEGUNDO_ORIGINAL))
