"""Leitura S3 do original com a identidade `reader`. Não existe método de escrita ou exclusão."""
import hashlib

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from analise_imagens.falhas import FalhaPermanente, FalhaTransitoria


def criar_cliente_leitura(endpoint, chave, segredo):
    return boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1",
                        aws_access_key_id=chave, aws_secret_access_key=segredo,
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                      connect_timeout=3, read_timeout=15,
                                      retries={"max_attempts": 2, "mode": "standard"}))


class LeitorFotografias:
    def __init__(self, cliente, bucket):
        self.cliente = cliente
        self.bucket = bucket

    def ler(self, fotografia):
        """Baixa o original e confere tamanho e SHA-256 com o PostgreSQL antes de analisar."""
        chave, tamanho, resumo = fotografia["chave_objeto"], fotografia["tamanho_bytes"], fotografia["sha256"]
        try:
            resposta = self.cliente.get_object(Bucket=self.bucket, Key=chave)
            corpo = resposta["Body"]
            try:
                conteudo = corpo.read(tamanho + 1)   # nunca lê além do tamanho registrado + 1
            finally:
                corpo.close()
        except ClientError as erro:
            estado = erro.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if estado == 404:
                raise FalhaPermanente("objeto_ausente") from None
            if estado == 403:
                raise FalhaPermanente("acesso_objeto_negado") from None
            raise FalhaTransitoria("armazenamento_indisponivel") from None
        except (BotoCoreError, OSError):
            raise FalhaTransitoria("armazenamento_indisponivel") from None
        if len(conteudo) != tamanho or hashlib.sha256(conteudo).hexdigest() != resumo:
            # Objeto divergente do registrado: não analisar e não tocar no objeto.
            raise FalhaPermanente("objeto_divergente")
        return conteudo
