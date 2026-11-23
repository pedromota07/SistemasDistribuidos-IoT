"""Aplica e verifica a política que nega exclusão de objetos no bucket de fotografias.

Uso (rede infra-v2-net, secret seaweed_s3 com a identidade bootstrap):
  python -B infra/validation/politica_bucket_fotografias.py aplicar|verificar

- Recusa sobrescrever uma política existente diferente.
- A verificação tenta excluir somente uma chave INEXISTENTE e grava um objeto novo
  em testes/politica/<uuid>/; nenhum objeto real é removido.
- Reversível pelo administrador com DeleteBucketPolicy (não negado pela política).
"""
import json
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ENDPOINT = "http://seaweedfs:8333"
BUCKET = "fotos-dev"


def politica_de_exclusao(bucket):
    return {"Version": "2012-10-17", "Statement": [{
        "Sid": "NegarExclusaoDeObjetos", "Effect": "Deny", "Principal": "*",
        "Action": ["s3:DeleteObject", "s3:DeleteObjectVersion"],
        # SeaweedFS 4.54 devolve um Resource único como string em GetBucketPolicy.
        "Resource": f"arn:aws:s3:::{bucket}/*"}]}


def cliente(identidade):
    configuracao = json.loads(Path("/run/secrets/seaweed_s3").read_text())
    credencial = next(i for i in configuracao["identities"] if i["name"] == identidade)["credentials"][0]
    return boto3.client("s3", endpoint_url=ENDPOINT, region_name="us-east-1",
                        aws_access_key_id=credencial["accessKey"], aws_secret_access_key=credencial["secretKey"],
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                      retries={"max_attempts": 1}))


def estado(operacao):
    try:
        resposta = operacao()
        return resposta.get("ResponseMetadata", {}).get("HTTPStatusCode", 200)
    except ClientError as erro:
        return erro.response["ResponseMetadata"]["HTTPStatusCode"]


def politica_atual(admin):
    try:
        return json.loads(admin.get_bucket_policy(Bucket=BUCKET)["Policy"])
    except ClientError as erro:
        if erro.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return None
        raise


def verificar():
    escritor, leitor = cliente("uploader"), cliente("reader")
    prefixo = f"testes/politica/{uuid.uuid4().hex}"
    chave = f"{prefixo}/sonda.txt"
    resultado = {
        "escritor_put_novo": estado(lambda: escritor.put_object(Bucket=BUCKET, Key=chave, Body=b"sonda", IfNoneMatch="*")),
        "escritor_put_condicional_repetido": estado(lambda: escritor.put_object(Bucket=BUCKET, Key=chave, Body=b"x", IfNoneMatch="*")),
        "leitor_get": estado(lambda: leitor.get_object(Bucket=BUCKET, Key=chave)),
        "escritor_delete_inexistente": estado(lambda: escritor.delete_object(Bucket=BUCKET, Key=f"{prefixo}/nao-existe.txt")),
        "leitor_delete_inexistente": estado(lambda: leitor.delete_object(Bucket=BUCKET, Key=f"{prefixo}/nao-existe.txt")),
    }
    try:
        with urlopen(Request(f"{ENDPOINT}/{BUCKET}/{chave}"), timeout=10) as resposta:
            resultado["anonimo_get"] = resposta.status
    except HTTPError as erro:
        resultado["anonimo_get"] = erro.code
    resultado["prefixo_sonda"] = prefixo
    resultado["aprovado"] = (resultado["escritor_put_novo"] == 200 and resultado["escritor_put_condicional_repetido"] == 412
                             and resultado["leitor_get"] == 200 and resultado["escritor_delete_inexistente"] == 403
                             and resultado["leitor_delete_inexistente"] == 403 and resultado["anonimo_get"] == 403)
    return resultado


def main(modo):
    admin = cliente("bootstrap")
    atual = politica_atual(admin)
    esperada = politica_de_exclusao(BUCKET)
    saida = {"modo": modo, "politica_existente": atual is not None}
    if modo == "aplicar":
        if atual is not None and atual != esperada:
            raise SystemExit("Política diferente já existe; nada alterado.")
        if atual is None:
            saida["aplicar"] = estado(lambda: admin.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(esperada)))
            atual = politica_atual(admin)
    saida["politica_confere"] = atual == esperada
    if saida["politica_confere"]:
        saida.update(verificar())
    else:
        saida["aprovado"] = False
    print(json.dumps(saida))
    return 0 if saida["aprovado"] else 1


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("aplicar", "verificar"):
        raise SystemExit("Uso: aplicar | verificar")
    try:
        sys.exit(main(sys.argv[1]))
    except ClientError as erro:
        raise SystemExit("Operação S3 recusada: HTTP " + str(erro.response["ResponseMetadata"]["HTTPStatusCode"])) from None
