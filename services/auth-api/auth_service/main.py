"""Autenticação humana e OAuth2 de serviço, com identidades e tokens separados."""

from contextlib import asynccontextmanager
from functools import lru_cache
import logging
import secrets
import time
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import psycopg

from auth_service.fotografias import FalhaFotografia, MENSAGENS
from auth_service.consulta_sensores import FalhaConsulta
from auth_service.repositorio_fotografias import versao_pipeline_configurada
from auth_service.senhas import hash_ficticio
from auth_service.tokens import (
    Configuracao, DURACAO_SEGUNDOS, ESCOPO_LEITURA,
    ESCOPOS_CONCEDIDOS_CLIENTE, emitir_token, configuracao_usuarios,
)
from auth_service.rotas_fotografias import router as router_fotografias
from auth_service.rotas_sensores import router as router_sensores
from auth_service.rotas_usuarios import router as router_usuarios
from auth_service.rotas_painel import router as router_painel
from auth_service.rotas_associacao import router as router_associacao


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
    if caminho in ("/api/painel/resumo", "/api/historico-integrado", "/api/sistema/estado"):
        return "interface_web"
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



@app.exception_handler(FalhaConsulta)
async def erro_consulta(requisicao: Request, erro: FalhaConsulta):
    return JSONResponse(status_code=erro.estado_http, content={"detail": {
        "codigo": erro.codigo,
        "mensagem": "Reduza o intervalo de consulta." if erro.estado_http == 422 else "Consulta à origem não concluída.",
        "identificador_requisicao": getattr(requisicao.state, "identificador_consulta", None),
    }})



@app.exception_handler(RequestValidationError)
async def erro_validacao(requisicao, erro):
    # FastAPI normalmente inclui input nos erros; nunca devolver a senha recebida.
    return JSONResponse(status_code=422, content={"detail": "Dados de entrada inválidos."})


@app.exception_handler(psycopg.Error)
async def erro_banco(requisicao, erro):
    return JSONResponse(status_code=503, content={"detail": "Serviço de usuários temporariamente indisponível."})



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
# Rotas de negocio mantidas em modulos pequenos, sem dependencias circulares.
app.include_router(router_usuarios)
app.include_router(router_fotografias)
app.include_router(router_sensores)
app.include_router(router_painel)
app.include_router(router_associacao)
