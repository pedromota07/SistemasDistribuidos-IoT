"""Contrato HTTP protegido usando verificador JWT real e dados de teste explícitos."""
from datetime import datetime, timedelta, timezone
import os
import secrets
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from auth_service.banco_dados import obter_repositorio
from auth_service.cliente_influxdb import ClienteInfluxLeitura
from auth_service.consulta_sensores import FalhaConsulta
from auth_service.main import app
from auth_service.tokens import Configuracao, ConfiguracaoUsuarios, configuracao_usuarios, emitir_token, emitir_token_usuario
from test_autenticacao import RepositorioMemoria
from test_cliente_influxdb import configuracao_teste, RespostaSimulada, DADOS


class TestConsultaSensores(unittest.TestCase):
    def setUp(self):
        self.repositorio = RepositorioMemoria()
        self.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32))
        self.usuario = self.repositorio.criar("pessoa", "nao-utilizado-no-teste-de-bearer")
        self.administrador = self.repositorio.criar("administrador", "nao-utilizado-no-teste-de-bearer", "administrador")
        app.dependency_overrides[obter_repositorio] = lambda: self.repositorio
        app.dependency_overrides[configuracao_usuarios] = lambda: self.configuracao_humana
        self.abrir = Mock(side_effect=lambda *args, **kwargs: RespostaSimulada())
        self.leitor = ClienteInfluxLeitura(configuracao_teste(), self.abrir)
        self.substituicao = patch("auth_service.rotas_sensores.obter_cliente_leitura", return_value=self.leitor)
        self.fabrica = self.substituicao.start()
        self.ambiente = patch.dict(os.environ, {"JANELA_CONSULTA_DIAS": "7"})
        self.ambiente.start()
        self.cliente = TestClient(app)
        self.parametros = {"inicio": "2025-12-31T21:00:00-03:00", "fim": "2026-01-02T00:00:00Z"}

    def tearDown(self):
        self.cliente.close()
        self.substituicao.stop()
        self.ambiente.stop()
        app.dependency_overrides.clear()

    def cabecalho(self, usuario=None, instante=None):
        return {"Authorization": "Bearer " + emitir_token_usuario(self.configuracao_humana, usuario or self.usuario, instante)}

    def consultar(self, **valores):
        return self.cliente.get("/api/sensores/leituras", **valores)

    def test_cliente_e_administrador_leem_fixture_sem_fundir_instantes(self):
        for usuario in (self.usuario, self.administrador):
            resposta = self.consultar(params=self.parametros, headers=self.cabecalho(usuario))
            self.assertEqual(resposta.status_code, 200)
            dados = resposta.json()
            self.assertEqual((dados["inicio"], dados["quantidade"], dados["campos_ausentes"]), ("2026-01-01T00:00:00Z", 5, []))
            self.assertFalse(dados["unidades_confirmadas"])
            self.assertTrue(all(unidade is None for unidade in dados["unidades"].values()))
            self.assertEqual(dados["identificador_requisicao"], resposta.headers["x-identificador-requisicao"])
            self.assertEqual(resposta.headers["cache-control"], "no-store")

    def test_ausente_expirado_adulterado_servico_e_conta_inativa_401(self):
        configuracao_servico = Configuracao("servico-teste", "c" * 64, "d" * 128, "emissor", "servicos")
        cabecalhos = [{}, {"Authorization": "Bearer invalido"},
                      self.cabecalho(instante=datetime.now(timezone.utc) - timedelta(hours=1)),
                      {"Authorization": "Bearer " + emitir_token(configuracao_servico, ["sensores:ler"])}]
        for cabecalho in cabecalhos:
            self.assertEqual(self.consultar(params=self.parametros, headers=cabecalho).status_code, 401)
        cabecalho = self.cabecalho()
        self.usuario["ativo"] = False
        self.assertEqual(self.consultar(params=self.parametros, headers=cabecalho).status_code, 401)
        self.abrir.assert_not_called()
        self.fabrica.assert_not_called()

    def test_papel_nao_autorizado_403_sem_criar_terceiro_papel_real(self):
        cabecalho = self.cabecalho()
        # Estado impossível no schema atual; testa a defesa explícita sem alterar PostgreSQL.
        self.usuario["papel"] = "sem_permissao"
        self.assertEqual(self.consultar(params=self.parametros, headers=cabecalho).status_code, 403)
        self.abrir.assert_not_called()

    def test_intervalos_invalidos_sem_acesso_remoto(self):
        for inicio, fim in (("2026-01-01T00:00:00", "2026-01-02T00:00:00Z"),
                            ("2026-01-01", "2026-01-02"), ("1700000000", "1800000000"),
                            ("2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
                            ("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z"),
                            ("2026-01-01T00:00:00Z", "2026-01-08T00:00:00.000000001Z"),
                            ("2026-01-01T00:00:00-00:00", "2026-01-02T00:00:00Z"),
                            ("2026-01-01T00:00:00+03:99", "2026-01-02T00:00:00Z"),
                            ("2026-02-30T00:00:00Z", "2026-03-01T00:00:00Z"),
                            ('x") |> to(bucket:"outro")', "2026-01-02T00:00:00Z")):
            resposta = self.consultar(params={"inicio": inicio, "fim": fim}, headers=self.cabecalho())
            self.assertEqual(resposta.status_code, 422)
        self.abrir.assert_not_called()

    def test_janela_exata_sete_dias_aceita(self):
        parametros = {"inicio": "2026-01-01T00:00:00Z", "fim": "2026-01-08T00:00:00Z"}
        self.assertEqual(self.consultar(params=parametros, headers=self.cabecalho()).status_code, 200)

    def test_rejeita_limite_usuario_flux_datas_duplicadas_ou_ausentes(self):
        for parametros in ({}, {"inicio": self.parametros["inicio"]},
                           {**self.parametros, "limite": "0"}, {**self.parametros, "flux": "from(bucket:secreto)"},
                           [*self.parametros.items(), ("inicio", self.parametros["inicio"]) ]):
            self.assertEqual(self.consultar(params=parametros, headers=self.cabecalho()).status_code, 422)
        self.abrir.assert_not_called()

    def test_ausencia_de_campos_nao_vira_zero(self):
        self.abrir.side_effect = lambda *args, **kwargs: RespostaSimulada(b"\n".join(DADOS.splitlines()[:6]))
        dados = self.consultar(params=self.parametros, headers=self.cabecalho()).json()
        self.assertEqual(dados["campos_ausentes"], ["humidity", "pressure", "rssi"])
        self.assertEqual([registro["valor"] for registro in dados["leituras"]], [23.5, None])

    def test_resposta_vazia_explicita(self):
        self.abrir.side_effect = lambda *args, **kwargs: RespostaSimulada(b"")
        resposta = self.consultar(params=self.parametros, headers=self.cabecalho())
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["leituras"], [])
        self.assertEqual(resposta.json()["quantidade"], 0)

    def test_origem_nao_configurada_503_preserva_login(self):
        self.fabrica.side_effect = FalhaConsulta("origem_nao_configurada", 503)
        self.assertEqual(self.consultar(params=self.parametros, headers=self.cabecalho()).status_code, 503)
        self.assertEqual(self.cliente.get("/usuarios/eu", headers=self.cabecalho()).status_code, 200)

    def test_erros_e_logs_nao_revelam_corpo_token_ou_url(self):
        from urllib.error import HTTPError
        from io import BytesIO
        for codigo in (401, 403, 500):
            self.abrir.side_effect = HTTPError("https://origem-privada.invalid", codigo,
                                             "segredo-privado", {}, BytesIO(b"segredo-privado"))
            with self.assertLogs("uvicorn.error", level="INFO") as registros:
                resposta = self.consultar(params=self.parametros, headers=self.cabecalho())
            self.assertEqual(resposta.status_code, 503 if codigo in (401, 403) else 502)
            texto = resposta.text + "\n".join(registros.output)
            for segredo in ("origem-privada", "segredo-privado", self.leitor.configuracao.token):
                self.assertNotIn(segredo, texto)
            self.assertIn("duracao_ms=", texto)
            self.assertIn(resposta.headers["x-identificador-requisicao"], texto)

    def test_limite_excedido_e_falha_parcial_nao_publicam_leituras(self):
        from dataclasses import replace
        self.leitor.configuracao = replace(self.leitor.configuracao, limite=4)
        resposta = self.consultar(params={**self.parametros, "resolucao": "bruta"}, headers=self.cabecalho())
        self.assertEqual(resposta.status_code, 422)
        self.assertNotIn("leituras", resposta.json())
        self.abrir.side_effect = lambda *args, **kwargs: RespostaSimulada(b'\n,error,reference\n,privado,1')
        self.assertEqual(self.consultar(params=self.parametros, headers=self.cabecalho()).status_code, 502)

    def test_auto_recorre_a_agregacao_e_declara_a_janela(self):
        from dataclasses import replace
        from json import loads
        self.leitor.configuracao = replace(self.leitor.configuracao, limite=4)
        self.abrir.side_effect = [RespostaSimulada(), RespostaSimulada(b"\n".join(DADOS.splitlines()[:5]))]
        resposta = self.consultar(params=self.parametros, headers=self.cabecalho())
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["resolucao"], "agregada")
        self.assertEqual(resposta.json()["agregacao"], {"metodo": "media", "janela_segundos": 86400})
        self.assertIn("aggregateWindow(every: 86400s", loads(self.abrir.call_args.args[0].data)["query"])
        self.assertEqual(self.abrir.call_count, 2)

    def test_unidades_so_declaradas_com_confirmacao(self):
        from dataclasses import replace
        self.leitor.configuracao = replace(self.leitor.configuracao, unidades_confirmadas=True)
        dados = self.consultar(params=self.parametros, headers=self.cabecalho()).json()
        self.assertEqual(dados["unidades"], {"temperature": "°C", "humidity": "%", "pressure": "Pa", "rssi": None})
        self.assertTrue(dados["unidades_confirmadas"])
