"""Acesso S3 ao SeaweedFS com duas identidades distintas e sem privilégio administrativo.

- escrita (`uploader`, ação `Write:<bucket>`): somente `PutObject` condicional;
- leitura (`reader`, ação `Read:<bucket>`): `HeadObject` e `GetObject`.

O módulo não cria bucket, não altera política e não chama DeleteObject.
"""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from auth_service.fotografias import FalhaFotografia

PADRAO_BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
PADRAO_PREFIXO = re.compile(r"[a-z0-9][a-z0-9-]{0,62}(/[a-z0-9][a-z0-9-]{0,62}){0,4}")
SEGREDO_ESCRITA = "/run/secrets/seaweed_escrita_fotografias"
SEGREDO_LEITURA = "/run/secrets/seaweed_leitura_fotografias"


class ObjetoExistente(Exception):
    """PutObject condicional recusado (412): a chave já tem conteúdo; conferir antes de concluir."""


@dataclass(frozen=True)
class Credencial:
    chave_acesso: str = field(repr=False)
    chave_secreta: str = field(repr=False)

    @classmethod
    def de_arquivo(cls, caminho):
        try:
            dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
            credencial = cls(dados["accessKey"], dados["secretKey"])
        except (OSError, ValueError, KeyError, TypeError):
            raise FalhaFotografia("armazenamento_nao_configurado", 503) from None
        if not all(isinstance(v, str) and 16 <= len(v) <= 256 for v in (credencial.chave_acesso, credencial.chave_secreta)):
            raise FalhaFotografia("armazenamento_nao_configurado", 503)
        return credencial


@dataclass(frozen=True)
class ConfiguracaoArmazenamento:
    endpoint: str
    bucket: str
    prefixo: str
    escrita: Credencial = field(repr=False)
    leitura: Credencial = field(repr=False)

    def __post_init__(self):
        destino = urlsplit(self.endpoint)
        # Gateway interno da rede Docker; sem credencial, caminho ou query na URL.
        if (destino.scheme not in ("http", "https") or not destino.hostname or destino.username
                or destino.password or destino.path not in ("", "/") or destino.query or destino.fragment
                or not PADRAO_BUCKET.fullmatch(self.bucket) or not PADRAO_PREFIXO.fullmatch(self.prefixo)
                or self.escrita == self.leitura):
            raise FalhaFotografia("armazenamento_nao_configurado", 503)

    @classmethod
    def ambiente(cls):
        return cls(os.getenv("ENDPOINT_S3_FOTOGRAFIAS", "http://seaweedfs:8333"),
                   os.getenv("BUCKET_FOTOGRAFIAS", "fotos-dev"),
                   os.getenv("PREFIXO_OBJETOS_FOTOGRAFIAS", "originais"),
                   Credencial.de_arquivo(SEGREDO_ESCRITA), Credencial.de_arquivo(SEGREDO_LEITURA))


def criar_cliente_s3(configuracao, credencial):
    return boto3.client(
        "s3", endpoint_url=configuracao.endpoint, region_name="us-east-1",
        aws_access_key_id=credencial.chave_acesso, aws_secret_access_key=credencial.chave_secreta,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      connect_timeout=3, read_timeout=15,
                      # Retentativas limitadas; o PUT condicional torna a repetição segura.
                      retries={"max_attempts": 2, "mode": "standard"}),
    )


def estado_http_s3(erro):
    return erro.response.get("ResponseMetadata", {}).get("HTTPStatusCode")


class ArmazenamentoFotografias:
    def __init__(self, configuracao, cliente_escrita=None, cliente_leitura=None):
        self.configuracao = configuracao
        self.escrita = cliente_escrita or criar_cliente_s3(configuracao, configuracao.escrita)
        self.leitura = cliente_leitura or criar_cliente_s3(configuracao, configuracao.leitura)

    def montar_chave(self, usuario_id, foto_id, extensao):
        # Partes geradas pelo servidor e revalidadas; nenhum dado do nome do arquivo enviado.
        usuario_id, foto_id = str(usuario_id), str(foto_id)
        for parte in (usuario_id, foto_id):
            if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", parte):
                raise FalhaFotografia("inconsistencia_interna", 500)
        if extensao not in ("jpg", "png"):
            raise FalhaFotografia("inconsistencia_interna", 500)
        return f"{self.configuracao.prefixo}/{usuario_id}/{foto_id}.{extensao}"

    def gravar(self, chave, conteudo, mime, foto_id, sha256):
        try:
            self.escrita.put_object(Bucket=self.configuracao.bucket, Key=chave, Body=conteudo,
                                    ContentType=mime, ContentLength=len(conteudo),
                                    Metadata={"foto-id": str(foto_id), "sha256": sha256},
                                    IfNoneMatch="*")
        except ClientError as erro:
            if estado_http_s3(erro) == 412:
                raise ObjetoExistente() from None
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        except (BotoCoreError, OSError):
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None

    def conferir(self, chave, tamanho, sha256):
        """True se o objeto existe com o mesmo tamanho e o SHA-256 gravado nos metadados."""
        try:
            resposta = self.leitura.head_object(Bucket=self.configuracao.bucket, Key=chave)
        except ClientError as erro:
            if estado_http_s3(erro) == 404:
                return False
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        except (BotoCoreError, OSError):
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        return resposta.get("ContentLength") == tamanho and resposta.get("Metadata", {}).get("sha256") == sha256

    def ler(self, chave, tamanho_esperado):
        try:
            resposta = self.leitura.get_object(Bucket=self.configuracao.bucket, Key=chave)
            corpo = resposta["Body"]
            try:
                conteudo = corpo.read(tamanho_esperado + 1)
            finally:
                corpo.close()
        except ClientError as erro:
            if estado_http_s3(erro) == 404:
                raise FalhaFotografia("objeto_ausente", 500) from None
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        except (BotoCoreError, OSError):
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        return conteudo
