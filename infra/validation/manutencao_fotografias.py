"""Prepara ou confere o bucket protegido. Reconcilia apenas o UUID solicitado."""
import argparse
import json
from pathlib import Path
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
import psycopg

from auth_service.armazenamento_fotografias import (
    ConfiguracaoArmazenamento, Credencial, criar_cliente_s3, estado_http_s3,
)
from auth_service.fotografias import FalhaFotografia
from auth_service.servico_fotografias import obter_servico_fotografias
from politica_bucket_fotografias import politica_de_exclusao


def cliente_bootstrap(configuracao):
    dados = json.loads(Path("/run/secrets/seaweed_s3").read_text(encoding="utf-8"))
    identidade = next(i for i in dados["identities"] if i["name"] == "bootstrap")
    chave = identidade["credentials"][0]
    return criar_cliente_s3(configuracao, Credencial(chave["accessKey"], chave["secretKey"]))


def configuracao_lock(dias):
    return {"ObjectLockEnabled": "Enabled", "Rule": {"DefaultRetention": {"Mode": "COMPLIANCE", "Days": dias}}}


def ler_estado(admin, bucket):
    versao = admin.get_bucket_versioning(Bucket=bucket).get("Status")
    lock = admin.get_object_lock_configuration(Bucket=bucket)["ObjectLockConfiguration"]
    try:
        politica = json.loads(admin.get_bucket_policy(Bucket=bucket)["Policy"])
    except ClientError as erro:
        if estado_http_s3(erro) != 404:
            raise
        politica = None
    return versao, lock, politica


def verificar(admin, bucket, dias):
    if ler_estado(admin, bucket) != ("Enabled", configuracao_lock(dias), politica_de_exclusao(bucket)):
        raise SystemExit("Configuração protegida divergente. Confira versionamento, retenção e política.")
    return {"bucket": bucket, "versionamento": "Enabled", "retencao": "COMPLIANCE",
            "retencao_dias": dias, "politica_de_exclusao": True}


def preparar(admin, bucket, dias):
    try:
        admin.head_bucket(Bucket=bucket)
    except ClientError as erro:
        if estado_http_s3(erro) != 404:
            raise
        admin.create_bucket(Bucket=bucket, ObjectLockEnabledForBucket=True)
    versao, lock, politica = ler_estado(admin, bucket)
    esperada = politica_de_exclusao(bucket)
    if versao != "Enabled" or lock.get("ObjectLockEnabled") != "Enabled":
        raise SystemExit("O destino precisa ser um bucket novo criado com Object Lock.")
    retencao_faltante = "Rule" not in lock
    if (not retencao_faltante and lock != configuracao_lock(dias)) or politica not in (None, esperada):
        raise SystemExit("O destino já tem configuração diferente. Revise a configuração existente.")
    if retencao_faltante or politica is None:
        existentes = admin.list_object_versions(Bucket=bucket, MaxKeys=1)
        if existentes.get("Versions") or existentes.get("DeleteMarkers") or existentes.get("IsTruncated"):
            raise SystemExit("Prepare um destino vazio para os novos uploads protegidos.")
        if retencao_faltante:
            admin.put_object_lock_configuration(Bucket=bucket, ObjectLockConfiguration=configuracao_lock(dias))
        if politica is None:
            admin.put_bucket_policy(Bucket=bucket, Policy=json.dumps(esperada))
    return verificar(admin, bucket, dias)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    comandos = parser.add_subparsers(dest="comando", required=True)
    comandos.add_parser("preparar")
    comandos.add_parser("verificar")
    comandos.add_parser("reconciliar").add_argument("foto_id", type=UUID)
    opcoes = parser.parse_args()
    config = ConfiguracaoArmazenamento.ambiente()
    if config.bucket_protegido is None:
        raise SystemExit("Configure BUCKET_FOTOGRAFIAS_PROTEGIDAS e RETENCAO_FOTOGRAFIAS_DIAS.")
    admin = cliente_bootstrap(config)
    if opcoes.comando == "preparar":
        resultado = preparar(admin, config.bucket_protegido, config.retencao_dias)
    else:
        resultado = verificar(admin, config.bucket_protegido, config.retencao_dias)
    if opcoes.comando == "reconciliar":
        servico = obter_servico_fotografias()
        if servico.obter(opcoes.foto_id)["bucket_objeto"] != config.bucket_protegido:
            raise SystemExit("O UUID informado precisa pertencer ao bucket protegido configurado.")
        resultado = servico.reconciliar_pendentes(catalogo=admin, foto_id=opcoes.foto_id)
        print(json.dumps(resultado))
        return 1 if resultado["falhas"] or resultado["sem_objeto"] else 0
    print(json.dumps(resultado))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (BotoCoreError, ClientError, FalhaFotografia, KeyError, OSError, ValueError, StopIteration, psycopg.Error):
        raise SystemExit("Manutenção indisponível. Confira a configuração e as permissões do ambiente.") from None
