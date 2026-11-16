"""Contrato dos eventos e leitura simulada do sensor."""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import random
import time
import uuid


@dataclass(frozen=True)
class SensorConfig:
    sensor_id: str
    tipo: str
    unidade: str
    valor_base: float = 23.4
    amplitude: float = 1.5
    ruido: float = 0.05


class SensorSimulado:
    """Substituir ler_sensor() por uma leitura real sem mudar o produtor MQTT."""

    def __init__(self, config: SensorConfig, *, clock=None, rng=None):
        self.config = config
        self.clock = clock or time.monotonic
        self.rng = rng or random.Random()
        self.inicio = self.clock()

    def ler_sensor(self) -> float:
        segundos = self.clock() - self.inicio
        tendencia = self.config.amplitude * math.sin(2 * math.pi * segundos / 120)
        ruido = self.rng.uniform(-self.config.ruido, self.config.ruido)
        return round(self.config.valor_base + tendencia + ruido, 2)


def construir_evento(config: SensorConfig, valor: float, *, instante=None, event_id=None) -> dict:
    """Timestamp é obtido na origem da leitura; event_id permite deduplicação futura."""
    if not math.isfinite(valor):
        raise ValueError("Leitura nao finita.")
    instante = instante or datetime.now(timezone.utc)
    if instante.tzinfo is None or instante.utcoffset() is None:
        raise ValueError("O instante precisa conter fuso horario.")
    horario = instante.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {
        "event_id": event_id or str(uuid.uuid4()),
        "sensor_id": config.sensor_id,
        "timestamp": horario,
        "tipo": config.tipo,
        "valor": float(valor),
        "unidade": config.unidade,
    }
