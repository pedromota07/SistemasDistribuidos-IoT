"""Testes reais da infraestrutura; requer Docker Compose e Python 3.10+."""

import argparse
import csv
import io
import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    "INFLUXDB_USERNAME", "INFLUXDB_PASSWORD", "INFLUXDB_ADMIN_TOKEN",
    "INFLUXDB_ORG", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD",
)
VALUES = {}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_env():
    for number, line in enumerate((ROOT / ".env").read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=([^\r\n]+)", line)
        check(match is not None, f".env: linha {number} invalida ou vazia.")
        key, value = match.groups()
        check(key not in VALUES, f".env: chave duplicada: {key}.")
        check(value == value.strip() and '"' not in value and "'" not in value,
              f".env: espacos ou aspas indevidas em {key}.")
        VALUES[key] = value
    for key in REQUIRED:
        check(bool(VALUES.get(key)), f".env: falta {key}.")
        check(key not in os.environ or os.environ[key] == VALUES[key],
              f"{key} no terminal diverge do .env; remova a sobrescrita antes do teste.")
    for key in ("INFLUXDB_PASSWORD", "INFLUXDB_ADMIN_TOKEN", "MINIO_ROOT_PASSWORD"):
        check(len(VALUES[key]) >= 32 and not VALUES[key].startswith("substituir-"),
              f"{key}: use uma credencial aleatoria, nao o valor ilustrativo.")
    check(re.fullmatch(r"[A-Za-z0-9_-]+", VALUES["MINIO_ROOT_USER"]) is not None
          and re.fullmatch(r"[A-Za-z0-9_-]+", VALUES["MINIO_ROOT_PASSWORD"]) is not None,
          "As credenciais MinIO usadas no teste devem ser seguras para uma URL (use o gerador).")


def redact(text):
    for key in ("INFLUXDB_PASSWORD", "INFLUXDB_ADMIN_TOKEN", "MINIO_ROOT_PASSWORD"):
        if VALUES.get(key):
            text = text.replace(VALUES[key], "[OCULTO]")
    return text


def compose(*args, input_text=None, timeout=90):
    result = subprocess.run(
        ["docker", "compose", *args], cwd=ROOT, input=input_text,
        text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout,
    )
    check(result.returncode == 0,
          f"Docker Compose falhou ({args[0]}): {redact(result.stderr or result.stdout)}")
    return result.stdout


def http(url, method="GET", data=None, headers=None):
    request = Request(url, data=data.encode() if data is not None else None,
                      headers=headers or {}, method=method)
    with urlopen(request, timeout=15) as response:
        return response.status, response.read().decode()


def container_states():
    raw = compose("ps", "--all", "--format", "json").strip()
    if not raw:
        return {}
    rows = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines()]
    return {row["Service"]: row for row in rows}


def wait_ready():
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        rows = container_states()
        if (rows.get("mosquitto", {}).get("State") == "running"
                and all(rows.get(name, {}).get("State") == "running"
                        and rows[name].get("Health") == "healthy"
                        for name in ("influxdb", "minio"))):
            return
        time.sleep(2)
    raise RuntimeError("Servicos indisponiveis ou healthchecks falharam; consulte os logs locais.")


def check_network_and_ports():
    ids = compose("ps", "--quiet", "mosquitto", "influxdb", "minio").split()
    result = subprocess.run(["docker", "inspect", *ids], text=True, capture_output=True, timeout=30)
    check(result.returncode == 0, "Nao foi possivel inspecionar os containers.")
    containers = json.loads(result.stdout)
    check(len(containers) == 3, "Esperados tres servicos em execucao.")
    common = set.intersection(*(set(item["NetworkSettings"]["Networks"]) for item in containers))
    check(any(name.endswith("sd-net") for name in common), "Rede sd-net nao compartilhada.")
    expected = {"mosquitto": {"1883/tcp"}, "influxdb": {"8086/tcp"},
                "minio": {"9000/tcp", "9001/tcp"}}
    for item in containers:
        name = item["Config"]["Labels"]["com.docker.compose.service"]
        ports = {port: bindings for port, bindings in item["NetworkSettings"]["Ports"].items() if bindings}
        check(set(ports) == expected[name], f"Portas inesperadas em {name}.")
        check(all(binding["HostIp"] == "127.0.0.1" for bindings in ports.values() for binding in bindings),
              f"Porta de {name} exposta fora do loopback.")
        check(any(mount["Type"] == "volume" for mount in item["Mounts"]),
              f"Volume persistente ausente em {name}.")
    print("OK rede compartilhada, portas em 127.0.0.1 e volumes nomeados")


def mqtt(run_id):
    topic = f"teste/etapa0b/{run_id}"
    subscriber = subprocess.Popen(
        ["docker", "compose", "exec", "-T", "mosquitto", "mosquitto_sub",
         "-h", "127.0.0.1", "-t", topic, "-q", "1", "-C", "1", "-W", "10"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        time.sleep(1)
        compose("exec", "-T", "mosquitto", "mosquitto_pub", "-h", "127.0.0.1",
                "-t", topic, "-q", "1", "-m", run_id)
        output, error = subscriber.communicate(timeout=15)
        check(subscriber.returncode == 0 and output.strip() == run_id,
              f"Publicacao/assinatura MQTT falhou: {error}")
    finally:
        if subscriber.poll() is None:
            subscriber.kill()
            subscriber.communicate()
    print("OK publicacao e assinatura MQTT (QoS 1)")


def mc(*args, input_text=None):
    command = ('export MC_HOST_local="http://$MINIO_ROOT_USER:$MINIO_ROOT_PASSWORD@127.0.0.1:9000"; '
               'exec mc "$@"')
    return compose("exec", "-T", "minio", "sh", "-ec", command, "mc", *args, input_text=input_text)


def expect_private(url, method="GET", data=None):
    try:
        http(url, method, data)
    except HTTPError as error:
        check(error.code == 403, f"Esperado 403 para acesso anonimo, recebido {error.code}.")
    else:
        raise RuntimeError(f"Acesso anonimo permitido: {method} {url}")


def influx_query(run_id, headers):
    query = ('from(bucket: "sensores") |> range(start: -1h) '
             f'|> filter(fn: (r) => r._measurement == "infra_validacao" and '
             f'r.execucao == "{run_id}" and r._field == "valor")')
    url = "http://127.0.0.1:8086/api/v2/query?" + urlencode({"org": VALUES["INFLUXDB_ORG"]})
    _, data = http(url, "POST", json.dumps({"query": query, "type": "flux"}),
                   {**headers, "Content-Type": "application/json", "Accept": "application/csv"})
    rows = csv.DictReader(io.StringIO("\n".join(line for line in data.splitlines()
                                               if line and not line.startswith("#"))))
    check(any(row.get("execucao") == run_id and row.get("_value") == "1" for row in rows),
          "Ponto de teste nao encontrado no InfluxDB.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--persistence", action="store_true",
                        help="Reinicia os tres servicos sem remover volumes e confere os mesmos dados.")
    args = parser.parse_args()
    read_env()
    compose("config", "--quiet")
    print("OK .env sem valores vazios ou ilustrativos; Docker Compose valido")
    wait_ready()
    init = container_states().get("minio-init", {})
    check(init.get("State") == "exited" and init.get("ExitCode") == 0,
          "minio-init deve ter terminado com codigo zero.")
    print("OK InfluxDB/MinIO saudaveis; Mosquitto ativo; minio-init concluido")
    check_network_and_ports()
    run_id = uuid.uuid4().hex
    print(f"Execucao de teste: {run_id}")
    mqtt(run_id)
    headers = {"Authorization": "Token " + VALUES["INFLUXDB_ADMIN_TOKEN"]}
    status, body = http("http://127.0.0.1:8086/health")
    check(status == 200 and json.loads(body)["status"] == "pass", "InfluxDB sem saude.")
    _, body = http("http://127.0.0.1:8086/api/v2/buckets?" + urlencode(
        {"org": VALUES["INFLUXDB_ORG"], "name": "sensores"}), headers=headers)
    check(any(bucket["name"] == "sensores" for bucket in json.loads(body)["buckets"]),
          "Bucket sensores ausente na organizacao configurada.")
    print("OK InfluxDB HTTP e bucket sensores autenticado")
    check(http("http://127.0.0.1:9000/minio/health/ready")[0] == 200, "MinIO indisponivel.")
    check(http("http://127.0.0.1:9001")[0] == 200, "Console MinIO indisponivel.")
    check(json.loads(mc("stat", "--json", "local/fotos"))["status"] == "success", "Bucket fotos ausente.")
    check("private" in mc("anonymous", "get", "local/fotos").lower(), "Bucket fotos nao privado.")
    print("OK MinIO API, console e bucket fotos privado")
    timestamp = time.time_ns()
    write_url = "http://127.0.0.1:8086/api/v2/write?" + urlencode(
        {"org": VALUES["INFLUXDB_ORG"], "bucket": "sensores", "precision": "ns"})
    check(http(write_url, "POST", f"infra_validacao,execucao={run_id} valor=1i {timestamp}",
               {**headers, "Content-Type": "text/plain"})[0] == 204, "Falha ao gravar ponto.")
    influx_query(run_id, headers)
    object_path = f"local/fotos/validacao/{run_id}.txt"
    content = "validacao-etapa0b-" + run_id
    mc("pipe", object_path, input_text=content)
    check(mc("cat", object_path) == content, "Objeto diferente do enviado.")
    object_url = f"http://127.0.0.1:9000/fotos/validacao/{run_id}.txt"
    expect_private("http://127.0.0.1:9000/fotos")
    expect_private(object_url)
    expect_private(object_url, "PUT", "nao-autorizado")
    print("OK gravacao/leitura nos dois bancos; listagem, leitura e escrita anonimas negadas (403)")
    for _ in range(2):
        compose("run", "--rm", "--no-deps", "minio-init")
    check(mc("cat", object_path) == content, "Inicializacao alterou o objeto existente.")
    print("OK criacao idempotente do bucket executada duas vezes sem perder o objeto")
    if args.persistence:
        compose("restart", "mosquitto", "influxdb", "minio")
        wait_ready()
        influx_query(run_id, headers)
        check(mc("cat", object_path) == content, "Objeto nao persistiu apos reinicio.")
        expect_private(object_url)
        mqtt(run_id)
        print("OK persistencia do mesmo ponto UTC e do mesmo objeto apos reiniciar os tres servicos")
    else:
        print("NAO EXECUTADO: reinicio/persistencia; use --persistence para validar.")
    mc("rm", object_path)
    instant = datetime.fromtimestamp(timestamp / 1e9, timezone.utc)
    delete_body = {"start": (instant - timedelta(seconds=1)).isoformat(),
                   "stop": (instant + timedelta(seconds=1)).isoformat(),
                   "predicate": f'_measurement="infra_validacao" AND execucao="{run_id}"'}
    http("http://127.0.0.1:8086/api/v2/delete?" + urlencode(
        {"org": VALUES["INFLUXDB_ORG"], "bucket": "sensores"}), "POST", json.dumps(delete_body),
        {**headers, "Content-Type": "application/json"})
    print("OK removidos somente o ponto e o objeto desta execucao")
    print("Testes solicitados concluidos. Verifique tambem os logs locais dos servicos.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit("FALHOU: " + redact(str(error)))
