"""Confere isolamento antes de gravar e, opcionalmente, reiniciar SO os servicos novos.

Nao remove containers, volumes, objetos ou linhas. Guarda evidencia sem segredos.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {"seaweedfs": "seaweedfs_v2_data", "metadata-db": "metadata_v2_data"}
LABEL = "etapa02-isolated-development"


def docker(*args, timeout=60):
    result = subprocess.run(["docker", *args], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode:
        raise RuntimeError("Docker falhou na operacao " + args[0] + "; saida omitida para proteger segredos.")
    return result.stdout


def inspect_isolation():
    ids = docker("compose", "--profile", "infra-v2", "ps", "-a", "-q", *SERVICES).split()
    if len(ids) != 2:
        raise RuntimeError("Esperados exatamente os dois servicos novos.")
    items = json.loads(docker("inspect", *ids))
    snapshot = {}
    project = None
    volumes = set()
    for item in items:
        labels = item["Config"]["Labels"]
        service = labels.get("com.docker.compose.service")
        current_project = labels.get("com.docker.compose.project")
        if service not in SERVICES or labels.get("br.edu.sd.environment") != LABEL:
            raise RuntimeError("Servico sem identificacao de isolamento.")
        if project and project != current_project:
            raise RuntimeError("Projetos diferentes.")
        project = current_project
        mounts = [m for m in item["Mounts"] if m["Type"] == "volume"]
        expected = f"{project}_{SERVICES[service]}"
        if len(mounts) != 1 or mounts[0]["Name"] != expected:
            raise RuntimeError("Volume inesperado; recusando operacao.")
        networks = item["NetworkSettings"]["Networks"]
        if set(networks) != {f"{project}_infra-v2-net"}:
            raise RuntimeError("Rede compartilhada com legado; recusando operacao.")
        volume = json.loads(docker("volume", "inspect", expected))[0]
        if (volume.get("Labels") or {}).get("br.edu.sd.environment") != LABEL:
            raise RuntimeError("Volume sem identificacao de desenvolvimento.")
        volumes.add(expected)
        snapshot[service] = {"id": item["Id"], "volume": expected}
    all_ids = docker("ps", "-a", "-q").split()
    for item in json.loads(docker("inspect", *all_ids)) if all_ids else []:
        if item["Id"] not in {v["id"] for v in snapshot.values()}:
            if any(m.get("Name") in volumes for m in item["Mounts"]):
                raise RuntimeError("Outro container compartilha volume de teste.")
    return snapshot


def wait_healthy():
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        ids = docker("compose", "--profile", "infra-v2", "ps", "-q", *SERVICES).split()
        if len(ids) == 2:
            items = json.loads(docker("inspect", *ids))
            if all(i["State"].get("Health", {}).get("Status") == "healthy" for i in items):
                return
        time.sleep(2)
    raise RuntimeError("Servicos novos nao ficaram saudaveis.")


def phase(phase_name, run_id):
    output = docker("compose", "--profile", "tools", "run", "--no-deps",
                    "--name", f"etapa02-{phase_name}-{run_id}", "infra-validation",
                    "python", "-B", "scripts/testar_armazenamento.py", phase_name,
                    "--run-id", run_id, timeout=120)
    result = json.loads(output.strip())
    print(json.dumps(result), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restart-isolated", action="store_true",
                        help="Reinicia exclusivamente os dois servicos novos apos confirmar isolamento por labels/mounts.")
    args = parser.parse_args()
    docker("compose", "--profile", "infra-v2", "--profile", "tools", "config", "--quiet")
    snapshot = inspect_isolation()
    wait_healthy()
    run_id = str(uuid.uuid4())
    report = {"run_id": run_id, "started_at": datetime.now(timezone.utc).isoformat(),
              "isolation": snapshot, "persistence": "not_executed", "results": []}
    directory = ROOT / ".local"
    directory.mkdir(exist_ok=True)
    report_path = directory / f"etapa02-{run_id}.json"
    print("Isolamento confirmado. Execucao: " + run_id, flush=True)
    try:
        report["results"].append(phase("write", run_id))
        if args.restart_isolated:
            if inspect_isolation() != snapshot:
                raise RuntimeError("Recursos mudaram durante a verificacao.")
            print("Reiniciando apenas seaweedfs e metadata-db; nenhum recurso sera removido.", flush=True)
            docker("compose", "--profile", "infra-v2", "restart", *SERVICES, timeout=90)
            wait_healthy()
            if inspect_isolation() != snapshot:
                raise RuntimeError("Container/volume alterado apos reinicio.")
            report["results"].append(phase("verify", run_id))
            report["persistence"] = "passed"
        report["status"] = "passed"
    except Exception as error:
        report["status"] = "failed"
        report["error_type"] = type(error).__name__
        raise
    finally:
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("Evidencia local sem segredos: " + str(report_path.relative_to(ROOT)), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit("VALIDACAO BLOQUEADA/FALHOU: " + type(error).__name__ + "; consulte verificacoes de ambiente e evidencia local.") from None
