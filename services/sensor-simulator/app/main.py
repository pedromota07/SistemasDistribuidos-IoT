"""Simula e grava as leituras diretamente no InfluxDB local."""
import json
import logging
import math
import os
import random
import signal
import threading
import time
from urllib.error import HTTPError, URLError

from app.sensor import CENARIOS, SensorConfig, SensorSimulado, simular_ciclo
from ingestion.contract import validar_evento
from ingestion.influx import EscritorInflux

LOG = logging.getLogger("sensor-simulator")


def configuracao():
    sensor_id = os.getenv("SENSOR_ID", "sensor-01")
    intervalo = float(os.getenv("SENSOR_INTERVAL_SECONDS", "5"))
    periodo = float(os.getenv("SENSOR_CYCLE_SECONDS", "86400"))
    if not (math.isfinite(intervalo) and intervalo >= 0.001):
        raise ValueError("SENSOR_INTERVAL_SECONDS deve ser finito e de pelo menos 1 ms.")
    if not (math.isfinite(periodo) and periodo >= 4 * intervalo):
        raise ValueError("SENSOR_CYCLE_SECONDS deve ser finito e ter pelo menos quatro amostras por ciclo.")
    cenario = os.getenv("SENSOR_SCENARIO", "temperado")
    if cenario not in CENARIOS:
        raise ValueError("SENSOR_SCENARIO deve ser temperado, quente-umido ou seco.")
    temperatura, umidade, pressao = CENARIOS[cenario]
    parametros = ("SENSOR_BASE_VALUE", "SENSOR_AMPLITUDE", "SENSOR_NOISE")
    temperatura = tuple(float(os.getenv(nome) or padrao) for nome, padrao in zip(parametros, temperatura))
    tipo_legado = os.getenv("SENSOR_TYPE", "").strip()
    unidade = (os.getenv("SENSOR_UNIT") or "C").strip() if tipo_legado else "C"
    configs = [SensorConfig(sensor_id, tipo_legado or "temperatura", unidade, *temperatura)]
    if not tipo_legado:
        configs.extend((SensorConfig(sensor_id, "umidade", "%", *umidade),
                        SensorConfig(sensor_id, "pressao", "Pa", *pressao)))
    semente = os.getenv("SENSOR_SEED", "0")
    sensores = [SensorSimulado(config, rng=random.Random(f"{semente}:{sensor_id}:{config.tipo}"),
                              periodo=periodo * (2 if config.tipo == "pressao" else 1),
                              fase=math.pi if config.tipo == "umidade" else 0)
                for config in configs]
    return sensores, intervalo


def persistir_ciclo(escritor, eventos, parar):
    """Uma escrita síncrona por ciclo; repete os mesmos IDs e timestamps em falhas transitórias."""
    leituras = [validar_evento(f"sensores/{e['sensor_id']}/leituras",
                              json.dumps(e, separators=(",", ":")).encode("utf8")) for e in eventos]
    tentativa = 0
    while not parar.is_set():
        try:
            escritor.gravar_lote(leituras)
        except HTTPError as erro:
            if erro.code not in (408, 429, 500, 502, 503, 504):
                raise RuntimeError(f"InfluxDB recusou a escrita: HTTP {erro.code}.") from None
            LOG.warning("InfluxDB temporariamente indisponível: HTTP %s.", erro.code)
        except (URLError, OSError, TimeoutError):
            LOG.warning("InfluxDB temporariamente indisponível.")
        else:
            return True
        tentativa += 1
        parar.wait(min(2 ** min(tentativa, 5), 30))
    return False


def executar():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sensores, intervalo = configuracao()
    # O produtor simulado nunca usa URL remota ou bucket de metadados.
    escritor = EscritorInflux("http://influxdb:8086", os.environ["INFLUXDB_ORG"],
                             "sensores", os.environ.get("INFLUXDB_SENSOR_WRITE_TOKEN", ""))
    parar = threading.Event()

    def encerrar(*_):
        parar.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, encerrar)
    LOG.info("Simulando %s a cada %s s; escrita direta no bucket sensores.",
             ", ".join(s.config.tipo for s in sensores), intervalo)
    ciclo = 0
    while not parar.is_set():
        inicio = time.monotonic()
        eventos = simular_ciclo(sensores, ciclo * intervalo)
        if not persistir_ciclo(escritor, eventos, parar):
            break
        LOG.info("Ciclo persistido: sensor=%s grandezas=%s timestamp=%s",
                 eventos[0]["sensor_id"], len(eventos), eventos[0]["timestamp"])
        ciclo += 1
        parar.wait(max(0, intervalo - (time.monotonic() - inicio)))


if __name__ == "__main__":
    executar()
