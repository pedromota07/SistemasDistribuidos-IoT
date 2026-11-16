"""Valida o fluxo MQTT -> InfluxDB, duplicatas e recuperação de indisponibilidade."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import subprocess
import time
from urllib.parse import urlencode
import uuid

import test_infra as infra


def compose(*args, timeout=100):
    retorno = subprocess.run(
        ["docker", "compose", *args],
        cwd=infra.ROOT, capture_output=True, text=True, timeout=timeout,
    )
    if retorno.returncode:
        raise RuntimeError(f"Comando Docker falhou ({args[0]}), código {retorno.returncode}.")
    return retorno.stdout


def publicar(topico, payload):
    compose(
        "exec", "-T", "mosquitto", "mosquitto_pub",
        "-h", "localhost", "-q", "1", "-t", topico, "-m", payload,
    )


def consultar(sensor_id, field):
    consulta = (
        'from(bucket: "sensores") |> range(start: -1h) '
        '|> filter(fn: (r) => r._measurement == "leitura_sensor" '
        f'and r.sensor_id == "{sensor_id}" and r._field == "{field}")'
    )
    url = "http://127.0.0.1:8086/api/v2/query?" + urlencode(
        {"org": infra.VALUES["INFLUXDB_ORG"]}
    )
    cabecalhos = {
        "Authorization": "Token " + infra.VALUES["INFLUXDB_ADMIN_TOKEN"],
        "Content-Type": "application/json",
        "Accept": "application/csv",
    }
    _, csv_data = infra.http(url, "POST", json.dumps({"query": consulta, "type": "flux"}), cabecalhos)
    linhas = [linha for linha in csv_data.splitlines() if linha and not linha.startswith("#")]
    return list(csv.DictReader(io.StringIO("\n".join(linhas)))) if linhas else []


def aguardar(sensor_id, quantidade, timeout=35):
    limite = time.monotonic() + timeout
    ultimo = []
    while time.monotonic() < limite:
        ultimo = consultar(sensor_id, "valor")
        if len(ultimo) == quantidade:
            return ultimo
        time.sleep(1)
    raise AssertionError(
        f"Esperados {quantidade} pontos no InfluxDB, recebidos {len(ultimo)}."
    )


def evento(sensor_id, identificador, horario, valor):
    return json.dumps(
        {
            "event_id": identificador,
            "sensor_id": sensor_id,
            "timestamp": horario.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "tipo": "temperatura",
            "valor": valor,
            "unidade": "C",
        }, separators=(",", ":"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--outage", action="store_true",
        help="Interrompe temporariamente o InfluxDB e verifica a recuperação da escrita.",
    )
    args = parser.parse_args()
    infra.read_env()
    compose("config", "--quiet")
    sensor_id = "teste-ingestao-" + uuid.uuid4().hex[:12]
    topico = f"sensores/{sensor_id}/leituras"
    origem = datetime.now(timezone.utc) - timedelta(seconds=20)
    influx_parado = False
    try:
        primeiro_id = str(uuid.uuid4())
        publicar(topico, evento(sensor_id, primeiro_id, origem, 37.25))
        pontos = aguardar(sensor_id, 1)
        assert float(pontos[0]["_value"]) == 37.25
        assert pontos[0]["_time"].startswith(origem.strftime("%Y-%m-%dT%H:%M:%S"))
        ids = consultar(sensor_id, "event_id")
        assert len(ids) == 1 and ids[0]["_value"] == primeiro_id
        print("OK leitura MQTT persistida com o timestamp original e UUID rastreavel.")

        publicar(topico, evento(sensor_id, primeiro_id, origem, 37.25))
        time.sleep(3)
        assert len(consultar(sensor_id, "valor")) == 1, "Evento repetido criou ponto adicional."
        print("OK republicacao do mesmo evento nao duplicou a serie temporal.")

        publicar(topico, "nao-e-json")
        segundo_id = str(uuid.uuid4())
        publicar(topico, evento(sensor_id, segundo_id, origem + timedelta(seconds=1), 38.5))
        pontos = aguardar(sensor_id, 2)
        assert sorted(float(p["_value"]) for p in pontos) == [37.25, 38.5]
        print("OK mensagem malformada isolada sem impedir a proxima leitura valida.")

        if args.outage:
            compose("stop", "influxdb")
            influx_parado = True
            terceiro_id = str(uuid.uuid4())
            publicar(topico, evento(sensor_id, terceiro_id, origem + timedelta(seconds=2), 39.75))
            time.sleep(7)
            compose("start", "influxdb")
            influx_parado = False
            deadline = time.monotonic() + 100
            while time.monotonic() < deadline:
                try:
                    pontos = aguardar(sensor_id, 3, timeout=5)
                    break
                except (AssertionError, OSError):
                    time.sleep(2)
            else:
                raise AssertionError("Mensagem pendente nao foi persistida apos retorno do banco.")
            assert 39.75 in [float(p["_value"]) for p in pontos]
            print("OK leitura pendente gravada depois da recuperacao do InfluxDB.")
        print("Etapa 2: testes de integracao aprovados.")
    finally:
        if influx_parado:
            compose("start", "influxdb")
        # Nunca apaga registros de outros sensores: cada execução possui sensor_id exclusivo.
        cabecalhos = {
            "Authorization": "Token " + infra.VALUES["INFLUXDB_ADMIN_TOKEN"],
            "Content-Type": "application/json",
        }
        delete_body = json.dumps({
            "start": (origem - timedelta(seconds=1)).isoformat(),
            "stop": (origem + timedelta(seconds=5)).isoformat(),
            "predicate": f'_measurement="leitura_sensor" AND sensor_id="{sensor_id}"',
        })
        url = "http://127.0.0.1:8086/api/v2/delete?" + urlencode({
            "org": infra.VALUES["INFLUXDB_ORG"], "bucket": "sensores",
        })
        try:
            infra.http(url, "POST", delete_body, cabecalhos)
            print("OK registros exclusivos da execução de teste removidos.")
        except Exception as exc:
            print(f"AVISO limpeza pendente para {sensor_id}: {type(exc).__name__}.")


if __name__ == "__main__":
    main()
