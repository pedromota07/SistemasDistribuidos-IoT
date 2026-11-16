"""Teste integrado isolado: câmera temporária, MQTT e objetos próprios no MinIO."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import struct
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import urlopen
import uuid
import zlib

import test_infra as infra


def comando(*args, timeout=100):
    result = subprocess.run(
        args, cwd=infra.ROOT, capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(f"Comando falhou: {args[:3]} (status {result.returncode}).")
    return result.stdout.strip()


def compose(*args, timeout=100):
    return comando("docker", "compose", *args, timeout=timeout)


def png_teste(destino: Path):
    """Gera um PNG simples com a biblioteca padrão, sem fotos reais."""
    largura, altura = 32, 32
    linhas = b"".join(b"\x00" + b"\x30\x80\xd0" * largura for _ in range(altura))

    def bloco(tipo, dados):
        return (struct.pack(">I", len(dados)) + tipo + dados
                + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF))

    payload = (
        b"\x89PNG\r\n\x1a\n"
        + bloco(b"IHDR", struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0))
        + bloco(b"IDAT", zlib.compress(linhas))
        + bloco(b"IEND", b"")
    )
    destino.write_bytes(payload)


def resumo_objeto(chave):
    """Consulta bytes reais do MinIO autenticado, sem mostrar credenciais."""
    codigo = (
        "import os,sys,boto3,hashlib,json;"
        "c=boto3.client('s3',endpoint_url='http://minio:9000',"
        "aws_access_key_id=os.environ['MINIO_ROOT_USER'],"
        "aws_secret_access_key=os.environ['MINIO_ROOT_PASSWORD']);"
        "r=c.get_object(Bucket='fotos',Key=sys.argv[1]);"
        "data=r['Body'].read();"
        "print(json.dumps({'sha256':hashlib.sha256(data).hexdigest(),"
        "'size_bytes':len(data),'content_type':r['ContentType'],"
        "'jpeg':data[:2]==bytes.fromhex('ffd8'),"
        "'png':data[:8]==bytes.fromhex('89504e470d0a1a0a'),"
        "'event_id':r['Metadata'].get('event-id'),"
        "'meta_sha':r['Metadata'].get('sha256')}))"
    )
    return json.loads(compose(
        "exec", "-T", "camera-producer", "python", "-c", codigo, chave,
    ))


def verificar(evento, camera_id, origem, mime, extensao):
    assert set(evento) == {
        "event_id", "camera_id", "timestamp", "bucket", "object_key",
        "content_type", "sha256", "size_bytes", "source",
    }, "Contrato JSON inesperado."
    assert evento["camera_id"] == camera_id
    assert evento["bucket"] == "fotos"
    assert evento["source"] == origem
    assert evento["content_type"] == mime
    assert re.fullmatch(r"[0-9a-f]{64}", evento["sha256"])
    assert evento["size_bytes"] > 70
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", evento["timestamp"])
    instante = datetime.fromisoformat(evento["timestamp"].replace("Z", "+00:00"))
    assert instante.tzinfo == timezone.utc
    assert abs((datetime.now(timezone.utc) - instante).total_seconds()) < 180
    uuid.UUID(evento["event_id"])
    chave = evento["object_key"]
    assert re.fullmatch(
        rf"cameras/{re.escape(camera_id)}/\d{{4}}/\d{{2}}/\d{{2}}/"
        rf"[0-9a-f-]{{36}}\.{extensao}",
        chave,
    )
    assert evento["event_id"] in chave
    dados = resumo_objeto(chave)
    assert dados["size_bytes"] == evento["size_bytes"]
    assert dados["content_type"] == evento["content_type"]
    assert dados["sha256"] == evento["sha256"]
    assert dados["meta_sha"] == evento["sha256"]
    assert dados["event_id"] == evento["event_id"]
    assert dados["jpeg"] if mime == "image/jpeg" else dados["png"]
    try:
        with urlopen(f"http://127.0.0.1:9000/fotos/{chave}", timeout=10):
            raise AssertionError("Objeto acessivel anonimamente.")
    except HTTPError as error:
        assert error.code == 403, f"Esperado HTTP 403, obtido {error.code}."


def capturar_em_container(camera_id, quantidade, source="simulated", filename=None,
                          segundos=65):
    """Inicia uma instância de teste separada, sem modificar o produtor principal."""
    nome = "iot-camera-e2e-" + uuid.uuid4().hex[:12]
    mqtt_sub = subprocess.Popen(
        ["docker", "compose", "exec", "-T", "mosquitto", "mosquitto_sub",
         "-h", "localhost", "-q", "1", "-t", f"cameras/{camera_id}/capturas",
         "-C", str(quantidade), "-W", str(segundos)],
        cwd=infra.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    iniciou = False
    try:
        time.sleep(1)
        extras = [
            "-e", f"CAMERA_ID={camera_id}",
            "-e", "CAMERA_INTERVAL_SECONDS=3",
            "-e", f"CAMERA_SOURCE={source}",
        ]
        if filename:
            extras += ["-e", f"CAMERA_INPUT_FILE=/input/{filename}"]
        compose("run", "-d", "--rm", "--no-deps", "--name", nome,
                *extras, "camera-producer", timeout=80)
        iniciou = True
        try:
            saida, erros = mqtt_sub.communicate(timeout=segundos + 15)
        except subprocess.TimeoutExpired:
            mqtt_sub.kill()
            mqtt_sub.communicate()
            raise AssertionError("Tempo esgotado aguardando os eventos MQTT.")
        if mqtt_sub.returncode:
            raise AssertionError(
                f"Nao chegaram {quantidade} capturas MQTT da camera temporaria."
            )
        eventos = [json.loads(x) for x in saida.splitlines() if x.strip()]
        assert len(eventos) == quantidade
        assert len({e["event_id"] for e in eventos}) == len(eventos)
        return eventos
    finally:
        if mqtt_sub.poll() is None:
            mqtt_sub.kill()
            mqtt_sub.communicate()
        if iniciou:
            try:
                comando("docker", "stop", "--time", "6", nome, timeout=25)
            except (RuntimeError, subprocess.TimeoutExpired):
                # Nao permite que o produtor temporario continue gerando objetos.
                comando("docker", "rm", "-f", nome, timeout=25)


def limpar_teste(camera_id):
    """Remove SOMENTE o prefixo exclusivo da câmera criada por esta execução."""
    assert re.fullmatch(r"teste-cam-[0-9a-f]{12}", camera_id)
    infra.mc("rm", "--recursive", "--force", f"local/fotos/cameras/{camera_id}/")
    print(f"OK removidos apenas os objetos do prefixo temporario {camera_id}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--persistence", action="store_true",
                        help="Reinicia MinIO e comprova persistencia do objeto.")
    args = parser.parse_args()
    infra.read_env()
    compose("config", "--quiet")
    sufixo = uuid.uuid4().hex[:12]
    camera_jpeg = "teste-cam-" + sufixo
    camera_png = "teste-cam-" + uuid.uuid4().hex[:12]
    arquivo_png = infra.ROOT / "camera-input" / f"teste_{sufixo}.png"
    try:
        eventos = capturar_em_container(camera_jpeg, 2)
        for evento in eventos:
            verificar(evento, camera_jpeg, "simulada", "image/jpeg", "jpg")
        print("OK 2 JPEGs sinteticos enviados por MQTT com SHA-256 e timestamp UTC validados.")
        print("OK acesso anonimo aos objetos negado com HTTP 403.")

        if args.persistence:
            compose("restart", "minio", timeout=90)
            limite = time.monotonic() + 80
            while time.monotonic() < limite:
                try:
                    verificar(eventos[0], camera_jpeg, "simulada", "image/jpeg", "jpg")
                    break
                except Exception:
                    time.sleep(2)
            else:
                raise AssertionError("Imagem nao recuperada apos reiniciar MinIO.")
            compose("run", "--rm", "--no-deps", "minio-init", timeout=80)
            verificar(eventos[0], camera_jpeg, "simulada", "image/jpeg", "jpg")
            print("OK persistencia apos reiniciar MinIO e executar minio-init.")

        arquivo_png.parent.mkdir(parents=True, exist_ok=True)
        png_teste(arquivo_png)
        eventos_png = capturar_em_container(
            camera_png, 1, source="file", filename=arquivo_png.name,
        )
        verificar(eventos_png[0], camera_png, "arquivo", "image/png", "png")
        print("OK modo file: PNG valido carregado do host, enviado ao MinIO e anunciado via MQTT.")
        print("Etapa 4: todos os testes integrados aprovados.")
    finally:
        arquivo_png.unlink(missing_ok=True)
        for camera in (camera_jpeg, camera_png):
            try:
                limpar_teste(camera)
            except Exception:
                print(f"AVISO: limpeza pendente do prefixo temporario {camera}.")


if __name__ == "__main__":
    main()
