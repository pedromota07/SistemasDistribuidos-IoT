"""Cria credenciais locais sem sobrescrever um .env existente."""

import secrets
from pathlib import Path


# A leitura do InfluxDB remoto é opcional. A API informa indisponibilidade
# enquanto esses parâmetros não forem configurados com valores reais.
INFLUX_LEITURA_OPCIONAL = {
    "URL_INFLUX_LEITURA", "ORGANIZACAO_INFLUX_LEITURA", "BUCKET_INFLUX_LEITURA",
    "MEDICAO_INFLUX_LEITURA", "TOKEN_INFLUX_LEITURA",
}


def main():
    root = Path(__file__).resolve().parents[1]
    values = {}
    for line in (root / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value
    values["INFLUXDB_PASSWORD"] = secrets.token_hex(32)
    values["INFLUXDB_ADMIN_TOKEN"] = secrets.token_hex(64)
    values["MINIO_ROOT_PASSWORD"] = secrets.token_hex(32)
    values["AUTH_CLIENT_SECRET"] = secrets.token_hex(32)
    values["AUTH_JWT_SECRET"] = secrets.token_hex(64)
    values["SEGREDO_JWT_USUARIOS"] = secrets.token_hex(32)
    for key in values:
        if key.startswith(("METADATA_", "SEAWEED_")):
            values[key] = secrets.token_hex(32)
    if any(not value.strip() for key, value in values.items() if key not in INFLUX_LEITURA_OPCIONAL):
        raise SystemExit("Ha valores vazios em .env.example; corrija-os antes de continuar.")
    try:
        with (root / ".env").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write("".join(f"{key}={value}\n" for key, value in values.items()))
    except FileExistsError:
        raise SystemExit(".env ja existe e foi preservado. Nenhuma credencial foi alterada.")
    print(".env criado com credenciais aleatorias. Valores nao exibidos.")


if __name__ == "__main__":
    main()
