"""Contrato dos eventos e leitura simulada do sensor."""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import random
import re
import time
import uuid


# Base, amplitude e ruído máximo para temperatura (C), umidade (%) e pressão (Pa).
CENARIOS = {
    "temperado": ((23.4, 1.5, 0.05), (60.0, 6.0, 0.2), (101325.0, 100.0, 3.0)),
    "quente-umido": ((29.0, 2.0, 0.05), (78.0, 7.0, 0.2), (100900.0, 120.0, 3.0)),
    "seco": ((27.0, 3.0, 0.05), (35.0, 5.0, 0.2), (101600.0, 100.0, 3.0)),
}


@dataclass(frozen=True)
class SensorConfig:
    sensor_id: str
    tipo: str
    unidade: str
    valor_base: float = 23.4
    amplitude: float = 1.5
    ruido: float = 0.05

    def __post_init__(self):
        # Mesmos limites de ingestion/contract.py, sem alterar eventos validos.
        if not isinstance(self.sensor_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.sensor_id):
            raise ValueError("sensor_id fora do contrato de ingestao.")
        for value in (self.tipo, self.unidade):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.%/-]{1,32}", value):
                raise ValueError("tipo/unidade fora do contrato de ingestao.")
        if not all(math.isfinite(v) for v in (self.valor_base, self.amplitude, self.ruido)) or min(self.amplitude, self.ruido) < 0:
            raise ValueError("Base, amplitude e ruido devem ser finitos; amplitude e ruido nao podem ser negativos.")


class SensorSimulado:
    """Substituir ler_sensor() por uma leitura real sem mudar o contrato de eventos."""

    def __init__(self, config: SensorConfig, *, clock=None, rng=None, periodo=120, fase=0.0):
        self.config = config
        self.clock = clock or time.monotonic
        self.rng = rng or random.Random()
        self.inicio = self.clock()
        self.periodo = periodo
        self.fase = fase

    def ler_sensor(self, segundos=None) -> float:
        if segundos is None:
            segundos = self.clock() - self.inicio
        tendencia = self.config.amplitude * math.sin(2 * math.pi * segundos / self.periodo + self.fase)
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
        "origem": "simulada",
    }


def simular_ciclo(sensores, segundos, instante=None):
    instante = instante or datetime.now(timezone.utc)
    return [construir_evento(s.config, s.ler_sensor(segundos), instante=instante) for s in sensores]
