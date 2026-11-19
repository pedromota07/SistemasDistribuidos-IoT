"""Identidade humana e autorização com estado atual obtido do banco."""
from typing import Annotated
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt

from auth_service.banco_dados import obter_repositorio
from auth_service.tokens import configuracao_usuarios, verificar_token_usuario

esquema_humano = HTTPBearer(auto_error=False, scheme_name="UsuarioHumano")


def nao_autenticado():
    return HTTPException(status_code=401, detail="Autenticação inválida ou expirada.",
                         headers={"WWW-Authenticate": "Bearer"})


def obter_usuario_atual(
    credencial: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_humano)],
    repositorio=Depends(obter_repositorio), configuracao=Depends(configuracao_usuarios),
):
    if credencial is None:
        raise nao_autenticado()
    try:
        dados = verificar_token_usuario(configuracao, credencial.credentials)
    except jwt.PyJWTError:
        raise nao_autenticado() from None
    usuario = repositorio.obter_por_identificador(dados["sub"])
    if not usuario or not usuario["ativo"] or usuario["versao_token"] != dados["versao"]:
        raise nao_autenticado()
    return usuario


def exigir_administrador(usuario=Depends(obter_usuario_atual)):
    if usuario["papel"] != "administrador":
        raise HTTPException(status_code=403, detail="Operação exclusiva de administrador.")
    return usuario


def exigir_consulta_sensores(usuario=Depends(obter_usuario_atual)):
    if usuario["papel"] not in ("cliente", "administrador"):
        raise HTTPException(status_code=403, detail="Papel sem permissão de consulta.")
    return usuario


def exigir_consulta_fotografias(usuario=Depends(obter_usuario_atual)):
    # Envio é exclusivo de administrador (exigir_administrador); consulta vale para os dois papéis.
    if usuario["papel"] not in ("cliente", "administrador"):
        raise HTTPException(status_code=403, detail="Papel sem permissão de consulta.")
    return usuario
