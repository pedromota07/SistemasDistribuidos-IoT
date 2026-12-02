"""Contrato temporal de leitura: instantes precisos, sem interpolar medições."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

CAMPOS_PERMITIDOS = ("temperature", "humidity", "pressure", "rssi")
UNIDADES_PREVISTAS = {"temperature": "°C", "humidity": "%", "pressure": "Pa", "rssi": None}
NANOS_POR_SEGUNDO = 1_000_000_000
EPOCA = datetime(1970, 1, 1, tzinfo=timezone.utc)
PADRAO_INSTANTE = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})")


class FalhaConsulta(Exception):
    """Somente códigos internos constantes; nunca transportar a resposta externa."""

    def __init__(self, codigo, estado_http=502):
        self.codigo = codigo
        self.estado_http = estado_http
        super().__init__(codigo)


def instante_em_nanos(valor):
    correspondencia = PADRAO_INSTANTE.fullmatch(valor)
    if not correspondencia or correspondencia[3] == "-00:00":
        raise ValueError("Informe data RFC3339 com fuso explícito conhecido.")
    fuso = correspondencia[3]
    if fuso != "Z" and (int(fuso[1:3]) > 23 or int(fuso[4:6]) > 59):
        raise ValueError("Fuso inválido.")
    instante = datetime.fromisoformat(correspondencia[1] + fuso.replace("Z", "+00:00"))
    intervalo = instante.astimezone(timezone.utc) - EPOCA
    nanos = (intervalo.days * 86400 + intervalo.seconds) * 1_000_000_000
    nanos += int((correspondencia[2] or "").ljust(9, "0"))
    if not -(2**63) < nanos < 2**63 - 1:
        raise ValueError("Instante fora do intervalo suportado pelo InfluxDB.")
    return nanos


def instante_utc(nanos):
    segundos, fracao = divmod(nanos, 1_000_000_000)
    instante = EPOCA + timedelta(seconds=segundos)
    sufixo = ("." + f"{fracao:09d}".rstrip("0")) if fracao else ""
    return instante.strftime("%Y-%m-%dT%H:%M:%S") + sufixo + "Z"


@dataclass(frozen=True)
class IntervaloConsulta:
    inicio_ns: int
    fim_ns: int

    @classmethod
    def criar(cls, inicio, fim, janela_dias):
        intervalo = cls(instante_em_nanos(inicio), instante_em_nanos(fim))
        if not 0 < intervalo.fim_ns - intervalo.inicio_ns <= janela_dias * 86400 * 1_000_000_000:
            raise ValueError("Intervalo inválido ou maior que a janela permitida.")
        return intervalo


class ParametrosConsulta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inicio: str
    fim: str
    resolucao: Literal["auto", "bruta", "agregada"] = "auto"


class LeituraSensor(BaseModel):
    instante: str
    campo: str
    valor: float | int | None
    marcadores: dict[str, str | None]


class AgregacaoSensores(BaseModel):
    metodo: Literal["media"]
    janela_segundos: int


class RespostaSensores(BaseModel):
    inicio: str
    fim: str
    leituras: list[LeituraSensor]
    quantidade: int
    limite: int
    campos_consultados: list[str]
    campos_ausentes: list[str]
    unidades: dict[str, str | None]
    unidades_confirmadas: bool
    origem: Literal["remota", "simulada"] = "remota"
    resolucao: Literal["bruta", "agregada"] = "bruta"
    agregacao: AgregacaoSensores | None = None
    identificador_requisicao: str


def montar_resposta(intervalo, leituras, configuracao, identificador, janela_segundos=None):
    presentes = {leitura["campo"] for leitura in leituras}
    return {
        "inicio": instante_utc(intervalo.inicio_ns), "fim": instante_utc(intervalo.fim_ns),
        "leituras": leituras, "quantidade": len(leituras), "limite": configuracao.limite,
        "campos_consultados": list(configuracao.campos),
        "campos_ausentes": [campo for campo in configuracao.campos if campo not in presentes],
        "unidades": {campo: UNIDADES_PREVISTAS[campo] if configuracao.unidades_confirmadas else None
                     for campo in configuracao.campos},
        "unidades_confirmadas": configuracao.unidades_confirmadas,
        "origem": getattr(configuracao, "origem", "remota"),
        "resolucao": "bruta" if janela_segundos is None else "agregada",
        "agregacao": None if janela_segundos is None else {"metodo": "media", "janela_segundos": janela_segundos},
        "identificador_requisicao": identificador,
    }
