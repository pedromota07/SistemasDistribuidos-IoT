"""Executa integração em banco exclusivo, conferindo os recursos preservados."""
import json
from pathlib import Path
import subprocess
import uuid

RAIZ = Path(__file__).resolve().parents[1]


def executar_docker(*argumentos):
    resultado = subprocess.run(["docker", *argumentos], cwd=RAIZ, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=180)
    if resultado.returncode:
        raise RuntimeError("Operação Docker não concluída; configuração e logs privados não exibidos.")
    return resultado.stdout


def conferir_recursos():
    identificadores = executar_docker("compose", "--profile", "infra-v2", "ps", "-q", "metadata-db", "seaweedfs").split()
    if len(identificadores) != 2:
        raise ValueError("Os dois armazenamentos precisam estar ativos.")
    resumo = {}
    for recurso in json.loads(executar_docker("inspect", *identificadores)):
        rotulos = recurso["Config"]["Labels"]
        if rotulos.get("br.edu.sd.environment") != "etapa02-isolated-development":
            raise ValueError("Recurso não identificado como desenvolvimento isolado.")
        if recurso["State"].get("Health", {}).get("Status") != "healthy":
            raise ValueError("Armazenamento não está saudável.")
        resumo[rotulos["com.docker.compose.service"]] = {
            "identificador": recurso["Id"],
            "volumes": sorted(montagem["Name"] for montagem in recurso["Mounts"] if montagem["Type"] == "volume"),
        }
    return resumo


def main():
    anteriores = conferir_recursos()
    identificador = uuid.uuid4().hex
    resultado = subprocess.run(
        ["docker", "compose", "--profile", "tools", "run", "--no-deps", "--name",
         "validacao-usuarios-" + identificador, "validacao-usuarios"],
        cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    # Só imprimir o resumo estruturado e linhas controladas do executor unittest.
    linhas = resultado.stdout.splitlines()
    resumo = next((json.loads(linha) for linha in reversed(linhas) if linha.startswith('{"banco_teste"')), {})
    for linha in resultado.stderr.splitlines():
        if linha.startswith(("test_", "Ran ", "OK", "FAILED")):
            print(linha)
    preservados = conferir_recursos() == anteriores
    resumo.update(recursos_preservados=preservados, codigo_saida=resultado.returncode)
    pasta = RAIZ / ".local"
    pasta.mkdir(exist_ok=True)
    caminho = pasta / ("validacao-autenticacao-" + identificador + ".json")
    caminho.write_text(json.dumps(resumo, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(resumo))
    print("Evidência sem segredos: " + str(caminho.relative_to(RAIZ)))
    if resultado.returncode or not preservados or not resumo.get("sucesso"):
        raise SystemExit("Integração não aprovada; dados de teste mantidos para diagnóstico.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as erro:
        raise SystemExit("Validação bloqueada: " + type(erro).__name__) from None
