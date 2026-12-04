"""Cria uma autorização local restrita à escrita de sensores. Não altera dados."""
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler

from inicializar_ambiente_local import parse_env

ROOT = Path(__file__).resolve().parents[1]
KEY = "INFLUXDB_SENSOR_WRITE_TOKEN"
BASE = "http://127.0.0.1:8086"
DESCRICAO = "sd-simulador-escrita-sensores"


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api(path, token, payload=None):
    req = Request(BASE + path, headers={"Authorization": "Token " + token,
                  "Accept": "application/json", "Content-Type": "application/json"},
                  data=json.dumps(payload).encode() if payload is not None else None)
    with build_opener(SemRedirecionamento()).open(req, timeout=15) as resposta:
        return json.load(resposta)


def escopo_exato(auth, bucket_id):
    permissoes = auth.get("permissions", [])
    return (auth.get("status") == "active" and len(permissoes) == 1
            and permissoes[0].get("action") == "write"
            and permissoes[0].get("resource", {}).get("type") == "buckets"
            and permissoes[0]["resource"].get("id") == bucket_id)


def configurar():
    f = ROOT / ".env"
    original = f.read_text(encoding="utf8")
    env = parse_env(original)
    admin, org = env["INFLUXDB_ADMIN_TOKEN"], env["INFLUXDB_ORG"]
    buckets = api("/api/v2/buckets?" + urlencode({"org": org, "name": "sensores"}), admin)["buckets"]
    if len(buckets) != 1 or buckets[0]["name"] != "sensores":
        raise ValueError("Bucket sensores não identificado de forma única.")
    b = buckets[0]
    auths = api("/api/v2/authorizations?" + urlencode({"orgID": b["orgID"]}), admin)["authorizations"]
    existente = env.get(KEY, "")
    if existente:
        if not any(a.get("token") == existente and escopo_exato(a, b["id"]) for a in auths):
            raise ValueError("Credencial existente sem escopo confirmado; configuração preservada.")
        print("Token de escrita existente: escopo confirmado.")
        return
    candidatos = [a for a in auths if a.get("description") == DESCRICAO
                  and escopo_exato(a, b["id"]) and a.get("token")]
    if len(candidatos) > 1:
        raise ValueError("Mais de uma autorização correspondente; revisar localmente.")
    a = candidatos[0] if candidatos else api("/api/v2/authorizations", admin, {
        "orgID": b["orgID"], "description": DESCRICAO, "permissions": [
            {"action": "write", "resource": {"type": "buckets", "id": b["id"], "orgID": b["orgID"]}}]})
    if not escopo_exato(a, b["id"]) or not a.get("token"):
        raise ValueError("Autorização sem escopo confirmado.")
    if f.read_text(encoding="utf8") != original:
        raise ValueError("Arquivo .env alterado durante a operação.")
    linhas = [linha for linha in original.splitlines() if not linha.startswith(KEY + "=")]
    f.write_text("\n".join(linhas + [KEY + "=" + a["token"]]) + "\n", encoding="utf8")
    print("Token local confirmado: somente escrita no bucket sensores. Nenhum valor exibido.")


if __name__ == "__main__":
    try:
        configurar()
    except (ValueError, KeyError, OSError, HTTPError, URLError):
        raise SystemExit("Não foi possível confirmar a credencial restrita. Confira o InfluxDB local e o .env.") from None
