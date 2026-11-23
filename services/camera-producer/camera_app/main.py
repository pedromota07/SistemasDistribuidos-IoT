"""Captura imagem no SeaweedFS e publica metadados MQTT após upload conferido."""

from datetime import datetime, timezone
import logging
import math
import os
import re
import signal
import threading
import uuid

import paho.mqtt.client as mqtt
from botocore.exceptions import BotoCoreError, ClientError

from camera_app.capture import carregar_arquivo, gerar_cena
from camera_app.metadata import criar_metadados, serializar
from camera_app.storage import Armazenamento


LOG = logging.getLogger("camera-producer")


def configuracao():
    camera_id = os.getenv("CAMERA_ID", "camera-01")
    modo = os.getenv("CAMERA_SOURCE", "simulated")
    intervalo = float(os.getenv("CAMERA_INTERVAL_SECONDS", "15"))
    porta = int(os.getenv("MQTT_PORT", "1883"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", camera_id):
        raise ValueError("CAMERA_ID invalido.")
    if modo not in {"simulated", "file"}:
        raise ValueError("CAMERA_SOURCE deve ser simulated ou file.")
    if not math.isfinite(intervalo) or intervalo <= 0:
        raise ValueError("Intervalo de captura deve ser positivo e finito.")
    if not 1 <= porta <= 65535:
        raise ValueError("Porta MQTT invalida.")
    arquivo = os.getenv("CAMERA_INPUT_FILE", "/input/foto.jpg")
    return camera_id, modo, intervalo, porta, arquivo


def executar():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    camera_id, modo, intervalo, porta, arquivo = configuracao()
    bucket = os.getenv("CAMERA_BUCKET", "fotos-dev")
    protegido = os.getenv("BUCKET_FOTOGRAFIAS_PROTEGIDAS", "")
    if protegido and bucket != protegido:
        raise ValueError("Camera deve usar o bucket protegido configurado.")
    armazenamento = Armazenamento(
        os.getenv("ENDPOINT_S3_FOTOGRAFIAS", "http://seaweedfs:8333"),
        bucket, protegido=bool(protegido),
    )
    parar = threading.Event()
    conectado = threading.Event()
    topico = f"cameras/{camera_id}/capturas"

    def ao_conectar(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            conectado.clear()
            LOG.warning("Conexao MQTT recusada: %s", reason_code)
        else:
            conectado.set()
            LOG.info("Conectado ao broker MQTT.")

    def ao_desconectar(client, userdata, disconnect_flags, reason_code, properties):
        conectado.clear()
        if not parar.is_set():
            LOG.warning("Conexao MQTT perdida: %s", reason_code)

    def sinal_de_parada(signum, frame):
        parar.set()

    signal.signal(signal.SIGTERM, sinal_de_parada)
    signal.signal(signal.SIGINT, sinal_de_parada)
    cliente = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"camera-{camera_id}-{uuid.uuid4().hex[:10]}",
        protocol=mqtt.MQTTv311,
    )
    cliente.on_connect = ao_conectar
    cliente.on_disconnect = ao_desconectar
    cliente.on_connect_fail = lambda client, userdata: LOG.warning(
        "Broker MQTT indisponivel; reconexao em andamento."
    )
    cliente.reconnect_delay_set(min_delay=1, max_delay=30)
    cliente.connect_async(os.getenv("MQTT_HOST", "mosquitto"), porta, keepalive=30)
    cliente.loop_start()
    LOG.info("Camera=%s modo=%s intervalo=%ss topico=%s", camera_id, modo, intervalo, topico)

    try:
        while not parar.is_set():
            # Marca o horario na origem antes de produzir ou carregar os bytes.
            instante = datetime.now(timezone.utc)
            try:
                if modo == "simulated":
                    imagem, content_type = gerar_cena(camera_id, instante)
                    origem = "simulada"
                else:
                    imagem, content_type = carregar_arquivo(arquivo)
                    origem = "arquivo"
                metadados = criar_metadados(camera_id, instante, imagem, content_type, origem, bucket=bucket)
            except (ValueError, OSError) as erro:
                LOG.warning("Nao foi possivel obter imagem: %s", erro)
                parar.wait(intervalo)
                continue

            enviado_ao_seaweedfs = False
            tentativa = 0
            while not enviado_ao_seaweedfs and not parar.is_set():
                try:
                    versao = armazenamento.enviar(imagem, metadados)
                    if versao:
                        metadados["version_id"] = versao
                    enviado_ao_seaweedfs = True
                except (BotoCoreError, ClientError, OSError, ValueError) as erro:
                    tentativa += 1
                    LOG.warning(
                        "Armazenamento SeaweedFS nao confirmado (%s), tentativa %s.",
                        type(erro).__name__, tentativa,
                    )
                    parar.wait(min(2 ** min(tentativa, 5), 30))
            if not enviado_ao_seaweedfs:
                break

            payload = serializar(metadados)
            publicado = False
            while not publicado and not parar.is_set():
                if not conectado.wait(timeout=1):
                    continue
                try:
                    resultado = cliente.publish(topico, payload, qos=1, retain=False)
                    if resultado.rc == mqtt.MQTT_ERR_SUCCESS:
                        resultado.wait_for_publish(timeout=8)
                        publicado = resultado.is_published()
                    if not publicado:
                        LOG.warning("Publicacao MQTT nao confirmada; tentando novamente.")
                except (RuntimeError, ValueError, OSError) as erro:
                    LOG.warning("Falha na confirmacao MQTT: %s", type(erro).__name__)
                if not publicado:
                    parar.wait(1)
            if publicado:
                LOG.info(
                    "Imagem armazenada e anunciada camera=%s evento=%s chave=%s bytes=%s",
                    camera_id, metadados["event_id"], metadados["object_key"],
                    metadados["size_bytes"],
                )
                parar.wait(intervalo)
    finally:
        parar.set()
        cliente.disconnect()
        cliente.loop_stop()
        LOG.info("Camera-producer encerrado.")


if __name__ == "__main__":
    executar()
