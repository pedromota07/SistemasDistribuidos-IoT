"""Rotas de leitura para a interface web: galeria, resumo, histórico integrado e estado."""
from datetime import datetime, timedelta, timezone
import logging
import os
import threading
import time
from typing import Annotated, Literal

from dataclasses import replace

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
import psycopg

from auth_service.cliente_influxdb import ConfiguracaoLeitura, ClienteInfluxLeitura, janela_consulta
from auth_service.consulta_painel import (
    CursorInvalido, EstadoAnalise, EstadoArmazenamento, OrdenacaoFotografias, PaginaFotografias,
    obter_repositorio_painel, utc_texto,
)
from auth_service.consulta_sensores import FalhaConsulta, IntervaloConsulta, instante_em_nanos, montar_resposta
from auth_service.historico_integrado import REGRA_CORRELACAO, correlacionar, nanos_de_datetime
from auth_service.permissoes import exigir_administrador, exigir_consulta_fotografias, exigir_consulta_sensores
from auth_service.politica_temporal import ConfiguracaoPoliticaInvalida, PoliticaTemporal, instante_referencia
from auth_service.sincronizacao_metadados import RepositorioAssociacoes

router = APIRouter(tags=["interface web"])
registro_log = logging.getLogger("uvicorn.error")
VARIAVEIS_ORIGEM = ("URL_INFLUX_LEITURA", "ORGANIZACAO_INFLUX_LEITURA", "BUCKET_INFLUX_LEITURA",
                    "MEDICAO_INFLUX_LEITURA", "TOKEN_INFLUX_LEITURA")


def instante_parametro(valor, nome):
    if valor is None:
        return None
    try:
        nanos = instante_em_nanos(valor)
    except (ValueError, OverflowError):
        raise HTTPException(status_code=422, detail=f"Parâmetro {nome} inválido; use RFC 3339 com fuso.") from None
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=nanos // 1000)


def origem_configurada():
    return all(os.getenv(nome, "") for nome in VARIAVEIS_ORIGEM)


def origem_declarada():
    return os.getenv("ORIGEM_INFLUX_LEITURA", "remota") if origem_configurada() else None


@router.get("/api/fotografias", response_model=PaginaFotografias,
            summary="Listar fotografias (paginação por cursor, mais recentes primeiro)")
def listar_fotografias(
    limite: Annotated[int, Query(ge=1, le=100)] = 24,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    ordenar: OrdenacaoFotografias = "enviada_em",
    estado_armazenamento: EstadoArmazenamento | None = None,
    estado_analise: EstadoAnalise | None = None,
    inicio: Annotated[str | None, Query(max_length=40)] = None,
    fim: Annotated[str | None, Query(max_length=40)] = None,
    usuario=Depends(exigir_consulta_fotografias),
):
    inicio_dt, fim_dt = instante_parametro(inicio, "inicio"), instante_parametro(fim, "fim")
    if inicio_dt and fim_dt and inicio_dt >= fim_dt:
        raise HTTPException(status_code=422, detail="O início deve ser anterior ao fim.")
    try:
        return obter_repositorio_painel().listar_fotografias(
            limite=limite, cursor=cursor, ordenacao=ordenar, estado_armazenamento=estado_armazenamento,
            estado_analise=estado_analise, inicio=inicio_dt, fim=fim_dt)
    except CursorInvalido:
        raise HTTPException(status_code=422, detail="Cursor de paginação inválido.") from None


@router.get("/api/painel/resumo", summary="Indicadores agregados reais para a visão geral")
def resumo_painel(usuario=Depends(exigir_consulta_fotografias)):
    repositorio = obter_repositorio_painel()
    dados = repositorio.resumo()
    return {
        "gerado_em": utc_texto(datetime.now(timezone.utc)),
        "versao_pipeline": repositorio.versao_pipeline,
        "fotografias": {"total": sum(dados["armazenamento"].values()),
                        "por_estado_armazenamento": dados["armazenamento"],
                        "por_estado_analise": dados["analise"],
                        "por_fonte_horario": dados["fonte_horario"],
                        "ultima_enviada_em": utc_texto(dados["ultima_fotografia_enviada_em"])},
        "ultimas_tarefas": [{"foto_id": str(t["foto_id"]), "versao_pipeline": t["versao_pipeline"],
                             "estado": t["estado"], "tentativas": t["tentativas"], "erro_codigo": t["erro_codigo"],
                             "criado_em": utc_texto(t["criado_em"]), "concluido_em": utc_texto(t["concluido_em"]),
                             "atualizado_em": utc_texto(t["atualizado_em"])} for t in dados["ultimas_tarefas"]],
        "sensores": {"origem_configurada": origem_configurada(), "origem": origem_declarada()},
    }


@router.get("/api/historico-integrado", summary="Sensores e fotografias de um período, com correlação temporal explícita")
def historico_integrado(
    requisicao: Request,
    inicio: Annotated[str, Query(max_length=40)],
    fim: Annotated[str, Query(max_length=40)],
    tolerancia_segundos: Annotated[int, Query(ge=0, le=3600)] = 600,
    usuario=Depends(exigir_consulta_sensores),
):
    try:
        intervalo = IntervaloConsulta.criar(inicio, fim, janela_consulta())
    except (ValueError, OverflowError):
        raise HTTPException(status_code=422, detail="Datas ou intervalo inválidos; use fuso explícito e janela permitida.") from None
    inicio_dt, fim_dt = instante_parametro(inicio, "inicio"), instante_parametro(fim, "fim")
    try:
        politica = PoliticaTemporal.ambiente()
    except ConfiguracaoPoliticaInvalida:
        raise HTTPException(status_code=503, detail="Política temporal mal configurada.") from None
    # Mesma regra de fonte de horário da associação persistida; a tolerância é a pedida na consulta.
    politica_consulta = replace(politica, tolerancia_segundos=tolerancia_segundos)
    com_horario, com_horario_truncado, sem_horario, sem_horario_truncado = (
        obter_repositorio_painel().fotografias_no_periodo(
            inicio_dt, fim_dt, correlacionar_navegador=politica.correlacionar_navegador))
    referencias = {str(foto.foto_id): instante_referencia(foto, politica_consulta) for foto in com_horario}
    identificador = requisicao.state.identificador_consulta
    margem = tolerancia_segundos * 1_000_000_000
    # Leituras até a tolerância fora da janela permitem correlacionar fotos próximas das bordas.
    intervalo_sensores = IntervaloConsulta(intervalo.inicio_ns - margem, intervalo.fim_ns + margem)
    sensores = {"estado": "indisponivel", "codigo": None, "origem": origem_declarada(), "consulta": None}
    leituras, campos = [], []
    try:
        configuracao = ConfiguracaoLeitura.ambiente()
        cliente = ClienteInfluxLeitura(configuracao)
        serie, janela = cliente.consultar_serie(intervalo_sensores)
        # Em períodos densos o gráfico usa médias, mas a correspondência usa os pontos brutos
        # imediatamente antes e depois do instante de referência de cada foto (política temporal).
        leituras = serie if janela is None else cliente.consultar_vizinhas(
            [nanos_de_datetime(referencia.instante_utc) for referencia in referencias.values()
             if referencia.utilizavel], margem)
        campos = list(configuracao.campos)
        sensores.update(estado="disponivel", origem=configuracao.origem,
                        consulta=montar_resposta(intervalo_sensores, serie, configuracao, identificador, janela))
    except FalhaConsulta as falha:
        sensores.update(estado="nao_configurado" if falha.codigo == "origem_nao_configurada" else "indisponivel",
                        codigo=falha.codigo)
    return {
        "inicio": utc_texto(inicio_dt), "fim": utc_texto(fim_dt),
        "tolerancia_segundos": tolerancia_segundos, "regra_correlacao": REGRA_CORRELACAO,
        "sensores": sensores,
        "fotografias": [item.model_dump(mode="json") for item in com_horario],
        "fotografias_truncadas": com_horario_truncado,
        "fotografias_sem_horario_confiavel": [item.model_dump(mode="json") for item in sem_horario],
        "fotografias_sem_horario_truncadas": sem_horario_truncado,
        "correspondencias": [
            {**item, "instante_referencia": utc_texto(referencias[item["foto_id"]].instante_utc),
             "confiabilidade_horario": referencias[item["foto_id"]].confiabilidade}
            for item in correlacionar(com_horario, leituras, campos, tolerancia_segundos,
                                      instante_de=lambda foto: referencias[str(foto.foto_id)].instante_utc)
        ] if campos else [],
        "politica_horario": {"correlacionar_horario_navegador": politica.correlacionar_navegador,
                             "persistencia": politica.descrever()},
        "sincronizacao": sincronizacao_das_fotos([*com_horario, *sem_horario], politica.versao),
        "identificador_requisicao": identificador,
    }


def sincronizacao_das_fotos(fotos, versao_politica):
    """Estado da associação persistida (versão vigente) de cada foto; ausência é informada como tal."""
    try:
        estados = RepositorioAssociacoes().estados([str(foto.foto_id) for foto in fotos], versao_politica)
    except (psycopg.Error, OSError):
        return {"disponivel": False, "versao_politica": versao_politica, "fotos": {}}
    return {"disponivel": True, "versao_politica": versao_politica, "fotos": {
        str(foto.foto_id): ({"estado": linha["estado"], "erro_codigo": linha["erro_codigo"],
                             "estado_associacao": linha["estado_associacao"]}
                            if (linha := estados.get(str(foto.foto_id))) else {"estado": "nao_enfileirada",
                                                                              "erro_codigo": None, "estado_associacao": None})
        for foto in fotos}}


EstadoComponente = Literal["saudavel", "indisponivel", "nao_configurado", "desconhecido"]
_cache_estado = {"instante": 0.0, "valor": None}
_trava_estado = threading.Lock()
INTERVALO_CACHE_ESTADO = 15


def verificar_componentes():
    agora = utc_texto(datetime.now(timezone.utc))
    repositorio = obter_repositorio_painel()
    componentes = {"api": {"estado": "saudavel", "verificado_em": agora}}
    fila = ultima = None
    try:
        repositorio.verificar_banco()
        componentes["banco_metadados"] = {"estado": "saudavel", "verificado_em": agora}
        fila, ultima = repositorio.ultima_conclusao()
    except Exception:
        componentes["banco_metadados"] = {"estado": "indisponivel", "verificado_em": agora}
    componentes["armazenamento_fotografias"] = {"estado": "desconhecido", "verificado_em": agora}
    if ultima:
        try:
            from auth_service.servico_fotografias import obter_servico_fotografias
            armazenamento = obter_servico_fotografias().armazenamento
            opcoes = {"VersionId": ultima["versao_objeto"]} if ultima["bucket_objeto"] else {}
            armazenamento.leitura.head_object(Bucket=ultima["bucket_objeto"] or armazenamento.configuracao.bucket,
                                              Key=ultima["chave_objeto"], **opcoes)
            componentes["armazenamento_fotografias"]["estado"] = "saudavel"
        except Exception:
            componentes["armazenamento_fotografias"]["estado"] = "indisponivel"
    if not origem_configurada():
        componentes["origem_sensores"] = {"estado": "nao_configurado", "verificado_em": agora, "origem": None}
    else:
        estado, origem = "indisponivel", origem_declarada()
        try:
            configuracao = ConfiguracaoLeitura.ambiente()
            fim = time.time_ns()
            ClienteInfluxLeitura(configuracao).consultar_medicoes(IntervaloConsulta(fim - 60_000_000_000, fim))
            estado = "saudavel"
        except FalhaConsulta as falha:
            estado = "saudavel" if falha.codigo == "limite_leituras_excedido" else "indisponivel"
        componentes["origem_sensores"] = {"estado": estado, "verificado_em": agora, "origem": origem}
    # Sem sinal de vida do worker no banco: nunca afirmar que está saudável.
    componentes["worker_analise"] = {
        "estado": "desconhecido", "verificado_em": agora,
        "ultima_conclusao_em": utc_texto(fila["concluido"]) if fila else None,
        "tarefas_na_fila": fila["fila"] if fila else None,
        "tarefas_com_erro": fila["erros"] if fila else None,
        "versao_pipeline": repositorio.versao_pipeline,
    }
    return {"verificado_em": agora, "intervalo_cache_segundos": INTERVALO_CACHE_ESTADO, "componentes": componentes}


@router.get("/api/sistema/estado", summary="Estado sanitizado dos componentes (administrador)")
async def estado_sistema(administrador=Depends(exigir_administrador)):
    with _trava_estado:
        if _cache_estado["valor"] and time.monotonic() - _cache_estado["instante"] < INTERVALO_CACHE_ESTADO:
            return _cache_estado["valor"]
    valor = await run_in_threadpool(verificar_componentes)
    with _trava_estado:
        _cache_estado.update(instante=time.monotonic(), valor=valor)
    return valor
