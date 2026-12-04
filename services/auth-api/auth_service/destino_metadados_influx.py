"""Destino dos metadados fotográficos no InfluxDB 2.x: bucket e credencial PRÓPRIOS.

Separação obrigatória:
- leituras de sensores: bucket `sensores`, credencial somente leitura (cliente_influxdb.py);
- metadados de fotografias: bucket dedicado (`fotografias_metadados`) com DUAS credenciais próprias,
  ambas restritas a esse bucket: uma só de escrita (sincronizador grava) e outra só de leitura
  (sincronizador confere o que gravou; a API audita). Nunca a de sensores, nunca admin, e uma
  nunca substitui a outra: sem a de leitura, a gravação não é dada como confirmada.

Os tokens são lidos de arquivos (secrets do Docker), nunca de código, log ou variável impressa.

Modelagem (measurement `associacao_fotografia`), 4 pontos por (foto, versão da política):
- tags: foto_id, versao_politica, grandeza (fotografia | temperatura | umidade | pressao)
- timestamp: instante de captura usado na correlação (ou o de recebimento, identificado em
  `base_instante_ponto`, quando não há horário utilizável) — determinístico a partir do snapshot.
Identidade = measurement + tags + timestamp: reenviar o mesmo snapshot sobrescreve os mesmos
pontos com os mesmos campos (idempotente). `foto_id` como tag cria 4 séries por foto e versão;
para a escala do projeto (milhares de fotos) isso é baixo para o InfluxDB, e permite buscar uma
foto por tag. Valores de leitura são campos (`natureza=referencia_leitura_sensor`), nunca tags.
"""
import csv
from dataclasses import dataclass, field
from http.client import HTTPException
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, ProxyHandler

from auth_service.cliente_influxdb import RecusarRedirecionamento
from auth_service.consulta_sensores import instante_utc

MEDICAO = "associacao_fotografia"
ARQUIVO_TOKEN_PADRAO = "/run/secrets/influx_metadados_escrita"
ARQUIVO_TOKEN_LEITURA_PADRAO = "/run/secrets/influx_metadados_leitura"
PADRAO_TOKEN = re.compile(r"[A-Za-z0-9_\-=]{16,1024}")
PADRAO_NOME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
PADRAO_TAG = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
# HTTP só no loopback e em nomes internos do Compose (sem ponto: não resolvem na internet).
PADRAO_HOST_INTERNO = re.compile(r"influxdb[a-z0-9-]*")


class FalhaDestino(Exception):
    """Código constante; nunca carrega resposta externa, URL ou token."""

    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(codigo)


@dataclass(frozen=True)
class ConfiguracaoDestino:
    url: str = field(repr=False)
    organizacao: str = field(repr=False)
    bucket: str = field(repr=False)
    token: str = field(repr=False)                      # escrita ("" = não configurada)
    timeout: int = 10
    token_leitura: str = field(default="", repr=False)  # leitura de confirmação ("" = não configurada)

    def __post_init__(self):
        destino = urlsplit(self.url)
        http_permitido = destino.hostname in ("127.0.0.1", "localhost", "::1") or bool(
            destino.hostname and PADRAO_HOST_INTERNO.fullmatch(destino.hostname))
        if ((destino.scheme != "https" and not (destino.scheme == "http" and http_permitido))
                or not destino.hostname or destino.username or destino.password or destino.query
                or destino.fragment or destino.path not in ("", "/")):
            raise FalhaDestino("configuracao_destino_invalida")
        if not PADRAO_NOME.fullmatch(self.organizacao) or not PADRAO_NOME.fullmatch(self.bucket):
            raise FalhaDestino("configuracao_destino_invalida")
        if not (self.token or self.token_leitura) or not 1 <= self.timeout <= 30:
            raise FalhaDestino("configuracao_destino_invalida")
        if any(token and not PADRAO_TOKEN.fullmatch(token) for token in (self.token, self.token_leitura)):
            raise FalhaDestino("configuracao_destino_invalida")
        if self.token and self.token == self.token_leitura:
            raise FalhaDestino("credencial_reutilizada")

    @property
    def escrita_configurada(self):
        return bool(self.token)

    @property
    def leitura_configurada(self):
        return bool(self.token_leitura)

    @classmethod
    def ambiente(cls, exigir_escrita=True):
        """exigir_escrita=True: sincronizador (precisa gravar). False: API (só leitura de auditoria)."""
        url = os.getenv("URL_INFLUX_METADADOS", "")
        organizacao = os.getenv("ORGANIZACAO_INFLUX_METADADOS", "")
        bucket = os.getenv("BUCKET_INFLUX_METADADOS", "")
        token = _ler_token(os.getenv("ARQUIVO_TOKEN_INFLUX_METADADOS", ARQUIVO_TOKEN_PADRAO)) if exigir_escrita else ""
        token_leitura = _ler_token(os.getenv("ARQUIVO_TOKEN_INFLUX_METADADOS_LEITURA", ARQUIVO_TOKEN_LEITURA_PADRAO))
        necessario = token if exigir_escrita else token_leitura
        if not (url and organizacao and bucket and necessario):
            raise FalhaDestino("destino_nao_configurado")
        # Separação de credenciais e de dados: nunca o bucket de sensores nem o token de leitura dele.
        if bucket == os.getenv("BUCKET_INFLUX_LEITURA", "") and url.rstrip("/") == os.getenv("URL_INFLUX_LEITURA", "").rstrip("/"):
            raise FalhaDestino("destino_igual_sensores")
        token_sensores = os.getenv("TOKEN_INFLUX_LEITURA", "")
        if token_sensores and token_sensores in (token, token_leitura):
            raise FalhaDestino("credencial_reutilizada")
        try:
            timeout = int(os.getenv("TEMPO_LIMITE_INFLUX_METADADOS_SEGUNDOS", "10"))
        except ValueError:
            raise FalhaDestino("configuracao_destino_invalida") from None
        return cls(url, organizacao, bucket, token, timeout, token_leitura)


def _ler_token(caminho):
    arquivo = Path(caminho)
    try:
        return arquivo.read_text(encoding="utf-8").strip() if arquivo.is_file() else ""
    except OSError:
        return ""


# ---------- Line protocol ----------
def _tag(valor):
    if not isinstance(valor, str) or not PADRAO_TAG.fullmatch(valor):
        raise ValueError("Tag fora do padrão.")
    return valor


def _campo(valor):
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, int):
        return f"{valor}i"
    if isinstance(valor, float):
        if not math.isfinite(valor):
            raise ValueError("Valor não finito.")
        return repr(valor)
    texto = str(valor)
    return '"' + texto.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _linha(foto_id, versao, grandeza, campos, instante_ns):
    pares = ",".join(f"{chave}={_campo(valor)}" for chave, valor in campos.items() if valor is not None)
    return f"{MEDICAO},foto_id={_tag(foto_id)},grandeza={_tag(grandeza)},versao_politica={_tag(versao)} {pares} {instante_ns}"


def pontos_do_snapshot(snapshot):
    """Converte o snapshot em 4 linhas determinísticas (mesma entrada → mesmos bytes)."""
    foto, horario, versao = snapshot["foto"], snapshot["horario"], snapshot["versao_politica"]
    instante = int(snapshot["instante_ponto_ns"])
    associadas = sum(1 for item in snapshot["grandezas"].values() if item["estado"] == "correspondencia_encontrada")
    linhas = [_linha(foto["foto_id"], versao, "fotografia", {
        "natureza": "metadados_fotografia", "estado_associacao": snapshot["estado"],
        "fonte_horario": foto["fonte_horario"], "horario_utilizavel": bool(horario["utilizavel"]),
        "confiabilidade_horario": horario["confiabilidade"], "motivo_horario": horario["motivo"],
        "instante_referencia": horario["instante_referencia"], "base_instante_ponto": snapshot["base_instante_ponto"],
        "enviada_em": foto["enviada_em"], "sha256": foto["sha256"], "referencia": foto["referencia"],
        "tolerancia_segundos": int(snapshot["tolerancia_segundos"]), "regra": snapshot["regra"],
        "grandezas_associadas": associadas, "origem_leituras": snapshot.get("origem_leituras"),
    }, instante)]
    for tipo in sorted(snapshot["grandezas"]):
        item = snapshot["grandezas"][tipo]
        campos = {"natureza": "referencia_leitura_sensor", "estado": item["estado"], "campo_origem": item["campo"],
                  "tolerancia_segundos": int(snapshot["tolerancia_segundos"]), "fonte_horario": foto["fonte_horario"]}
        if item["estado"] == "correspondencia_encontrada":
            campos.update(sensor_id=item.get("sensor_id"), unidade=item.get("unidade"),
                          instante_leitura=item["instante_leitura"], valor_leitura=float(item["valor"]),
                          diferenca_segundos=float(item["diferenca_segundos"]))
        linhas.append(_linha(foto["foto_id"], versao, tipo, campos, instante))
    return linhas


class DestinoMetadadosInflux:
    def __init__(self, configuracao, abrir=None):
        self.configuracao = configuracao
        self.abrir = abrir or build_opener(ProxyHandler({}), RecusarRedirecionamento()).open

    def _requisitar(self, caminho, parametros, corpo, tipo, aceitar, leitura=False):
        configuracao = self.configuracao
        token = configuracao.token_leitura if leitura else configuracao.token
        if not token:
            raise FalhaDestino("leitura_confirmacao_nao_configurada" if leitura else "destino_nao_configurado")
        requisicao = Request(configuracao.url.rstrip("/") + caminho + "?" + urlencode(parametros), data=corpo, method="POST",
                             headers={"Authorization": "Token " + token, "Content-Type": tipo,
                                      "Accept": aceitar, "Accept-Encoding": "identity"})
        try:
            with self.abrir(requisicao, timeout=configuracao.timeout) as resposta:
                return resposta.status, resposta.read(2_097_153)
        except HTTPError as erro:
            estado = erro.code
            erro.close()
            if estado in (401, 403):
                raise FalhaDestino("acesso_leitura_recusado" if leitura else "acesso_destino_recusado") from None
            if estado == 404:
                # O InfluxDB 2.x responde 404 também para bucket que o token não pode ver.
                raise FalhaDestino("bucket_inacessivel_leitura" if leitura else "bucket_destino_inexistente") from None
            if estado in (400, 422):
                raise FalhaDestino("consulta_recusada" if leitura else "escrita_recusada") from None
            raise FalhaDestino("destino_indisponivel") from None
        except (TimeoutError, socket.timeout):
            raise FalhaDestino("destino_tempo_excedido") from None
        except (URLError, OSError, HTTPException):
            raise FalhaDestino("destino_indisponivel") from None

    def gravar(self, snapshot):
        corpo = "\n".join(pontos_do_snapshot(snapshot)).encode("utf-8")
        estado, _ = self._requisitar("/api/v2/write", {"org": self.configuracao.organizacao,
                                     "bucket": self.configuracao.bucket, "precision": "ns"},
                                     corpo, "text/plain; charset=utf-8", "application/json")
        if estado != 204:
            raise FalhaDestino("resposta_destino_inesperada")

    def ler(self, foto_id, versao_politica, instante_ns):
        """Pontos gravados para (foto, versão): {grandeza: {campo: valor}}. Vazio se não houver."""
        inicio, fim = instante_utc(instante_ns - 1_000_000_000), instante_utc(instante_ns + 1_000_000_000)
        consulta = (f'from(bucket: {json.dumps(self.configuracao.bucket)})\n'
                    f'  |> range(start: {inicio}, stop: {fim})\n'
                    f'  |> filter(fn: (r) => r._measurement == {json.dumps(MEDICAO)})\n'
                    f'  |> filter(fn: (r) => r.foto_id == {json.dumps(_tag(foto_id))} and r.versao_politica == {json.dumps(_tag(versao_politica))})\n'
                    f'  |> limit(n: 200)')
        corpo = json.dumps({"query": consulta, "type": "flux", "dialect": {
            "header": True, "delimiter": ",", "annotations": ["datatype"], "dateTimeFormat": "RFC3339Nano"}}).encode()
        estado, conteudo = self._requisitar("/api/v2/query", {"org": self.configuracao.organizacao}, corpo,
                                            "application/json", "application/csv", leitura=True)
        if estado != 200 or len(conteudo) > 2_097_152:
            raise FalhaDestino("resposta_destino_inesperada")
        return interpretar_pontos(conteudo.decode("utf-8-sig"))


def interpretar_pontos(texto):
    pontos, cabecalho, tipos, tipos_linha = {}, None, {}, []
    try:
        for linha in csv.reader(StringIO(texto, newline="")):
            if not linha:
                cabecalho = None
                continue
            if linha[0] == "#datatype":
                tipos_linha = linha
                cabecalho = None
                continue
            if cabecalho is None:
                if "error" in linha:
                    raise FalhaDestino("resposta_destino_inesperada")
                cabecalho = linha
                tipos = dict(zip(linha, tipos_linha))
                continue
            dados = dict(zip(cabecalho, linha))
            valor = dados["_value"]
            tipo = tipos.get("_value", "string")
            if tipo == "double":
                valor = float(valor)
            elif tipo in ("long", "unsignedLong"):
                valor = int(valor)
            elif tipo == "boolean":
                valor = valor == "true"
            pontos.setdefault(dados["grandeza"], {})[dados["_field"]] = valor
            pontos[dados["grandeza"]]["_time"] = dados["_time"]
    except (KeyError, ValueError, csv.Error, UnboundLocalError):
        raise FalhaDestino("resposta_destino_inesperada") from None
    return pontos


def conferir(snapshot, pontos):
    """Os pontos lidos correspondem exatamente ao snapshot enviado?"""
    esperado = {}
    for linha in pontos_do_snapshot(snapshot):
        grandeza = linha.split(",grandeza=", 1)[1].split(",", 1)[0]
        esperado[grandeza] = linha
    if set(pontos) != set(esperado):
        return False
    foto = pontos["fotografia"]
    if foto.get("sha256") != snapshot["foto"]["sha256"] or foto.get("estado_associacao") != snapshot["estado"]:
        return False
    for tipo, item in snapshot["grandezas"].items():
        lido = pontos.get(tipo, {})
        if lido.get("estado") != item["estado"]:
            return False
        if item["estado"] == "correspondencia_encontrada" and (
                lido.get("valor_leitura") != float(item["valor"]) or lido.get("instante_leitura") != item["instante_leitura"]):
            return False
    return True


def obter_destino(exigir_escrita=True):
    return DestinoMetadadosInflux(ConfiguracaoDestino.ambiente(exigir_escrita))
