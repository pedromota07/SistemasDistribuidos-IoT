"""Sonda executada contra uma instância SeaweedFS descartável.

Mede se uma política de bucket `Deny s3:DeleteObject` impede a exclusão pela
identidade de escrita sem quebrar PUT condicional e leitura. Nunca aponta para
o gateway real: o endpoint vem do orquestrador `scripts/testar_politica_exclusao_s3.py`.
"""
import json
import os
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from politica_bucket_fotografias import politica_de_exclusao

ENDPOINT = os.environ["ENDPOINT_DESCARTAVEL"]
if not re.fullmatch(r"http://sonda-seaweedfs-[a-f0-9]{12}:8333", ENDPOINT):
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


def ler(leitor, chave):
    with leitor.get_object(Bucket=BUCKET, Key=chave)["Body"] as corpo:
        return corpo.read()


def leitura_anonima(chave):
    try:
        with build_opener(ProxyHandler({})).open(f"{ENDPOINT}/{BUCKET}/{chave}", timeout=5) as resposta:
            return resposta.status
    except HTTPError as erro:
        return erro.code


def medir(rotulo, escritor, leitor):
    prefixo = f"{rotulo}/{uuid.uuid4().hex}"
    chave = f"{prefixo}/exclusao.txt"
    chaves_lote = [f"{prefixo}/exclusao-lote-{indice}.txt" for indice in (1, 2)]
    chave_sobrescrita = f"{prefixo}/sobrescrita.txt"
    original = b"original"

    def gravar(chave_objeto, conteudo, **opcoes):
        return estado(lambda: escritor.put_object(Bucket=BUCKET, Key=chave_objeto, Body=conteudo, **opcoes))

    novo = gravar(chave, original, IfNoneMatch="*")
    repetido = gravar(chave, b"x", IfNoneMatch="*")
    resultado = {
        "put_novo": novo,
        "put_condicional_repetido": repetido,
        "leitor_preservou_bytes": ler(leitor, chave) == original,
        "anonimo_get": leitura_anonima(chave),
        "escritor_delete_inexistente": estado(lambda: escritor.delete_object(Bucket=BUCKET, Key=f"{prefixo}/nao-existe.txt")),
        "escritor_delete_existente": estado(lambda: escritor.delete_object(Bucket=BUCKET, Key=chave)),
    }
    resultado["objeto_ainda_existe"] = estado(lambda: leitor.head_object(Bucket=BUCKET, Key=chave)) == 200
    resultado["bytes_apos_delete_iguais"] = resultado["objeto_ainda_existe"] and ler(leitor, chave) == original
    for chave_lote in chaves_lote:
        if gravar(chave_lote, original, IfNoneMatch="*") != 200:
            raise SystemExit("Não foi possível preparar os objetos descartáveis do lote.")
    lote = escritor.delete_objects(Bucket=BUCKET, Delete={"Objects": [{"Key": chave} for chave in chaves_lote]})
    # DeleteObjects pode retornar 200 mesmo quando a política nega cada exclusão.
    resultado["escritor_delete_multiplo"] = lote["ResponseMetadata"]["HTTPStatusCode"]
    resultado["erros_por_item"] = [e["Code"] for e in lote.get("Errors", [])]
    chaves_restantes = [chave for chave in chaves_lote
                       if estado(lambda: leitor.head_object(Bucket=BUCKET, Key=chave)) == 200]
    resultado["objetos_lote_restantes"] = len(chaves_restantes)
    resultado["bytes_apos_delete_lote_iguais"] = (
        chaves_restantes == chaves_lote and all(ler(leitor, chave) == original for chave in chaves_restantes)
    )
    if gravar(chave_sobrescrita, original, IfNoneMatch="*") != 200:
        raise SystemExit("Não foi possível preparar o objeto descartável de sobrescrita.")
    resultado["escritor_put_sem_condicao"] = gravar(chave_sobrescrita, b"substituto")
    resultado["bytes_apos_put_sem_condicao_iguais"] = ler(leitor, chave_sobrescrita) == original
    return resultado


def testar_politica_put_condicional(admin, escritor, leitor, politica):
    """Experimental e restrita ao bucket descartável da sonda."""
    regra = {"Sid": "ExigirCriacaoCondicional", "Effect": "Deny", "Principal": "*",
             "Action": "s3:PutObject", "Resource": f"arn:aws:s3:::{BUCKET}/*",
             "Condition": {"Null": {"s3:if-none-match": "true"}}}
    candidata = {**politica, "Statement": [*politica["Statement"], regra]}
    chave = f"politica-put/{uuid.uuid4().hex}.txt"
    original = b"original"
    estado_put = estado(lambda: escritor.put_object(Bucket=BUCKET, Key=chave, Body=original, IfNoneMatch="*"))
    if estado_put != 200:
        raise SystemExit("Não foi possível preparar o objeto da política de PUT.")
    aplicacao = estado(lambda: admin.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(candidata)))
    saida = {"aplicar_politica": aplicacao}
    if aplicacao == 204:
        saida["put_novo_condicional"] = estado(lambda: escritor.put_object(
            Bucket=BUCKET, Key=chave + ".novo", Body=original, IfNoneMatch="*"
        ))
        saida["put_condicional_repetido"] = estado(lambda: escritor.put_object(
            Bucket=BUCKET, Key=chave, Body=b"repetido", IfNoneMatch="*"
        ))
        saida["put_sem_condicao"] = estado(lambda: escritor.put_object(Bucket=BUCKET, Key=chave, Body=b"substituto"))
        saida["bytes_iguais"] = ler(leitor, chave) == original
    return saida


def main():
    admin, escritor, leitor = cliente("admin"), cliente("escritor"), cliente("leitor")
    aguardar(admin)
    status_bucket = estado(lambda: admin.head_bucket(Bucket=BUCKET))
    if status_bucket == 404:
        admin.create_bucket(Bucket=BUCKET)
    elif status_bucket != 200:
        raise SystemExit("Não foi possível acessar o bucket descartável.")
    if estado(lambda: admin.get_bucket_policy(Bucket=BUCKET)) != 404:
        raise SystemExit("Bucket descartável já tem política. Use um ambiente de teste novo.")
    antes = medir("sem-politica", escritor, leitor)
    politica = politica_de_exclusao(BUCKET)
    aplicacao = estado(lambda: admin.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(politica)))
    politica_lida = admin.get_bucket_policy(Bucket=BUCKET)
    politica_confere = json.loads(politica_lida["Policy"]) == politica
    depois = medir("com-politica", escritor, leitor)
    exclusao_bloqueada = (
        aplicacao == 204 and politica_confere
        and antes["escritor_delete_existente"] in (200, 204) and not antes["objeto_ainda_existe"]
        and antes["escritor_delete_multiplo"] == 200 and not antes["erros_por_item"] and antes["objetos_lote_restantes"] == 0
        and depois["escritor_delete_inexistente"] == depois["escritor_delete_existente"] == 403
        and depois["escritor_delete_multiplo"] == 200 and depois["erros_por_item"] == ["AccessDenied"] * 2
        and depois["bytes_apos_delete_iguais"] and depois["bytes_apos_delete_lote_iguais"]
        and depois["put_novo"] == 200 and depois["put_condicional_repetido"] == 412 and depois["leitor_preservou_bytes"]
        and antes["anonimo_get"] == depois["anonimo_get"] == 403
    )
    sobrescrita_bloqueada = (
        depois["escritor_put_sem_condicao"] == 403 and depois["bytes_apos_put_sem_condicao_iguais"]
    )
    relatorio = {"sem_politica": antes, "aplicar_politica": aplicacao,
                 "politica_lida": politica_lida["ResponseMetadata"]["HTTPStatusCode"],
                 "politica_confere": politica_confere, "com_politica": depois,
                 "politica_exclusao_aprovada": exclusao_bloqueada,
                 "sobrescrita_bloqueada": sobrescrita_bloqueada,
                 "aprovado": exclusao_bloqueada and sobrescrita_bloqueada,
                 "politica_put_condicional_experimental": testar_politica_put_condicional(admin, escritor, leitor, politica)}
    print(json.dumps(relatorio))
    return 0 if relatorio["aprovado"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ClientError, BotoCoreError) as erro:
        print(json.dumps({"erro": type(erro).__name__}))
        sys.exit(1)
