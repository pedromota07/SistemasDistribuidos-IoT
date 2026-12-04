"""Rotas de fotos e análises. Somente a API orquestra upload e consulta."""
import base64
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from auth_service.fotografias import (
    CABECALHO_HORARIO_DECLARADO, FotografiaPublica, FalhaFotografia, ler_fotografia_multipart,
)
from auth_service.permissoes import exigir_administrador, exigir_consulta_fotografias
from auth_service.servico_fotografias import obter_servico_fotografias
from auth_service.consulta_analises import AnalisePublica, obter_repositorio_analises
from auth_service.repositorio_fotografias import PADRAO_VERSAO_PIPELINE

router = APIRouter(tags=["fotografias e analises"])

ESQUEMA_ENVIO_FOTOGRAFIA = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["arquivo"],
    "properties": {"arquivo": {"type": "string", "format": "binary",
                               "description": "Uma fotografia JPEG ou PNG original, até 8 MiB."}},
}}}}}


@router.post("/api/fotografias", response_model=FotografiaPublica, status_code=201,
          summary="Enviar fotografia original (administrador)", openapi_extra=ESQUEMA_ENVIO_FOTOGRAFIA,
          responses={200: {"description": "Repetição idempotente: fotografia já registrada"}})
async def enviar_fotografia(
    requisicao: Request, resposta: Response, administrador=Depends(exigir_administrador),
    chave_idempotencia: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    horario_declarado: Annotated[str | None, Header(
        alias=CABECALHO_HORARIO_DECLARADO,   # tamanho e formato validados no serviço (erro com código próprio)
        description="Somente para quadro capturado pela câmera no navegador: instante do quadro em RFC 3339 "
                    "com fuso explícito (ex.: 2026-12-02T14:03:21.120-03:00). Registrado como "
                    "`navegador_declarado`; recusado (422) se o arquivo tiver horário EXIF.",
    )] = None,
):
    # A autenticação/autorização já ocorreu: o corpo só é lido para administradores.
    envio = await ler_fotografia_multipart(requisicao)
    servico = obter_servico_fotografias()
    registro, criado = await run_in_threadpool(servico.enviar, administrador, envio, chave_idempotencia,
                                               horario_declarado)
    resposta.status_code = 201 if criado else 200
    resposta.headers["Location"] = f"/api/fotografias/{registro['foto_id']}"
    return FotografiaPublica.de_registro(registro)


@router.get("/api/fotografias/{foto_id}", response_model=FotografiaPublica,
         summary="Consultar metadados de uma fotografia")
def consultar_fotografia(foto_id: UUID, usuario=Depends(exigir_consulta_fotografias)):
    return FotografiaPublica.de_registro(obter_servico_fotografias().obter(foto_id))


@router.get("/api/fotografias/{foto_id}/analise", response_model=AnalisePublica,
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


@router.get("/api/fotografias/{foto_id}/arquivo", summary="Baixar os bytes originais da fotografia",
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
