"""YOLO SIMULADO: conversão de caixas e carregamento com modelo falso (sem PyTorch)."""
from dataclasses import replace
import hashlib
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from analise_imagens.configuracao import ConfiguracaoWorker
from analise_imagens.deteccao_objetos import DetectorYolo, converter_caixas
from analise_imagens.falhas import FalhaPermanente, FalhaTransitoria

NOMES = {0: "person", 41: "cup", 58: "potted plant", 75: "vase"}
INTERESSE = ("cup", "vase", "potted plant")


def configuracao_teste(**valores):
    with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE":"yolov8s-coco-tesseract-v3"}, clear=True):
        base = ConfiguracaoWorker.ambiente()
    return replace(base, **valores)


class Tensor(list):
    def tolist(self):
        return list(self)


class ModeloFalso:
    names = NOMES

    def __init__(self, caixas=(), falhar=False):
        self.caixas = caixas
        self.falhar = falhar
        self.chamadas = []

    def predict(self, **parametros):
        self.chamadas.append(parametros)
        if self.falhar:
            raise RuntimeError("detalhe interno")
        caixas = type("Caixas", (), {"xyxy": Tensor([c[0] for c in self.caixas]),
                                     "conf": Tensor([c[1] for c in self.caixas]),
                                     "cls": Tensor([c[2] for c in self.caixas])})()
        return [type("Resultado", (), {"boxes": caixas})()]


class TestConverterCaixas(unittest.TestCase):
    def test_zero_uma_e_multiplas_deteccoes(self):
        self.assertEqual(converter_caixas(NOMES, [], [], [], 640, 480, 0.35, INTERESSE), [])
        uma = converter_caixas(NOMES, [[10, 20, 110, 220]], [0.9], [41], 640, 480, 0.35, INTERESSE)
        self.assertEqual([(d.classe, d.confianca, d.x_min, d.y_min, d.x_max, d.y_max) for d in uma],
                         [("cup", 0.9, 10.0, 20.0, 110.0, 220.0)])
        varias = converter_caixas(NOMES, [[0, 0, 50, 50], [5, 5, 60, 90], [1, 1, 30, 30]], [0.5, 0.95, 0.7],
                                  [75, 58, 41], 640, 480, 0.35, INTERESSE)
        self.assertEqual([d.classe for d in varias], ["potted plant", "cup", "vase"])   # confiança decrescente

    def test_filtra_classe_limiar_e_caixa_invalida(self):
        caixas = [[0, 0, 10, 10], [0, 0, 10, 10], [5, 5, 5.5, 50], [0, 0, math.nan, 10], [0, 0, 10, 10]]
        resultado = converter_caixas(NOMES, caixas, [0.99, 0.2, 0.9, 0.9, math.inf], [0, 41, 41, 41, 41],
                                     640, 480, 0.35, INTERESSE)
        self.assertEqual(resultado, [])

    def test_recorta_aos_limites_e_normaliza_ordem(self):
        [deteccao] = converter_caixas(NOMES, [[700, -20, 600, 500]], [0.8], [75], 640, 480, 0.35, INTERESSE)
        self.assertEqual((deteccao.x_min, deteccao.y_min, deteccao.x_max, deteccao.y_max), (600.0, 0.0, 640.0, 480.0))
        self.assertTrue(0 <= deteccao.confianca <= 1)


class TestDetectorYolo(unittest.TestCase):
    def setUp(self):
        self.diretorio = tempfile.TemporaryDirectory()
        self.pesos = Path(self.diretorio.name) / "modelo.pt"
        self.pesos.write_bytes(b"pesos-de-teste")
        self.configuracao = configuracao_teste(caminho_modelo=self.pesos,
                                               sha256_modelo=hashlib.sha256(b"pesos-de-teste").hexdigest())
        self.imagem = Image.new("RGB", (640, 480))

    def tearDown(self):
        self.diretorio.cleanup()

    def test_carrega_confere_hash_e_parametros_de_inferencia(self):
        modelo = ModeloFalso([([10, 10, 100, 100], 0.8, 58)])
        detector = DetectorYolo(self.configuracao, lambda caminho: modelo).carregar()
        [deteccao] = detector.detectar(self.imagem)
        self.assertEqual(deteccao.classe, "potted plant")
        self.assertEqual((modelo.chamadas[0]["device"], modelo.chamadas[0]["imgsz"], modelo.chamadas[0]["conf"]),
                         ("cpu", 640, 0.35))
        self.assertNotIn("agnostic_nms", modelo.chamadas[0])      # v3: NMS por classe, como antes

    def test_pesos_ausentes_ou_divergentes_sao_permanentes(self):
        with self.assertRaises(FalhaPermanente) as contexto:
            DetectorYolo(replace(self.configuracao, sha256_modelo="0" * 64), lambda c: ModeloFalso()).carregar()
        self.assertEqual(contexto.exception.codigo, "modelo_divergente")
        with self.assertRaises(FalhaPermanente):
            DetectorYolo(replace(self.configuracao, caminho_modelo=Path(self.diretorio.name) / "x.pt"),
                         lambda c: ModeloFalso()).carregar()

    def test_classes_ausentes_no_modelo(self):
        modelo = ModeloFalso()
        modelo.names = {0: "person"}
        with self.assertRaises(FalhaPermanente):
            DetectorYolo(self.configuracao, lambda c: modelo).carregar()

    def test_falha_de_inferencia_e_transitoria_sem_vazar_detalhe(self):
        detector = DetectorYolo(self.configuracao, lambda c: ModeloFalso(falhar=True)).carregar()
        with self.assertRaises(FalhaTransitoria) as contexto:
            detector.detectar(self.imagem)
        self.assertNotIn("detalhe", str(contexto.exception))


class TestVocabularioVasosV4(unittest.TestCase):
    """v4: o modelo conhece 7 classes; só as do vaso viram detecção (as demais absorvem distratores)."""
    NOMES_V4 = {0: "flower pot", 1: "plant pot", 2: "planter", 3: "vase", 4: "cup", 5: "mug", 6: "bowl"}

    def test_distratores_do_vocabulario_sao_descartados(self):
        caixas = [[10, 10, 50, 50], [60, 60, 90, 90], [5, 5, 30, 30], [20, 20, 70, 70]]
        deteccoes = converter_caixas(self.NOMES_V4, caixas, [0.9, 0.8, 0.07, 0.6], [4, 0, 2, 3], 100, 100, 0.05,
                                     ("flower pot", "plant pot", "planter"))
        self.assertEqual([(d.classe, d.confianca) for d in deteccoes], [("flower pot", 0.8), ("planter", 0.07)])

    def test_limiar_baixo_do_perfil_ainda_corta_abaixo_dele(self):
        deteccoes = converter_caixas(self.NOMES_V4, [[1, 1, 9, 9]], [0.049], [0], 10, 10, 0.05, ("flower pot",))
        self.assertEqual(deteccoes, [])


class TestCategoriasR2(unittest.TestCase):
    """Perfil ativo: vasos a partir de 0,05; copo e planta em vaso a partir de 0,20; NMS agnóstico."""
    NOMES = {0: "flower pot", 1: "plant pot", 2: "planter", 3: "potted plant", 4: "vase", 5: "cup", 6: "mug", 7: "bowl"}
    INTERESSE = ("cup", "potted plant", "flower pot", "plant pot", "planter")
    MINIMOS = (("cup", 0.20), ("potted plant", 0.20))

    def test_limiar_proprio_por_classe_e_distratores_descartados(self):
        caixas = [[0, 0, 10, 10], [10, 10, 20, 20], [20, 20, 30, 30], [30, 30, 40, 40], [40, 40, 50, 50], [50, 50, 60, 60]]
        deteccoes = converter_caixas(self.NOMES, caixas, [0.06, 0.19, 0.21, 0.19, 0.9, 0.04], [0, 5, 5, 3, 4, 1],
                                     100, 100, 0.05, self.INTERESSE, limiares_classe=self.MINIMOS)
        self.assertEqual([(d.classe, d.confianca) for d in deteccoes], [("cup", 0.21), ("flower pot", 0.06)])

    def test_perfil_ativo_passa_nms_agnostico_e_limiar_minimo_ao_modelo(self):
        with tempfile.TemporaryDirectory() as diretorio:
            pesos = Path(diretorio) / "yolo-categorias.pt"
            pesos.write_bytes(b"x")
            configuracao = replace(configuracao_teste(), caminho_modelo=pesos, sha256_modelo=hashlib.sha256(b"x").hexdigest(),
                                   classes_interesse=self.INTERESSE, limiar_confianca=0.05,
                                   limiares_classe=self.MINIMOS, nms_agnostico=True)
            modelo = ModeloFalso([([1, 1, 50, 50], 0.12, 5), ([60, 60, 90, 90], 0.12, 1)])
            modelo.names = self.NOMES
            [deteccao] = DetectorYolo(configuracao, lambda c: modelo).carregar().detectar(Image.new("RGB", (100, 100)))
        self.assertEqual((deteccao.classe, deteccao.confianca), ("plant pot", 0.12))
        self.assertEqual((modelo.chamadas[0]["conf"], modelo.chamadas[0]["agnostic_nms"]), (0.05, True))
