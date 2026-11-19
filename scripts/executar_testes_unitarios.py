"""Executa as suites em processos independentes, sem iniciar os servicos."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    print("Python " + sys.version.split()[0], flush=True)
    failed = False
    for location in (".", "services/auth-api", "services/camera-producer", "services/analise-imagens"):
        print(f"SUITE: {location}", flush=True)
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=ROOT / location,
        )
        failed |= result.returncode != 0
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
