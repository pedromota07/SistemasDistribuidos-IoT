"""Emissão e validação de JWT para clientes de serviço (OAuth2 client credentials)."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
import re
import uuid

import jwt


ESCOPO_LEITURA = "sensores:ler"
ESCOPO_ADMIN = "sensores:administrar"
ESCOPOS_DISPONIVEIS = {
    ESCOPO_LEITURA: "Consultar recursos protegidos de sensores",
    ESCOPO_ADMIN: "Administrar recursos protegidos",
}
ESCOPOS_CONCEDIDOS_CLIENTE = {ESCOPO_LEITURA}
DURACAO_SEGUNDOS = 900


@dataclass(frozen=True)
class Configuracao:
    client_id: str
    client_secret: str
    jwt_secret: str
    issuer: str
    audience: str

    @classmethod
    def ambiente(cls):
        config = cls(
            client_id=os.environ["AUTH_CLIENT_ID"],
            client_secret=os.environ["AUTH_CLIENT_SECRET"],
            jwt_secret=os.environ["AUTH_JWT_SECRET"],
            issuer=os.environ["AUTH_ISSUER"],
            audience=os.environ["AUTH_AUDIENCE"],
        )
        config.validar()
        return config

    def validar(self):
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", self.client_id):
            raise ValueError("AUTH_CLIENT_ID invalido.")
        if len(self.client_secret) < 32 or self.client_secret.startswith("substituir-"):
            raise ValueError("AUTH_CLIENT_SECRET deve ser forte e privado.")
        if len(self.jwt_secret) < 64 or self.jwt_secret.startswith("substituir-"):
            raise ValueError("AUTH_JWT_SECRET deve ser forte e privado.")
        if not self.issuer or not self.audience:
            raise ValueError("AUTH_ISSUER e AUTH_AUDIENCE sao obrigatorios.")


def emitir_token(config: Configuracao, escopos: list[str], instante: datetime | None = None) -> str:
    if not escopos or set(escopos) - ESCOPOS_CONCEDIDOS_CLIENTE:
        raise ValueError("Escopo solicitado nao permitido.")
    instante = instante or datetime.now(timezone.utc)
    if instante.tzinfo is None:
        raise ValueError("Instante precisa conter timezone.")
    instante = instante.astimezone(timezone.utc)
    claims = {
        "iss": config.issuer,
        "aud": config.audience,
        "sub": config.client_id,
        "iat": instante,
        "nbf": instante,
        "exp": instante + timedelta(seconds=DURACAO_SEGUNDOS),
        "jti": str(uuid.uuid4()),
        "scope": " ".join(sorted(set(escopos))),
    }
    return jwt.encode(claims, config.jwt_secret, algorithm="HS256")


def verificar_token(config: Configuracao, token: str) -> dict:
    claims = jwt.decode(
        token,
        config.jwt_secret,
        algorithms=["HS256"],
        audience=config.audience,
        issuer=config.issuer,
        options={"require": ["iss", "aud", "sub", "iat", "nbf", "exp", "jti", "scope"]},
        leeway=0,
    )
    if claims["sub"] != config.client_id:
        raise jwt.InvalidTokenError("Sujeito desconhecido.")
    if not isinstance(claims["scope"], str):
        raise jwt.InvalidTokenError("Escopos invalidos.")
    scopes = claims["scope"].split()
    if not scopes or len(scopes) != len(set(scopes)) or set(scopes) - ESCOPOS_DISPONIVEIS.keys():
        raise jwt.InvalidTokenError("Escopos invalidos.")
    return claims
