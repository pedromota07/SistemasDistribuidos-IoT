"""Horário de captura a partir do EXIF, sem inventar fuso nem usar a hora de envio.

Somente três etiquetas do IFD Exif são lidas:
- DateTimeOriginal (0x9003): data/hora civil em que a foto foi tirada;
- OffsetTimeOriginal (0x9011): deslocamento do fuso dessa data/hora (EXIF 2.31);
- SubSecTimeOriginal (0x9291): fração de segundo dessa data/hora.

DateTime (0x0132) registra modificação do arquivo e DateTimeDigitized (0x9004)
registra digitalização; nenhum dos dois é tratado como captura. GPS, modelo,
número de série e demais etiquetas pessoais não são lidos.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

ETIQUETA_IFD_EXIF = 0x8769
ETIQUETA_DATA_ORIGINAL = 0x9003
ETIQUETA_OFFSET_ORIGINAL = 0x9011
ETIQUETA_SUBSEGUNDO_ORIGINAL = 0x9291

FONTES_HORARIO = ("exif_com_fuso", "exif_sem_fuso", "ausente", "invalido")
PADRAO_DATA = re.compile(r"(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})")
PADRAO_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})")


@dataclass(frozen=True)
class HorarioCaptura:
    fonte_horario: str
    capturada_em_local: datetime | None = None   # horário civil sem fuso, como no EXIF
    offset_captura: str | None = None             # ex.: "-03:00"
    capturada_em_utc: datetime | None = None      # somente quando há offset confiável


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
