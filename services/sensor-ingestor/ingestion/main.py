"""Consome eventos MQTT e confirma recebimento somente após persistir no InfluxDB."""

import logging
import os
from queue import Empty, Full, Queue
import signal
import threading
from urllib.error import HTTPError, URLError

import paho.mqtt.client as mqtt

from ingestion.contract import validar_evento
from ingestion.influx import EscritorInflux


LOG = logging.getLogger("sensor-ingestor")


def executar():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    escritor = EscritorInflux(
        url=os.getenv("INFLUXDB_URL", "http://influxdb:8086"),
        org=os.environ["INFLUXDB_ORG"],
        bucket=os.getenv("INFLUXDB_BUCKET", "sensores"),
        token=os.environ["INFLUXDB_TOKEN"],
    )

    parar = threading.Event()
    fila = Queue(maxsize=256)
    online = threading.Event()
    cliente = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="sensor-ingestor",
        clean_session=False,
        protocol=mqtt.MQTTv311,
        manual_ack=True,
    )
    cliente.reconnect_delay_set(min_delay=1, max_delay=30)

    def ao_conectar(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            LOG.error("Broker recusou a conexão: %s", reason_code)
            online.clear()
            return
        online.set()
        resultado, mid = client.subscribe("sensores/+/leituras", qos=1)
        if resultado != mqtt.MQTT_ERR_SUCCESS:
            LOG.error("Falha ao assinar tópico MQTT: %s", resultado)
            return
        LOG.info("Conectado ao Mosquitto; assinatura enviada (mid=%s).", mid)

    def ao_desconectar(client, userdata, disconnect_flags, reason_code, properties):
        online.clear()
        if not parar.is_set():
            LOG.warning("Conexão com o broker interrompida: %s", reason_code)

    def ao_mensagem(client, userdata, mensagem):
        # Falha explícita conserva mensagens não confirmadas na sessão persistente do broker.
        if mensagem.qos != 1:
            LOG.warning("Recebida mensagem com QoS inesperado: %s", mensagem.qos)
            return
        try:
            fila.put_nowait(mensagem)
        except Full:
            LOG.critical("Fila de ingestão esgotada; encerrando para preservar as entregas pendentes.")
            os._exit(75)

    cliente.on_connect = ao_conectar
    cliente.on_disconnect = ao_desconectar
    cliente.on_message = ao_mensagem
    cliente.on_connect_fail = lambda client, userdata: LOG.warning(
        "Broker indisponível; reconexão automática em andamento."
    )

    def confirmar(mensagem):
        if mensagem.qos:
            codigo = cliente.ack(mensagem.mid, mensagem.qos)
            if codigo != mqtt.MQTT_ERR_SUCCESS:
                LOG.warning("Não foi possível confirmar a mensagem MQTT (rc=%s).", codigo)

    def consumidor():
        while not parar.is_set():
            try:
                mensagem = fila.get(timeout=0.5)
            except Empty:
                continue

            try:
                try:
                    leitura = validar_evento(mensagem.topic, mensagem.payload)
                except (ValueError, OverflowError, TypeError) as erro:
                    LOG.warning("Mensagem inválida descartada: %s", erro)
                    confirmar(mensagem)
                    continue

                tentativa = 0
                while not parar.is_set():
                    try:
                        escritor.gravar(leitura)
                    except HTTPError as erro:
                        tentativa += 1
                        LOG.warning(
                            "InfluxDB HTTP %s; escrita pendente, tentativa %s.",
                            erro.code, tentativa,
                        )
                    except (URLError, OSError, TimeoutError) as erro:
                        tentativa += 1
                        LOG.warning(
                            "InfluxDB indisponível (%s); escrita pendente, tentativa %s.",
                            type(erro).__name__, tentativa,
                        )
                    else:
                        confirmar(mensagem)
                        LOG.info(
                            "Leitura gravada: sensor=%s evento=%s horario=%s",
                            leitura.sensor_id, leitura.event_id,
                            leitura.instante.isoformat(),
                        )
                        break
                    parar.wait(min(2 ** min(tentativa, 5), 30))
            finally:
                fila.task_done()

    thread = threading.Thread(target=consumidor, name="influx-writer", daemon=True)
    thread.start()

    def ao_encerrar(signum, frame):
        LOG.info("Solicitação de encerramento recebida.")
        parar.set()

    signal.signal(signal.SIGTERM, ao_encerrar)
    signal.signal(signal.SIGINT, ao_encerrar)

    host = os.getenv("MQTT_HOST", "mosquitto")
    porta = int(os.getenv("MQTT_PORT", "1883"))
    cliente.connect_async(host, porta, keepalive=30)
    cliente.loop_start()
    LOG.info("Aguardando leituras no tópico sensores/+/leituras.")
    try:
        while not parar.wait(0.5):
            if not thread.is_alive():
                raise RuntimeError("Processador de mensagens encerrou inesperadamente.")
    finally:
        parar.set()
        cliente.disconnect()
        cliente.loop_stop()
        thread.join(timeout=5)
        LOG.info("Serviço de ingestão encerrado.")


if __name__ == "__main__":
    executar()
