"""Grava capturas no SeaweedFS privado, com PUT condicional e conferencia dos bytes.

A identidade writer pode apenas escrever; reader apenas consultar objetos.
Nao acessa PostgreSQL e nao substitui a API de fotografias autenticadas.
"""
import hashlib
import json
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


SEGREDO_ESCRITA = Path("/run/secrets/seaweed_escrita_fotografias")
SEGREDO_LEITURA = Path("/run/secrets/seaweed_leitura_fotografias")


def credenciais(caminho):
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    if set(dados) != {"accessKey", "secretKey"} or not all(
        isinstance(dados[c], str) and len(dados[c]) >= 16 for c in dados
    ):
        raise ValueError("Credencial S3 invalida.")
    return dados


def cliente_s3(endpoint, credencial):
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=credencial["accessKey"],
        aws_secret_access_key=credencial["secretKey"],
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      connect_timeout=4, read_timeout=10,
                      retries={"max_attempts": 2, "mode": "standard"}),
    )


class Armazenamento:
    def __init__(self, endpoint, bucket, protegido=False,
                 segredo_escrita=SEGREDO_ESCRITA, segredo_leitura=SEGREDO_LEITURA):
        # A camera conversa apenas com o gateway S3 na rede Docker interna.
        if endpoint != "http://seaweedfs:8333":
            raise ValueError("Endpoint de armazenamento invalido.")
        if not bucket or "/" in bucket or ".." in bucket:
            raise ValueError("Bucket de fotografias invalido.")
        self.bucket = bucket
        self.protegido = bool(protegido)
        self.escrita = cliente_s3(endpoint, credenciais(segredo_escrita))
        self.leitura = cliente_s3(endpoint, credenciais(segredo_leitura))

    def _conferir(self, metadados, version_id=None):
        argumentos = {"Bucket": self.bucket, "Key": metadados["object_key"]}
        if version_id:
            argumentos["VersionId"] = version_id
        resposta = self.leitura.get_object(**argumentos)
        with resposta["Body"] as corpo:
            conteudo = corpo.read(8 * 1024 * 1024 + 1)
        original = metadados["sha256"]
        if (len(conteudo) != metadados["size_bytes"]
                or len(conteudo) > 8 * 1024 * 1024
                or hashlib.sha256(conteudo).hexdigest() != original
                or resposta.get("Metadata", {}).get("sha256") != original
                or resposta.get("Metadata", {}).get("event-id") != metadados["event_id"]):
            raise ValueError("Objeto S3 diverge do evento da camera.")
        recebido = resposta.get("VersionId")
        if version_id and recebido != version_id:
            raise ValueError("Versao S3 diferente do original gravado.")
        if self.protegido and (not recebido or recebido == "null"):
            raise ValueError("VersionId real obrigatorio no bucket protegido.")
        return recebido

    def enviar(self, imagem, metadados):
        if metadados["bucket"] != self.bucket:
            raise ValueError("Bucket do evento difere do configurado.")
        if hashlib.sha256(imagem).hexdigest() != metadados["sha256"]:
            raise ValueError("SHA-256 da captura divergente.")
        try:
            resposta = self.escrita.put_object(
                Bucket=self.bucket,
                Key=metadados["object_key"],
                Body=imagem,
                ContentType=metadados["content_type"],
                IfNoneMatch="*",
                Metadata={"event-id": metadados["event_id"], "sha256": metadados["sha256"]},
            )
        except ClientError as erro:
            # PUT confirmado pelo servidor, com ACK perdido: somente publica se
            # o objeto atual for exatamente o mesmo evento e os mesmos bytes.
            if erro.response.get("Error", {}).get("Code") not in (
                    "PreconditionFailed", "412"):
                raise
            return self._conferir(metadados)
        version_id = resposta.get("VersionId")
        if self.protegido and (not version_id or version_id == "null"):
            raise ValueError("Bucket protegido nao retornou VersionId real.")
        confirmado = self._conferir(metadados, version_id)
        if self.protegido and confirmado != version_id:
            raise ValueError("Objeto protegido nao confirmado.")
        return confirmado
