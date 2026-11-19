"""Contratos humanos; respostas públicas nunca incluem hash de senha."""
from datetime import datetime
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, SecretStr, field_validator


def normalizar_login(nome_usuario: str) -> str:
    nome_usuario = nome_usuario.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,64}", nome_usuario):
        raise ValueError("Login deve ter de 3 a 64 caracteres ASCII: letras, números, ponto, hífen ou sublinhado.")
    return nome_usuario


class EntradaLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nome_usuario: str
    senha: SecretStr

    @field_validator("nome_usuario")
    @classmethod
    def validar_login(cls, valor):
        return normalizar_login(valor)

    @field_validator("senha")
    @classmethod
    def validar_tamanho_senha(cls, valor):
        if not 1 <= len(valor.get_secret_value().encode("utf-8")) <= 72:
            raise ValueError("Senha fora do limite de bytes permitido.")
        return valor


class CriacaoUsuario(EntradaLogin):
    papel: Literal["cliente", "administrador"] = "cliente"

    @field_validator("senha")
    @classmethod
    def validar_senha_criacao(cls, valor):
        if len(valor.get_secret_value()) < 12:
            raise ValueError("A senha precisa ter ao menos 12 caracteres.")
        return valor


class AlteracaoUsuario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ativo: bool
    papel: Literal["cliente", "administrador"]


class UsuarioPublico(BaseModel):
    identificador: UUID
    nome_usuario: str
    papel: Literal["cliente", "administrador"]
    ativo: bool
    criado_em: datetime
    atualizado_em: datetime


class UsuarioDuplicado(Exception):
    """Login já cadastrado, sem expor a exceção SQL."""


class AdministradorExistente(Exception):
    """Bootstrap não pode ser usado depois do primeiro administrador."""
