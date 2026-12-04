"""Diagnostica e configura a leitura do InfluxDB remoto (colaborador B) pela tailnet, sem expor o token.

O token é lido sem eco (getpass) ou da variável TOKEN_INFLUX_LEITURA do processo, nunca de argumentos.
Nada é escrito no InfluxDB remoto: só GET /health e POST /api/v2/query (Flux de leitura).
Nenhuma requisição é feita ao endpoint de escrita.

  python -B scripts/configurar_influx_remoto.py --url https://<host>.<tailnet>.ts.net
  python -B scripts/configurar_influx_remoto.py --url ... --gravar   # grava no .env após validar

Depois de gravar: docker compose --profile infra-v2 up -d --no-deps --wait auth-api
"""
import argparse
import csv
from getpass import getpass
from io import StringIO
import json
import os
from pathlib import Path
import socket
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

RAIZ = Path(__file__).resolve().parents[1]
ARQUIVO_AMBIENTE = RAIZ / ".env"
SENSOR_ESPERADO = "sensor-01"
CONTEXTO_TLS = ssl.create_default_context()   # verificação de certificado sempre ativa


def etapa(nome, ok, detalhe=""):
    print(f"[{'OK' if ok else 'FALHA'}] {nome}{' — ' + detalhe if detalhe else ''}", flush=True)
    return ok


def requisitar(url, token=None, corpo=None, tipo="application/json", aceitar="application/json", metodo=None):
    cabecalhos = {"Accept": aceitar, "Accept-Encoding": "identity"}
    if token:
        cabecalhos["Authorization"] = "Token " + token
    if corpo is not None:
        cabecalhos["Content-Type"] = tipo
    requisicao = Request(url, data=corpo, headers=cabecalhos, method=metodo)
    with urlopen(requisicao, timeout=15, context=CONTEXTO_TLS) as resposta:
        return resposta.status, resposta.read().decode("utf-8")


def consultar(base, org, token, flux):
    corpo = json.dumps({"query": flux, "type": "flux",
                        "dialect": {"header": True, "annotations": [], "dateTimeFormat": "RFC3339Nano"}}).encode()
    # /api/v2/query só lê; o token nunca aparece em saída ou exceção.
    _, texto = requisitar(f"{base}/api/v2/query?{urlencode({'org': org})}", token, corpo, aceitar="application/csv")
    linhas = []
    for linha in csv.DictReader(StringIO(texto)):
        # Cada tabela Flux repete o cabeçalho após uma linha vazia; essas linhas não são dados.
        if linha and any(linha.values()) and linha.get("_value") != "_value" and linha.get("result") != "result":
            linhas.append(linha)
    return linhas


def diagnosticar(base, org, bucket, medicao, token):
    host = urlsplit(base).hostname
    try:
        enderecos = sorted({a[4][0] for a in socket.getaddrinfo(host, 443)})
        etapa("DNS", True, ", ".join(enderecos))
    except OSError as erro:
        return etapa("DNS", False, f"nome não resolvido ({erro.__class__.__name__}); confira o Tailscale/MagicDNS")
    try:
        socket.create_connection((host, 443), timeout=5).close()
        etapa("Rota TCP 443", True)
    except OSError as erro:
        return etapa("Rota TCP 443", False, f"{erro.__class__.__name__}; host fora da tailnet ou desligado")
    try:
        _, texto = requisitar(base + "/health")
        saude = json.loads(texto)
        etapa("TLS + /health", saude.get("status") == "pass", f"{saude.get('status')} · InfluxDB {saude.get('version')}")
    except ssl.SSLError as erro:
        return etapa("TLS", False, f"certificado não validado: {erro.reason}")
    except (HTTPError, URLError) as erro:
        return etapa("/health", False, str(getattr(erro, "code", erro)))

    try:
        medicoes = [l["_value"] for l in consultar(base, org, token,
                    f'import "influxdata/influxdb/schema"\nschema.measurements(bucket: {json.dumps(bucket)})')]
        etapa("Autorização de leitura", True, f"measurements no bucket: {medicoes}")
    except HTTPError as erro:
        return etapa("Autorização de leitura", False, f"HTTP {erro.code} (token inválido, sem leitura ou org/bucket errados)")
    if medicao not in medicoes:
        return etapa("Measurement", False, f"'{medicao}' não existe no bucket")

    grupos = consultar(base, org, token, (
        f'from(bucket: {json.dumps(bucket)}) |> range(start: -7d)'
        f' |> filter(fn: (r) => r._measurement == {json.dumps(medicao)})'
        ' |> group(columns: ["_field", "tipo", "sensor_id", "unidade"]) |> last()'))
    contagens = {(l.get("_field"), l.get("tipo"), l.get("sensor_id"), l.get("unidade")): l.get("_value") for l in consultar(
        base, org, token, (
            f'from(bucket: {json.dumps(bucket)}) |> range(start: -7d)'
            f' |> filter(fn: (r) => r._measurement == {json.dumps(medicao)})'
            ' |> group(columns: ["_field", "tipo", "sensor_id", "unidade"]) |> count()'))}
    etapa("Esquema (últimos 7 dias)", bool(grupos), f"{len(grupos)} série(s)")
    for linha in grupos:
        chave = (linha.get("_field"), linha.get("tipo"), linha.get("sensor_id"), linha.get("unidade"))
        print(f"    _field={chave[0]} tipo={chave[1]} sensor_id={chave[2]} unidade={chave[3]}"
              f" · pontos={contagens.get(chave)} · última={linha.get('_time')} valor={linha.get('_value')}")

    # Exigências do contrato com B, conferidas só por leitura.
    series = [(l.get("_field"), l.get("tipo"), l.get("sensor_id")) for l in grupos]
    if not etapa("Campo valor + tipo=temperatura", any(c == "valor" and t == "temperatura" for c, t, _ in series)):
        return False
    if not etapa(f"Sensor {SENSOR_ESPERADO}", any(sensor == SENSOR_ESPERADO for _, _, sensor in series)):
        return False
    # Nenhuma requisição ao endpoint de escrita: a ausência de escrita é declarada por B (token só leitura).
    print("    Permissão de escrita: não sondada (nenhuma requisição a /api/v2/write); token declarado só leitura por B.")
    return True


def gravar_ambiente(valores):
    texto = ARQUIVO_AMBIENTE.read_text(encoding="utf-8") if ARQUIVO_AMBIENTE.exists() else ""
    quebra = "\r\n" if "\r\n" in texto else "\n"
    linhas = texto.splitlines()
    pendentes = dict(valores)
    for indice, linha in enumerate(linhas):
        chave = linha.split("=", 1)[0].strip()
        if chave in pendentes:
            linhas[indice] = f"{chave}={pendentes.pop(chave)}"
    if pendentes:
        linhas += ["", "# Leitura do InfluxDB remoto (colaborador B) pela tailnet; token somente leitura."]
        linhas += [f"{chave}={valor}" for chave, valor in pendentes.items()]
    ARQUIVO_AMBIENTE.write_text(quebra.join(linhas) + quebra, encoding="utf-8")


def main():
    opcoes = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    opcoes.add_argument("--url", required=True, help="Base HTTPS do InfluxDB remoto, sem caminho")
    opcoes.add_argument("--organizacao", default="sistemas_distribuidos")
    opcoes.add_argument("--bucket", default="sensores")
    opcoes.add_argument("--medicao", default="leitura_sensor")
    opcoes.add_argument("--gravar", action="store_true", help="Grava a configuração no .env se tudo passar")
    argumentos = opcoes.parse_args()
    base = argumentos.url.rstrip("/")
    destino = urlsplit(base)
    if destino.scheme != "https" or destino.path not in ("", "/") or destino.username or destino.query:
        raise SystemExit("Use apenas https://host (sem caminho, credenciais ou parâmetros).")
    token = os.environ.get("TOKEN_INFLUX_LEITURA") or getpass("Token de leitura (não será exibido): ")
    if not token.strip():
        raise SystemExit("Token vazio.")
    if not diagnosticar(base, argumentos.organizacao, argumentos.bucket, argumentos.medicao, token.strip()):
        raise SystemExit("Diagnóstico com falha; .env não alterado.")
    if argumentos.gravar:
        gravar_ambiente({
            "URL_INFLUX_LEITURA": base, "ORGANIZACAO_INFLUX_LEITURA": argumentos.organizacao,
            "BUCKET_INFLUX_LEITURA": argumentos.bucket, "MEDICAO_INFLUX_LEITURA": argumentos.medicao,
            "TOKEN_INFLUX_LEITURA": token.strip(), "ORIGEM_INFLUX_LEITURA": "remota",
            "ESQUEMA_INFLUX_LEITURA": "leitura_sensor",
        })
        print("Configuração gravada no .env (token não exibido). Recrie só a API:\n"
              "  docker compose --profile infra-v2 up -d --no-deps --wait auth-api")
    return 0


if __name__ == "__main__":
    sys.exit(main())
