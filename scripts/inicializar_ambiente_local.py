"""Gera somente configuracao local; preserva valores e arquivos preexistentes."""

import json
from pathlib import Path
import re
import secrets

from init_env import main as init_legacy

ROOT = Path(__file__).resolve().parents[1]
SECRET_KEYS = (
    "SEGREDO_JWT_USUARIOS",
    "METADATA_ADMIN_PASSWORD", "METADATA_APP_PASSWORD", "METADATA_WORKER_PASSWORD",
    "SEAWEED_ADMIN_ACCESS_KEY", "SEAWEED_ADMIN_SECRET_KEY",
    "SEAWEED_UPLOAD_ACCESS_KEY", "SEAWEED_UPLOAD_SECRET_KEY",
    "SEAWEED_READ_ACCESS_KEY", "SEAWEED_READ_SECRET_KEY",
)
BUCKET = "fotos-dev"


def parse_env(text):
    values = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            raise ValueError("Configuracao malformada; nenhum valor exibido.")
        key, value = line.split("=", 1)
        if key in values:
            raise ValueError("Chave duplicada; configuracao preservada.")
        values[key] = value
    return values


def s3_config(values):
    legado = values.get("BUCKET_FOTOGRAFIAS") or BUCKET
    protegido = values.get("BUCKET_FOTOGRAFIAS_PROTEGIDAS")
    buckets = [legado]
    if protegido:
        if protegido == legado or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", protegido):
            raise ValueError("Bucket protegido inválido.")
        buckets.append(protegido)
    identities = []
    for label, prefix, actions in (
        ("bootstrap", "ADMIN", [f"{acao}:{bucket}" for bucket in buckets for acao in ("Admin", "Read", "List")]),
        ("uploader", "UPLOAD", [f"Write:{protegido or legado}"]),
        ("reader", "READ", [f"Read:{bucket}" for bucket in buckets]),
    ):
        identities.append({"name": label, "credentials": [{
            "accessKey": values[f"SEAWEED_{prefix}_ACCESS_KEY"],
            "secretKey": values[f"SEAWEED_{prefix}_SECRET_KEY"],
        }], "actions": actions})
    return {"identities": identities}


def credencial_s3(values, prefix):
    return json.dumps({"accessKey": values[f"SEAWEED_{prefix}_ACCESS_KEY"],
                       "secretKey": values[f"SEAWEED_{prefix}_SECRET_KEY"]}, indent=2) + "\n"


def prepare(root):
    path = root / ".env"
    original = path.read_text(encoding="utf-8")
    values = parse_env(original)
    additions = {key: secrets.token_hex(32) for key in SECRET_KEYS if key not in values}
    values.update(additions)
    for key in SECRET_KEYS:
        value = values[key]
        if len(value) < 64 or any(c not in "0123456789abcdef" for c in value):
            raise ValueError(f"{key} precisa de hexadecimal forte; valor nao exibido.")
    payloads = {
        "segredo-jwt-usuarios": values["SEGREDO_JWT_USUARIOS"],
        "metadata-admin-password": values["METADATA_ADMIN_PASSWORD"],
        "metadata-app-password": values["METADATA_APP_PASSWORD"],
        # Papel limitado do worker de análise (tarefas/resultados; sem usuários).
        "metadata-worker-password": values["METADATA_WORKER_PASSWORD"],
        "seaweed-s3.json": json.dumps(s3_config(values), indent=2) + "\n",
        # A API recebe somente as identidades uploader e reader, nunca a bootstrap (Admin).
        "seaweed-escrita-fotografias.json": credencial_s3(values, "UPLOAD"),
        "seaweed-leitura-fotografias.json": credencial_s3(values, "READ"),
    }
    target = root / ".secrets"
    # Validar tudo antes de acrescentar qualquer arquivo/configuracao.
    for name, content in payloads.items():
        p = target / name
        if p.exists() and p.read_text(encoding="utf-8") != content:
            raise ValueError("Segredo local existente diverge do .env; nada sobrescrito.")
    if additions:
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(("" if original.endswith("\n") else "\n") +
                         "".join(f"{k}={v}\n" for k, v in additions.items()))
    target.mkdir(exist_ok=True)
    for name, content in payloads.items():
        p = target / name
        if not p.exists():
            with p.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
    print("Configuracao local preparada; valores existentes preservados; segredos nao exibidos.")


def main():
    if not (ROOT / ".env").exists():
        init_legacy()
    prepare(ROOT)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError):
        raise SystemExit("Configuracao bloqueada: confira localmente formato/consistencia e permissoes; nenhum segredo exibido.") from None
