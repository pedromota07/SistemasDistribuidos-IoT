"""Sonda executada contra uma instância SeaweedFS DESCARTÁVEL (tmpfs, rede interna própria).

Mede se uma política de bucket `Deny s3:DeleteObject` impede a exclusão pela
identidade de escrita sem quebrar PUT condicional e leitura. Nunca aponta para
o gateway real: o endpoint vem do orquestrador `scripts/testar_politica_exclusao_s3.py`.
"""
import json
import os
import sys
import time

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

ENDPOINT = os.environ["ENDPOINT_DESCARTAVEL"]
if "seaweedfs:8333" in ENDPOINT:
    raise SystemExit("Recusado: a sonda só roda contra a instância descartável.")
CREDENCIAIS = json.loads(os.environ["CREDENCIAIS_DESCARTAVEIS"])
BUCKET = "sonda-politica"


def cliente(nome):
    chave, segredo = CREDENCIAIS[nome]
    return boto3.client("s3", endpoint_url=ENDPOINT, region_name="us-east-1", aws_access_key_id=chave,
                        aws_secret_access_key=segredo,
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                      retries={"max_attempts": 1}))


def estado(operacao):
    try:
        resposta = operacao()
        return resposta.get("ResponseMetadata", {}).get("HTTPStatusCode", 200) if isinstance(resposta, dict) else 200
    except ClientError as erro:
        return erro.response["ResponseMetadata"]["HTTPStatusCode"]


def aguardar(admin):
    for _ in range(60):
        try:
            admin.list_buckets()
            return
        except (ClientError, BotoCoreError):
            time.sleep(1)
    raise SystemExit("Instância descartável não respondeu.")


def medir(rotulo, escritor, leitor):
    chave = f"{rotulo}/objeto.txt"
    resultado = {
        "put_novo": estado(lambda: escritor.put_object(Bucket=BUCKET, Key=chave, Body=b"original", IfNoneMatch="*")),
        "put_condicional_repetido": estado(lambda: escritor.put_object(Bucket=BUCKET, Key=chave, Body=b"x", IfNoneMatch="*")),
        "leitor_get": estado(lambda: leitor.get_object(Bucket=BUCKET, Key=chave)),
        "escritor_delete_inexistente": estado(lambda: escritor.delete_object(Bucket=BUCKET, Key=f"{rotulo}/nao-existe.txt")),
        "escritor_delete_existente": estado(lambda: escritor.delete_object(Bucket=BUCKET, Key=chave)),
        "escritor_delete_multiplo": estado(lambda: escritor.delete_objects(
            Bucket=BUCKET, Delete={"Objects": [{"Key": chave}]})),
    }
    # Existência após as tentativas de exclusão (DeleteObjects pode responder 200 com erros por item).
    resultado["objeto_ainda_existe"] = estado(lambda: leitor.head_object(Bucket=BUCKET, Key=chave)) == 200
    return resultado


def main():
    admin, escritor, leitor = cliente("admin"), cliente("escritor"), cliente("leitor")
    aguardar(admin)
    admin.create_bucket(Bucket=BUCKET)
    relatorio = {"sem_politica": medir("sem-politica", escritor, leitor)}
    politica = {"Version": "2012-10-17", "Statement": [{
        "Sid": "NegarExclusaoDeObjetos", "Effect": "Deny", "Principal": "*",
        "Action": ["s3:DeleteObject", "s3:DeleteObjectVersion"],
        "Resource": [f"arn:aws:s3:::{BUCKET}/*"]}]}
    relatorio["aplicar_politica"] = estado(lambda: admin.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(politica)))
    relatorio["politica_lida"] = estado(lambda: admin.get_bucket_policy(Bucket=BUCKET))
    relatorio["com_politica"] = medir("com-politica", escritor, leitor)
    print(json.dumps(relatorio))


if __name__ == "__main__":
    try:
        main()
    except (ClientError, BotoCoreError) as erro:
        print(json.dumps({"erro": type(erro).__name__}))
        sys.exit(1)
