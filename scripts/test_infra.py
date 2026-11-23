"""Diagnostico SOMENTE LEITURA de Mosquitto, InfluxDB local e SeaweedFS.

Nao cria buckets, escreve dados, reinicia servicos ou mexe em volumes.
Para testar a camera, use test_camera_e2e.py em projeto Compose descartavel.
"""
import argparse
import json
from pathlib import Path
import subprocess
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]


def executar(*args, timeout=25):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"Comando falhou ({args[0]}), status {p.returncode}.")
    return p.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", help="Nome do projeto Compose que ja esta em execucao")
    args = parser.parse_args()
    base = ["docker", "compose"]
    if args.project:
        base += ["-p", args.project]
    base += ["--profile", "infra-v2"]
    executar(*base, "config", "--quiet")
    resposta = executar(*base, "ps", "--all", "--format", "json")
    itens = json.loads(resposta) if resposta.startswith("[") else [
        json.loads(linha) for linha in resposta.splitlines() if linha.strip()
    ]
    servicos = {item["Service"]: item for item in itens}
    for nome in ("mosquitto", "influxdb", "seaweedfs"):
        if nome not in servicos:
            print(f"{nome}: nao iniciado (nenhuma alteracao realizada)")
            continue
        item = servicos[nome]
        print(f"{nome}: {item.get('State','desconhecido')}; health={item.get('Health','indefinido')}")
    print("Diagnostico somente leitura. Nenhum objeto, usuario, volume ou container alterado.")


if __name__ == "__main__":
    main()
