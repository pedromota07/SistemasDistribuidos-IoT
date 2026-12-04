"""Rotas de leitura da interface web: galeria, usuários, resumo, histórico e estado."""
from datetime import datetime, timezone
import os
import secrets
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient

from auth_service.banco_dados import obter_repositorio
from auth_service.cliente_influxdb import ConfiguracaoLeitura, construir_consulta
from auth_service.consulta_analises import montar_analise
from auth_service.consulta_painel import (
    CursorInvalido, ItemFotografia, PaginaFotografias, codificar_cursor, decodificar_cursor,
)
from auth_service.consulta_sensores import FalhaConsulta, IntervaloConsulta
from auth_service.historico_integrado import correlacionar
from auth_service.main import app
from auth_service.tokens import ConfiguracaoUsuarios, configuracao_usuarios, emitir_token_usuario
from test_autenticacao import RepositorioMemoria

AGORA = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
VARIAVEIS_INFLUX = ("URL_INFLUX_LEITURA", "ORGANIZACAO_INFLUX_LEITURA", "BUCKET_INFLUX_LEITURA",
                    "MEDICAO_INFLUX_LEITURA", "TOKEN_INFLUX_LEITURA")


class RepositorioUsuariosListavel(RepositorioMemoria):
    def listar(self, limite=50, apos=None, papel=None, ativo=None):
        itens = sorted(self.usuarios.values(), key=lambda u: (u["criado_em"], str(u["identificador"])))
        if papel:
            itens = [u for u in itens if u["papel"] == papel]
        if ativo is not None:
            itens = [u for u in itens if u["ativo"] == ativo]
        if apos:
            itens = [u for u in itens if (u["criado_em"], str(u["identificador"])) > (apos[0], str(apos[1]))]
        return itens[:limite + 1]


def item(foto_id=None, capturada=None, **extras):
    dados = {"foto_id": foto_id or uuid.uuid4(), "usuario_id": uuid.uuid4(), "mime": "image/jpeg",
             "tamanho_bytes": 10, "largura": 4, "altura": 3, "enviada_em": AGORA,
             "fonte_horario": "exif_com_fuso" if capturada else "ausente",
             "capturada_em_local": None, "offset_captura": None, "capturada_em_utc": capturada,
             "estado_armazenamento": "armazenado", "estado_analise": "concluido", "quantidade_deteccoes": 1,
             "texto_ocr_encontrado": False, "versoes_disponiveis": ["v3"], "arquivo": "/api/fotografias/x/arquivo"}
    dados.update(extras)
    return ItemFotografia(**dados)


class RepositorioPainelFalso:
    versao_pipeline = "yolov8s-coco-tesseract-v3-ocr-det"

    def __init__(self):
        self.argumentos = None
        self.fotos_periodo = ([], False, [], False)

    def listar_fotografias(self, **argumentos):
        self.argumentos = argumentos
        if argumentos.get("cursor") == "ruim":
            raise CursorInvalido()
        return PaginaFotografias(itens=[item()], proximo_cursor=None, limite=argumentos["limite"],
                                 ordenacao=argumentos["ordenacao"], versao_pipeline=self.versao_pipeline)

    def fotografias_no_periodo(self, inicio, fim, correlacionar_navegador=False):
        self.argumentos = (inicio, fim)
        self.correlacionar_navegador = correlacionar_navegador
        return self.fotos_periodo

    def resumo(self):
        return {"armazenamento": {"armazenado": 3}, "analise": {"concluido": 2, "pendente": 1},
                "fonte_horario": {"ausente": 3}, "ultima_fotografia_enviada_em": AGORA,
                "ultimas_tarefas": [{"foto_id": uuid.uuid4(), "versao_pipeline": self.versao_pipeline,
                                     "estado": "concluido", "tentativas": 1, "erro_codigo": None,
                                     "criado_em": AGORA, "concluido_em": AGORA, "atualizado_em": AGORA}]}

    def verificar_banco(self):
        return None

    def ultima_conclusao(self):
        return {"concluido": AGORA, "fila": 0, "erros": 0}, None


class BaseRotas(unittest.TestCase):
    def setUp(self):
        self.usuarios = RepositorioUsuariosListavel()
        self.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32))
        self.cliente_humano = self.usuarios.criar("pessoa", "x")
        self.administrador = self.usuarios.criar("admin", "x", "administrador")
        app.dependency_overrides[obter_repositorio] = lambda: self.usuarios
        app.dependency_overrides[configuracao_usuarios] = lambda: self.configuracao_humana
        self.painel = RepositorioPainelFalso()
        self.substituicao = patch("auth_service.rotas_painel.obter_repositorio_painel", return_value=self.painel)
        self.substituicao.start()
        self.ambiente = patch.dict(os.environ, {nome: "" for nome in VARIAVEIS_INFLUX} | {"JANELA_CONSULTA_DIAS": "7"})
        self.ambiente.start()
        self.cliente = TestClient(app)

    def tearDown(self):
        self.cliente.close()
        self.ambiente.stop()
        self.substituicao.stop()
        app.dependency_overrides.clear()

    def cabecalho(self, usuario):
        return {"Authorization": "Bearer " + emitir_token_usuario(self.configuracao_humana, usuario)}


class TestListagemFotografias(BaseRotas):
    def test_exige_autenticacao_e_aceita_os_dois_papeis(self):
        self.assertEqual(self.cliente.get("/api/fotografias").status_code, 401)
        for usuario in (self.cliente_humano, self.administrador):
            resposta = self.cliente.get("/api/fotografias", headers=self.cabecalho(usuario))
            self.assertEqual(resposta.status_code, 200)
            corpo = resposta.json()
            self.assertEqual(len(corpo["itens"]), 1)
            self.assertTrue(resposta.headers["X-Identificador-Requisicao"])
            for interno in ("chave_objeto", "sha256", "bucket", "chave_idempotencia"):
                self.assertNotIn(interno, resposta.text)

    def test_encaminha_filtros_e_valida_parametros(self):
        cabecalho = self.cabecalho(self.cliente_humano)
        resposta = self.cliente.get("/api/fotografias", headers=cabecalho, params={
            "limite": 5, "ordenar": "capturada_em_utc", "estado_analise": "erro",
            "inicio": "2026-11-01T00:00:00-03:00", "fim": "2026-11-02T00:00:00Z"})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(self.painel.argumentos["limite"], 5)
        self.assertEqual(self.painel.argumentos["ordenacao"], "capturada_em_utc")
        self.assertEqual(self.painel.argumentos["inicio"], datetime(2026, 11, 1, 3, tzinfo=timezone.utc))
        for parametros in ({"limite": 0}, {"limite": 101}, {"ordenar": "sha256"}, {"estado_analise": "x"},
                           {"inicio": "2026-11-01T00:00:00"}, {"cursor": "ruim"},
                           {"inicio": "2026-11-02T00:00:00Z", "fim": "2026-11-01T00:00:00Z"}):
            with self.subTest(parametros=parametros):
                self.assertEqual(self.cliente.get("/api/fotografias", headers=cabecalho, params=parametros).status_code, 422)

    def test_cursor_ida_e_volta_e_recusa_outra_ordenacao(self):
        foto_id = uuid.uuid4()
        cursor = codificar_cursor("enviada_em", AGORA, foto_id)
        self.assertEqual(decodificar_cursor(cursor, "enviada_em"), (AGORA, foto_id))
        for errado, ordenacao in ((cursor, "capturada_em_utc"), ("!!", "enviada_em"), ("e30", "enviada_em")):
            with self.assertRaises(CursorInvalido):
                decodificar_cursor(errado, ordenacao)


class TestUsuarios(BaseRotas):
    def test_listagem_somente_administrador_paginada_e_sem_hash(self):
        for indice in range(3):
            self.usuarios.criar(f"conta{indice}", "hash-secreto")
        self.assertEqual(self.cliente.get("/usuarios", headers=self.cabecalho(self.cliente_humano)).status_code, 403)
        self.assertEqual(self.cliente.get("/usuarios").status_code, 401)
        cabecalho = self.cabecalho(self.administrador)
        primeira = self.cliente.get("/usuarios", headers=cabecalho, params={"limite": 3}).json()
        self.assertEqual(len(primeira["itens"]), 3)
        self.assertTrue(primeira["proximo_cursor"])
        segunda = self.cliente.get("/usuarios", headers=cabecalho,
                                   params={"limite": 3, "cursor": primeira["proximo_cursor"]}).json()
        self.assertEqual(len(segunda["itens"]), 2)
        self.assertIsNone(segunda["proximo_cursor"])
        nomes = [u["nome_usuario"] for u in primeira["itens"] + segunda["itens"]]
        self.assertEqual(len(set(nomes)), 5)
        self.assertNotIn("hash", str(primeira) + str(segunda))
        self.assertNotIn("versao_token", str(primeira))
        clientes = self.cliente.get("/usuarios", headers=cabecalho, params={"papel": "administrador"}).json()
        self.assertEqual([u["nome_usuario"] for u in clientes["itens"]], ["admin"])
        self.assertEqual(self.cliente.get("/usuarios", headers=cabecalho, params={"cursor": "x"}).status_code, 422)


class TestResumoEEstado(BaseRotas):
    def test_resumo_com_numeros_do_repositorio_e_origem_nao_configurada(self):
        corpo = self.cliente.get("/api/painel/resumo", headers=self.cabecalho(self.cliente_humano)).json()
        self.assertEqual(corpo["fotografias"]["total"], 3)
        self.assertEqual(corpo["fotografias"]["por_estado_analise"], {"concluido": 2, "pendente": 1})
        self.assertEqual(corpo["sensores"], {"origem_configurada": False, "origem": None})
        self.assertTrue(corpo["ultimas_tarefas"][0]["concluido_em"].endswith("Z"))

    def test_estado_exclusivo_de_administrador_e_worker_desconhecido(self):
        self.assertEqual(self.cliente.get("/api/sistema/estado", headers=self.cabecalho(self.cliente_humano)).status_code, 403)
        with patch("auth_service.rotas_painel._cache_estado", {"instante": 0.0, "valor": None}):
            corpo = self.cliente.get("/api/sistema/estado", headers=self.cabecalho(self.administrador)).json()
        componentes = corpo["componentes"]
        self.assertEqual(componentes["banco_metadados"]["estado"], "saudavel")
        self.assertEqual(componentes["origem_sensores"]["estado"], "nao_configurado")
        self.assertEqual(componentes["worker_analise"]["estado"], "desconhecido")
        self.assertEqual(componentes["armazenamento_fotografias"]["estado"], "desconhecido")
        for proibido in ("token", "password", "senha", "metadata-db", "http://"):
            self.assertNotIn(proibido, str(corpo).lower())


class TestHistoricoIntegrado(BaseRotas):
    def test_sem_origem_devolve_fotos_e_estado_factual(self):
        self.painel.fotos_periodo = ([item(capturada=AGORA)], False, [item()], False)
        resposta = self.cliente.get("/api/historico-integrado", headers=self.cabecalho(self.cliente_humano),
                                    params={"inicio": "2026-11-20T00:00:00Z", "fim": "2026-11-21T00:00:00Z"})
        self.assertEqual(resposta.status_code, 200)
        corpo = resposta.json()
        self.assertEqual(corpo["sensores"]["estado"], "nao_configurado")
        self.assertEqual(len(corpo["fotografias"]), 1)
        self.assertEqual(len(corpo["fotografias_sem_horario_confiavel"]), 1)
        self.assertEqual(corpo["correspondencias"], [])

    def test_intervalo_invalido(self):
        cabecalho = self.cabecalho(self.cliente_humano)
        for parametros in ({"inicio": "2026-11-20T00:00:00Z", "fim": "2026-12-20T00:00:00Z"},
                           {"inicio": "2026-11-20T00:00:00", "fim": "2026-11-21T00:00:00Z"},
                           {"inicio": "2026-11-20T00:00:00Z", "fim": "2026-11-21T00:00:00Z", "tolerancia_segundos": 9999}):
            self.assertEqual(self.cliente.get("/api/historico-integrado", headers=cabecalho, params=parametros).status_code, 422)

    def test_com_origem_correlaciona_dentro_da_tolerancia(self):
        self.painel.fotos_periodo = ([item(capturada=AGORA)], False, [], False)
        leituras = [{"instante": "2026-11-20T11:58:00Z", "campo": "temperature", "valor": 21.5, "marcadores": {}}]
        with patch("auth_service.rotas_painel.ConfiguracaoLeitura.ambiente",
                   return_value=ConfiguracaoLeitura("https://influx.exemplo", "org", "bucket", "medicao", "t" * 32,
                                                    campos=("temperature", "humidity"))), \
             patch("auth_service.rotas_painel.ClienteInfluxLeitura.consultar_medicoes", return_value=leituras):
            corpo = self.cliente.get("/api/historico-integrado", headers=self.cabecalho(self.cliente_humano),
                                     params={"inicio": "2026-11-20T00:00:00Z", "fim": "2026-11-21T00:00:00Z",
                                             "tolerancia_segundos": 300}).json()
        self.assertEqual(corpo["sensores"]["estado"], "disponivel")
        [correspondencia] = corpo["correspondencias"]
        self.assertEqual(correspondencia["leituras"]["temperature"]["diferenca_segundos"], -120.0)
        self.assertEqual(correspondencia["campos_sem_correspondencia"], ["humidity"])

    def test_historico_agregado_ainda_usa_vizinhas_brutas_para_correlacionar(self):
        self.painel.fotos_periodo = ([item(capturada=AGORA)], False, [], False)
        media = {"instante": "2026-11-20T11:59:00Z", "campo": "temperature", "valor": 20.0, "marcadores": {}}
        exata = {**media, "instante": "2026-11-20T12:00:00.250Z", "valor": 23.5}
        with patch("auth_service.rotas_painel.ConfiguracaoLeitura.ambiente",
                   return_value=ConfiguracaoLeitura("https://influx.exemplo", "org", "bucket", "medicao", "t" * 32,
                                                    campos=("temperature",))), \
             patch("auth_service.rotas_painel.ClienteInfluxLeitura.consultar_serie", return_value=([media], 60)), \
             patch("auth_service.rotas_painel.ClienteInfluxLeitura.consultar_vizinhas", return_value=[exata]) as vizinhas:
            corpo = self.cliente.get("/api/historico-integrado", headers=self.cabecalho(self.cliente_humano),
                                     params={"inicio": "2026-11-20T00:00:00Z", "fim": "2026-11-21T00:00:00Z"}).json()
        vizinhas.assert_called_once()
        self.assertEqual(corpo["sensores"]["consulta"]["agregacao"]["janela_segundos"], 60)
        self.assertEqual(corpo["sensores"]["consulta"]["leituras"], [media])
        leitura = corpo["correspondencias"][0]["leituras"]["temperature"]
        self.assertEqual((leitura["valor"], leitura["diferenca_segundos"]), (23.5, 0.25))

    def test_falha_da_origem_nao_derruba_historico(self):
        with patch("auth_service.rotas_painel.ConfiguracaoLeitura.ambiente", side_effect=FalhaConsulta("origem_indisponivel", 503)):
            corpo = self.cliente.get("/api/historico-integrado", headers=self.cabecalho(self.cliente_humano),
                                     params={"inicio": "2026-11-20T00:00:00Z", "fim": "2026-11-21T00:00:00Z"}).json()
        self.assertEqual((corpo["sensores"]["estado"], corpo["sensores"]["codigo"]), ("indisponivel", "origem_indisponivel"))


class TestCorrelacao(unittest.TestCase):
    def leitura(self, instante, valor, campo="temperature"):
        return {"instante": instante, "campo": campo, "valor": valor, "marcadores": {}}

    def test_mais_proxima_empate_anterior_tolerancia_e_nulos(self):
        foto = item(capturada=AGORA)
        leituras = [self.leitura("2026-11-20T11:59:00Z", 1), self.leitura("2026-11-20T12:01:00Z", 2),
                    self.leitura("2026-11-20T12:00:30Z", None), self.leitura("2026-11-20T12:30:00Z", 9, "humidity")]
        [resultado] = correlacionar([foto], leituras, ["temperature", "humidity"], 60)
        self.assertEqual(resultado["leituras"]["temperature"]["valor"], 1)      # empate → anterior; nulo ignorado
        self.assertIsNone(resultado["leituras"]["humidity"])                    # fora da tolerância
        [exata] = correlacionar([foto], [self.leitura("2026-11-20T12:00:00Z", 5)], ["temperature"], 0)
        self.assertEqual(exata["leituras"]["temperature"]["diferenca_segundos"], 0.0)


class TestFonteSimulada(unittest.TestCase):
    def test_http_interno_so_na_origem_simulada_e_consulta_mapeia_tipos(self):
        argumentos = ("http://influxdb:8086", "org", "sensores", "leitura_sensor", "t" * 32)
        with self.assertRaises(FalhaConsulta):
            ConfiguracaoLeitura(*argumentos)
        with self.assertRaises(FalhaConsulta):
            ConfiguracaoLeitura(*argumentos, origem="desconhecida")
        configuracao = ConfiguracaoLeitura(*argumentos, origem="simulada", esquema="leitura_sensor",
                                           campos=("temperature", "humidity"))
        consulta = construir_consulta(configuracao, IntervaloConsulta(0, 10))
        self.assertIn('r._field == "valor"', consulta)
        self.assertIn('if r.tipo == "temperatura" then "temperature"', consulta)
        self.assertNotIn("pressao", consulta)
        with self.assertRaises(FalhaConsulta):
            ConfiguracaoLeitura("http://outro-host:8086", *argumentos[1:], origem="simulada")

    def test_origem_remota_por_tailnet_com_esquema_leitura_sensor(self):
        # InfluxDB do colaborador B: HTTPS obrigatório (TLS verificado), mesmo esquema do ingestor.
        remota = ConfiguracaoLeitura("https://maquina-b.exemplo.ts.net", "org", "sensores", "leitura_sensor", "t" * 32,
                                     esquema="leitura_sensor")
        self.assertEqual((remota.origem, remota.esquema), ("remota", "leitura_sensor"))
        consulta = construir_consulta(remota, IntervaloConsulta(0, 10))
        self.assertIn('r._measurement == "leitura_sensor"', consulta)
        self.assertIn('if r.tipo == "temperatura" then "temperature"', consulta)
        for url in ("http://maquina-b.exemplo.ts.net", "http://influxdb:8086", "https://maquina-b.exemplo.ts.net/api"):
            with self.subTest(url=url), self.assertRaises(FalhaConsulta):
                ConfiguracaoLeitura(url, "org", "sensores", "leitura_sensor", "t" * 32, esquema="leitura_sensor")


class TestVersoesDisponiveis(unittest.TestCase):
    def test_montar_analise_inclui_versoes(self):
        foto = {"foto_id": str(uuid.uuid4()), "estado_analise": "pendente", "estado_armazenamento": "armazenado"}
        analise = montar_analise(foto, None, None, [], "v3", ["v3", "v2"])
        self.assertEqual(analise.versoes_disponiveis, ["v3", "v2"])
        self.assertEqual(montar_analise(foto, None, None, [], "v3").versoes_disponiveis, [])
