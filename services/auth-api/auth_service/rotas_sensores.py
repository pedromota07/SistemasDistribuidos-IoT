"""Consulta somente leitura ao InfluxDB remoto, quando configurado."""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from auth_service.permissoes import exigir_consulta_sensores
from auth_service.cliente_influxdb import obter_cliente_leitura, janela_consulta
from auth_service.consulta_sensores import (
    IntervaloConsulta, ParametrosConsulta, RespostaSensores, montar_resposta,
)

router = APIRouter(tags=["sensores"])

@router.get("/api/sensores/leituras", response_model=RespostaSensores,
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
