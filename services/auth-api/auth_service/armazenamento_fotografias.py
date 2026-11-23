"""Acesso S3 ao SeaweedFS com duas identidades distintas e sem privilégio administrativo.

- escrita (`uploader`, ação `Write:<bucket>`): a API usa `PutObject` condicional;
- leitura (`reader`, ação `Read:<bucket>`): a API usa `GetObject` para conferir e baixar.

O módulo não cria bucket, não altera política e não chama DeleteObject.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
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
    bucket_protegido: str | None = None
    retencao_dias: int | None = None

    def __post_init__(self):
        destino = urlsplit(self.endpoint)
        # Gateway interno da rede Docker; sem credencial, caminho ou query na URL.
        if (destino.scheme not in ("http", "https") or not destino.hostname or destino.username
                or destino.password or destino.path not in ("", "/") or destino.query or destino.fragment
                or not PADRAO_BUCKET.fullmatch(self.bucket) or not PADRAO_PREFIXO.fullmatch(self.prefixo)
                or self.escrita == self.leitura):
            raise FalhaFotografia("armazenamento_nao_configurado", 503)
        if self.bucket_protegido is None and self.retencao_dias is None:
            return
        if (not self.bucket_protegido or not PADRAO_BUCKET.fullmatch(self.bucket_protegido)
                or self.bucket_protegido == self.bucket or not self.retencao_dias or self.retencao_dias < 1):
            raise FalhaFotografia("armazenamento_nao_configurado", 503)

    @classmethod
    def ambiente(cls):
        dias = os.getenv("RETENCAO_FOTOGRAFIAS_DIAS", "")
        try:
            retencao = int(dias) if dias else None
        except ValueError:
            raise FalhaFotografia("armazenamento_nao_configurado", 503) from None
        return cls(os.getenv("ENDPOINT_S3_FOTOGRAFIAS", "http://seaweedfs:8333"),
                   os.getenv("BUCKET_FOTOGRAFIAS", "fotos-dev"),
                   os.getenv("PREFIXO_OBJETOS_FOTOGRAFIAS", "originais"),
                   Credencial.de_arquivo(SEGREDO_ESCRITA), Credencial.de_arquivo(SEGREDO_LEITURA),
                   os.getenv("BUCKET_FOTOGRAFIAS_PROTEGIDAS") or None, retencao)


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


def versao_valida(versao):
    return (isinstance(versao, str) and 0 < len(versao) <= 1024
            and versao == versao.strip() and versao != "null")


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

    def gravar(self, chave, conteudo, mime, foto_id, sha256, *, bucket=None):
        try:
            resposta = self.escrita.put_object(Bucket=self.configuracao.bucket if bucket is None else bucket,
                                              Key=chave, Body=conteudo,
                                              ContentType=mime, ContentLength=len(conteudo),
                                              Metadata={"foto-id": str(foto_id), "sha256": sha256},
                                              IfNoneMatch="*")
        except ClientError as erro:
            if estado_http_s3(erro) == 412:
                raise ObjetoExistente() from None
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        except (BotoCoreError, OSError):
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        if bucket is not None:
            versao = resposta.get("VersionId")
            if not versao_valida(versao):
                raise FalhaFotografia("inconsistencia_armazenamento", 500)
            return versao
        return None

    def conferir(self, chave, tamanho, sha256, *, bucket=None, versao=None, foto_id=None, retencao_desde=None):
        """Confere os bytes reais, além dos metadados gravados pelo uploader."""
        try:
            resposta, conteudo = self._ler_objeto(chave, tamanho, bucket, versao)
        except FalhaFotografia as erro:
            if erro.codigo == "objeto_ausente":
                return False
            raise
        metadados = resposta.get("Metadata", {})
        return (len(conteudo) == tamanho and resposta.get("ContentLength") == tamanho
                and metadados.get("sha256") == sha256
                and (bucket is None or metadados.get("foto-id") == str(foto_id))
                and hashlib.sha256(conteudo).hexdigest() == sha256
                and (retencao_desde is None or self._retencao_confere(resposta, retencao_desde)))

    def _retencao_confere(self, resposta, inicio):
        dias = self.configuracao.retencao_dias
        fim = resposta.get("ObjectLockRetainUntilDate")
        # O SeaweedFS inicia a retenção antes de publicar o LastModified do PUT.
        # O horário de recebimento é registrado antes do PUT, com comparação em segundos.
        return (dias is not None and resposta.get("ObjectLockMode") == "COMPLIANCE"
                and fim is not None and fim > datetime.now(timezone.utc)
                and (fim - inicio.replace(microsecond=0)).days >= dias)

    def recuperar_versao(self, registro, catalogo):
        """Procura uma única versão íntegra e retida para a chave exata da reserva."""
        bucket, chave = registro["bucket_objeto"], registro["chave_objeto"]
        if bucket != self.configuracao.bucket_protegido:
            raise FalhaFotografia("armazenamento_nao_configurado", 503)
        encontrada = None
        try:
            paginas = catalogo.get_paginator("list_object_versions").paginate(
                Bucket=bucket, Prefix=chave, PaginationConfig={"PageSize": 100}
            )
            for indice, pagina in enumerate(paginas):
                if indice >= 10:
                    raise FalhaFotografia("registro_pendente", 503)
                for item in pagina.get("Versions", ()):
                    versao = item.get("VersionId")
                    if (item["Key"] != chave or item["Size"] != registro["tamanho_bytes"]
                            or not versao_valida(versao)):
                        continue
                    if self.conferir(chave, registro["tamanho_bytes"], registro["sha256"],
                                     bucket=bucket, versao=versao, foto_id=registro["foto_id"],
                                     retencao_desde=registro["enviada_em"]):
                        if encontrada is not None and encontrada != versao:
                            raise FalhaFotografia("registro_pendente", 503)
                        encontrada = versao
        except (BotoCoreError, ClientError, OSError):
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        return encontrada

    def ler(self, chave, tamanho_esperado, *, bucket=None, versao=None):
        _, conteudo = self._ler_objeto(chave, tamanho_esperado, bucket, versao)
        return conteudo

    def _ler_objeto(self, chave, tamanho_esperado, bucket, versao):
        if (bucket is None and versao is not None) or (bucket is not None and not versao_valida(versao)):
            raise FalhaFotografia("inconsistencia_armazenamento", 500)
        opcoes = {"VersionId": versao} if bucket is not None else {}
        try:
            resposta = self.leitura.get_object(Bucket=self.configuracao.bucket if bucket is None else bucket,
                                               Key=chave, **opcoes)
            corpo = resposta["Body"]
            try:
                if bucket is not None and resposta.get("VersionId") != versao:
                    raise FalhaFotografia("inconsistencia_armazenamento", 500)
                conteudo = corpo.read(tamanho_esperado + 1)
            finally:
                corpo.close()
        except ClientError as erro:
            if estado_http_s3(erro) == 404:
                raise FalhaFotografia("objeto_ausente", 500) from None
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        except (BotoCoreError, OSError):
            raise FalhaFotografia("armazenamento_indisponivel", 503) from None
        return resposta, conteudo
