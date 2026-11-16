"""API OAuth2 de cliente de serviço, com tokens JWT de curta duração."""

from contextlib import asynccontextmanager
from functools import lru_cache
import secrets
from typing import Annotated

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, Security, status
from fastapi.openapi.models import OAuthFlows as OAuthFlowsModel
from fastapi.security import HTTPBasic, HTTPBasicCredentials, OAuth2, SecurityScopes
from fastapi.security.utils import get_authorization_scheme_param
import jwt

from auth_service.tokens import (
    Configuracao, DURACAO_SEGUNDOS, ESCOPO_ADMIN, ESCOPO_LEITURA,
    ESCOPOS_CONCEDIDOS_CLIENTE, ESCOPOS_DISPONIVEIS, emitir_token, verificar_token,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Recusa iniciar com credenciais ausentes ou demonstrativas.
    Configuracao.ambiente()
    yield


app = FastAPI(
    title="Autenticação de serviços — IoT",
    description="Fluxo OAuth2 client_credentials para o ambiente local acadêmico.",
    version="0.1.0",
    lifespan=lifespan,
)
cliente_basico = HTTPBasic(auto_error=False)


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
