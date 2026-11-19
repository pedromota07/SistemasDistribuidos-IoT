"""bcrypt com custo 12 e rejeição explícita acima de 72 bytes UTF-8."""
from functools import lru_cache
import secrets
import bcrypt


def gerar_hash_senha(senha: str) -> str:
    dados = senha.encode("utf-8")
    if len(senha) < 12 or len(dados) > 72:
        raise ValueError("Senha exige 12 caracteres e no máximo 72 bytes UTF-8.")
    return bcrypt.hashpw(dados, bcrypt.gensalt(rounds=12)).decode("ascii")


@lru_cache
def hash_ficticio() -> str:
    # Mesmo custo para login desconhecido; não corresponde a uma conta/padrão.
    return gerar_hash_senha(secrets.token_hex(24))


def verificar_senha(senha: str, senha_hash: str) -> bool:
    dados = senha.encode("utf-8")
    if not 1 <= len(dados) <= 72:
        return False
    try:
        return bcrypt.checkpw(dados, senha_hash.encode("ascii"))
    except (ValueError, UnicodeError):
        return False
