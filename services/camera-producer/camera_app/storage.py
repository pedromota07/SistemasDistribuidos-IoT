"""Armazenamento privado no MinIO via API compatível com S3."""

import boto3
from botocore.config import Config


class Armazenamento:
    def __init__(self, endpoint: str, usuario: str, senha: str):
        if not endpoint or not usuario or not senha:
            raise ValueError("Configuracao do MinIO incompleta.")
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=usuario,
            aws_secret_access_key=senha,
            region_name="us-east-1",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=4,
                read_timeout=8,
                retries={"max_attempts": 2, "mode": "standard"},
            ),
        )

    def enviar(self, imagem: bytes, metadados: dict) -> None:
        self.client.put_object(
            Bucket=metadados["bucket"],
            Key=metadados["object_key"],
            Body=imagem,
            ContentType=metadados["content_type"],
            Metadata={
                "event-id": metadados["event_id"],
                "sha256": metadados["sha256"],
            },
        )
