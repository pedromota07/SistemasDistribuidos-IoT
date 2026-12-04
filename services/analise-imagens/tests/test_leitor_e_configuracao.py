"""Leitor S3 somente leitura e recusa de credenciais de escrita/administração no worker."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError, EndpointConnectionError

from analise_imagens.configuracao import (
    CLASSES_PADRAO, PERFIL_COCO_V3, PERFIL_VASOS_V4, ConfiguracaoInvalida, ConfiguracaoWorker,
    conferir_segredos, credencial_leitura, perfil_deteccao,
)
from analise_imagens.falhas import FalhaPermanente, FalhaTransitoria
from analise_imagens.leitor_fotografias import LeitorFotografias


def erro_s3(codigo):
    return ClientError({"Error": {"Code": str(codigo)}, "ResponseMetadata": {"HTTPStatusCode": codigo}}, "GetObject")


class ClienteFalso:
    def __init__(self, conteudo=b"original", falha=None):
        self.conteudo, self.falha, self.chamadas = conteudo, falha, []

    def get_object(self, Bucket, Key):
        self.chamadas.append(("get_object", Key))
        if self.falha:
            raise self.falha
        return {"Body": BytesIO(self.conteudo)}


FOTO = {"chave_objeto": "originais/u/f.jpg", "tamanho_bytes": 8, "sha256": hashlib.sha256(b"original").hexdigest()}


class TestLeitorFotografias(unittest.TestCase):
    def test_le_bucket_e_versao_registrados_e_recusa_versao_diferente(self):
        foto = {**FOTO, "bucket_objeto": "fotos-protegidas", "versao_objeto": "original"}
        cliente = Mock()
        cliente.get_object.return_value = {"Body": BytesIO(b"original"), "VersionId": "original"}
        leitor = LeitorFotografias(cliente, "fotos-dev")
        self.assertEqual(leitor.ler(foto), b"original")
        cliente.get_object.assert_called_once_with(Bucket="fotos-protegidas", Key=FOTO["chave_objeto"], VersionId="original")
        cliente.get_object.return_value = {"Body": BytesIO(b"original"), "VersionId": "outra"}
        with self.assertRaises(FalhaPermanente) as contexto:
            leitor.ler(foto)
        self.assertEqual(contexto.exception.codigo, "objeto_divergente")

    def test_reserva_protegida_sem_versao_nao_faz_get_comum(self):
        cliente = Mock()
        with self.assertRaises(FalhaPermanente):
            LeitorFotografias(cliente, "fotos-dev").ler({**FOTO, "bucket_objeto": "fotos-protegidas"})
        cliente.get_object.assert_not_called()

    def test_le_e_confere_hash(self):
        cliente = ClienteFalso()
        self.assertEqual(LeitorFotografias(cliente, "fotos-dev").ler(FOTO), b"original")
        self.assertEqual(cliente.chamadas, [("get_object", "originais/u/f.jpg")])

    def test_ausente_adulterado_e_tamanho_divergente_sao_permanentes(self):
        for cliente, codigo in ((ClienteFalso(falha=erro_s3(404)), "objeto_ausente"),
                                (ClienteFalso(b"adulter"), "objeto_divergente"),
                                (ClienteFalso(b"original-maior"), "objeto_divergente"),
                                (ClienteFalso(falha=erro_s3(403)), "acesso_objeto_negado")):
            with self.assertRaises(FalhaPermanente) as contexto:
                LeitorFotografias(cliente, "fotos-dev").ler(FOTO)
            self.assertEqual(contexto.exception.codigo, codigo)

    def test_indisponibilidade_e_transitoria(self):
        for falha in (erro_s3(503), EndpointConnectionError(endpoint_url="http://seaweedfs:8333")):
            with self.assertRaises(FalhaTransitoria):
                LeitorFotografias(ClienteFalso(falha=falha), "fotos-dev").ler(FOTO)

    def test_sem_metodos_de_escrita_ou_exclusao(self):
        for nome in ("gravar", "escrever", "excluir", "apagar", "put_object", "delete_object", "remover"):
            self.assertFalse(hasattr(LeitorFotografias, nome))


class TestConfiguracaoWorker(unittest.TestCase):
    def test_recusa_segredo_de_escrita_ou_administracao(self):
        with tempfile.TemporaryDirectory() as diretorio:
            proibido = Path(diretorio) / "seaweed_escrita_fotografias"
            conferir_segredos((proibido,))
            proibido.write_text("{}")
            with self.assertRaises(ConfiguracaoInvalida):
                conferir_segredos((proibido,))

    def test_credencial_de_leitura_validada(self):
        with tempfile.TemporaryDirectory() as diretorio:
            caminho = Path(diretorio) / "leitura.json"
            caminho.write_text(json.dumps({"accessKey": "a" * 20, "secretKey": "b" * 40}))
            self.assertEqual(credencial_leitura(caminho), ("a" * 20, "b" * 40))
            caminho.write_text("{}")
            with self.assertRaises(ConfiguracaoInvalida):
                credencial_leitura(caminho)

    def test_parametros_invalidos_recusados(self):
        for nome, valor in (("LIMIAR_CONFIANCA_YOLO", "1.5"), ("TAMANHO_INFERENCIA_YOLO", "99999"),
                            ("IDIOMAS_OCR", "por;rm -rf"), ("VERSAO_PIPELINE_ANALISE", "../x"),
                            ("CLASSES_INTERESSE", "cup,DROP TABLE"), ("MAXIMO_TENTATIVAS_ANALISE", "0"),
                            ("OCR_SEM_DETECCAO", "sim"), ("RECONCILIAR_TAREFAS_ANALISE", "sim")):
            with patch.dict(os.environ, {nome: valor}), self.assertRaises(ConfiguracaoInvalida):
                ConfiguracaoWorker.ambiente()

    def test_padroes_e_identificador_unico_por_processo(self):
        primeira, segunda = ConfiguracaoWorker.ambiente(), ConfiguracaoWorker.ambiente()
        self.assertEqual(primeira.classes_interesse, ("cup", "potted plant", "flower pot", "plant pot", "planter"))
        self.assertEqual((primeira.idiomas_ocr, primeira.limiar_confianca, primeira.tamanho_inferencia), ("por+eng", 0.05, 640))
        self.assertEqual((primeira.limiares_classe, primeira.nms_agnostico), ((("cup", 0.20), ("potted plant", 0.20)), True))
        self.assertNotEqual(primeira.dono, segunda.dono)

    def test_perfil_ativo_condiciona_ocr_e_preserva_identidade_historica(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VERSAO_PIPELINE_ANALISE", None)
            os.environ.pop("OCR_SEM_DETECCAO", None)
            padrao = ConfiguracaoWorker.ambiente()
        self.assertEqual((padrao.versao_pipeline, padrao.ocr_sem_deteccao), ("yoloworld-s-categorias-r2-ocr-det", False))
        with patch.dict(os.environ, {"OCR_SEM_DETECCAO": "1", "VERSAO_PIPELINE_ANALISE": "yolov8s-coco-tesseract-v3"}):
            with self.assertRaises(ConfiguracaoInvalida):
                ConfiguracaoWorker.ambiente()

    def test_recusa_versao_ativa_historica_ou_incompativel_com_modo_e_classes(self):
        base = {"OCR_SEM_DETECCAO": "0", "VERSAO_PIPELINE_ANALISE": "yolov8s-coco-tesseract-v3"}
        for alteracao in ({"VERSAO_PIPELINE_ANALISE": "yolov8s-coco-tesseract-v2"},
                          {"VERSAO_PIPELINE_ANALISE": "yolov8s-coco-tesseract-v3-ocr-sempre"},
                          {"CLASSES_INTERESSE": "cup,potted plant,dog"}):
            with self.subTest(alteracao=alteracao), patch.dict(os.environ, {**base, **alteracao}):
                with self.assertRaises(ConfiguracaoInvalida):
                    ConfiguracaoWorker.ambiente()

    def test_v4_vasos_usa_perfil_proprio_de_modelo_classes_e_limiar(self):
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": "yoloworld-s-vasos-tesseract-v4", "OCR_SEM_DETECCAO": "0",
                                     "LIMIAR_CONFIANCA_YOLO": "", "CLASSES_INTERESSE": ""}):
            v4 = ConfiguracaoWorker.ambiente()
        self.assertEqual(v4.versao_pipeline, "yoloworld-s-vasos-tesseract-v4-ocr-det")
        self.assertEqual(v4.classes_interesse, ("flower pot", "plant pot", "planter"))
        self.assertEqual((str(v4.caminho_modelo), v4.nome_modelo, v4.limiar_confianca),
                         ("/modelos/yolo-vasos-v4.pt", "yolo-vasos-v4.pt", 0.05))
        self.assertRegex(v4.sha256_modelo, r"^[0-9a-f]{64}$")
        self.assertNotEqual(v4.sha256_modelo, PERFIL_COCO_V3.sha256)
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": "yoloworld-s-vasos-tesseract-v4", "OCR_SEM_DETECCAO": "1"}):
            with self.assertRaises(ConfiguracaoInvalida):
                ConfiguracaoWorker.ambiente()

    def test_categorias_r1_identifica_limiar_unico_e_perfis_calibrados_recusam_ajustes(self):
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": "yoloworld-s-categorias-r1", "OCR_SEM_DETECCAO": "0",
                                     "LIMIAR_CONFIANCA_YOLO": "", "CLASSES_INTERESSE": ""}):
            r1 = ConfiguracaoWorker.ambiente()
        self.assertEqual((r1.versao_pipeline, r1.limiar_confianca, r1.limiares_classe, r1.nms_agnostico),
                         ("yoloworld-s-categorias-r1-ocr-det", 0.20, (), True))
        for alteracao in ({"LIMIAR_CONFIANCA_YOLO": "0.3"}, {"TAMANHO_INFERENCIA_YOLO": "960"},
                          {"SHA256_MODELO_YOLO": "0" * 64}, {"CAMINHO_MODELO_YOLO": "/modelos/yolov8s.pt"}):
            with self.subTest(alteracao=alteracao), patch.dict(os.environ, {
                    "VERSAO_PIPELINE_ANALISE": "yoloworld-s-categorias-r2", "OCR_SEM_DETECCAO": "0", **alteracao}):
                with self.assertRaises(ConfiguracaoInvalida):
                    ConfiguracaoWorker.ambiente()

    def test_v4_recusa_classes_do_coco_com_ocr_condicionado(self):
        for classes in ("cup,vase,potted plant", "flower pot,plant pot,planter,cup"):
            with self.subTest(classes=classes), patch.dict(os.environ, {
                    "VERSAO_PIPELINE_ANALISE": "yoloworld-s-vasos-tesseract-v4", "OCR_SEM_DETECCAO": "0",
                    "CLASSES_INTERESSE": classes}), self.assertRaises(ConfiguracaoInvalida):
                ConfiguracaoWorker.ambiente()

    def test_v3_continua_com_yolov8s_coco_e_variaveis_vazias_valem_padrao(self):
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": "yolov8s-coco-tesseract-v3", "OCR_SEM_DETECCAO": "0",
                                     "LIMIAR_CONFIANCA_YOLO": "", "CLASSES_INTERESSE": ""}):
            v3 = ConfiguracaoWorker.ambiente()
        self.assertEqual((v3.nome_modelo, v3.sha256_modelo, v3.limiar_confianca, v3.classes_interesse),
                         ("yolov8s.pt", PERFIL_COCO_V3.sha256, 0.35, CLASSES_PADRAO))
        self.assertIs(perfil_deteccao("yoloworld-s-vasos-tesseract-v4-ocr-sempre"), PERFIL_VASOS_V4)
        self.assertIs(perfil_deteccao("outra-base-v9"), PERFIL_COCO_V3)

    def test_reconciliacao_automatica_exige_opt_in(self):
        with patch.dict(os.environ):
            os.environ.pop("RECONCILIAR_TAREFAS_ANALISE", None)
            self.assertFalse(ConfiguracaoWorker.ambiente().reconciliar_fotografias)
        with patch.dict(os.environ, {"RECONCILIAR_TAREFAS_ANALISE": "1"}):
            self.assertTrue(ConfiguracaoWorker.ambiente().reconciliar_fotografias)
