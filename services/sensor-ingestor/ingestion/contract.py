"""Validação do contrato MQTT e conversão para InfluxDB Line Protocol."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import re
import uuid

TOPICO = re.compile(r"^sensores/([A-Za-z0-9_-]{1,64})/leituras$")
HORARIO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
IDENTIFICADOR = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TEXTO_CURTO = re.compile(r"^[A-Za-z0-9_.%/-]{1,32}$")
CAMPOS = {"event_id", "sensor_id", "timestamp", "tipo", "valor", "unidade"}


@dataclass(frozen=True)
class Leitura:
    event_id: str
    sensor_id: str
    instante: datetime
    tipo: str
    valor: float
    unidade: str
    origem: str | None = None


def _sem_chaves_duplicadas(pares):
    obj = {}
    for chave, valor in pares:
        if chave in obj:
            raise ValueError("Chave JSON duplicada.")
        obj[chave] = valor
    return obj


def validar_evento(topico: str, payload: bytes) -> Leitura:
    match = TOPICO.fullmatch(topico)
    if match is None:
        raise ValueError("Topico MQTT invalido.")
    if not payload or len(payload) > 2048:
        raise ValueError("Mensagem vazia ou maior que 2 KiB.")
    try:
        dados = json.loads(payload.decode("utf-8"), object_pairs_hook=_sem_chaves_duplicadas)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("JSON invalido.") from exc
    if not isinstance(dados, dict) or dados.keys() not in (CAMPOS, CAMPOS | {"origem"}):
        raise ValueError("Campos da leitura diferentes do contrato.")
    if "origem" in dados and dados["origem"] != "simulada":
        raise ValueError("Origem da leitura invalida.")
    ident = dados["sensor_id"]
    if not isinstance(ident, str) or not IDENTIFICADOR.fullmatch(ident) or ident != match.group(1):
        raise ValueError("Identificador do sensor nao corresponde ao topico.")
    event_id = dados["event_id"]
    if not isinstance(event_id, str):
        raise ValueError("event_id deve ser UUID.")
    try:
        if str(uuid.UUID(event_id)) != event_id:
            raise ValueError("Formato UUID nao canonico.")
    except (ValueError, AttributeError) as exc:
        raise ValueError("event_id deve ser UUID canonico.") from exc
    horario = dados["timestamp"]
    if not isinstance(horario, str) or not HORARIO.fullmatch(horario):
        raise ValueError("timestamp deve estar em UTC com milissegundos.")
    try:
        instante = datetime.fromisoformat(horario.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("timestamp invalido.") from exc
    valor = dados["valor"]
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ValueError("Leitura deve conter numero finito.")
    for chave in ("tipo", "unidade"):
        texto = dados[chave]
        if not isinstance(texto, str) or not TEXTO_CURTO.fullmatch(texto):
            raise ValueError(f"{chave} invalido.")
    return Leitura(event_id, ident, instante, dados["tipo"], float(valor), dados["unidade"], dados.get("origem"))


def gerar_line_protocol(leitura: Leitura) -> str:
    """Série identificada por sensor/tipo/unidade; UUID fica em field, não em tag."""
    instante = leitura.instante.astimezone(timezone.utc)
    nanosegundos = int(instante.timestamp()) * 1_000_000_000 + instante.microsecond * 1000
    tags = f"sensor_id={leitura.sensor_id},tipo={leitura.tipo},unidade={leitura.unidade}"
    if leitura.origem == "simulada":
        tags += ",origem=simulada"
    return (f'leitura_sensor,{tags} valor={leitura.valor},event_id="{leitura.event_id}" '
            f"{nanosegundos}")
