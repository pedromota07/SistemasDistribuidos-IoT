"""Grava, sem eco, as credenciais do bucket de METADADOS fotográficos (Etapa 3) como secrets do Docker.

- Escrita (`.secrets/influx-metadados-escrita`): usada só pelo sincronizador para gravar.
- Leitura (`.secrets/influx-metadados-leitura`): confirmação pós-escrita (sincronizador) e auditoria (API).
  Se ainda não foi fornecida, deixe em branco: o arquivo fica vazio e nenhuma tarefa é dada como concluída.

Os tokens são lidos com getpass (nunca de argumentos), nunca impressos, e os arquivos ficam restritos
ao usuário atual. Nada é gravado no InfluxDB: as verificações são apenas consultas (POST /api/v2/query),
inclusive a de que nenhuma das credenciais consegue ler o bucket de sensores.

  python -B scripts/configurar_credenciais_metadados.py
  python -B scripts/configurar_credenciais_metadados.py --somente-leitura   # mantém a de escrita já gravada
"""
import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

RAIZ = Path(__file__).resolve().parents[1]
SEGREDOS = RAIZ / ".secrets"
ARQUIVO_AMBIENTE = RAIZ / ".env"
ARQUIVOS = {"escrita": SEGREDOS / "influx-metadados-escrita", "leitura": SEGREDOS / "influx-metadados-leitura"}
PADRAO_TOKEN = re.compile(r"[A-Za-z0-9_\-=]{16,1024}")
CONTEXTO_TLS = ssl.create_default_context()   # verificação de certificado sempre ativa


def ler_ambiente():
    valores = {}
    if ARQUIVO_AMBIENTE.is_file():
        for linha in ARQUIVO_AMBIENTE.read_text(encoding="utf-8").splitlines():
            if "=" in linha and not linha.lstrip().startswith("#"):
                chave, valor = linha.split("=", 1)
                valores[chave.strip()] = valor.strip()
    return valores


def consultar(url, organizacao, token, bucket):
    """Consulta mínima (nenhuma escrita). Devolve o código HTTP ou 'rede'."""
    corpo = json.dumps({"query": f'from(bucket: {json.dumps(bucket)}) |> range(start: -1m) |> limit(n: 1)',
                        "type": "flux"}).encode()
    requisicao = Request(f"{url.rstrip('/')}/api/v2/query?{urlencode({'org': organizacao})}", data=corpo, method="POST",
                         headers={"Authorization": "Token " + token, "Content-Type": "application/json",
                                  "Accept": "application/csv"})
    try:
        with urlopen(requisicao, timeout=10, context=CONTEXTO_TLS) as resposta:
            return resposta.status
    except HTTPError as erro:
        erro.close()
        return erro.code
    except (URLError, OSError):
        return "rede"


def restringir(arquivo):
    """Somente o usuário atual lê o arquivo (Windows: ACL; demais: 0600)."""
    if os.name == "nt":
        usuario = os.environ.get("USERNAME", "")
        subprocess.run(["icacls", str(arquivo), "/inheritance:r", "/grant:r", f"{usuario}:(R,W)"],
                       check=True, capture_output=True)
    else:
        os.chmod(arquivo, 0o600)


def gravar(arquivo, conteudo):
    SEGREDOS.mkdir(exist_ok=True)
    arquivo.write_text(conteudo, encoding="utf-8")
    restringir(arquivo)


def pedir(nome, opcional):
    dica = " (Enter para deixar sem configurar)" if opcional else ""
    token = getpass(f"Token de {nome} do bucket de metadados{dica}: ").strip()
    if not token and opcional:
        return ""
    if not PADRAO_TOKEN.fullmatch(token):
        raise SystemExit(f"Token de {nome} em formato inesperado; nada foi gravado.")
    return token


def main():
    opcoes = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    opcoes.add_argument("--somente-leitura", action="store_true", help="Mantém a credencial de escrita já gravada.")
    argumentos = opcoes.parse_args()
    ambiente = ler_ambiente()
    url = ambiente.get("URL_INFLUX_METADADOS", "")
    organizacao = ambiente.get("ORGANIZACAO_INFLUX_METADADOS", "")
    bucket = ambiente.get("BUCKET_INFLUX_METADADOS", "")
    if not (url and organizacao and bucket) or urlsplit(url).scheme != "https":
        raise SystemExit("Defina URL_INFLUX_METADADOS (https), ORGANIZACAO_INFLUX_METADADOS e BUCKET_INFLUX_METADADOS no .env.")
    if bucket == ambiente.get("BUCKET_INFLUX_LEITURA"):
        raise SystemExit("O bucket de metadados não pode ser o de sensores.")
    sensores = ambiente.get("TOKEN_INFLUX_LEITURA", "")

    if argumentos.somente_leitura:
        if not ARQUIVOS["escrita"].is_file():
            raise SystemExit("Credencial de escrita ainda não gravada; execute sem --somente-leitura.")
        escrita = ARQUIVOS["escrita"].read_text(encoding="utf-8").strip()
        if not escrita:
            raise SystemExit("Credencial de escrita ainda não gravada; execute sem --somente-leitura.")
    else:
        escrita = pedir("ESCRITA", opcional=False)
    leitura = pedir("LEITURA", opcional=True)
    if escrita in (sensores, leitura) or (leitura and leitura == sensores):
        raise SystemExit("Credenciais reutilizadas (escrita, leitura e sensores devem ser distintas); nada foi gravado.")

    # Verificações somente por consulta. O token de escrita não deve ler nada (403/404 esperado).
    problemas = []
    if consultar(url, organizacao, escrita, ambiente.get("BUCKET_INFLUX_LEITURA", "sensores")) == 200:
        problemas.append("a credencial de ESCRITA consegue ler o bucket de sensores (escopo maior que o necessário)")
    if leitura:
        estado = consultar(url, organizacao, leitura, bucket)
        if estado != 200:
            raise SystemExit(f"A credencial de LEITURA não leu o bucket de metadados (resultado: {estado}); nada foi gravado.")
        if consultar(url, organizacao, leitura, ambiente.get("BUCKET_INFLUX_LEITURA", "sensores")) == 200:
            problemas.append("a credencial de LEITURA também lê o bucket de sensores (escopo maior que o necessário)")
    if problemas:
        raise SystemExit("Escopo inadequado: " + "; ".join(problemas) + ". Peça ao responsável pelo InfluxDB "
                         "um token restrito a " + bucket + ". Nada foi gravado.")

    if not argumentos.somente_leitura:
        gravar(ARQUIVOS["escrita"], escrita)
    gravar(ARQUIVOS["leitura"], leitura)
    print("Credencial de escrita: " + ("mantida." if argumentos.somente_leitura else "gravada (valor não exibido)."))
    print("Credencial de leitura: " + ("verificada e gravada (valor não exibido)." if leitura
                                       else "não fornecida; tarefas não serão concluídas até configurá-la."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
