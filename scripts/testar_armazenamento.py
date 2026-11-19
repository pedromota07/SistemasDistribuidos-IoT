"""Probe isolado, sem exclusoes. Executar somente pelo validador de infraestrutura.

Destinos fixos na rede Docker nova; nao aceita URL/credencial do professor.
Escreve exclusivamente uma chave com UUID e uma linha de diagnostico nova.
"""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from PIL import Image
import psycopg

ENDPOINT = "http://seaweedfs:8333"
BUCKET = "fotos-dev"


def s3(identity):
    config = json.loads(Path("/run/secrets/seaweed_s3").read_text())
    credentials = next(i for i in config["identities"] if i["name"] == identity)["credentials"][0]
    return boto3.client(
        "s3", endpoint_url=ENDPOINT, region_name="us-east-1",
        aws_access_key_id=credentials["accessKey"],
        aws_secret_access_key=credentials["secretKey"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      connect_timeout=4, read_timeout=15, retries={"max_attempts": 2}),
    )


def denied(operation):
    try:
        operation()
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 403:
            raise AssertionError("Negativa S3 nao retornou HTTP 403.") from None
    else:
        raise AssertionError("Operacao sem privilegio foi aceita.")


def anonymous_denied(path, method="GET", data=None):
    try:
        with urlopen(Request(ENDPOINT + path, method=method, data=data), timeout=10):
            pass
    except HTTPError as error:
        if error.code != 403:
            raise AssertionError("Negativa anonima nao retornou HTTP 403.") from None
    else:
        raise AssertionError("Acesso anonimo foi aceito.")


def probe(phase, run_id):
    run_id = str(uuid.UUID(run_id))
    key = f"etapa02/{run_id}/original.png"
    buffer = BytesIO()
    Image.new("RGB", (8, 8), color=(35, 145, 60)).save(buffer, format="PNG")
    content = buffer.getvalue()
    digest = hashlib.sha256(content).hexdigest()
    uploader, reader = s3("uploader"), s3("reader")
    if phase == "write":
        admin = s3("bootstrap")
        try:
            admin.head_bucket(Bucket=BUCKET)
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            admin.create_bucket(Bucket=BUCKET)
        # Evita sobrescrever mesmo em uma repeticao acidental do run_id.
        uploader.put_object(Bucket=BUCKET, Key=key, Body=content, ContentType="image/png",
                            Metadata={"foto-id": run_id, "sha256": digest}, IfNoneMatch="*")
    response = reader.get_object(Bucket=BUCKET, Key=key)
    downloaded = response["Body"].read()
    response["Body"].close()
    assert downloaded == content and hashlib.sha256(downloaded).hexdigest() == digest
    assert response["ContentType"] == "image/png"
    assert response["Metadata"] == {"foto-id": run_id, "sha256": digest}
    assert response["ContentLength"] == len(content)
    for path in (f"/{BUCKET}/{key}", f"/{BUCKET}?list-type=2"):
        anonymous_denied(path)
    anonymous_denied(f"/{BUCKET}/etapa02/{run_id}/anon.png", "PUT", content)
    denied(lambda: uploader.get_object(Bucket=BUCKET, Key=key))
    denied(lambda: reader.put_object(Bucket=BUCKET, Key=f"etapa02/{run_id}/denied.png", Body=content))
    denied(lambda: reader.list_objects_v2(Bucket="fora-do-escopo-etapa02"))
    denied(lambda: uploader.get_bucket_policy(Bucket=BUCKET))
    password = Path("/run/secrets/metadata_app_password").read_text().strip()
    with psycopg.connect(host="metadata-db", port=5432, dbname="agricultura",
                         user="metadata_app", password=password, connect_timeout=10) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname=current_user")
            assert cursor.fetchone() == (False, False, False)
            cursor.execute("SELECT has_schema_privilege('app','CREATE'), has_table_privilege('infra_validation.probes','DELETE')")
            assert cursor.fetchone() == (False, False)
            if phase == "write":
                cursor.execute("INSERT INTO infra_validation.probes(run_id,object_key,sha256) VALUES (%s,%s,%s)",
                               (run_id, key, digest))
            cursor.execute("SELECT object_key,sha256 FROM infra_validation.probes WHERE run_id=%s", (run_id,))
            assert cursor.fetchone() == (key, digest)
    print(json.dumps({"status": "passed", "phase": phase, "run_id": run_id,
                      "object_key": key, "sha256": digest, "size_bytes": len(content),
                      "anonymous_get_list_put": 403, "restricted_credentials": "passed",
                      "postgres_insert_select": "passed", "data_retained": True}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("write", "verify"))
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    try:
        probe(args.phase, args.run_id)
    except Exception as error:
        # Nao reproduzir excecoes de SDK/SQL que possam incluir valores sensiveis.
        raise SystemExit("PROBE FALHOU: " + type(error).__name__ + "; nenhum segredo exibido.") from None
