"""Contrato dos metadados de captura para correlação futura com sensores."""

from datetime import datetime, timezone
import hashlib
import json
import re
import uuid


IDENTIFICADOR = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TIPOS = {"image/jpeg": "jpg", "image/png": "png"}


def criar_metadados(camera_id: str, momento: datetime, imagem: bytes,
                   content_type: str, origem: str, event_id: str | None = None,
                   bucket: str = "fotos-dev") -> dict:
    if not IDENTIFICADOR.fullmatch(camera_id):
        raise ValueError("Identificador de camera invalido.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
        raise ValueError("Bucket de fotografias invalido.")
    if momento.tzinfo is None or momento.utcoffset() is None:
        raise ValueError("Captura deve possuir fuso horario.")
    if content_type not in TIPOS:
        raise ValueError("Formato de imagem nao permitido.")
    if origem not in ("simulada", "arquivo"):
        raise ValueError("Origem da imagem invalida.")
    if not imagem or len(imagem) > 8 * 1024 * 1024:
        raise ValueError("Imagem vazia ou maior que 8 MiB.")
    momento = momento.astimezone(timezone.utc)
    event_id = str(uuid.UUID(event_id)) if event_id else str(uuid.uuid4())
    object_key = (f"cameras/{camera_id}/{momento:%Y/%m/%d}/"
                  f"{event_id}.{TIPOS[content_type]}")
    return {
        "event_id": event_id,
        "camera_id": camera_id,
        "timestamp": momento.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "bucket": bucket,
        "object_key": object_key,
        "content_type": content_type,
        "sha256": hashlib.sha256(imagem).hexdigest(),
        "size_bytes": len(imagem),
        "source": origem,
    }


def serializar(metadados: dict) -> str:
    return json.dumps(metadados, ensure_ascii=False, separators=(",", ":"))
