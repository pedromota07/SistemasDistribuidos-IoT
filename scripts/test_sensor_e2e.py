"""Consulta somente leitura do fluxo direto; não publica, apaga nem reinicia serviços."""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import time
from uuid import UUID
from urllib.parse import urlencode

from configurar_escrita_sensores import api
from configurar_influx_remoto import consultar
from inicializar_ambiente_local import parse_env

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sensor-id", default="sensor-01")
    parser.add_argument("--espera", type=int, default=25)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.sensor_id) or not 1 <= args.espera <= 300:
        raise SystemExit("Parâmetros inválidos.")
    env = parse_env((ROOT / ".env").read_text(encoding="utf8"))
    org, admin = env["INFLUXDB_ORG"], env["INFLUXDB_ADMIN_TOKEN"]
    buckets = api("/api/v2/buckets?" + urlencode({"org": org, "name": "sensores"}), admin)["buckets"]
    assert len(buckets) == 1
    bucket = buckets[0]
    auths = api("/api/v2/authorizations?" + urlencode({"orgID": bucket["orgID"]}), admin)["authorizations"]
    tokens = []
    for auth in auths:
        ps = auth.get("permissions", [])
        if (auth.get("status") == "active" and len(ps) == 1 and ps[0].get("action") == "read"
                and ps[0].get("resource", {}).get("type") == "buckets"
                and ps[0]["resource"].get("id") == bucket["id"] and auth.get("token")):
            tokens.append(auth["token"])
    if not tokens:
        raise SystemExit("Não existe token somente leitura confirmado para sensores.")
    inicio = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    query = ('from(bucket:"sensores") |> range(start: time(v: ' + json.dumps(inicio) + '))'
             ' |> filter(fn:(r)=> r._measurement=="leitura_sensor" and r.origem=="simulada"'
             ' and r.sensor_id==' + json.dumps(args.sensor_id) + ' and (r._field=="valor" or r._field=="event_id"))'
             ' |> pivot(rowKey:["_time"],columnKey:["_field"],valueColumn:"_value")'
             ' |> group(columns:[]) |> sort(columns:["_time"])')
    unidades = {"temperatura": "C", "umidade": "%", "pressao": "Pa"}
    limite = time.monotonic() + args.espera
    while time.monotonic() < limite:
        linhas = consultar("http://127.0.0.1:8086", org, tokens[0], query)
        ciclos = {}
        for linha in linhas:
            if linha.get("tipo") not in unidades or not linha.get("valor") or not linha.get("event_id"):
                continue
            ciclos.setdefault(linha["_time"], []).append(linha)
        completos = [ls for ls in ciclos.values() if len(ls) == 3 and {x["tipo"] for x in ls} == set(unidades)]
        if len(completos) >= 2:
            ids = set()
            for ls in completos:
                for linha in ls:
                    assert linha["unidade"] == unidades[linha["tipo"]]
                    assert math.isfinite(float(linha["valor"]))
                    ident = str(UUID(linha["event_id"]))
                    assert ident not in ids
                    ids.add(ident)
            print(f"OK {len(completos)} ciclos completos, {len(ids)} UUIDs distintos, unidades e horário preservados.")
            print("Consulta com token somente leitura; nenhum dado alterado.")
            return
        time.sleep(1)
    raise SystemExit("Não foram observados dois ciclos completos; verifique o simulador e o intervalo.")


if __name__ == "__main__":
    main()
