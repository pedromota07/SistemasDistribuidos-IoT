"""Rota GET /api/fotografias/{id}/analise com JWT real e dados persistidos simulados."""
from datetime import datetime, timedelta, timezone
import os
import secrets
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient

from auth_service.banco_dados import obter_repositorio
from auth_service.consulta_analises import montar_analise
from auth_service.main import app
from auth_service.repositorio_fotografias import versao_pipeline_configurada
from auth_service.tokens import Configuracao, ConfiguracaoUsuarios, configuracao_usuarios, emitir_token, emitir_token_usuario
from test_autenticacao import RepositorioMemoria

AGORA = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)


class RepositorioAnalisesFalso:
    def __init__(self):
        self.dados = {}
        self.chamadas = 0
        self.versao_solicitada = None

    def obter(self, foto_id, versao_pipeline=None):
        self.chamadas += 1
        self.versao_solicitada = versao_pipeline
        return self.dados.get(str(foto_id))


def tarefa(estado, **extras):
    base = {"estado": estado, "tentativas": 1, "maximo_tentativas": 3, "criado_em": AGORA, "iniciado_em": None,
            "concluido_em": None, "proxima_execucao": None, "erro_codigo": None, "reserva_expirada": False}
    base.update(extras)
    return base


class TestConsultaAnalises(unittest.TestCase):
    def setUp(self):
        self.usuarios = RepositorioMemoria()
        self.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32))
        self.cliente_humano = self.usuarios.criar("pessoa", "x")
        self.administrador = self.usuarios.criar("admin", "x", "administrador")
        app.dependency_overrides[obter_repositorio] = lambda: self.usuarios
        app.dependency_overrides[configuracao_usuarios] = lambda: self.configuracao_humana
        self.repositorio = RepositorioAnalisesFalso()
        self.substituicao = patch("auth_service.rotas_fotografias.obter_repositorio_analises", return_value=self.repositorio)
        self.substituicao.start()
        self.cliente = TestClient(app)

    def tearDown(self):
        self.cliente.close()
        self.substituicao.stop()
        app.dependency_overrides.clear()

    def cabecalho(self, usuario):
        return {"Authorization": "Bearer " + emitir_token_usuario(self.configuracao_humana, usuario)}

    def registrar(self, estado_analise, tarefa_dados=None, resultado=None, deteccoes=()):
        foto_id = str(uuid.uuid4())
        foto = {"foto_id": foto_id, "estado_analise": estado_analise, "estado_armazenamento": "armazenado"}
        self.repositorio.dados[foto_id] = montar_analise(foto, tarefa_dados, resultado, list(deteccoes), "yolov8s-coco-tesseract-v2")
        return foto_id

    def test_401_sem_token_invalido_e_token_de_servico(self):
        foto_id = self.registrar("pendente", tarefa("pendente"))
        servico = Configuracao("servico-teste", "c" * 64, "d" * 128, "emissor", "servicos")
        for cabecalho in ({}, {"Authorization": "Bearer x"},
                          {"Authorization": "Bearer " + emitir_token(servico, ["sensores:ler"])}):
            self.assertEqual(self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=cabecalho).status_code, 401)
        self.assertEqual(self.repositorio.chamadas, 0)

    def test_404_e_422(self):
        self.assertEqual(self.cliente.get(f"/api/fotografias/{uuid.uuid4()}/analise",
                                          headers=self.cabecalho(self.cliente_humano)).status_code, 404)
        self.assertEqual(self.cliente.get("/api/fotografias/x/analise", headers=self.cabecalho(self.cliente_humano)).status_code, 422)

    def test_consulta_encaminha_versao_exata_e_recusa_formato_invalido(self):
        foto_id = self.registrar("pendente", tarefa("pendente"))
        rota = f"/api/fotografias/{foto_id}/analise"
        cabecalho = self.cabecalho(self.cliente_humano)
        historica = "yolov8s-coco-tesseract-v2"
        self.assertEqual(self.cliente.get(rota, headers=cabecalho, params={"versao_pipeline": historica}).status_code, 200)
        self.assertEqual(self.repositorio.versao_solicitada, historica)
        self.assertEqual(self.cliente.get(rota, headers=cabecalho, params={"versao_pipeline": "../x"}).status_code, 422)
        self.assertEqual(self.repositorio.chamadas, 1)

    def test_reprocessamento_so_acompanha_resultado_principal_concluido(self):
        foto = {"foto_id": str(uuid.uuid4()), "estado_analise": "concluido", "estado_armazenamento": "armazenado"}
        resultado = {"modelo": "yolov8s.pt", "modelo_sha256": "a" * 64, "limiar_confianca": 0.35, "tamanho_inferencia": 640,
                     "classes_interesse": ["cup"], "largura": 10, "altura": 10, "estado_ocr": "nao_executado",
                     "texto_ocr": None, "idiomas_ocr": None, "versao_tesseract": None, "duracao_ms": 5, "concluido_em": AGORA}
        concluida = montar_analise(foto, tarefa("concluido", concluido_em=AGORA), resultado, [], "v-antiga",
                                   ["v-ativa", "v-antiga"], "processando")
        self.assertEqual((concluida.estado_analise, concluida.reprocessamento, concluida.versao_pipeline),
                         ("concluido", "processando", "v-antiga"))
        pendente = montar_analise(foto, tarefa("pendente"), None, [], "v-ativa", ["v-ativa"], "pendente")
        self.assertEqual((pendente.estado_analise, pendente.reprocessamento), ("pendente", None))

    def test_versao_ativa_distingue_modo_e_recusa_rotulo_incompativel(self):
        base = "yolov8s-coco-tesseract-v3"
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": base, "OCR_SEM_DETECCAO": "0"}):
            self.assertEqual(versao_pipeline_configurada(), base + "-ocr-det")
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": base, "OCR_SEM_DETECCAO": "1"}):
            with self.assertRaises(ValueError):
                versao_pipeline_configurada()
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": base + "-ocr-sempre", "OCR_SEM_DETECCAO": "0"}):
            with self.assertRaises(ValueError):
                versao_pipeline_configurada()

    def test_estados_pendente_processando_erro_e_sem_tarefa(self):
        casos = [("pendente", tarefa("pendente", proxima_execucao=AGORA)),
                 ("processando", tarefa("processando", iniciado_em=AGORA, reserva_expirada=False)),
                 ("erro", tarefa("erro", tentativas=3, concluido_em=AGORA, erro_codigo="objeto_divergente")),
                 ("nao_analisada", None)]
        for estado, dados in casos:
            foto_id = self.registrar(estado, dados)
            for usuario in (self.cliente_humano, self.administrador):
                resposta = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=self.cabecalho(usuario))
                self.assertEqual(resposta.status_code, 200)
                corpo = resposta.json()
                self.assertEqual((corpo["estado_analise"], corpo["resultado"]), (estado, None))
                self.assertEqual(corpo["tarefa"] is None, dados is None)
        self.assertTrue(corpo["versao_pipeline"])

    def test_concluido_com_deteccoes_e_ocr_sem_campos_internos(self):
        resultado = {"modelo": "yolov8s.pt", "modelo_sha256": "a" * 64, "limiar_confianca": 0.35, "tamanho_inferencia": 640,
                     "classes_interesse": ["cup", "vase", "potted plant"], "largura": 640, "altura": 480,
                     "estado_ocr": "texto_encontrado", "texto_ocr": "LOTE 7", "idiomas_ocr": "por+eng",
                     "versao_tesseract": "tesseract 5.3.0", "duracao_ms": 812, "concluido_em": AGORA + timedelta(seconds=2)}
        deteccoes = [{"indice": 0, "classe": "potted plant", "confianca": 0.873211, "x_min": 10.5, "y_min": 20.0,
                      "x_max": 200.0, "y_max": 300.0, "estado_ocr": "sem_texto", "texto_ocr": None}]
        foto_id = self.registrar("concluido", tarefa("concluido", concluido_em=AGORA), resultado, deteccoes)
        resposta = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=self.cabecalho(self.cliente_humano))
        corpo = resposta.json()
        self.assertEqual(corpo["estado_analise"], "concluido")
        [deteccao] = corpo["resultado"]["deteccoes"]
        self.assertEqual((deteccao["classe"], deteccao["confianca"], deteccao["caixa"]),
                         ("potted plant", 0.8732, {"x_min": 10.5, "y_min": 20.0, "x_max": 200.0, "y_max": 300.0}))
        self.assertEqual(corpo["resultado"]["texto_ocr"], "LOTE 7")
        self.assertTrue(corpo["resultado"]["concluido_em"].endswith("Z"))
        for interno in ("chave_objeto", "dono_reserva", "processado_por", "originais/", "reserva_expira_em"):
            self.assertNotIn(interno, resposta.text)
        self.assertEqual((corpo["resultado"]["motivo_ocr"], deteccao["motivo_ocr"]), (None, None))

    def test_motivo_de_ocr_nao_executado_e_identificavel(self):
        resultado = {"modelo": "yolov8s.pt", "modelo_sha256": "a" * 64, "limiar_confianca": 0.35, "tamanho_inferencia": 640,
                     "classes_interesse": ["cup"], "largura": 250, "altura": 96, "estado_ocr": "nao_executado",
                     "texto_ocr": None, "idiomas_ocr": None, "versao_tesseract": None, "duracao_ms": 70,
                     "concluido_em": AGORA}
        foto_id = self.registrar("concluido", tarefa("concluido", concluido_em=AGORA), resultado)
        corpo = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=self.cabecalho(self.cliente_humano)).json()
        self.assertEqual((corpo["resultado"]["estado_ocr"], corpo["resultado"]["motivo_ocr"]),
                         ("nao_executado", "sem_deteccao_relevante"))
        resultado.update(estado_ocr="sem_texto", idiomas_ocr="por+eng")
        acima_do_limite = {"indice": 10, "classe": "cup", "confianca": 0.4, "x_min": 1, "y_min": 1, "x_max": 9, "y_max": 9,
                           "estado_ocr": "nao_executado", "texto_ocr": None}
        foto_id = self.registrar("concluido", tarefa("concluido", concluido_em=AGORA), resultado, [acima_do_limite])
        corpo = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=self.cabecalho(self.cliente_humano)).json()
        self.assertEqual(corpo["resultado"]["motivo_ocr"], None)
        self.assertEqual(corpo["resultado"]["deteccoes"][0]["motivo_ocr"], "limite_regioes_ocr")

    def test_estado_descreve_a_versao_consultada_e_nao_outra(self):
        # fotografias.estado_analise = "concluido" veio da v1; a versão consultada ainda não tem tarefa.
        foto_id = self.registrar("concluido", None)
        corpo = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=self.cabecalho(self.cliente_humano)).json()
        self.assertEqual((corpo["estado_analise"], corpo["tarefa"], corpo["resultado"]), ("nao_analisada", None, None))
        foto_id = self.registrar("concluido", tarefa("processando", iniciado_em=AGORA))
        corpo = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=self.cabecalho(self.cliente_humano)).json()
        self.assertEqual(corpo["estado_analise"], "processando")
