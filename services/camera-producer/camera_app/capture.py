"""Fontes de imagem: cena sintética ou fotografia JPEG/PNG fornecida pelo grupo."""

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError


LIMITE_BYTES = 8 * 1024 * 1024


def gerar_cena(camera_id: str, instante: datetime) -> tuple[bytes, str]:
    """Gera uma imagem sintética; não representa uma fotografia de webcam."""
    tela = Image.new("RGB", (640, 360), (219, 231, 236))
    desenho = ImageDraw.Draw(tela)
    desenho.rectangle((0, 244, 639, 359), fill=(96, 109, 115))
    desenho.rectangle((55, 42, 285, 235), fill=(250, 252, 249), outline=(55, 78, 94), width=5)
    desenho.rectangle((69, 55, 271, 222), fill=(142, 193, 214))
    desenho.line((169, 55, 169, 222), fill=(67, 91, 103), width=5)
    desenho.line((69, 140, 271, 140), fill=(67, 91, 103), width=5)
    desenho.ellipse((425, 150, 505, 258), fill=(62, 109, 76))
    desenho.rectangle((456, 245, 472, 307), fill=(103, 71, 48))
    desenho.rectangle((372, 303, 560, 320), fill=(136, 103, 73))
    fonte = ImageFont.load_default()
    utc = instante.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    desenho.rectangle((9, 9, 360, 34), fill=(32, 47, 53))
    desenho.text((17, 16), f"{camera_id}  {utc}", fill="white", font=fonte)
    fluxo = BytesIO()
    tela.save(fluxo, format="JPEG", quality=82, optimize=True)
    return fluxo.getvalue(), "image/jpeg"


def carregar_arquivo(caminho: str) -> tuple[bytes, str]:
    """Lê uma fotografia já presente no diretório privado montado no container."""
    arquivo = Path(caminho)
    if not arquivo.is_file() or arquivo.stat().st_size > LIMITE_BYTES:
        raise ValueError("Arquivo ausente ou excede 8 MiB.")
    dados = arquivo.read_bytes()
    if not dados:
        raise ValueError("Arquivo de imagem vazio.")
    try:
        with Image.open(BytesIO(dados)) as imagem:
            formato = imagem.format
            imagem.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Arquivo nao contem imagem valida.") from exc
    tipos = {"JPEG": "image/jpeg", "PNG": "image/png"}
    if formato not in tipos:
        raise ValueError("Apenas JPEG e PNG sao permitidos.")
    return dados, tipos[formato]
