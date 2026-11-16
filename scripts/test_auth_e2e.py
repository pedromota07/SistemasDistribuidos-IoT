"""Verifica OAuth2/JWT na API local sem exibir credenciais ou tokens."""

import base64
import json
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "http://127.0.0.1:8000"


def carregar_env():
    valores = {}
    for linha in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if not linha.strip() or linha.lstrip().startswith("#"):
            continue
        chave, valor = linha.split("=", 1)
        valores[chave] = valor
    for chave in ("AUTH_CLIENT_ID", "AUTH_CLIENT_SECRET", "AUTH_JWT_SECRET"):
        assert len(valores.get(chave, "")) >= (128 if chave == "AUTH_JWT_SECRET" else 15)
    return valores


def requisitar(caminho, metodo="GET", dados=None, cabecalhos=None):
    corpo = urlencode(dados).encode("utf-8") if dados is not None else None
    headers = dict(cabecalhos or {})
    if corpo is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = Request(BASE_URL + caminho, data=corpo, headers=headers, method=metodo)
    try:
        with urlopen(req, timeout=10) as resposta:
            return resposta.status, dict(resposta.headers), json.loads(resposta.read().decode())
    except HTTPError as erro:
        return erro.code, dict(erro.headers), json.loads(erro.read().decode())


def autorizar(cliente, segredo):
    base64_str = base64.b64encode(f"{cliente}:{segredo}".encode()).decode()
    return {"Authorization": "Basic " + base64_str}


def exigir(condicao, descricao):
    if not condicao:
        raise AssertionError(descricao)


def aguardar_saude(segundos=45):
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        try:
            codigo, _, json_resp = requisitar("/health")
            if codigo == 200 and json_resp.get("status") == "ok":
                return
        except (URLError, TimeoutError, OSError):
            pass
        time.sleep(1)
    raise AssertionError("API nao ficou saudavel.")


def main():
    env = carregar_env()
    aguardar_saude()
    print("OK endpoint de saude publico.")
    status, _, _ = requisitar("/api/protegido")
    exigir(status == 401, "Recurso protegido sem token deveria responder 401.")
    print("OK requisição sem token recusada.")

    correto = autorizar(env["AUTH_CLIENT_ID"], env["AUTH_CLIENT_SECRET"])
    falso = autorizar(env["AUTH_CLIENT_ID"], "senha-errada")
    status, _, _ = requisitar("/oauth/token", "POST", {"grant_type": "client_credentials"}, falso)
    exigir(status == 401, "Senha incorreta nao foi rejeitada.")
    status, _, _ = requisitar("/oauth/token", "POST", {"grant_type": "client_credentials"}, autorizar("outro-cliente", env["AUTH_CLIENT_SECRET"]))
    exigir(status == 401, "Identidade de cliente incorreta nao foi rejeitada.")
    print("OK credenciais incorretas recusadas.")

    status, _, _ = requisitar("/oauth/token", "POST", {"grant_type": "password"}, correto)
    exigir(status == 400, "Grant incorreto foi aceito.")
    status, _, _ = requisitar("/oauth/token", "POST", {"grant_type": "client_credentials", "scope": "sensores:administrar"}, correto)
    exigir(status == 400, "Escopo nao autorizado foi concedido.")
    print("OK grant e escopo indevidos recusados.")

    status, cabecalhos, resposta = requisitar(
        "/oauth/token", "POST",
        {"grant_type": "client_credentials", "scope": "sensores:ler"}, correto,
    )
    exigir(status == 200, "Emissão de token falhou.")
    token = resposta["access_token"]
    exigir(resposta["token_type"].lower() == "bearer" and resposta["expires_in"] == 900,
           "Formato do token incorreto.")
    exigir("no-store" in {k.lower(): v for k, v in cabecalhos.items()}.get("cache-control", "").lower(),
           "Resposta de token pode ser armazenada em cache.")
    exigir(len(token.split(".")) == 3, "Token nao parece JWT.")
    print("OK JWT emitido com TTL curto e sem cache.")

    bearer = {"Authorization": "Bearer " + token}
    status, _, json_resp = requisitar("/api/protegido", cabecalhos=bearer)
    exigir(status == 200 and json_resp["cliente_id"] == env["AUTH_CLIENT_ID"],
           "JWT valido nao autorizou recurso.")
    status, _, _ = requisitar("/api/administracao", cabecalhos=bearer)
    exigir(status == 403, "Escopo insuficiente deveria retornar 403.")
    print("OK acesso permitido no recurso de leitura e proibido no administrativo.")

    pedacos = token.split(".")
    falsificado = pedacos[0] + "." + pedacos[1][::-1] + "." + pedacos[2]
    status, _, _ = requisitar("/api/protegido", cabecalhos={"Authorization": "Bearer " + falsificado})
    exigir(status == 401, "JWT alterado nao foi recusado.")
    status, _, _ = requisitar("/api/protegido", cabecalhos={"Authorization": "Token " + token})
    exigir(status == 401, "Esquema de autenticação diferente de Bearer foi aceito.")
    print("OK token adulterado e esquema indevido recusados.")

    codigo, _, openapi = requisitar("/openapi.json")
    esquemas = openapi.get("components", {}).get("securitySchemes", {})
    oauth = [e for e in esquemas.values() if e.get("type") == "oauth2"]
    exigir(codigo == 200 and any("clientCredentials" in e.get("flows", {}) for e in oauth),
           "OpenAPI nao declara OAuth2 client_credentials.")
    print("OK documentacao OpenAPI descreve o fluxo OAuth2.")

    reinicio = subprocess.run(
        ["docker", "compose", "restart", "auth-api"], cwd=ROOT,
        capture_output=True, text=True, timeout=60,
    )
    exigir(reinicio.returncode == 0, "Falha ao reiniciar container de autenticacao.")
    aguardar_saude()
    status, _, _ = requisitar("/api/protegido", cabecalhos=bearer)
    exigir(status == 200, "JWT perdeu validade apos reinicio com mesma chave.")
    print("OK JWT permanece valido apos reiniciar o container.")
    print("Etapa 3: autenticacao e autorizacao local aprovadas.")


if __name__ == "__main__":
    main()
