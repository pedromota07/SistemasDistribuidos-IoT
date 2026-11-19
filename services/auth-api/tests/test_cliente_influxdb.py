"""Consulta remota validada com CSV sintético, transporte simulado e HTTP loopback."""
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
from threading import Thread
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from auth_service.cliente_influxdb import (
    ClienteInfluxLeitura, ConfiguracaoLeitura, construir_consulta, interpretar_csv, janela_consulta,
)
from auth_service.consulta_sensores import FalhaConsulta, IntervaloConsulta, instante_em_nanos, instante_utc

DADOS = (Path(__file__).parent / "dados/leituras.csv").read_bytes()


def configuracao_teste(**valores):
    return replace(ConfiguracaoLeitura("https://influx.invalid", "organizacao_teste", "bucket_teste",
                                      "medidas_teste", secrets.token_hex(32)), **valores)


class RespostaSimulada(BytesIO):
    def __init__(self, conteudo=DADOS, estado=200, tipo="text/csv; charset=utf-8"):
        super().__init__(conteudo)
        self.status = estado
        self.headers = {"Content-Type": tipo}


class TestClienteInflux(unittest.TestCase):
    def setUp(self):
        self.configuracao = configuracao_teste()
        self.intervalo = IntervaloConsulta.criar("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", 7)

    def test_leitura_tabelas_multiplas_nulos_campos_e_series(self):
        registros = interpretar_csv(DADOS, self.configuracao, self.intervalo)
        self.assertEqual(len(registros), 5)
        self.assertEqual({registro["campo"] for registro in registros}, {"temperature", "humidity", "pressure", "rssi"})
        self.assertEqual([registro["valor"] for registro in registros if registro["campo"] == "temperature"], [23.5, None])
        pressao = next(registro for registro in registros if registro["campo"] == "pressure")
        self.assertEqual((pressao["valor"], pressao["instante"], pressao["marcadores"]),
                         (101325, "2026-01-01T00:00:01Z", {"dispositivo": "estufa-b"}))
        self.assertEqual(registros[-1]["instante"], "2026-01-01T00:10:00.000000001Z")

    def test_fuso_e_nanos_preservados(self):
        intervalo = IntervaloConsulta.criar("2025-12-31T21:00:00.000000001-03:00", "2026-01-01T01:00:00+00:00", 7)
        self.assertEqual(instante_utc(intervalo.inicio_ns), "2026-01-01T00:00:00.000000001Z")
        self.assertEqual(instante_em_nanos("2026-01-01T00:00:00.000000002Z") - intervalo.inicio_ns, 1)

    def test_limites_exatos_inicio_inclusivo_fim_exclusivo(self):
        dados = DADOS.split(b"\n\n")[0].splitlines()
        uma_linha = b"\n".join(dados[:5])
        self.assertEqual(len(interpretar_csv(uma_linha, self.configuracao, self.intervalo)), 1)
        for instante in (b"2026-01-02T00:00:00Z", b"2025-12-31T23:59:59.999999999Z"):
            with self.assertRaises(FalhaConsulta):
                interpretar_csv(uma_linha.replace(b"2026-01-01T00:00:00Z", instante), self.configuracao, self.intervalo)

    def test_periodo_sem_dados_e_cabecalho_vazio(self):
        for conteudo in (b"", b"\r\n", b"\n".join(DADOS.splitlines()[:4])):
            self.assertEqual(interpretar_csv(conteudo, self.configuracao, self.intervalo), [])

    def test_default_de_tag_e_valor_preservado(self):
        conteudo = b"\n".join(DADOS.splitlines()[:5]).replace(b"#default,_result,,,,,,", b"#default,_result,,,12.5,,,estufa-padrao")
        conteudo = conteudo.replace(b",23.5,", b",,").replace(b",estufa-a", b",")
        registro = interpretar_csv(conteudo, self.configuracao, self.intervalo)[0]
        self.assertEqual(registro["valor"], 12.5)
        self.assertEqual(registro["marcadores"], {"dispositivo": "estufa-padrao"})

    def test_erro_csv_apos_resultado_parcial_nao_retorna_sucesso(self):
        erro = b'\n\n#datatype,string,long\n,error,reference\n,detalhe-privado,897\n'
        for conteudo in (erro, DADOS + erro):
            with self.assertRaises(FalhaConsulta) as contexto:
                interpretar_csv(conteudo, self.configuracao, self.intervalo)
            self.assertEqual(contexto.exception.codigo, "erro_parcial_origem")
            self.assertNotIn("privado", str(contexto.exception))

    def test_rejeita_formato_tipo_campos_valores_e_bloco_incompleto(self):
        for conteudo in (b'{"error":"privado"}', b"#datatype,string,long\n", DADOS.replace(b",23.5,", b",NaN,"),
                         DADOS.replace(b",23.5,", b",Infinity,"), DADOS.replace(b",23.5,", b",texto,"),
                         DADOS.replace(b"medidas_teste", b"outra"), DADOS.replace(b",temperature,", b",segredo,"),
                         DADOS.replace(b",double,", b",boolean,"), DADOS + b'\n"sem-fechar',
                         DADOS.replace(b",-67,", b",9223372036854775808,"), b"\xff"):
            with self.subTest(conteudo=conteudo[:20]), self.assertRaises(FalhaConsulta):
                interpretar_csv(conteudo, self.configuracao, self.intervalo)

    def test_limite_global_recusa_resultado_incompleto(self):
        with self.assertRaises(FalhaConsulta) as contexto:
            interpretar_csv(DADOS, replace(self.configuracao, limite=4), self.intervalo)
        self.assertEqual((contexto.exception.estado_http, contexto.exception.codigo), (422, "limite_leituras_excedido"))
        self.assertEqual(len(interpretar_csv(DADOS, replace(self.configuracao, limite=5), self.intervalo)), 5)

    def test_chama_somente_post_query_sem_retentativa(self):
        abrir = Mock(return_value=RespostaSimulada())
        ClienteInfluxLeitura(self.configuracao, abrir).consultar_medicoes(self.intervalo)
        abrir.assert_called_once()
        requisicao = abrir.call_args.args[0]
        self.assertEqual((requisicao.method, urlsplit(requisicao.full_url).path), ("POST", "/api/v2/query"))
        self.assertEqual(abrir.call_args.kwargs, {"timeout": 10})
        corpo = json.loads(requisicao.data)
        self.assertIn("|> range(start: 2026-01-01T00:00:00Z, stop: 2026-01-02T00:00:00Z)", corpo["query"])
        self.assertIn("|> limit(n: 1001)", corpo["query"])
        self.assertEqual(corpo["dialect"]["annotations"], ["datatype", "group", "default"])
        self.assertEqual(corpo["dialect"]["dateTimeFormat"], "RFC3339Nano")
        for proibido in ("/write", "/delete", "to(", "http.", "import "):
            self.assertNotIn(proibido, requisicao.full_url + corpo["query"])
        self.assertFalse(any(hasattr(ClienteInfluxLeitura, nome) for nome in ("gravar", "escrever", "excluir", "write", "delete")))

    def test_timeout_rede_e_http_externos_tratados(self):
        casos = [(TimeoutError("privado"), 504), (URLError(TimeoutError("privado")), 504),
                 (URLError("privado"), 503)]
        casos += [(HTTPError("https://privado.invalid", codigo, "privado", {}, BytesIO(b"privado")), esperado)
                  for codigo, esperado in ((401, 503), (403, 503), (429, 503), (500, 502), (503, 503), (302, 502))]
        for erro, esperado in casos:
            abrir = Mock(side_effect=erro)
            with self.assertRaises(FalhaConsulta) as contexto:
                ClienteInfluxLeitura(self.configuracao, abrir).consultar_medicoes(self.intervalo)
            self.assertEqual(contexto.exception.estado_http, esperado)
            self.assertNotIn("privado", str(contexto.exception))
            abrir.assert_called_once()

    def test_tipo_tamanho_estado_e_prazo_da_resposta(self):
        for resposta in (RespostaSimulada(tipo="application/json"), RespostaSimulada(estado=204),
                         RespostaSimulada(b"x" * 1025)):
            with self.assertRaises(FalhaConsulta):
                ClienteInfluxLeitura(replace(self.configuracao, maximo_bytes=1024), Mock(return_value=resposta)).consultar_medicoes(self.intervalo)
        with patch("auth_service.cliente_influxdb.time.monotonic", side_effect=[0, 11]):
            with self.assertRaises(FalhaConsulta) as contexto:
                ClienteInfluxLeitura(self.configuracao, Mock(return_value=RespostaSimulada())).consultar_medicoes(self.intervalo)
            self.assertEqual(contexto.exception.estado_http, 504)

    def test_configuracao_rejeita_injecao_url_e_valores_inseguros(self):
        for alteracao in ({"url": "http://professor.invalid"}, {"url": "https://a:b@professor.invalid"},
                          {"url": "https://professor.invalid/api/v2/write"}, {"url": "https://professor.invalid?token=algo"},
                          {"bucket": 'a") |> to(bucket:"outro")'}, {"medicao": '${die(msg:"x")}'},
                          {"token": "invalido\n"}, {"campos": ("password",)}, {"limite": 0}, {"limite": 10001},
                          {"timeout": 0}, {"maximo_bytes": 100}):
            with self.assertRaises(FalhaConsulta):
                replace(self.configuracao, **alteracao)
        self.assertNotIn(self.configuracao.token, repr(self.configuracao))

    def test_configuracao_ausente_nao_reutiliza_token_local(self):
        with patch.dict(os.environ, {"INFLUXDB_ADMIN_TOKEN": secrets.token_hex(32)}, clear=True):
            with self.assertRaises(FalhaConsulta) as contexto:
                ConfiguracaoLeitura.ambiente()
            self.assertEqual(contexto.exception.codigo, "origem_nao_configurada")

    def test_limites_configuraveis_tem_tetos(self):
        for valor in ("0", "-1", "32", "ilimitado"):
            with patch.dict(os.environ, {"JANELA_CONSULTA_DIAS": valor}), self.assertRaises(FalhaConsulta):
                janela_consulta()
        with patch.dict(os.environ, {"JANELA_CONSULTA_DIAS": "7"}):
            self.assertEqual(janela_consulta(), 7)

    def test_http_real_loopback_e_redirecionamento_recusado(self):
        recebidos = []

        class ServidorConsulta(BaseHTTPRequestHandler):
            def do_POST(self):
                recebidos.append((self.command, self.path, self.rfile.read(int(self.headers["Content-Length"]))))
                if len(recebidos) == 1:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv")
                    self.end_headers()
                    self.wfile.write(DADOS)
                else:
                    self.send_response(307)
                    self.send_header("Location", "/destino-proibido")
                    self.end_headers()

            def log_message(self, format, *args):
                pass

        servidor = ThreadingHTTPServer(("127.0.0.1", 0), ServidorConsulta)
        tarefa = Thread(target=servidor.serve_forever, daemon=True)
        tarefa.start()
        try:
            cliente = ClienteInfluxLeitura(replace(self.configuracao, url="http://127.0.0.1:" + str(servidor.server_port)))
            self.assertEqual(len(cliente.consultar_medicoes(self.intervalo)), 5)
            with self.assertRaises(FalhaConsulta):
                cliente.consultar_medicoes(self.intervalo)
            self.assertEqual(len(recebidos), 2)
            self.assertTrue(all(metodo == "POST" and urlsplit(caminho).path == "/api/v2/query"
                                for metodo, caminho, corpo in recebidos))
        finally:
            servidor.shutdown()
            servidor.server_close()
            tarefa.join(timeout=2)
