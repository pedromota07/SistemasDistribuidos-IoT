"""Etapa 3: correlação temporal, snapshot, line protocol, sincronizador (outbox) e rotas."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
import re
import secrets
import threading
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient

from auth_service.associacao_ambiental import calcular_associacao
from auth_service.banco_dados import obter_repositorio
from auth_service.consulta_painel import ItemFotografia
from auth_service.consulta_sensores import FalhaConsulta
from auth_service.destino_metadados_influx import (
    ConfiguracaoDestino, FalhaDestino, conferir, interpretar_pontos, pontos_do_snapshot,
)
from auth_service.historico_integrado import SeriesPorCampo, correlacionar, nanos_de_datetime
from auth_service.main import app
from auth_service.politica_temporal import PoliticaTemporal, disponivel_para_calculo, instante_referencia
from auth_service.sincronizacao_metadados import SincronizadorMetadados, espera_apos_falha
from auth_service.tokens import ConfiguracaoUsuarios, configuracao_usuarios, emitir_token_usuario
from test_autenticacao import RepositorioMemoria

CAPTURA = datetime(2026, 12, 2, 17, 0, 0, tzinfo=timezone.utc)
POLITICA = PoliticaTemporal(600, True, 60)
TIPO = {"temperature": ("temperatura", "C"), "humidity": ("umidade", "%"), "pressure": ("pressao", "Pa")}


def leitura(campo, segundos, valor, instante_texto=None, unidade=True, sensor="sensor-01"):
    tipo, simbolo = TIPO[campo]
    marcadores = {"origem": "simulada", "sensor_id": sensor, "tipo": tipo}
    if unidade:
        marcadores["unidade"] = simbolo
    instante = instante_texto or (CAPTURA + timedelta(seconds=segundos)).isoformat().replace("+00:00", "Z")
    return {"instante": instante, "campo": campo, "valor": valor, "marcadores": marcadores}


def foto(fonte="exif_com_fuso", **extras):
    linha = {"foto_id": uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001"), "sha256": "b" * 64, "fonte_horario": fonte,
             "enviada_em": CAPTURA + timedelta(seconds=40), "capturada_em_utc": None, "captura_declarada_utc": None,
             "estado_armazenamento": "armazenado"}
    if fonte == "exif_com_fuso":
        linha["capturada_em_utc"] = CAPTURA
    if fonte == "navegador_declarado":
        linha["captura_declarada_utc"] = CAPTURA
    linha.update(extras)
    return linha


class TestCorrelacao(unittest.TestCase):
    def associar(self, leituras, tolerancia=600):
        return SeriesPorCampo(leituras, ("temperature", "humidity", "pressure")).associar(CAPTURA, tolerancia)

    def test_tres_grandezas_com_timestamps_distintos(self):
        resultado = self.associar([leitura("temperature", -3, 22.0), leitura("humidity", 2, 61.0),
                                   leitura("pressure", -40, 101300.0), leitura("pressure", 90, 101310.0)])
        self.assertEqual({c: r["diferenca_segundos"] for c, r in resultado.items()},
                         {"temperature": -3.0, "humidity": 2.0, "pressure": -40.0})

    def test_exatamente_no_instante_anterior_posterior_e_empate(self):
        exata = self.associar([leitura("temperature", -5, 1.0), leitura("temperature", 0, 2.0)])["temperature"]
        self.assertEqual((exata["valor"], exata["diferenca_segundos"]), (2.0, 0.0))
        posterior = self.associar([leitura("temperature", -5, 1.0), leitura("temperature", 4, 2.0)])["temperature"]
        self.assertEqual(posterior["valor"], 2.0)
        anterior = self.associar([leitura("temperature", -4, 1.0), leitura("temperature", 5, 2.0)])["temperature"]
        self.assertEqual(anterior["valor"], 1.0)
        empate = self.associar([leitura("temperature", 5, 2.0), leitura("temperature", -5, 1.0)])["temperature"]
        self.assertEqual((empate["valor"], empate["diferenca_segundos"]), (1.0, -5.0))

    def test_ausencias_tolerancia_e_valores_nulos(self):
        resultado = self.associar([leitura("temperature", 1, 20.0), leitura("humidity", 1, None)])
        self.assertIsNotNone(resultado["temperature"])
        self.assertIsNone(resultado["humidity"])           # nulo ignorado, nada inventado
        self.assertIsNone(resultado["pressure"])           # grandeza ausente
        self.assertEqual(set(self.associar([]).values()), {None})
        self.assertIsNone(self.associar([leitura("temperature", 601, 20.0)])["temperature"])
        self.assertIsNotNone(self.associar([leitura("temperature", 600, 20.0)])["temperature"])

    def test_tolerancias_menores(self):
        leituras = [leitura("temperature", -7, 1.0), leitura("humidity", 3, 2.0), leitura("pressure", 31, 3.0)]
        for tolerancia, esperado in ((0, set()), (3, {"humidity"}), (5, {"humidity"}), (30, {"temperature", "humidity"}),
                                     (60, {"temperature", "humidity", "pressure"})):
            with self.subTest(tolerancia=tolerancia):
                encontrados = {c for c, r in self.associar(leituras, tolerancia).items() if r}
                self.assertEqual(encontrados, esperado)

    def test_leituras_com_fusos_diferentes_sao_comparadas_pelo_instante(self):
        # 13:59:58-03:00 == 16:59:58Z: 2 s antes da captura; 17:00:01+00:00 == 1 s depois.
        resultado = self.associar([leitura("temperature", 0, 1.0, "2026-12-02T13:59:58-03:00"),
                                   leitura("temperature", 0, 2.0, "2026-12-02T20:00:01+03:00")])
        self.assertEqual((resultado["temperature"]["valor"], resultado["temperature"]["diferenca_segundos"]), (2.0, 1.0))

    def test_correlacionar_preserva_contrato_e_aceita_instante_de(self):
        item = type("Foto", (), {"foto_id": "x", "capturada_em_utc": None})()
        self.assertEqual(correlacionar([item], [leitura("temperature", 0, 1.0)], ["temperature"], 600), [])
        com = correlacionar([item], [leitura("temperature", 0, 1.0)], ["temperature"], 600, instante_de=lambda f: CAPTURA)
        self.assertEqual(com[0]["campos_sem_correspondencia"], [])


class TestPolitica(unittest.TestCase):
    def test_fontes_de_horario(self):
        casos = {"exif_com_fuso": ("exif_com_fuso", None), "navegador_declarado": ("declarado_navegador", None),
                 "exif_sem_fuso": (None, "horario_sem_fuso"), "ausente": (None, "horario_ausente"),
                 "invalido": (None, "horario_invalido")}
        for fonte, (confiabilidade, motivo) in casos.items():
            with self.subTest(fonte=fonte):
                referencia = instante_referencia(foto(fonte), POLITICA)
                self.assertEqual((referencia.confiabilidade, referencia.motivo), (confiabilidade, motivo))
                # O horário de envio nunca é usado.
                self.assertNotEqual(referencia.instante_utc, foto(fonte)["enviada_em"])

    def test_navegador_bloqueado_por_politica_e_versao_distinta(self):
        sem = PoliticaTemporal(600, False, 60)
        self.assertEqual(instante_referencia(foto("navegador_declarado"), sem).motivo, "horario_navegador_nao_permitido")
        self.assertEqual((POLITICA.versao, sem.versao, PoliticaTemporal(300, True, 60).versao),
                         ("assoc-v1-t600-nav", "assoc-v1-t600-exif", "assoc-v1-t300-nav"))

    def test_modelo_publico_e_janela_de_estabilizacao(self):
        item = ItemFotografia(foto_id=uuid.uuid4(), usuario_id=uuid.uuid4(), mime="image/jpeg", tamanho_bytes=1, largura=1,
                              altura=1, enviada_em=CAPTURA, fonte_horario="navegador_declarado", capturada_em_local=None,
                              offset_captura=None, capturada_em_utc=None, captura_declarada_utc=CAPTURA,
                              offset_captura_declarada="-03:00", estado_armazenamento="armazenado", estado_analise="pendente",
                              quantidade_deteccoes=None, texto_ocr_encontrado=None, versoes_disponiveis=[], arquivo="/x")
        referencia = instante_referencia(item, POLITICA)
        self.assertEqual(referencia.instante_utc, CAPTURA)
        self.assertEqual(disponivel_para_calculo(referencia, POLITICA, CAPTURA), CAPTURA + timedelta(seconds=660))
        sem = instante_referencia(foto("ausente"), POLITICA)
        self.assertEqual(disponivel_para_calculo(sem, POLITICA, CAPTURA), CAPTURA)

    def test_configuracao_por_ambiente(self):
        with patch.dict(os.environ, {"TOLERANCIA_ASSOCIACAO_SEGUNDOS": "30", "CORRELACIONAR_HORARIO_NAVEGADOR": "0"}):
            self.assertEqual(PoliticaTemporal.ambiente().versao, "assoc-v1-t30-exif")
        for nome, valor in (("TOLERANCIA_ASSOCIACAO_SEGUNDOS", "3601"), ("CORRELACIONAR_HORARIO_NAVEGADOR", "talvez")):
            with self.subTest(nome=nome), patch.dict(os.environ, {nome: valor}), self.assertRaises(ValueError):
                PoliticaTemporal.ambiente()


class TestSnapshot(unittest.TestCase):
    def test_associacao_parcial_preserva_leitura_original(self):
        snapshot = calcular_associacao(foto(), POLITICA, [leitura("temperature", -2.5, 23.38), leitura("humidity", 4, 60.1, unidade=False)], "remota")
        temperatura, umidade, pressao = (snapshot["grandezas"][t] for t in ("temperatura", "umidade", "pressao"))
        self.assertEqual(snapshot["estado"], "associada")
        self.assertEqual((temperatura["sensor_id"], temperatura["unidade"], temperatura["valor"], temperatura["diferenca_segundos"]),
                         ("sensor-01", "C", 23.38, -2.5))
        self.assertEqual(temperatura["instante_leitura"], "2026-12-02T16:59:57.500000Z")
        self.assertIsNone(umidade["unidade"])               # sem tag: unidade não é deduzida
        self.assertEqual(pressao, {"estado": "sem_leitura_na_tolerancia", "campo": "pressure"})
        self.assertEqual((snapshot["horario"]["confiabilidade"], snapshot["base_instante_ponto"]), ("exif_com_fuso", "captura"))

    def test_sem_leituras_e_sem_horario(self):
        vazio = calcular_associacao(foto(), POLITICA, [], "remota")
        self.assertEqual(vazio["estado"], "sem_correspondencia")
        ausente = calcular_associacao(foto("ausente"), POLITICA, [leitura("temperature", 0, 1.0)])
        self.assertEqual(ausente["estado"], "horario_nao_utilizavel")
        self.assertEqual({g["estado"] for g in ausente["grandezas"].values()}, {"horario_nao_utilizavel"})
        self.assertEqual((ausente["base_instante_ponto"], ausente["instante_ponto"]), ("recebimento", "2026-12-02T17:00:40Z"))
        self.assertIsNone(ausente["origem_leituras"])

    def test_navegador_identificado(self):
        snapshot = calcular_associacao(foto("navegador_declarado"), POLITICA, [leitura("pressure", 1, 101325.0)], "remota")
        self.assertEqual((snapshot["horario"]["confiabilidade"], snapshot["foto"]["fonte_horario"]),
                         ("declarado_navegador", "navegador_declarado"))


class TestLineProtocol(unittest.TestCase):
    def snapshot(self):
        return calcular_associacao(foto(), POLITICA, [leitura("temperature", -2, 23.0), leitura("humidity", 1, 60.0)], "remota")

    def test_pontos_deterministicos_sem_conteudo_binario(self):
        snapshot = self.snapshot()
        linhas = pontos_do_snapshot(snapshot)
        self.assertEqual(linhas, pontos_do_snapshot(deepcopy(snapshot)))
        self.assertEqual(len(linhas), 4)
        self.assertTrue(all(l.startswith("associacao_fotografia,foto_id=aaaaaaaa-0000-4000-8000-000000000001,grandeza=") for l in linhas))
        self.assertTrue(all(l.endswith(f" {nanos_de_datetime(CAPTURA)}") for l in linhas))
        texto = "\n".join(linhas)
        self.assertIn('natureza="referencia_leitura_sensor"', texto)
        self.assertIn("valor_leitura=23.0", texto)
        self.assertNotIn("base64", texto.lower())
        self.assertNotRegex(texto, r"grandeza=pressao[^\n]*valor_leitura")   # sem leitura → sem valor

    def test_escape_de_strings_e_tags_invalidas(self):
        snapshot = self.snapshot()
        snapshot["foto"]["referencia"] = 'a"b\\c'
        self.assertIn('referencia="a\\"b\\\\c"', pontos_do_snapshot(snapshot)[0])
        snapshot["versao_politica"] = "Versao Com Espaco"
        with self.assertRaises(ValueError):
            pontos_do_snapshot(snapshot)

    def test_leitura_csv_e_conferencia(self):
        snapshot = self.snapshot()
        csv = ("#datatype,string,long,dateTime:RFC3339Nano,string,string,string,string,string,double\n"
               ",result,table,_time,_measurement,foto_id,grandeza,versao_politica,_field,_value\n")
        linhas = []
        for grandeza in ("fotografia", "temperatura", "umidade", "pressao"):
            linhas.append(f",_result,0,2026-12-02T17:00:00Z,associacao_fotografia,x,{grandeza},v,estado,0")
        pontos = interpretar_pontos(csv + "\n".join(linhas))
        self.assertEqual(set(pontos), {"fotografia", "temperatura", "umidade", "pressao"})
        self.assertFalse(conferir(snapshot, pontos))         # valores divergentes não conferem
        self.assertFalse(conferir(snapshot, {}))


class TestConfiguracaoDestino(unittest.TestCase):
    def setUp(self):
        self.arquivo = os.path.join(os.environ.get("TMPDIR", "/tmp"), "token-" + uuid.uuid4().hex)
        with open(self.arquivo, "w", encoding="utf-8") as saida:
            saida.write("w" * 40)
        self.addCleanup(os.remove, self.arquivo)
        self.base = {"URL_INFLUX_METADADOS": "https://influx.exemplo.ts.net", "ORGANIZACAO_INFLUX_METADADOS": "org",
                     "BUCKET_INFLUX_METADADOS": "fotografias_metadados", "ARQUIVO_TOKEN_INFLUX_METADADOS": self.arquivo,
                     "URL_INFLUX_LEITURA": "https://influx.exemplo.ts.net", "BUCKET_INFLUX_LEITURA": "sensores",
                     "TOKEN_INFLUX_LEITURA": "r" * 40}

    def configurar(self, **extras):
        with patch.dict(os.environ, {**self.base, **extras}, clear=False):
            return ConfiguracaoDestino.ambiente()

    def test_valida_e_separa_credenciais(self):
        self.assertEqual(self.configurar().bucket, "fotografias_metadados")
        self.assertNotIn("w" * 40, repr(self.configurar()))
        casos = {"destino_igual_sensores": {"BUCKET_INFLUX_METADADOS": "sensores"},
                 "credencial_reutilizada": {"TOKEN_INFLUX_LEITURA": "w" * 40},
                 "configuracao_destino_invalida": {"URL_INFLUX_METADADOS": "http://influx.exemplo.ts.net"},
                 "destino_nao_configurado": {"ARQUIVO_TOKEN_INFLUX_METADADOS": "/nao/existe"}}
        for codigo, extras in casos.items():
            with self.subTest(codigo=codigo), self.assertRaises(FalhaDestino) as contexto:
                self.configurar(**extras)
            self.assertEqual(contexto.exception.codigo, codigo)
        self.assertEqual(self.configurar(URL_INFLUX_METADADOS="http://influxdb-metadados-teste:8086").url,
                         "http://influxdb-metadados-teste:8086")

    def arquivo_token(self, conteudo):
        caminho = os.path.join(os.environ.get("TMPDIR", "/tmp"), "token-" + uuid.uuid4().hex)
        with open(caminho, "w", encoding="utf-8") as saida:
            saida.write(conteudo)
        self.addCleanup(os.remove, caminho)
        return caminho

    def test_credenciais_de_escrita_e_leitura_separadas(self):
        leitura_ok = self.arquivo_token("l" * 40)
        sem_leitura = "/nao/existe-leitura"
        configuracao = self.configurar(ARQUIVO_TOKEN_INFLUX_METADADOS_LEITURA=leitura_ok)
        self.assertTrue(configuracao.escrita_configurada and configuracao.leitura_configurada)
        self.assertNotIn("l" * 40, repr(configuracao))
        # Sincronizador sem leitura: grava, mas não pode confirmar.
        sem = self.configurar(ARQUIVO_TOKEN_INFLUX_METADADOS_LEITURA=sem_leitura)
        self.assertEqual((sem.escrita_configurada, sem.leitura_configurada), (True, False))
        # API (só auditoria): exige leitura e nunca carrega o token de escrita.
        with patch.dict(os.environ, {**self.base, "ARQUIVO_TOKEN_INFLUX_METADADOS_LEITURA": leitura_ok}):
            api = ConfiguracaoDestino.ambiente(exigir_escrita=False)
        self.assertEqual((api.escrita_configurada, api.leitura_configurada), (False, True))
        with patch.dict(os.environ, {**self.base, "ARQUIVO_TOKEN_INFLUX_METADADOS_LEITURA": sem_leitura}), \
                self.assertRaises(FalhaDestino) as contexto:
            ConfiguracaoDestino.ambiente(exigir_escrita=False)
        self.assertEqual(contexto.exception.codigo, "destino_nao_configurado")
        # Reutilização recusada: leitura igual à escrita ou igual ao token de sensores.
        for conteudo in ("w" * 40, "r" * 40):
            with self.subTest(conteudo=conteudo[0]), self.assertRaises(FalhaDestino) as contexto:
                self.configurar(ARQUIVO_TOKEN_INFLUX_METADADOS_LEITURA=self.arquivo_token(conteudo))
            self.assertEqual(contexto.exception.codigo, "credencial_reutilizada")

    def test_cada_operacao_usa_a_propria_credencial(self):
        from io import BytesIO
        from urllib.error import HTTPError
        from auth_service.destino_metadados_influx import DestinoMetadadosInflux
        enviados = []

        class Resposta(BytesIO):
            def __init__(self, status, corpo=b""):
                super().__init__(corpo)
                self.status = status

        def abrir(requisicao, timeout):
            enviados.append((requisicao.full_url.split("?")[0].rsplit("/", 1)[1], requisicao.get_header("Authorization")))
            if recusar_leitura and "query" in requisicao.full_url:
                raise HTTPError(requisicao.full_url, 403, "proibido", {}, None)
            return Resposta(204) if "write" in requisicao.full_url else Resposta(200, b"")

        snapshot = calcular_associacao(foto(), POLITICA, [leitura("temperature", 1, 23.0)], "remota")
        recusar_leitura = False
        completo = ConfiguracaoDestino("https://influx.exemplo.ts.net", "org", "fotografias_metadados", "w" * 40, 10, "l" * 40)
        destino = DestinoMetadadosInflux(completo, abrir)
        destino.gravar(snapshot)
        destino.ler(snapshot["foto"]["foto_id"], snapshot["versao_politica"], snapshot["instante_ponto_ns"])
        self.assertEqual(enviados, [("write", "Token " + "w" * 40), ("query", "Token " + "l" * 40)])
        recusar_leitura = True
        with self.assertRaises(FalhaDestino) as contexto:
            destino.ler(snapshot["foto"]["foto_id"], snapshot["versao_politica"], snapshot["instante_ponto_ns"])
        self.assertEqual(contexto.exception.codigo, "acesso_leitura_recusado")
        so_escrita = DestinoMetadadosInflux(replace(completo, token_leitura=""), abrir)
        enviados.clear()
        with self.assertRaises(FalhaDestino) as contexto:
            so_escrita.ler(snapshot["foto"]["foto_id"], snapshot["versao_politica"], snapshot["instante_ponto_ns"])
        self.assertEqual((contexto.exception.codigo, enviados), ("leitura_confirmacao_nao_configurada", []))
        so_leitura = DestinoMetadadosInflux(replace(completo, token=""), abrir)
        with self.assertRaises(FalhaDestino) as contexto:
            so_leitura.gravar(snapshot)
        self.assertEqual((contexto.exception.codigo, enviados), ("destino_nao_configurado", []))


# ---------- Dublês: fila com semântica de reserva e InfluxDB que respeita a identidade do ponto ----------
class RepositorioAssociacoesMemoria:
    def __init__(self, fotos):
        self.fotos = fotos
        self.linhas = {}
        self.trava = threading.Lock()
        self.falhar_conclusao = 0

    def reconciliar(self, versao, limite=500):
        criadas = 0
        with self.trava:
            for foto_id, linha_foto in self.fotos.items():
                if linha_foto["estado_armazenamento"] == "armazenado" and (foto_id, versao) not in self.linhas:
                    self.linhas[(foto_id, versao)] = {
                        "associacao_id": uuid.uuid4(), "foto_id": foto_id, "versao_politica": versao, "estado": "pendente",
                        "tentativas": 0, "proxima_execucao": datetime.min.replace(tzinfo=timezone.utc), "dono_reserva": None,
                        "reserva_expira_em": None, "erro_codigo": None, "calculado_em": None, "resultado": None,
                        "sincronizado_em": None}
                    criadas += 1
        return criadas

    def liberar_reservas_expiradas(self):
        return 0

    def reclamar(self, dono, duracao, versao):
        with self.trava:
            for (foto_id, v), linha in sorted(self.linhas.items(), key=lambda par: par[1]["proxima_execucao"]):
                if v == versao and linha["estado"] == "pendente" and linha["proxima_execucao"] <= self.agora:
                    linha.update(estado="processando", dono_reserva=dono, tentativas=linha["tentativas"] + 1,
                                 reserva_expira_em=self.agora + timedelta(seconds=duracao))
                    return dict(linha), self.fotos.get(foto_id)
        return None

    def _propria(self, tarefa):
        linha = self.linhas[(tarefa["foto_id"], tarefa["versao_politica"])]
        return linha if linha["dono_reserva"] == tarefa["dono_reserva"] and linha["estado"] == "processando" else None

    def salvar_snapshot(self, tarefa, resultado):
        with self.trava:
            linha = self._propria(tarefa)
            if linha is None:
                return None
            if linha["calculado_em"] is None:
                linha.update(resultado=deepcopy(resultado), calculado_em=self.agora)
            return dict(linha)

    def _liberar(self, tarefa, estado, quando, codigo, descontar=False):
        with self.trava:
            linha = self._propria(tarefa)
            if linha:
                linha.update(estado=estado, dono_reserva=None, reserva_expira_em=None, proxima_execucao=quando,
                             erro_codigo=codigo, tentativas=linha["tentativas"] - (1 if descontar else 0))
            return linha

    def adiar(self, tarefa, quando):
        return self._liberar(tarefa, "pendente", quando, None, True)

    def falhar(self, tarefa, codigo, quando, permanente=False):
        return self._liberar(tarefa, "erro" if permanente else "pendente", quando, codigo)

    def concluir(self, tarefa):
        with self.trava:
            if self.falhar_conclusao:
                self.falhar_conclusao -= 1
                raise ConexaoPerdida()
            linha = self._propria(tarefa)
            if linha is None or linha["calculado_em"] is None:
                return None
            linha.update(estado="sincronizado", sincronizado_em=self.agora, dono_reserva=None,
                         reserva_expira_em=None, erro_codigo=None)
            return dict(linha)

    def expirar_reservas(self):
        for linha in self.linhas.values():
            if linha["estado"] == "processando":
                linha.update(estado="pendente", dono_reserva=None, reserva_expira_em=None, erro_codigo="reserva_expirada")


import psycopg  # noqa: E402


class ConexaoPerdida(psycopg.OperationalError):
    pass


def ler_linha(linha):
    instante = linha.rsplit(" ", 1)[1]
    cabeca, campos = linha.split(" ", 1)[0], linha.split(" ", 1)[1].rsplit(" ", 1)[0]
    tags = dict(par.split("=", 1) for par in cabeca.split(",")[1:])
    valores = {}
    for chave, valor in re.findall(r'(\w+)=("(?:[^"\\]|\\.)*"|[^,]+)', campos):
        if valor.startswith('"'):
            valores[chave] = valor[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        elif valor.endswith("i"):
            valores[chave] = int(valor[:-1])
        elif valor in ("true", "false"):
            valores[chave] = valor == "true"
        else:
            valores[chave] = float(valor)
    return tags, valores, int(instante)


class InfluxMemoria:
    """Identidade de ponto como no InfluxDB: (measurement, tags, timestamp) → campos (último vence)."""

    def __init__(self):
        self.pontos = {}
        self.indisponivel = False
        self.escritas = 0

    def gravar(self, snapshot):
        if self.indisponivel:
            raise FalhaDestino("destino_indisponivel")
        for linha in pontos_do_snapshot(snapshot):
            tags, valores, instante = ler_linha(linha)
            chave = (tuple(sorted(tags.items())), instante)
            self.pontos[chave] = {**self.pontos.get(chave, {}), **valores}
        self.escritas += 1

    def ler(self, foto_id, versao, instante):
        if self.indisponivel:
            raise FalhaDestino("destino_indisponivel")
        resultado = {}
        for (tags, momento), valores in self.pontos.items():
            tags = dict(tags)
            if tags["foto_id"] == foto_id and tags["versao_politica"] == versao and abs(momento - instante) < 10**9:
                resultado[tags["grandeza"]] = dict(valores)
        return resultado


class BaseSincronizador(unittest.TestCase):
    def setUp(self):
        self.foto = foto("navegador_declarado")
        self.foto_id = self.foto["foto_id"]
        self.repositorio = RepositorioAssociacoesMemoria({self.foto_id: self.foto})
        self.influx = InfluxMemoria()
        self.leituras = [leitura("temperature", -2, 23.38), leitura("humidity", 3, 61.0), leitura("pressure", -1, 101325.0)]
        self.consultas_sensores = 0
        self.falha_sensores = None
        self.agora = CAPTURA + timedelta(seconds=700)
        self.repositorio.agora = self.agora

    def ler_sensores(self, instante, tolerancia):
        self.consultas_sensores += 1
        if self.falha_sensores:
            raise self.falha_sensores
        return list(self.leituras), "remota"

    def novo(self, politica=POLITICA, destino=None):
        return SincronizadorMetadados(self.repositorio, politica, self.ler_sensores, destino or (lambda: self.influx),
                                      relogio=lambda: self.agora, dono="teste:" + uuid.uuid4().hex[:6])

    def avancar(self, segundos):
        self.agora += timedelta(seconds=segundos)
        self.repositorio.agora = self.agora

    def linha(self, versao=POLITICA.versao):
        return self.repositorio.linhas[(self.foto_id, versao)]


class TestSincronizador(BaseSincronizador):
    def test_fluxo_completo_grava_quatro_pontos_e_conclui(self):
        self.repositorio.reconciliar(POLITICA.versao)
        self.assertEqual(self.novo().processar_proxima(), "sincronizado")
        linha = self.linha()
        self.assertEqual((linha["estado"], linha["resultado"]["estado"]), ("sincronizado", "associada"))
        self.assertEqual(len(self.influx.pontos), 4)
        self.assertEqual(self.influx.ler(str(self.foto_id), POLITICA.versao, linha["resultado"]["instante_ponto_ns"])
                         ["temperatura"]["valor_leitura"], 23.38)
        self.assertIsNone(self.novo().processar_proxima())   # fila vazia

    def test_aguarda_janela_de_estabilizacao_sem_contar_tentativa(self):
        self.agora = CAPTURA + timedelta(seconds=30)
        self.repositorio.agora = self.agora
        self.repositorio.reconciliar(POLITICA.versao)
        self.assertEqual(self.novo().processar_proxima(), "aguardando_janela")
        linha = self.linha()
        self.assertEqual((linha["estado"], linha["tentativas"], linha["proxima_execucao"]),
                         ("pendente", 0, CAPTURA + timedelta(seconds=660)))
        self.assertEqual(self.consultas_sensores, 0)
        self.assertIsNone(self.novo().processar_proxima())   # ainda não disponível
        self.avancar(631)
        self.assertEqual(self.novo().processar_proxima(), "sincronizado")

    def test_falha_ao_ler_sensores_nao_vira_ausencia_de_leituras(self):
        self.repositorio.reconciliar(POLITICA.versao)
        self.falha_sensores = FalhaConsulta("origem_indisponivel", 503)
        self.assertEqual(self.novo().processar_proxima(), "pendente")
        linha = self.linha()
        self.assertEqual((linha["erro_codigo"], linha["resultado"]), ("sensores_origem_indisponivel", None))
        self.assertEqual(linha["proxima_execucao"], self.agora + timedelta(seconds=30))
        self.assertEqual(self.influx.escritas, 0)

    def test_influx_indisponivel_preserva_snapshot_e_recupera(self):
        self.repositorio.reconciliar(POLITICA.versao)
        self.influx.indisponivel = True
        self.assertEqual(self.novo().processar_proxima(), "pendente")
        linha = self.linha()
        self.assertEqual((linha["estado"], linha["erro_codigo"]), ("pendente", "destino_indisponivel"))
        snapshot = deepcopy(linha["resultado"])
        self.assertIsNotNone(snapshot)
        # Leitura atrasada chega antes da nova tentativa: o snapshot congelado não muda.
        self.leituras.append(leitura("temperature", 0, 99.0))
        self.influx.indisponivel = False
        self.avancar(30)
        self.assertEqual(self.novo().processar_proxima(), "sincronizado")
        self.assertEqual(self.linha()["resultado"], snapshot)
        self.assertEqual(self.consultas_sensores, 1)
        self.assertEqual(self.influx.ler(str(self.foto_id), POLITICA.versao, snapshot["instante_ponto_ns"])
                         ["temperatura"]["valor_leitura"], 23.38)

    def test_destino_nao_configurado_mantem_pendente(self):
        self.repositorio.reconciliar(POLITICA.versao)

        def sem_destino():
            raise FalhaDestino("destino_nao_configurado")
        self.assertEqual(self.novo(destino=sem_destino).processar_proxima(), "pendente")
        linha = self.linha()
        self.assertEqual((linha["erro_codigo"], linha["proxima_execucao"]), ("destino_nao_configurado", self.agora + timedelta(seconds=300)))
        self.assertIsNotNone(linha["resultado"])

    def test_sem_credencial_de_leitura_grava_mas_nao_conclui(self):
        """Token só de escrita: HTTP 204 não basta; a tarefa espera a credencial de leitura."""
        self.repositorio.reconciliar(POLITICA.versao)
        sem_leitura = InfluxMemoria()

        def ler_recusado(*_argumentos):
            raise FalhaDestino("leitura_confirmacao_nao_configurada")
        sem_leitura.ler = ler_recusado
        self.assertEqual(self.novo(destino=lambda: sem_leitura).processar_proxima(), "pendente")
        linha = self.linha()
        self.assertEqual((linha["estado"], linha["erro_codigo"], linha["proxima_execucao"]),
                         ("pendente", "leitura_confirmacao_nao_configurada", self.agora + timedelta(seconds=300)))
        snapshot = deepcopy(linha["resultado"])
        self.assertEqual((sem_leitura.escritas, len(sem_leitura.pontos)), (1, 4))
        # Credencial de leitura entregue: mesma identidade, mesmo snapshot, conclui sem duplicar.
        self.influx.pontos = sem_leitura.pontos
        self.avancar(300)
        self.assertEqual(self.novo().processar_proxima(), "sincronizado")
        self.assertEqual((self.linha()["resultado"], len(self.influx.pontos), self.consultas_sensores), (snapshot, 4, 1))

    def test_falha_apos_influx_aceitar_e_antes_de_confirmar_nao_duplica(self):
        self.repositorio.reconciliar(POLITICA.versao)
        self.repositorio.falhar_conclusao = 1
        self.assertEqual(self.novo().processar_proxima(), "banco_indisponivel")
        self.assertEqual(self.influx.escritas, 1)
        self.repositorio.expirar_reservas()                  # reinício: a reserva expira
        self.assertEqual(self.novo().processar_proxima(), "sincronizado")
        self.assertEqual(self.influx.escritas, 2)
        self.assertEqual(len(self.influx.pontos), 4)         # mesmo registro lógico, sem duplicação

    def test_concorrencia_mesma_foto_um_reclama_por_vez(self):
        self.repositorio.reconciliar(POLITICA.versao)
        primeiro = self.repositorio.reclamar("a", 120, POLITICA.versao)
        self.assertIsNotNone(primeiro)
        self.assertIsNone(self.repositorio.reclamar("b", 120, POLITICA.versao))
        # Mesmo que dois processos gravem (reserva expirada no meio), o conteúdo é o mesmo snapshot.
        self.repositorio.expirar_reservas()
        resultados = []
        barreira = threading.Barrier(2)

        def rodar():
            barreira.wait()
            resultados.append(self.novo().processar_proxima())
        fios = [threading.Thread(target=rodar) for _ in range(2)]
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join()
        self.assertEqual(sorted(resultados, key=str), sorted(["sincronizado", None], key=str))
        self.assertEqual(len(self.influx.pontos), 4)

    def test_mudanca_de_politica_gera_nova_versao_e_preserva_a_anterior(self):
        self.repositorio.reconciliar(POLITICA.versao)
        self.novo().processar_proxima()
        anterior = deepcopy(self.linha())
        estreita = replace(POLITICA, tolerancia_segundos=2)
        self.repositorio.reconciliar(estreita.versao)
        self.assertEqual(self.novo(estreita).processar_proxima(), "sincronizado")
        nova = self.linha(estreita.versao)["resultado"]
        self.assertEqual({t: g["estado"] for t, g in nova["grandezas"].items()},
                         {"temperatura": "correspondencia_encontrada", "umidade": "sem_leitura_na_tolerancia",
                          "pressao": "correspondencia_encontrada"})
        self.assertEqual(self.linha(), anterior)
        self.assertEqual(len(self.influx.pontos), 8)

    def test_foto_sem_horario_e_foto_nao_armazenada(self):
        self.foto.update(fonte_horario="ausente", captura_declarada_utc=None)
        self.repositorio.reconciliar(POLITICA.versao)
        self.assertEqual(self.novo().processar_proxima(), "sincronizado")
        self.assertEqual(self.consultas_sensores, 0)
        self.assertEqual(self.linha()["resultado"]["estado"], "horario_nao_utilizavel")
        outra = foto(foto_id=uuid.uuid4(), estado_armazenamento="armazenado")
        self.repositorio.fotos[outra["foto_id"]] = outra
        self.repositorio.reconciliar(POLITICA.versao)
        outra["estado_armazenamento"] = "erro"
        self.assertEqual(self.novo().processar_proxima(), "erro")

    def test_espera_crescente_limitada(self):
        self.assertEqual([espera_apos_falha(n) for n in (1, 2, 3, 10, 20)], [30, 60, 120, 3600, 3600])


class TestRotas(BaseSincronizador):
    def setUp(self):
        super().setUp()
        self.usuarios = RepositorioMemoria()
        self.configuracao = ConfiguracaoUsuarios(secrets.token_hex(32))
        self.cliente_humano = self.usuarios.criar("pessoa", "x")
        app.dependency_overrides[obter_repositorio] = lambda: self.usuarios
        app.dependency_overrides[configuracao_usuarios] = lambda: self.configuracao
        self.http = TestClient(app)
        self.repositorio.reconciliar(POLITICA.versao)
        self.novo().processar_proxima()
        linhas = [dict(self.linha(), criado_em=CAPTURA)]
        servico = type("S", (), {"obter": lambda _s, _id: self.foto})()
        self.patches = [patch("auth_service.rotas_associacao.obter_servico_fotografias", return_value=servico),
                        patch("auth_service.rotas_associacao.RepositorioAssociacoes", return_value=type(
                            "R", (), {"obter": lambda _s, _id: linhas})()),
                        patch("auth_service.rotas_associacao.obter_destino", return_value=self.influx)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.http.close()
        app.dependency_overrides.clear()

    def consultar(self, cabecalho=True, **parametros):
        headers = {"Authorization": "Bearer " + emitir_token_usuario(self.configuracao, self.cliente_humano)} if cabecalho else {}
        return self.http.get(f"/api/fotografias/{self.foto_id}/associacao-ambiental", headers=headers, params=parametros)

    def test_cliente_le_associacao_e_verifica_no_influx(self):
        self.assertEqual(self.consultar(cabecalho=False).status_code, 401)
        corpo = self.consultar(verificar_influx="true").json()
        self.assertEqual((corpo["sincronizacao"]["estado"], corpo["horario"]["confiabilidade"]),
                         ("sincronizado", "declarado_navegador"))
        self.assertEqual(corpo["associacao"]["grandezas"]["temperatura"]["valor"], 23.38)
        self.assertEqual(corpo["persistencia_influx"]["verificacao"], "confirmada")
        self.influx.indisponivel = True
        self.assertEqual(self.consultar(verificar_influx="true").json()["persistencia_influx"]["verificacao"], "indisponivel")
        self.assertIsNone(self.consultar().json()["persistencia_influx"])


if __name__ == "__main__":
    unittest.main()
