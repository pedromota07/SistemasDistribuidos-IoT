"""Consulta e auditoria da associação ambiental persistida de uma fotografia.

O navegador nunca fala com o InfluxDB: a API devolve o snapshot guardado no PostgreSQL (o que foi
enviado) e, sob pedido, confere se os mesmos pontos estão no bucket de metadados.
"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
import psycopg

from auth_service.consulta_painel import utc_texto
from auth_service.destino_metadados_influx import ConfiguracaoDestino, FalhaDestino, conferir, obter_destino
from auth_service.fotografias import FalhaFotografia
from auth_service.permissoes import exigir_consulta_fotografias
from auth_service.politica_temporal import ConfiguracaoPoliticaInvalida, PoliticaTemporal, instante_referencia
from auth_service.servico_fotografias import obter_servico_fotografias
from auth_service.sincronizacao_metadados import RepositorioAssociacoes

router = APIRouter(tags=["fotografias e analises"])
VERIFICACAO_POR_CODIGO = {"destino_nao_configurado": "destino_nao_configurado",
                          "acesso_leitura_recusado": "acesso_recusado", "bucket_inacessivel_leitura": "acesso_recusado"}


def destino_configurado():
    """A API só audita: basta a credencial de LEITURA do bucket de metadados (nunca a de escrita)."""
    try:
        ConfiguracaoDestino.ambiente(exigir_escrita=False)
        return True
    except FalhaDestino:
        return False


def resumo_linha(linha):
    return {"versao_politica": linha["versao_politica"], "estado": linha["estado"], "tentativas": linha["tentativas"],
            "erro_codigo": linha["erro_codigo"], "proxima_execucao": utc_texto(linha["proxima_execucao"]),
            "calculado_em": utc_texto(linha["calculado_em"]), "sincronizado_em": utc_texto(linha["sincronizado_em"]),
            "criado_em": utc_texto(linha["criado_em"])}


def verificar_no_influx(snapshot):
    if snapshot is None:
        return {"verificacao": "sem_snapshot", "codigo": None}
    try:
        destino = obter_destino(exigir_escrita=False)
        pontos = destino.ler(snapshot["foto"]["foto_id"], snapshot["versao_politica"], int(snapshot["instante_ponto_ns"]))
    except FalhaDestino as falha:
        return {"verificacao": VERIFICACAO_POR_CODIGO.get(falha.codigo, "indisponivel"), "codigo": falha.codigo}
    if not pontos:
        return {"verificacao": "ausente", "codigo": None}
    return {"verificacao": "confirmada" if conferir(snapshot, pontos) else "divergente", "codigo": None}


@router.get("/api/fotografias/{foto_id}/associacao-ambiental",
            summary="Associação da foto com as leituras de sensores mais próximas (persistida) e estado da sincronização")
def consultar_associacao(
    foto_id: UUID,
    verificar_influx: Annotated[bool, Query(description="Confere no bucket de metadados os pontos enviados.")] = False,
    usuario=Depends(exigir_consulta_fotografias),
):
    foto = obter_servico_fotografias().obter(foto_id)
    try:
        politica = PoliticaTemporal.ambiente()
    except ConfiguracaoPoliticaInvalida:
        raise HTTPException(status_code=503, detail="Política temporal mal configurada.") from None
    try:
        linhas = RepositorioAssociacoes().obter(foto_id)
    except psycopg.Error:
        raise FalhaFotografia("registro_pendente", 503) from None
    vigente = next((linha for linha in linhas if linha["versao_politica"] == politica.versao), None)
    referencia = instante_referencia(foto, politica)
    snapshot = vigente["resultado"] if vigente else None
    return {
        "foto_id": str(foto_id),
        "politica": politica.descrever(),
        "horario": {"fonte_horario": foto["fonte_horario"], "utilizavel": referencia.utilizavel,
                    "instante_referencia": utc_texto(referencia.instante_utc),
                    "confiabilidade": referencia.confiabilidade, "motivo": referencia.motivo,
                    "enviada_em": utc_texto(foto["enviada_em"])},
        "sincronizacao": ({**resumo_linha(vigente), "destino_configurado": destino_configurado()} if vigente else
                          {"versao_politica": politica.versao, "estado": "nao_enfileirada", "tentativas": 0,
                           "erro_codigo": None, "proxima_execucao": None, "calculado_em": None, "sincronizado_em": None,
                           "criado_em": None, "destino_configurado": destino_configurado()}),
        "associacao": snapshot,
        "persistencia_influx": verificar_no_influx(snapshot) if verificar_influx else None,
        "versoes_anteriores": [resumo_linha(linha) for linha in linhas if linha["versao_politica"] != politica.versao],
    }
