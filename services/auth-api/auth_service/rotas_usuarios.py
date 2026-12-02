"""Login humano e administracao de contas."""
import base64
import binascii
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from auth_service.banco_dados import obter_repositorio
from auth_service.usuarios import (
    EntradaLogin, CriacaoUsuario, AlteracaoUsuario, UsuarioPublico, UsuarioDuplicado,
)
from auth_service.senhas import gerar_hash_senha, verificar_senha, hash_ficticio
from auth_service.permissoes import (
    obter_usuario_atual, exigir_administrador, nao_autenticado,
)
from auth_service.limitacao import LimiteExcedido, obter_limitador
from auth_service.tokens import configuracao_usuarios, emitir_token_usuario

router = APIRouter(tags=["usuarios e autenticacao"])

def limitar_login(requisicao: Request, limitador=Depends(obter_limitador)):
    origem = requisicao.client.host if requisicao.client else "desconhecida"
    try:
        limitador.registrar(origem)
    except LimiteExcedido:
        raise HTTPException(status_code=429, detail="Limite de tentativas atingido. Aguarde um minuto.",
                            headers={"Retry-After": "60"}) from None


@router.post("/autenticacao/entrar", dependencies=[Depends(limitar_login)])
def entrar(dados_entrada: EntradaLogin, resposta: Response,
           repositorio=Depends(obter_repositorio), configuracao_humana=Depends(configuracao_usuarios)):
    usuario = repositorio.obter_por_login(dados_entrada.nome_usuario)
    senha_hash = usuario["senha_hash"] if usuario else hash_ficticio()
    senha_correta = verificar_senha(dados_entrada.senha.get_secret_value(), senha_hash)
    if not usuario or not senha_correta or not usuario["ativo"]:
        raise nao_autenticado()
    resposta.headers["Cache-Control"] = "no-store"
    resposta.headers["Pragma"] = "no-cache"
    token_acesso = emitir_token_usuario(configuracao_humana, usuario)
    return {"access_token": token_acesso, "token_type": "bearer",
            "expires_in": configuracao_humana.duracao_minutos * 60}


@router.get("/usuarios/eu", response_model=UsuarioPublico)
def consultar_proprio_usuario(usuario=Depends(obter_usuario_atual)):
    return usuario


@router.post("/usuarios", response_model=UsuarioPublico, status_code=201)
def criar_usuario(dados_entrada: CriacaoUsuario, administrador=Depends(exigir_administrador),
                  repositorio=Depends(obter_repositorio)):
    try:
        return repositorio.criar(dados_entrada.nome_usuario,
                                 gerar_hash_senha(dados_entrada.senha.get_secret_value()), dados_entrada.papel)
    except UsuarioDuplicado:
        raise HTTPException(status_code=409, detail="Nome de usuário já cadastrado.") from None


class PaginaUsuarios(BaseModel):
    itens: list[UsuarioPublico]
    proximo_cursor: str | None
    limite: int


def codificar_cursor_usuario(usuario):
    texto = f"{usuario['criado_em'].astimezone(timezone.utc).isoformat()}|{usuario['identificador']}"
    return base64.urlsafe_b64encode(texto.encode()).decode().rstrip("=")


def decodificar_cursor_usuario(cursor):
    try:
        criado, identificador = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode().split("|")
        instante = datetime.fromisoformat(criado)
        if instante.tzinfo is None:
            raise ValueError()
        return instante, UUID(identificador)
    except (ValueError, binascii.Error, UnicodeError):
        raise HTTPException(status_code=422, detail="Cursor de paginação inválido.") from None


@router.get("/usuarios", response_model=PaginaUsuarios, summary="Listar contas (administrador)")
def listar_usuarios(limite: Annotated[int, Query(ge=1, le=100)] = 50,
                    cursor: Annotated[str | None, Query(max_length=256)] = None,
                    papel: Literal["cliente", "administrador"] | None = None, ativo: bool | None = None,
                    administrador=Depends(exigir_administrador), repositorio=Depends(obter_repositorio)):
    apos = decodificar_cursor_usuario(cursor) if cursor else None
    linhas = list(repositorio.listar(limite=limite, apos=apos, papel=papel, ativo=ativo))
    proximo = None
    if len(linhas) > limite:
        linhas = linhas[:limite]
        proximo = codificar_cursor_usuario(linhas[-1])
    return PaginaUsuarios(itens=[UsuarioPublico.model_validate(dict(l)) for l in linhas],
                          proximo_cursor=proximo, limite=limite)


@router.patch("/usuarios/{identificador}", response_model=UsuarioPublico)
def alterar_usuario(identificador: UUID, dados_entrada: AlteracaoUsuario,
                    administrador=Depends(exigir_administrador), repositorio=Depends(obter_repositorio)):
    if str(administrador["identificador"]) == str(identificador):
        raise HTTPException(status_code=409, detail="Administrador não altera o próprio estado ou papel por esta rota.")
    usuario = repositorio.alterar_estado(identificador, dados_entrada.ativo, dados_entrada.papel)
    if usuario is None:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    return usuario
