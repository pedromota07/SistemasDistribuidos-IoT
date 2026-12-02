"""Publica leituras do sensor no broker MQTT com QoS 1."""

import json
import logging
import math
import os
import random
import signal
import threading
import time
import uuid

import paho.mqtt.client as mqtt

from app.sensor import CENARIOS, SensorConfig, SensorSimulado, simular_ciclo


LOG = logging.getLogger("sensor-simulator")


def configuracao():
    sensor_id = os.getenv("SENSOR_ID", "sensor-01")
    intervalo = float(os.getenv("SENSOR_INTERVAL_SECONDS", "5"))
    porta = int(os.getenv("MQTT_PORT", "1883"))
    periodo = float(os.getenv("SENSOR_CYCLE_SECONDS", "86400"))
    if not (math.isfinite(intervalo) and intervalo >= 0.001):
        raise ValueError("SENSOR_INTERVAL_SECONDS deve ser finito e de pelo menos 1 ms.")
    if not (math.isfinite(periodo) and periodo >= 4 * intervalo):
        raise ValueError("SENSOR_CYCLE_SECONDS deve ser finito e ter pelo menos quatro amostras por ciclo.")
    if not (1 <= porta <= 65535):
        raise ValueError("MQTT_PORT deve estar entre 1 e 65535.")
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
    return sensores, intervalo, os.getenv("MQTT_HOST", "mosquitto"), porta


def executar():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sensores, intervalo, host, porta = configuracao()
    sensor_id = sensores[0].config.sensor_id
    ligado = threading.Event()
    parar = threading.Event()
    topico = f"sensores/{sensor_id}/leituras"

    def ao_conectar(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            LOG.warning("Broker recusou a conexao: %s", reason_code)
            ligado.clear()
        else:
            ligado.set()
            LOG.info("Conectado ao broker MQTT em %s:%s", host, porta)

    def ao_desconectar(client, userdata, disconnect_flags, reason_code, properties):
        ligado.clear()
        if not parar.is_set():
            LOG.warning("Conexao MQTT interrompida: %s", reason_code)

    def ao_falhar(client, userdata):
        LOG.warning("Nao foi possivel conectar ao broker; nova tentativa automatica.")

    def encerrar(signum, frame):
        LOG.info("Sinal de encerramento recebido.")
        parar.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, encerrar)

    cliente = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"sim-{sensor_id}-{uuid.uuid4().hex[:10]}",
        protocol=mqtt.MQTTv311,
    )
    cliente.on_connect = ao_conectar
    cliente.on_disconnect = ao_desconectar
    cliente.on_connect_fail = ao_falhar
    cliente.reconnect_delay_set(min_delay=1, max_delay=30)
    cliente.connect_async(host, porta, keepalive=30)
    cliente.loop_start()
    LOG.info("Simulando %s a cada %s s; publicando em %s",
             ", ".join(s.config.tipo for s in sensores), intervalo, topico)

    def publicar(evento):
        mensagem = json.dumps(evento, ensure_ascii=False, separators=(",", ":"))
        while not parar.is_set():
            if not ligado.wait(timeout=1):
                continue
            try:
                info = cliente.publish(topico, mensagem, qos=1, retain=False)
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    LOG.warning("Publicacao MQTT nao aceita: %s", info.rc)
                else:
                    info.wait_for_publish(timeout=8)
                    if info.is_published():
                        LOG.info("Publicado tipo=%s evento=%s valor=%.2f timestamp=%s",
                                 evento["tipo"], evento["event_id"], evento["valor"], evento["timestamp"])
                        return
            except (RuntimeError, ValueError, OSError) as exc:
                LOG.warning("Falha temporaria ao confirmar envio: %s", exc)
            parar.wait(1)

    try:
        ciclo = 0
        while not parar.is_set():
            if not ligado.wait(timeout=1):
                continue
            inicio = time.monotonic()
            for evento in simular_ciclo(sensores, ciclo * intervalo):
                publicar(evento)
            ciclo += 1
            parar.wait(max(0, intervalo - (time.monotonic() - inicio)))
    finally:
        parar.set()
        cliente.disconnect()
        cliente.loop_stop()
        LOG.info("Simulador encerrado.")


if __name__ == "__main__":
    executar()
