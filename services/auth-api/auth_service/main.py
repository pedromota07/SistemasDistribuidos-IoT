"""Autenticação humana e OAuth2 de serviço, com identidades e tokens separados."""

from contextlib import asynccontextmanager
from functools import lru_cache
import secrets
import logging
import time
from typing import Annotated

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, Security, status
from fastapi.openapi.models import OAuthFlows as OAuthFlowsModel
from fastapi.security import HTTPBasic, HTTPBasicCredentials, OAuth2, SecurityScopes
from fastapi.security.utils import get_authorization_scheme_param
import jwt
import psycopg
from uuid import UUID, uuid4
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from auth_service.banco_dados import obter_repositorio
from auth_service.usuarios import EntradaLogin, CriacaoUsuario, AlteracaoUsuario, UsuarioPublico, UsuarioDuplicado
from auth_service.senhas import gerar_hash_senha, verificar_senha, hash_ficticio
from auth_service.permissoes import (
    obter_usuario_atual, exigir_administrador, exigir_consulta_fotografias, exigir_consulta_sensores, nao_autenticado,
)
from auth_service.cliente_influxdb import obter_cliente_leitura, janela_consulta
from auth_service.consulta_sensores import (
    FalhaConsulta, IntervaloConsulta, ParametrosConsulta, RespostaSensores, montar_resposta,
)
from fastapi import Query, Header
from fastapi.concurrency import run_in_threadpool
from auth_service.fotografias import (
    FalhaFotografia, FotografiaPublica, MENSAGENS, ler_fotografia_multipart,
)
from auth_service.servico_fotografias import obter_servico_fotografias
from auth_service.consulta_analises import AnalisePublica, obter_repositorio_analises
from auth_service.repositorio_fotografias import PADRAO_VERSAO_PIPELINE, versao_pipeline_configurada
import base64
from auth_service.limitacao import LimiteExcedido, obter_limitador
from auth_service.tokens import configuracao_usuarios, emitir_token_usuario

from auth_service.tokens import (
    Configuracao, DURACAO_SEGUNDOS, ESCOPO_ADMIN, ESCOPO_LEITURA,
    ESCOPOS_CONCEDIDOS_CLIENTE, ESCOPOS_DISPONIVEIS, emitir_token, verificar_token,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Recusa iniciar com credenciais ausentes ou demonstrativas.
    Configuracao.ambiente()
    configuracao_usuarios()
    versao_pipeline_configurada()
    hash_ficticio()
    yield


app = FastAPI(
    title="Autenticação de usuários e serviços — IoT",
    description="Login humano e OAuth2 de aplicação separados; ambiente local acadêmico.",
    version="0.2.0",
    lifespan=lifespan,
)
cliente_basico = HTTPBasic(auto_error=False)


def recurso_registrado(caminho):
    if caminho == "/api/sensores/leituras":
        return "consulta_sensores"
    if caminho == "/api/fotografias" or caminho.startswith("/api/fotografias/"):
        return "fotografias"
    return None


@app.middleware("http")
async def registrar_consulta(requisicao: Request, proximo):
    recurso = recurso_registrado(requisicao.url.path)
    if recurso is None:
        return await proximo(requisicao)
    identificador = str(uuid4())
    requisicao.state.identificador_consulta = identificador
    inicio = time.monotonic()
    resposta = await proximo(requisicao)
    resposta.headers["X-Identificador-Requisicao"] = identificador
    resposta.headers["Cache-Control"] = "no-store"
    # Somente método, estado, duração e identificador: nunca token, nome de arquivo ou chave S3.
    logging.getLogger("uvicorn.error").info(
        "%s metodo=%s estado=%s duracao_ms=%.1f identificador=%s",
        recurso, requisicao.method, resposta.status_code, (time.monotonic() - inicio) * 1000, identificador,
    )
    return resposta


@app.exception_handler(FalhaFotografia)
async def erro_fotografia(requisicao: Request, erro: FalhaFotografia):
    corpo = {"codigo": erro.codigo, "mensagem": MENSAGENS.get(erro.estado_http, "Operação não concluída."),
             "identificador_requisicao": getattr(requisicao.state, "identificador_consulta", None)}
    if erro.foto_id:
        corpo["foto_id"] = str(erro.foto_id)
    return JSONResponse(status_code=erro.estado_http, content={"detail": corpo})


ESQUEMA_ENVIO_FOTOGRAFIA = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["arquivo"],
    "properties": {"arquivo": {"type": "string", "format": "binary",
                               "description": "Uma fotografia JPEG ou PNG original, até 8 MiB."}},
}}}}}


@app.post("/api/fotografias", response_model=FotografiaPublica, status_code=201,
          summary="Enviar fotografia original (administrador)", openapi_extra=ESQUEMA_ENVIO_FOTOGRAFIA,
          responses={200: {"description": "Repetição idempotente: fotografia já registrada"}})
async def enviar_fotografia(
    requisicao: Request, resposta: Response, administrador=Depends(exigir_administrador),
    chave_idempotencia: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    # A autenticação/autorização já ocorreu: o corpo só é lido para administradores.
    envio = await ler_fotografia_multipart(requisicao)
    servico = obter_servico_fotografias()
    registro, criado = await run_in_threadpool(servico.enviar, administrador, envio, chave_idempotencia)
    resposta.status_code = 201 if criado else 200
    resposta.headers["Location"] = f"/api/fotografias/{registro['foto_id']}"
    return FotografiaPublica.de_registro(registro)


@app.get("/api/fotografias/{foto_id}", response_model=FotografiaPublica,
         summary="Consultar metadados de uma fotografia")
def consultar_fotografia(foto_id: UUID, usuario=Depends(exigir_consulta_fotografias)):
    return FotografiaPublica.de_registro(obter_servico_fotografias().obter(foto_id))


@app.get("/api/fotografias/{foto_id}/analise", response_model=AnalisePublica,
         summary="Consultar estado e resultado da análise (YOLOv8 + Tesseract) já persistidos")
def consultar_analise(
    foto_id: UUID,
    versao_pipeline: str | None = Query(default=None, pattern=f"^{PADRAO_VERSAO_PIPELINE.pattern}$",
                                       description="Versão exata a consultar. O padrão é a versão ativa."),
    usuario=Depends(exigir_consulta_fotografias),
):
    # Somente leitura do PostgreSQL: nenhuma inferência é disparada por esta rota.
    analise = obter_repositorio_analises().obter(foto_id, versao_pipeline)
    if analise is None:
        raise FalhaFotografia("fotografia_inexistente", 404)
    return analise


@app.get("/api/fotografias/{foto_id}/arquivo", summary="Baixar os bytes originais da fotografia",
         response_class=Response, responses={200: {"content": {"image/jpeg": {}, "image/png": {}}}})
def baixar_fotografia(foto_id: UUID, usuario=Depends(exigir_consulta_fotografias)):
    registro, conteudo = obter_servico_fotografias().ler_arquivo(foto_id)
    extensao = registro["chave_objeto"].rsplit(".", 1)[-1]
    return Response(content=conteudo, media_type=registro["mime"], headers={
        "Content-Disposition": f'attachment; filename="{registro["foto_id"]}.{extensao}"',
        "ETag": f'"{registro["sha256"]}"',
        "Repr-Digest": "sha-256=:" + base64.b64encode(bytes.fromhex(registro["sha256"])).decode() + ":",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


@app.exception_handler(FalhaConsulta)
async def erro_consulta(requisicao: Request, erro: FalhaConsulta):
    return JSONResponse(status_code=erro.estado_http, content={"detail": {
        "codigo": erro.codigo,
        "mensagem": "Reduza o intervalo de consulta." if erro.estado_http == 422 else "Consulta à origem não concluída.",
        "identificador_requisicao": getattr(requisicao.state, "identificador_consulta", None),
    }})


@app.get("/api/sensores/leituras", response_model=RespostaSensores,
         summary="Consultar medições por período, exclusivamente em leitura")
def consultar_leituras(requisicao: Request, parametros: Annotated[ParametrosConsulta, Query()],
                      usuario=Depends(exigir_consulta_sensores)):
    if any(len(requisicao.query_params.getlist(nome)) != 1 for nome in ("inicio", "fim")):
        raise HTTPException(status_code=422, detail="Informe uma única ocorrência de início e fim.")
    try:
        intervalo = IntervaloConsulta.criar(parametros.inicio, parametros.fim, janela_consulta())
    except (ValueError, OverflowError):
        raise HTTPException(status_code=422, detail="Datas ou intervalo inválidos; use fuso explícito e janela permitida.") from None
    cliente = obter_cliente_leitura()
    leituras = cliente.consultar_medicoes(intervalo)
    return montar_resposta(intervalo, leituras, cliente.configuracao, requisicao.state.identificador_consulta)


@app.exception_handler(RequestValidationError)
async def erro_validacao(requisicao, erro):
    # FastAPI normalmente inclui input nos erros; nunca devolver a senha recebida.
    return JSONResponse(status_code=422, content={"detail": "Dados de entrada inválidos."})


@app.exception_handler(psycopg.Error)
async def erro_banco(requisicao, erro):
    return JSONResponse(status_code=503, content={"detail": "Serviço de usuários temporariamente indisponível."})


def limitar_login(requisicao: Request, limitador=Depends(obter_limitador)):
    origem = requisicao.client.host if requisicao.client else "desconhecida"
    try:
        limitador.registrar(origem)
    except LimiteExcedido:
        raise HTTPException(status_code=429, detail="Limite de tentativas atingido. Aguarde um minuto.",
                            headers={"Retry-After": "60"}) from None


@app.post("/autenticacao/entrar", dependencies=[Depends(limitar_login)])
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


@app.get("/usuarios/eu", response_model=UsuarioPublico)
def consultar_proprio_usuario(usuario=Depends(obter_usuario_atual)):
    return usuario


@app.post("/usuarios", response_model=UsuarioPublico, status_code=201)
def criar_usuario(dados_entrada: CriacaoUsuario, administrador=Depends(exigir_administrador),
                  repositorio=Depends(obter_repositorio)):
    try:
        return repositorio.criar(dados_entrada.nome_usuario,
                                 gerar_hash_senha(dados_entrada.senha.get_secret_value()), dados_entrada.papel)
    except UsuarioDuplicado:
        raise HTTPException(status_code=409, detail="Nome de usuário já cadastrado.") from None


@app.patch("/usuarios/{identificador}", response_model=UsuarioPublico)
def alterar_usuario(identificador: UUID, dados_entrada: AlteracaoUsuario,
                    administrador=Depends(exigir_administrador), repositorio=Depends(obter_repositorio)):
    if str(administrador["identificador"]) == str(identificador):
        raise HTTPException(status_code=409, detail="Administrador não altera o próprio estado ou papel por esta rota.")
    usuario = repositorio.alterar_estado(identificador, dados_entrada.ativo, dados_entrada.papel)
    if usuario is None:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    return usuario


class BearerClientCredentials(OAuth2):
    """Interpreta o header Bearer sem modificar o fluxo OAuth2 no OpenAPI."""

    async def __call__(self, request: Request) -> str | None:
        authorization = request.headers.get("Authorization")
        scheme, param = get_authorization_scheme_param(authorization)
        if not authorization or scheme.lower() != "bearer" or not param:
            return None
        return param


esquema_oauth2 = BearerClientCredentials(
    flows=OAuthFlowsModel(
        clientCredentials={
            "tokenUrl": "/oauth/token",
            "scopes": ESCOPOS_DISPONIVEIS,
        }
    ),
    auto_error=False,
)


@lru_cache
def configuracao() -> Configuracao:
    return Configuracao.ambiente()


def credencial_valida(credenciais: HTTPBasicCredentials | None, config: Configuracao) -> bool:
    if credenciais is None:
        return False
    identificador_correto = secrets.compare_digest(
        credenciais.username.encode("utf-8"), config.client_id.encode("utf-8")
    )
    segredo_correto = secrets.compare_digest(
        credenciais.password.encode("utf-8"), config.client_secret.encode("utf-8")
    )
    return identificador_correto and segredo_correto


def erro_credencial():
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Credenciais de cliente inválidas.",
        headers={"WWW-Authenticate": 'Basic realm="iot-local"'},
    )


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok"}


@app.post("/oauth/token")
def obter_token(
    response: Response,
    credenciais: Annotated[HTTPBasicCredentials | None, Depends(cliente_basico)],
    grant_type: Annotated[str, Form()],
    scope: Annotated[str, Form()] = "",
):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    config = configuracao()
    if not credencial_valida(credenciais, config):
        erro_credencial()
    if grant_type != "client_credentials":
        raise HTTPException(
            status_code=400, detail="grant_type não suportado (use client_credentials)."
        )
    solicitados = scope.split() if scope else [ESCOPO_LEITURA]
    if not solicitados or len(solicitados) != len(set(solicitados)):
        raise HTTPException(status_code=400, detail="Escopos inválidos.")
    if set(solicitados) - ESCOPOS_CONCEDIDOS_CLIENTE:
        raise HTTPException(status_code=400, detail="Escopo não autorizado para o cliente.")
    token = emitir_token(config, solicitados)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": DURACAO_SEGUNDOS,
        "scope": " ".join(sorted(solicitados)),
    }


def cliente_atual(
    security_scopes: SecurityScopes,
    token: Annotated[str | None, Depends(esquema_oauth2)],
) -> dict:
    autenticar = 'Bearer scope="' + security_scopes.scope_str + '"'
    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token Bearer necessário.",
            headers={"WWW-Authenticate": autenticar},
        )
    try:
        claims = verificar_token(configuracao(), token)
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido ou expirado.",
            headers={"WWW-Authenticate": autenticar},
        ) from None
    concedidos = set(claims["scope"].split())
    if set(security_scopes.scopes) - concedidos:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Escopo insuficiente.",
            headers={"WWW-Authenticate": autenticar},
        )
    return claims


@app.get("/api/protegido")
def recurso_protegido(
    claims: Annotated[dict, Security(cliente_atual, scopes=[ESCOPO_LEITURA])],
):
    return {"acesso": "autorizado", "cliente_id": claims["sub"], "escopos": claims["scope"].split()}


@app.get("/api/administracao")
def recurso_administrativo(
    claims: Annotated[dict, Security(cliente_atual, scopes=[ESCOPO_ADMIN])],
):
    return {"acesso": "autorizado", "cliente_id": claims["sub"]}
