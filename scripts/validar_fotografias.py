"""Executa a integração de fotografias e, opcionalmente, confere persistência após reinício.

Sem exclusões: banco de prova, linhas e objetos (prefixo testes/<uuid>/) são mantidos.
`--reinicio` executa `docker compose restart` somente em metadata-db e seaweedfs
(perfil infra-v2, volumes preservados) e depois confere linha e objeto.
"""
import argparse
import json
from pathlib import Path
import subprocess
import time
import uuid

RAIZ = Path(__file__).resolve().parents[1]


def docker(*argumentos, tempo=300):
    return subprocess.run(["docker", *argumentos], cwd=RAIZ, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=tempo)


def recursos():
    saida = docker("compose", "--profile", "infra-v2", "ps", "-q", "metadata-db", "seaweedfs")
    identificadores = saida.stdout.split()
    if saida.returncode or len(identificadores) != 2:
        raise ValueError("metadata-db e seaweedfs precisam estar ativos.")
    resumo = {}
    for recurso in json.loads(docker("inspect", *identificadores).stdout):
        rotulos = recurso["Config"]["Labels"]
        if rotulos.get("br.edu.sd.environment") != "etapa02-isolated-development":
            raise ValueError("Recurso não identificado como desenvolvimento isolado.")
        resumo[rotulos["com.docker.compose.service"]] = {
            "saudavel": recurso["State"].get("Health", {}).get("Status") == "healthy",
            "volumes": sorted(m["Name"] for m in recurso["Mounts"] if m["Type"] == "volume"),
        }
    return resumo


def aguardar_saude(limite=180):
    inicio = time.monotonic()
    while time.monotonic() - inicio < limite:
        if all(r["saudavel"] for r in recursos().values()):
            return True
        time.sleep(3)
    return False


def executar(*comando):
    nome = "validacao-fotografias-" + uuid.uuid4().hex
    resultado = docker("compose", "--profile", "tools", "run", "--rm", "--no-deps", "--name", nome,
                       "validacao-fotografias", *comando)
    for linha in resultado.stderr.splitlines():
        if linha.startswith(("test_", "Ran ", "OK", "FAILED")) or " ... " in linha:
            print(linha)
    linhas = [linha for linha in resultado.stdout.splitlines() if linha.startswith("{")]
    return resultado.returncode, (json.loads(linhas[-1]) if linhas else {})


def main():
    argumentos = argparse.ArgumentParser(description=__doc__)
    argumentos.add_argument("--reinicio", action="store_true")
    opcoes = argumentos.parse_args()
    antes = recursos()
    codigo, resumo = executar()
    resumo.update(codigo_saida=codigo)
    if opcoes.reinicio and codigo == 0 and resumo.get("foto_persistencia"):
        reinicio = docker("compose", "--profile", "infra-v2", "restart", "metadata-db", "seaweedfs")
        resumo["reinicio_executado"] = reinicio.returncode == 0
        resumo["saude_apos_reinicio"] = aguardar_saude()
        codigo_verificacao, verificacao = executar("python", "-B", "infra/validation/test_integracao_fotografias.py",
                                                    "verificar", resumo["banco_teste"], resumo["foto_persistencia"],
                                                    resumo["sha256_persistencia"])
        resumo.update(verificacao)
        codigo = codigo or codigo_verificacao
    depois = recursos()
    resumo["volumes_preservados"] = {k: v["volumes"] for k, v in antes.items()} == {k: v["volumes"] for k, v in depois.items()}
    pasta = RAIZ / ".local"
    pasta.mkdir(exist_ok=True)
    caminho = pasta / ("validacao-fotografias-" + uuid.uuid4().hex + ".json")
    caminho.write_text(json.dumps(resumo, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(resumo))
    print("Evidência sem segredos: " + str(caminho.relative_to(RAIZ)))
    if codigo or not resumo.get("sucesso") or not resumo["volumes_preservados"]:
        raise SystemExit("Integração de fotografias não aprovada; dados de teste mantidos para diagnóstico.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.TimeoutExpired) as erro:
        raise SystemExit("Validação bloqueada: " + type(erro).__name__) from None
