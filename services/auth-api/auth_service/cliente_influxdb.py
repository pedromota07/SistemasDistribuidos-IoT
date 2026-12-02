"""Adaptador Flux somente de consulta. Não importa o escritor do laboratório."""
import csv
from dataclasses import dataclass, field
from http.client import HTTPException
from io import StringIO
import json
import math
import os
import re
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from auth_service.consulta_sensores import (
    CAMPOS_PERMITIDOS, NANOS_POR_SEGUNDO, FalhaConsulta, IntervaloConsulta,
    instante_em_nanos, instante_utc,
)


def inteiro_configurado(nome, padrao, minimo, maximo):
    try:
        valor = int(os.getenv(nome, str(padrao)))
        if not minimo <= valor <= maximo:
            raise ValueError()
        return valor
    except ValueError:
        raise FalhaConsulta("configuracao_invalida", 503) from None


# Esquema do ingestor local de laboratório (services/sensor-ingestor): measurement único,
# campo "valor" e tag "tipo" em português. Mapeado para os mesmos campos da fonte remota.
TIPOS_LEITURA_SENSOR = {"temperatura": "temperature", "umidade": "humidity", "pressao": "pressure", "rssi": "rssi"}
UNIDADES_LEITURA_SENSOR = {"temperatura": "C", "umidade": "%", "pressao": "Pa"}
ORIGENS = ("remota", "simulada")
ESQUEMAS = ("campo_por_variavel", "leitura_sensor")
# A fonte simulada é o InfluxDB do Compose, acessado pela rede interna (sem TLS).
HOSTS_SIMULADOS = ("influxdb",)


def janela_consulta():
    return inteiro_configurado("JANELA_CONSULTA_DIAS", 7, 1, 31)


@dataclass(frozen=True)
class ConfiguracaoLeitura:
    url: str = field(repr=False)
    organizacao: str = field(repr=False)
    bucket: str = field(repr=False)
    medicao: str = field(repr=False)
    token: str = field(repr=False)
    campos: tuple = CAMPOS_PERMITIDOS
    limite: int = 1000
    timeout: int = 10
    maximo_bytes: int = 2_097_152
    unidades_confirmadas: bool = False
    origem: str = "remota"
    esquema: str = "campo_por_variavel"

    def __post_init__(self):
        try:
            if self.origem not in ORIGENS or self.esquema not in ESQUEMAS:
                raise ValueError()
            destino = urlsplit(self.url)
            # TLS obrigatório fora do loopback de testes e da fonte simulada interna do Compose.
            # Sem URL com credencial ou caminhos arbitrários.
            hosts_http = ("127.0.0.1", "localhost", "::1") + (HOSTS_SIMULADOS if self.origem == "simulada" else ())
            if (destino.scheme != "https" and not (
                destino.scheme == "http" and destino.hostname in hosts_http
            )) or not destino.hostname or destino.username or destino.password or destino.query or destino.fragment or destino.path not in ("", "/"):
                raise ValueError()
            if destino.port is not None and not 1 <= destino.port <= 65535:
                raise ValueError()
            for valor in (self.organizacao, self.bucket, self.medicao):
                # Lista conservadora impede strings/expressões Flux e interpolação ${...}.
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,127}", valor):
                    raise ValueError()
            if not re.fullmatch(r"[A-Za-z0-9_\-=]{16,1024}", self.token) or self.token.startswith("substituir-"):
                raise ValueError()
            if not self.campos or len(set(self.campos)) != len(self.campos) or set(self.campos) - set(CAMPOS_PERMITIDOS):
                raise ValueError()
            if not 1 <= self.limite <= 10000 or not 1 <= self.timeout <= 30 or not 1024 <= self.maximo_bytes <= 8_388_608:
                raise ValueError()
        except (ValueError, TypeError):
            raise FalhaConsulta("configuracao_invalida", 503) from None

    @classmethod
    def ambiente(cls):
        nomes = ("URL_INFLUX_LEITURA", "ORGANIZACAO_INFLUX_LEITURA", "BUCKET_INFLUX_LEITURA",
                 "MEDICAO_INFLUX_LEITURA", "TOKEN_INFLUX_LEITURA")
        valores = [os.getenv(nome, "") for nome in nomes]
        if not all(valores):
            raise FalhaConsulta("origem_nao_configurada", 503)
        origem = os.getenv("ORIGEM_INFLUX_LEITURA", "remota")
        esquema = os.getenv("ESQUEMA_INFLUX_LEITURA", "campo_por_variavel")
        confirmacao = os.getenv("UNIDADES_INFLUX_CONFIRMADAS", "") or (
            "true" if origem == "simulada" and esquema == "leitura_sensor" else "false")
        if confirmacao not in ("true", "false"):
            raise FalhaConsulta("configuracao_invalida", 503)
        return cls(*valores, origem=origem, esquema=esquema,
                   campos=tuple(os.getenv("CAMPOS_INFLUX_LEITURA", ",".join(CAMPOS_PERMITIDOS)).split(",")),
                   limite=inteiro_configurado("LIMITE_LEITURAS", 1000, 1, 10000),
                   timeout=inteiro_configurado("TEMPO_LIMITE_INFLUX_SEGUNDOS", 10, 1, 30),
                   maximo_bytes=inteiro_configurado("LIMITE_RESPOSTA_INFLUX_BYTES", 2_097_152, 1024, 8_388_608),
                   unidades_confirmadas=confirmacao == "true")


def consulta_base(configuracao, intervalo):
    campos = " or ".join(f'r._field == {json.dumps(campo)}' for campo in configuracao.campos)
    consulta = (f'from(bucket: {json.dumps(configuracao.bucket)})\n'
                f'  |> range(start: {instante_utc(intervalo.inicio_ns)}, stop: {instante_utc(intervalo.fim_ns)})\n'
                f'  |> filter(fn: (r) => r._measurement == {json.dumps(configuracao.medicao)})\n')
    if configuracao.esquema == "leitura_sensor":
        tipos = {tipo: campo for tipo, campo in TIPOS_LEITURA_SENSOR.items() if campo in configuracao.campos}
        filtro_tipos = []
        for tipo in tipos:
            filtro = f"r.tipo == {json.dumps(tipo)}"
            if configuracao.unidades_confirmadas and tipo in UNIDADES_LEITURA_SENSOR:
                filtro = f"({filtro} and r.unidade == {json.dumps(UNIDADES_LEITURA_SENSOR[tipo])})"
            filtro_tipos.append(filtro)
        conversao = "".join(f"if r.tipo == {json.dumps(tipo)} then {json.dumps(campo)} else "
                            for tipo, campo in tipos.items()) + '""'
        consulta += ('  |> filter(fn: (r) => r._field == "valor")\n'
                     f'  |> filter(fn: (r) => {" or ".join(filtro_tipos)})\n'
                     f'  |> map(fn: (r) => ({{r with _field: {conversao}}}))\n')
    return consulta + f'  |> filter(fn: (r) => {campos})\n'


def construir_consulta(configuracao, intervalo):
    # limit é por tabela Flux: o parser também aplica limite global e recusa excedentes.
    return consulta_base(configuracao, intervalo) + f'  |> limit(n: {configuracao.limite + 1})'


def janela_agregacao(configuracao, intervalo):
    janelas = configuracao.limite // len(configuracao.campos)
    if janelas == 0:
        raise FalhaConsulta("limite_leituras_excedido", 422)
    duracao = intervalo.fim_ns - intervalo.inicio_ns
    divisao = janelas * NANOS_POR_SEGUNDO
    return (duracao + divisao - 1) // divisao


def construir_consulta_agregada(configuracao, intervalo, segundos):
    # Uma série por campo. Alinhar a primeira janela ao início do pedido limita
    # o total de pontos, inclusive quando o intervalo não começa em segundo inteiro.
    deslocamento = intervalo.inicio_ns % (segundos * NANOS_POR_SEGUNDO)
    return consulta_base(configuracao, intervalo) + (
        '  |> filter(fn: (r) => exists r._value)\n'
        '  |> toFloat()\n'
        '  |> group(columns: ["_measurement", "_field", "_start", "_stop"])\n'
        f'  |> aggregateWindow(every: {segundos}s, offset: {deslocamento}ns, '
        'fn: mean, createEmpty: false, timeSrc: "_start")')


def construir_consulta_vizinhas(configuracao, alvos, tolerancia):
    consultas = []
    for alvo in alvos:
        for inicio, fim, seletor in ((alvo - tolerancia, alvo, "last"),
                                      (alvo, alvo + tolerancia + 1, "first")):
            if inicio >= fim:
                continue
            consultas.append(consulta_base(configuracao, IntervaloConsulta(inicio, fim)) + (
                '  |> filter(fn: (r) => exists r._value)\n'
                '  |> group(columns: ["_measurement", "_field"])\n'
                '  |> sort(columns: ["_time"])\n'
                f'  |> {seletor}()'))
    return consultas[0] if len(consultas) == 1 else "union(tables: [" + ",\n".join(consultas) + "])"


class RecusarRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Assinatura exigida pela biblioteca; não encaminhar o token para outro destino.
        return None


class ClienteInfluxLeitura:
    def __init__(self, configuracao, abrir=None):
        self.configuracao = configuracao
        self.abrir = abrir or build_opener(ProxyHandler({}), RecusarRedirecionamento()).open

    def consultar_medicoes(self, intervalo):
        return self._consultar(construir_consulta(self.configuracao, intervalo), intervalo)

    def consultar_serie(self, intervalo, resolucao="auto"):
        if resolucao != "agregada":
            try:
                return self.consultar_medicoes(intervalo), None
            except FalhaConsulta as falha:
                if resolucao != "auto" or falha.codigo not in ("limite_leituras_excedido", "resposta_externa_excessiva"):
                    raise
        segundos = janela_agregacao(self.configuracao, intervalo)
        consulta = construir_consulta_agregada(self.configuracao, intervalo, segundos)
        return self._consultar(consulta, intervalo), segundos

    def consultar_vizinhas(self, alvos, tolerancia):
        alvos = sorted(set(alvos))
        leituras = []
        # Cada alvo retorna até dois pontos por campo. Lotes mantêm a consulta Flux
        # e a resposta pequenas mesmo com muitas fotos no período.
        tamanho_lote = 12
        prazo = time.monotonic() + self.configuracao.timeout
        for i in range(0, len(alvos), tamanho_lote):
            lote = alvos[i:i + tamanho_lote]
            intervalo = IntervaloConsulta(lote[0] - tolerancia, lote[-1] + tolerancia + 1)
            consulta = construir_consulta_vizinhas(self.configuracao, lote, tolerancia)
            leituras.extend(self._consultar(consulta, intervalo, limite=2 * len(lote) * len(self.configuracao.campos),
                                           prazo=prazo))
        return leituras

    def _consultar(self, consulta, intervalo, *, limite=None, prazo=None):
        configuracao = self.configuracao
        corpo = json.dumps({"query": consulta, "type": "flux",
                            "dialect": {"header": True, "delimiter": ",",
                                        "annotations": ["datatype", "group", "default"],
                                        "dateTimeFormat": "RFC3339Nano"}}).encode("utf-8")
        requisicao = Request(configuracao.url.rstrip("/") + "/api/v2/query?" + urlencode({"org": configuracao.organizacao}),
                             data=corpo, method="POST", headers={
                                 "Authorization": "Token " + configuracao.token,
                                 "Content-Type": "application/json", "Accept": "application/csv",
                                 "Accept-Encoding": "identity",
                             })
        inicio = time.monotonic()
        prazo = inicio + configuracao.timeout if prazo is None else prazo
        if prazo <= inicio:
            raise FalhaConsulta("tempo_externo_excedido", 504)
        try:
            with self.abrir(requisicao, timeout=prazo - inicio) as resposta:
                if resposta.status != 200:
                    raise FalhaConsulta("resposta_externa_inesperada")
                tipo = resposta.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if tipo not in ("text/csv", "application/csv") or resposta.headers.get("Content-Encoding", "identity") != "identity":
                    raise FalhaConsulta("formato_externo_invalido")
                conteudo = bytearray()
                while True:
                    if time.monotonic() > prazo:
                        raise FalhaConsulta("tempo_externo_excedido", 504)
                    parte = resposta.read1(min(65536, configuracao.maximo_bytes + 1 - len(conteudo)))
                    if not parte:
                        break
                    conteudo.extend(parte)
                    if len(conteudo) > configuracao.maximo_bytes:
                        raise FalhaConsulta("resposta_externa_excessiva")
                if time.monotonic() > prazo:
                    raise FalhaConsulta("tempo_externo_excedido", 504)
            return interpretar_csv(bytes(conteudo), configuracao, intervalo, limite=limite)
        except HTTPError as erro:
            estado = erro.code
            erro.close()
            if estado in (401, 403):
                raise FalhaConsulta("acesso_origem_recusado", 503) from None
            raise FalhaConsulta("erro_http_origem", 503 if estado in (429, 503) else 502) from None
        except (TimeoutError, socket.timeout):
            raise FalhaConsulta("tempo_externo_excedido", 504) from None
        except URLError as erro:
            if isinstance(erro.reason, (TimeoutError, socket.timeout)):
                raise FalhaConsulta("tempo_externo_excedido", 504) from None
            raise FalhaConsulta("origem_indisponivel", 503) from None
        except (OSError, HTTPException):
            raise FalhaConsulta("origem_indisponivel", 503) from None


def interpretar_csv(conteudo, configuracao, intervalo, *, limite=None):
    try:
        return _interpretar_csv(conteudo.decode("utf-8-sig"), configuracao, intervalo,
                               configuracao.limite if limite is None else limite)
    except (UnicodeError, csv.Error, ValueError, OverflowError):
        raise FalhaConsulta("resposta_externa_invalida") from None


def _interpretar_csv(texto, configuracao, intervalo, limite):
    anotacoes = {}
    cabecalho = None
    registros = []
    nomes_internos = {"", "result", "table", "_start", "_stop", "_time", "_field", "_value", "_measurement"}
    for linha in csv.reader(StringIO(texto, newline=""), strict=True):
        if not linha:
            anotacoes, cabecalho = {}, None
            continue
        if linha[0].startswith("#"):
            if linha[0] not in ("#datatype", "#group", "#default"):
                raise ValueError()
            if cabecalho is not None:
                anotacoes, cabecalho = {}, None
            anotacoes[linha[0]] = linha
            continue
        if cabecalho is None:
            if "error" in linha:
                raise FalhaConsulta("erro_parcial_origem")
            cabecalho = linha
            if len(set(linha)) != len(linha) or not {"", "result", "table", "_time", "_field", "_value", "_measurement"}.issubset(linha):
                raise ValueError()
            if any(len(anotacoes.get(nome, [])) != len(linha) for nome in ("#datatype", "#group", "#default")):
                raise ValueError()
            tipos = dict(zip(linha, anotacoes["#datatype"]))
            if tipos["_time"] not in ("dateTime:RFC3339", "dateTime:RFC3339Nano") or tipos["_value"] not in ("double", "long", "unsignedLong"):
                raise ValueError()
            if any(tipos[nome] != "string" for nome in ("result", "_field", "_measurement")) or tipos["table"] != "long":
                raise ValueError()
            if any(valor not in ("true", "false") for valor in anotacoes["#group"][1:]):
                raise ValueError()
            continue
        if len(linha) != len(cabecalho) or linha[0]:
            raise ValueError()
        dados = dict(zip(cabecalho, [valor if valor != "" else padrao
                                    for valor, padrao in zip(linha, anotacoes["#default"])]))
        if dados["_field"] not in configuracao.campos or dados["_measurement"] != configuracao.medicao:
            raise ValueError()
        if not dados["table"].isdigit() or dados["result"] not in ("_result", ""):
            raise ValueError()
        instante = instante_em_nanos(dados["_time"])
        if not intervalo.inicio_ns <= instante < intervalo.fim_ns:
            raise ValueError()
        valor = None
        if dados["_value"] != "":
            valor = float(dados["_value"]) if tipos["_value"] == "double" else int(dados["_value"])
            if not math.isfinite(valor):
                raise ValueError()
            if tipos["_value"] == "long" and not -(2**63) <= valor < 2**63:
                raise ValueError()
            if tipos["_value"] == "unsignedLong" and not 0 <= valor < 2**64:
                raise ValueError()
        marcadores = {}
        for nome in cabecalho:
            if nome not in nomes_internos:
                if tipos[nome] != "string":
                    raise ValueError()
                marcadores[nome] = dados[nome] if dados[nome] != "" else None
        registros.append({"instante": instante_utc(instante), "campo": dados["_field"],
                          "valor": valor, "marcadores": marcadores})
        if len(registros) > limite:
            raise FalhaConsulta("limite_leituras_excedido", 422)
    # Um bloco interrompido após anotações não equivale a resultado vazio.
    if anotacoes and cabecalho is None:
        raise ValueError()
    return sorted(registros, key=lambda registro: (instante_em_nanos(registro["instante"]),
                  registro["campo"], json.dumps(registro["marcadores"], sort_keys=True)))


def obter_cliente_leitura():
    return ClienteInfluxLeitura(ConfiguracaoLeitura.ambiente())
