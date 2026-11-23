"""Login humano e administracao de contas."""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request, Response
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


@router.patch("/usuarios/{identificador}", response_model=UsuarioPublico)
def alterar_usuario(identificador: UUID, dados_entrada: AlteracaoUsuario,
                    administrador=Depends(exigir_administrador), repositorio=Depends(obter_repositorio)):
    if str(administrador["identificador"]) == str(identificador):
        raise HTTPException(status_code=409, detail="Administrador não altera o próprio estado ou papel por esta rota.")
    usuario = repositorio.alterar_estado(identificador, dados_entrada.ativo, dados_entrada.papel)
    if usuario is None:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    return usuario
