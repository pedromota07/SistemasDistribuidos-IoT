"""Compartilha a API IoT do Compose por um túnel privado do Microsoft Dev Tunnels."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

RAIZ = Path(__file__).resolve().parents[1]
# ID imutável de pedromota07/SistemasDistribuidos-IoT na API do GitHub.
ID_REPOSITORIO = "1459951269"


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def porta_da_api():
    mapeamento = subprocess.run(
        ["docker", "compose", "--profile", "infra-v2", "port", "auth-api", "8000"],
        cwd=RAIZ, capture_output=True, text=True, timeout=30, check=True,
    ).stdout.strip()
    endereco, _, porta = mapeamento.rpartition(":")
    # O túnel encaminha localhost. Exigir a publicação em loopback evita oferecer
    # uma porta já aberta à rede local ou encaminhar um serviço de outra interface.
    if endereco not in ("127.0.0.1", "[::1]") or not porta.isdigit():
        raise ValueError("O Compose precisa publicar a auth-api em localhost.")
    url = f"http://{mapeamento}"
    local = build_opener(ProxyHandler({}))
    with local.open(f"{url}/health", timeout=5) as resposta:
        saude = json.load(resposta)
    with local.open(f"{url}/openapi.json", timeout=5) as resposta:
        rotas = json.load(resposta)["paths"]
    if saude.get("status") != "ok" or not {"/autenticacao/entrar", "/api/fotografias"} <= rotas.keys():
        raise ValueError("A porta publicada não respondeu como a API IoT.")
    print(f"API IoT verificada em {url}/docs", flush=True)
    return int(porta)


def resposta_cli(cli, *argumentos):
    # No Windows, a CLI pode imprimir uma mensagem de boas-vindas antes do JSON.
    saida = subprocess.check_output([cli, *argumentos, "-j"], timeout=60)
    linhas = saida.decode("utf-8-sig").splitlines()
    for indice, linha in enumerate(linhas):
        if linha.lstrip().startswith("{"):
            return json.loads("\n".join(linhas[indice:]))
    raise ValueError("A CLI devtunnel não retornou a resposta JSON esperada.")


def permitir_repositorio(cli, identificador):
    nome, cluster = identificador.split(".")
    if not all(re.fullmatch(r"[a-z0-9-]+", parte) for parte in (nome, cluster)):
        raise ValueError("Identificador de túnel inesperado.")
    regra = {"type": "Repositories", "provider": "github", "subjects": [ID_REPOSITORIO], "scopes": ["connect"]}
    # O token de gestão só vale para o túnel recém-criado e fica na memória.
    token = resposta_cli(cli, "token", identificador, "--scopes", "manage")["token"]
    url = f"https://{cluster}.rel.tunnels.api.visualstudio.com/tunnels/{nome}?api-version=2023-09-27-preview"
    corpo = {"clusterId": cluster, "tunnelId": nome, "accessControl": {"entries": [regra]}}
    pedido = Request(url, data=json.dumps(corpo).encode(), method="PUT", headers={
        "Authorization": "tunnel " + token, "If-Match": "*", "Content-Type": "application/json",
        "User-Agent": "sd-iot-share/1.0",
    })
    with build_opener(SemRedirecionamento()).open(pedido, timeout=20) as resposta:
        if json.load(resposta)["accessControl"]["entries"] != [regra]:
            raise ValueError("O serviço não confirmou a permissão de conexão do repositório.")


def hospedar(cli, porta):
    identificador = resposta_cli(cli, "create", "--expiration", "1d")["tunnel"]["tunnelId"]
    try:
        permitir_repositorio(cli, identificador)
        subprocess.run([cli, "port", "create", identificador, "-p", str(porta), "--protocol", "http"],
                       check=True, timeout=30)
        print("Mantenha este terminal aberto. Ctrl+C encerra o compartilhamento.", flush=True)
        return subprocess.call([cli, "host", identificador])
    finally:
        # Somente o túnel que esta execução criou.
        subprocess.run([cli, "delete", identificador, "--force"], timeout=30)


def main():
    argumentos = argparse.ArgumentParser(description=__doc__)
    argumentos.add_argument("--verificar", action="store_true", help="Confere a API local e encerra.")
    opcoes = argumentos.parse_args()
    try:
        porta = porta_da_api()
    except (ValueError, KeyError, URLError, OSError, subprocess.SubprocessError) as erro:
        raise SystemExit(f"Confira se o Docker e a auth-api estão ativos. {erro}") from None
    if opcoes.verificar:
        return 0

    cli = shutil.which("devtunnel")
    if not cli:
        raise SystemExit("Instale o devtunnel e faça login. Consulte a seção de acesso da equipe no README.")
    try:
        return hospedar(cli, porta)
    except KeyboardInterrupt:
        return 0
    except (KeyError, ValueError, OSError, subprocess.SubprocessError) as erro:
        raise SystemExit(f"Falha ao compartilhar a API: {erro}") from None


if __name__ == "__main__":
    raise SystemExit(main())
