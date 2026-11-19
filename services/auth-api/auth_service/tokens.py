"""Emissão e validação separadas de JWT humano e OAuth2 de serviço."""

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
        "tipo": "servico",
    }
    return jwt.encode(claims, config.jwt_secret, algorithm="HS256")


def verificar_token(config: Configuracao, token: str) -> dict:
    claims = jwt.decode(
        token,
        config.jwt_secret,
        algorithms=["HS256"],
        audience=config.audience,
        issuer=config.issuer,
        options={"require": ["iss", "aud", "sub", "iat", "nbf", "exp", "jti", "scope", "tipo"]},
        leeway=0,
    )
    if claims["tipo"] != "servico" or claims["sub"] != config.client_id:
        raise jwt.InvalidTokenError("Sujeito desconhecido.")
    if not isinstance(claims["scope"], str):
        raise jwt.InvalidTokenError("Escopos invalidos.")
    scopes = claims["scope"].split()
    if not scopes or len(scopes) != len(set(scopes)) or set(scopes) - ESCOPOS_DISPONIVEIS.keys():
        raise jwt.InvalidTokenError("Escopos invalidos.")
    return claims


# Tokens humanos têm chave, audiencia e contrato distintos do OAuth2 legado.
from dataclasses import field
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class ConfiguracaoUsuarios:
    segredo: str = field(repr=False)
    emissor: str = "sd-iot-usuarios"
    audiencia: str = "sd-iot-pessoas"
    duracao_minutos: int = 15

    def validar(self):
        if len(self.segredo) < 64 or self.segredo.startswith("substituir-"):
            raise ValueError("Segredo humano ausente ou inadequado.")
        if not self.emissor or not self.audiencia or not 1 <= self.duracao_minutos <= 30:
            raise ValueError("Configuração de token humano inválida.")


@lru_cache
def configuracao_usuarios():
    configuracao = ConfiguracaoUsuarios(
        segredo=Path("/run/secrets/segredo_jwt_usuarios").read_text(encoding="utf-8").strip(),
        emissor=os.getenv("EMISSOR_JWT_USUARIOS", "sd-iot-usuarios"),
        audiencia=os.getenv("AUDIENCIA_JWT_USUARIOS", "sd-iot-pessoas"),
        duracao_minutos=int(os.getenv("TEMPO_EXPIRACAO_TOKEN_MINUTOS", "15")),
    )
    configuracao.validar()
    if configuracao.segredo == os.getenv("AUTH_JWT_SECRET") or configuracao.audiencia == os.getenv("AUTH_AUDIENCE"):
        raise ValueError("Tokens humanos e de serviço precisam de chave e audiência distintas.")
    return configuracao


def emitir_token_usuario(configuracao, usuario, instante=None):
    configuracao.validar()
    instante = instante or datetime.now(timezone.utc)
    if instante.tzinfo is None:
        raise ValueError("Instante precisa conter fuso.")
    dados = {
        "iss": configuracao.emissor, "aud": configuracao.audiencia,
        "sub": str(usuario["identificador"]), "tipo": "usuario", "papel": usuario["papel"],
        "versao": usuario["versao_token"], "jti": str(uuid.uuid4()),
        "iat": instante, "nbf": instante,
        "exp": instante + timedelta(minutes=configuracao.duracao_minutos),
    }
    return jwt.encode(dados, configuracao.segredo, algorithm="HS256")


def verificar_token_usuario(configuracao, token_acesso):
    dados = jwt.decode(
        token_acesso, configuracao.segredo, algorithms=["HS256"],
        audience=configuracao.audiencia, issuer=configuracao.emissor, leeway=0,
        options={"require": ["iss", "aud", "sub", "tipo", "papel", "versao", "iat", "nbf", "exp", "jti"]},
    )
    if dados["tipo"] != "usuario" or dados["papel"] not in ("cliente", "administrador"):
        raise jwt.InvalidTokenError("Tipo de identidade inválido.")
    for campo in ("iat", "nbf", "exp", "versao"):
        if type(dados[campo]) is not int or dados[campo] <= 0:
            raise jwt.InvalidTokenError("Claim numérica inválida.")
    if not dados["iat"] <= dados["nbf"] < dados["exp"] or dados["exp"] - dados["iat"] > configuracao.duracao_minutos * 60:
        raise jwt.InvalidTokenError("Intervalo de validade inválido.")
    try:
        for campo in ("sub", "jti"):
            if str(uuid.UUID(dados[campo])) != dados[campo]:
                raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise jwt.InvalidTokenError("Identificador inválido.") from None
    return dados
