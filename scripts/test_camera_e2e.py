"""Testa eventos de câmera MQTT e imagens privadas gravadas no MinIO."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import urlopen
import uuid

import test_infra as infra


def compose(*args, timeout=110):
    resultado = subprocess.run(
        ["docker", "compose", *args], cwd=infra.ROOT,
        capture_output=True, text=True, timeout=timeout,
    )
    if resultado.returncode:
        raise RuntimeError(f"Docker Compose falhou: {args[0]} (codigo {resultado.returncode}).")
    return resultado.stdout


def buscar_eventos(camera_id, quantidade=2, segundos=65):
    processo = subprocess.Popen(
        [
            "docker", "compose", "exec", "-T", "mosquitto", "mosquitto_sub",
            "-h", "localhost", "-q", "1", "-t",
            f"cameras/{camera_id}/capturas",
            "-C", str(quantidade), "-W", str(segundos),
        ],
        cwd=infra.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        saida, erros = processo.communicate(timeout=segundos + 15)
    except subprocess.TimeoutExpired:
        processo.kill()
        processo.communicate()
        raise AssertionError("Tempo esgotado aguardando anuncios de capturas.")
    if processo.returncode:
        raise RuntimeError(f"Nao chegaram {quantidade} capturas MQTT: {erros[-350:]}")
    eventos = [json.loads(linha) for linha in saida.splitlines() if linha.strip()]
    assert len(eventos) == quantidade, "Quantidade inesperada de eventos."
    return eventos


def resumo_objeto(chave):
    """Lê o objeto de MinIO com credenciais apenas dentro do container."""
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
        "'event_id':r['Metadata'].get('event-id'),"
        "'meta_sha':r['Metadata'].get('sha256')}))"
    )
    saida = compose("exec", "-T", "camera-producer", "python", "-c", codigo, chave)
    return json.loads(saida.strip())


def verificar(evento, camera_id):
    assert set(evento) == {
        "event_id", "camera_id", "timestamp", "bucket", "object_key",
        "content_type", "sha256", "size_bytes", "source",
    }, "Contrato JSON inesperado."
    assert evento["camera_id"] == camera_id
    assert evento["bucket"] == "fotos"
    assert evento["source"] == "simulada"
    assert evento["content_type"] == "image/jpeg"
    assert re.fullmatch(r"[0-9a-f]{64}", evento["sha256"])
    assert evento["size_bytes"] > 1000
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", evento["timestamp"])
    instante = datetime.fromisoformat(evento["timestamp"].replace("Z", "+00:00"))
    assert instante.tzinfo == timezone.utc
    assert abs((datetime.now(timezone.utc) - instante).total_seconds()) < 180
    uuid.UUID(evento["event_id"])
    chave = evento["object_key"]
    assert re.fullmatch(
        rf"cameras/{camera_id}/\d{{4}}/\d{{2}}/\d{{2}}/[0-9a-f-]{{36}}\.jpg",
        chave,
    )
    assert evento["event_id"] in chave
    dados = resumo_objeto(chave)
    assert dados["size_bytes"] == evento["size_bytes"]
    assert dados["content_type"] == evento["content_type"]
    assert dados["sha256"] == evento["sha256"]
    assert dados["meta_sha"] == evento["sha256"]
    assert dados["event_id"] == evento["event_id"]
    assert dados["jpeg"] is True
    try:
        with urlopen(f"http://127.0.0.1:9000/fotos/{chave}", timeout=10):
            raise AssertionError("Objeto pode ser acessado anonimamente.")
    except HTTPError as erro:
        assert erro.code == 403, f"Esperado HTTP 403, obtido {erro.code}."


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--persistence", action="store_true",
                        help="Reinicia MinIO e verifica que a imagem ainda existe.")
    args = parser.parse_args()
    infra.read_env()
    compose("config", "--quiet")
    camera_id = "camera-01"
    eventos = []
    try:
        eventos = buscar_eventos(camera_id, 2, 65)
        assert eventos[0]["event_id"] != eventos[1]["event_id"]
        for evento in eventos:
            verificar(evento, camera_id)
        print("OK 2 imagens JPEG no MinIO, SHA-256 igual ao anunciado via MQTT e timestamps UTC.")
        print("OK acesso anonimo aos objetos negado com HTTP 403.")

        if args.persistence:
            compose("restart", "minio", timeout=80)
            deadline = time.monotonic() + 80
            while time.monotonic() < deadline:
                try:
                    verificar(eventos[0], camera_id)
                    break
                except Exception:
                    time.sleep(2)
            else:
                raise AssertionError("Imagem nao recuperada apos reiniciar MinIO.")
            compose("run", "--rm", "--no-deps", "minio-init", timeout=80)
            verificar(eventos[0], camera_id)
            print("OK imagem mantida apos reinicio do MinIO e reinicializacao do bucket.")
        print("Etapa 4: testes de integracao aprovados.")
    finally:
        for evento in eventos:
            chave = evento.get("object_key", "")
            if re.fullmatch(
                r"cameras/camera-01/\d{4}/\d{2}/\d{2}/[0-9a-f-]{36}\.jpg", chave
            ):
                try:
                    infra.mc("rm", "local/fotos/" + chave)
                except Exception:
                    print("AVISO limpeza pendente de objeto da execucao.")


if __name__ == "__main__":
    main()
