"""Publica leituras do sensor no broker MQTT com QoS 1."""

import json
import logging
import math
import os
import re
import signal
import threading
import uuid

import paho.mqtt.client as mqtt

from app.sensor import SensorConfig, SensorSimulado, construir_evento


LOG = logging.getLogger("sensor-simulator")


def configuracao():
    sensor_id = os.getenv("SENSOR_ID", "sensor-01")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", sensor_id):
        raise ValueError("SENSOR_ID deve conter somente letras, numeros, '_' ou '-'.")
    intervalo = float(os.getenv("SENSOR_INTERVAL_SECONDS", "5"))
    porta = int(os.getenv("MQTT_PORT", "1883"))
    base = float(os.getenv("SENSOR_BASE_VALUE", "23.4"))
    amplitude = float(os.getenv("SENSOR_AMPLITUDE", "1.5"))
    ruido = float(os.getenv("SENSOR_NOISE", "0.05"))
    if not (math.isfinite(intervalo) and intervalo > 0):
        raise ValueError("SENSOR_INTERVAL_SECONDS deve ser positivo e finito.")
    if not (1 <= porta <= 65535):
        raise ValueError("MQTT_PORT deve estar entre 1 e 65535.")
    if not all(math.isfinite(v) for v in (base, amplitude, ruido)) or min(amplitude, ruido) < 0:
        raise ValueError("Valor base, amplitude e ruido precisam ser finitos e nao negativos onde aplicavel.")
    tipo = os.getenv("SENSOR_TYPE", "temperatura").strip()
    unidade = os.getenv("SENSOR_UNIT", "C").strip()
    if not tipo or not unidade:
        raise ValueError("SENSOR_TYPE e SENSOR_UNIT sao obrigatorios.")
    sensor = SensorConfig(sensor_id, tipo, unidade, base, amplitude, ruido)
    return sensor, intervalo, os.getenv("MQTT_HOST", "mosquitto"), porta


def executar():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config, intervalo, host, porta = configuracao()
    sensor = SensorSimulado(config)
    ligado = threading.Event()
    parar = threading.Event()
    topico = f"sensores/{config.sensor_id}/leituras"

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
        client_id=f"sim-{config.sensor_id}-{uuid.uuid4().hex[:10]}",
        protocol=mqtt.MQTTv311,
    )
    cliente.on_connect = ao_conectar
    cliente.on_disconnect = ao_desconectar
    cliente.on_connect_fail = ao_falhar
    cliente.reconnect_delay_set(min_delay=1, max_delay=30)
    cliente.connect_async(host, porta, keepalive=30)
    cliente.loop_start()
    LOG.info("Simulando %s (%s) a cada %s s; publicando em %s", config.tipo, config.unidade, intervalo, topico)
    try:
        while not parar.is_set():
            if not ligado.wait(timeout=1):
                continue
            evento = construir_evento(config, sensor.ler_sensor())
            mensagem = json.dumps(evento, ensure_ascii=False, separators=(",", ":"))
            enviado = False
            while not enviado and not parar.is_set():
                if not ligado.wait(timeout=1):
                    continue
                try:
                    info = cliente.publish(topico, mensagem, qos=1, retain=False)
                    if info.rc != mqtt.MQTT_ERR_SUCCESS:
                        LOG.warning("Publicacao MQTT nao aceita: %s", info.rc)
                    else:
                        info.wait_for_publish(timeout=8)
                        enviado = info.is_published()
                except (RuntimeError, ValueError, OSError) as exc:
                    LOG.warning("Falha temporaria ao confirmar envio: %s", exc)
                if not enviado:
                    parar.wait(1)
            if enviado:
                LOG.info("Publicado evento=%s valor=%.2f timestamp=%s", evento["event_id"], evento["valor"], evento["timestamp"])
                parar.wait(intervalo)
    finally:
        parar.set()
        cliente.disconnect()
        cliente.loop_stop()
        LOG.info("Simulador encerrado.")


if __name__ == "__main__":
    executar()
