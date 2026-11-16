"""Verifica publicacoes do sensor no Mosquitto em execucao via Docker Compose."""

import argparse
import json
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def docker(*args, timeout=40):
    result = subprocess.run(["docker", "compose", *args], cwd=ROOT,
                            capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(f"Docker Compose falhou: {result.stderr[-600:]}")
    return result.stdout


def ler_publicacoes(total, sensor_id, segundos=35):
    topico = f"sensores/{sensor_id}/leituras"
    comando = ["docker", "compose", "exec", "-T", "mosquitto", "mosquitto_sub",
               "-h", "localhost", "-t", topico, "-q", "1", "-C", str(total),
               "-W", str(segundos)]
    processo = subprocess.Popen(comando, cwd=ROOT, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
    try:
        saida, erros = processo.communicate(timeout=segundos + 10)
    except subprocess.TimeoutExpired:
        processo.kill()
        processo.communicate()
        raise RuntimeError("Tempo esgotado aguardando leituras MQTT.")
    if processo.returncode != 0:
        raise RuntimeError(f"Nao recebeu {total} leituras: {erros[-500:]}")
    eventos = [json.loads(linha) for linha in saida.splitlines() if linha.strip()]
    if len(eventos) != total:
        raise AssertionError(f"Esperados {total} eventos, recebidos {len(eventos)}.")
    return eventos


def validar_eventos(eventos, sensor_id):
    ids = set()
    horarios = []
    for evento in eventos:
        for chave in ("event_id", "sensor_id", "timestamp", "tipo", "valor", "unidade"):
            assert chave in evento, f"Campo ausente: {chave}"
        assert evento["sensor_id"] == sensor_id
        assert evento["tipo"] and evento["unidade"]
        assert isinstance(evento["valor"], (int, float)) and not isinstance(evento["valor"], bool)
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", evento["timestamp"])
        instante = datetime.fromisoformat(evento["timestamp"].replace("Z", "+00:00"))
        assert instante.tzinfo == timezone.utc
        ids.add(uuid.UUID(evento["event_id"]))
        horarios.append(instante)
    assert len(ids) == len(eventos), "Eventos duplicados no teste sequencial."
    assert all(0 < (b-a).total_seconds() < 15 for a,b in zip(horarios,horarios[1:])), "Timestamps fora de ordem ou intervalo inesperado."
    print(f"OK {len(eventos)} leituras JSON validas, com IDs exclusivos e horario UTC.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sensor-id", default="sensor-01")
    parser.add_argument("--reconnect", action="store_true", help="Reinicia o broker e verifica novas leituras.")
    args = parser.parse_args()
    docker("config", "--quiet")
    eventos = ler_publicacoes(3, args.sensor_id)
    validar_eventos(eventos, args.sensor_id)
    if args.reconnect:
        docker("restart", "mosquitto", timeout=60)
        eventos = ler_publicacoes(2, args.sensor_id, segundos=45)
        validar_eventos(eventos, args.sensor_id)
        print("OK o simulador voltou a publicar apos reiniciar o broker.")
    print("Etapa 1: testes de integracao aprovados.")


if __name__ == "__main__":
    main()
