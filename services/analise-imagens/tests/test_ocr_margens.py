import importlib.util
import os
import unittest
from unittest.mock import Mock, patch
from PIL import Image
from analise_imagens.configuracao import ConfiguracaoWorker, ocr_glifos_ampliado, perfil_deteccao, PERFIL_VASOS_V4
from analise_imagens.main import preparar_processador
from analise_imagens.processador_imagens import ProcessadorImagens
from analise_imagens.reconhecimento_texto import ReconhecedorTesseract, ResultadoOcr, CandidataGlifos


OPENCV = importlib.util.find_spec('cv2') is not None and importlib.util.find_spec('numpy') is not None


class TestOcrMargens(unittest.TestCase):
    def test_versao_preserva_perfil_e_isola_comportamento(self):
        self.assertFalse(ocr_glifos_ampliado("yoloworld-s-vasos-tesseract-v4-ocr-det"))
        for sufixo in ("-ocr-det", "-ocr-sempre"):
            versao = "yoloworld-s-vasos-tesseract-v4.1" + sufixo
            self.assertTrue(ocr_glifos_ampliado(versao))
            self.assertIs(perfil_deteccao(versao), PERFIL_VASOS_V4)

    def test_perfil_ativo_r2_mantem_ocr_original_sem_recuperacao_de_glifos(self):
        # A recuperação ampliada de glifos é exclusiva da v4.1; o perfil ativo (r2, OCR condicionado) não a usa.
        for versao in ("yoloworld-s-categorias-r2", "yoloworld-s-categorias-r2-ocr-det"):
            self.assertFalse(ocr_glifos_ampliado(versao))
        with patch.dict(os.environ, {"VERSAO_PIPELINE_ANALISE": "yoloworld-s-categorias-r2", "OCR_SEM_DETECCAO": "0",
                                     "LIMIAR_CONFIANCA_YOLO": "", "CLASSES_INTERESSE": ""}):
            configuracao = ConfiguracaoWorker.ambiente()
        self.assertEqual((configuracao.versao_pipeline, configuracao.ocr_sem_deteccao),
                         ("yoloworld-s-categorias-r2-ocr-det", False))
        # Reconhecedor real montado pelo worker (só a checagem do binário do Tesseract e o YOLO são simulados).
        with patch.object(ReconhecedorTesseract, "verificar", autospec=True, side_effect=lambda proprio: proprio), \
                patch("analise_imagens.main.DetectorYolo"):
            processador, reconhecedor = preparar_processador(configuracao)
        self.assertIsInstance(processador, ProcessadorImagens)  # construído sem OCR independente (que levantaria erro)
        self.assertIs(reconhecedor.recuperar_glifos, False)
        reconhecedor.localizador, reconhecedor.localizador_glifos = (lambda _: []), (lambda _: [])
        reconhecedor.reconhecer = Mock(return_value=ResultadoOcr("sem_texto", None))
        with patch.object(reconhecedor, "recuperar_caractere") as recuperar:
            self.assertEqual(reconhecedor.reconhecer_cena(Image.new("RGB", (100, 100))), ResultadoOcr("sem_texto", None))
            recuperar.assert_not_called()

    @unittest.skipUnless(OPENCV, "OpenCV ausente neste interpretador (presente na imagem do worker)")
    def test_recupera_glifo_e_remapeia_coordenadas(self):
        im = Image.new("RGB", (100, 100), "white")
        candidato = CandidataGlifos((30, 35, 70, 80), 1, im)
        localizar = Mock(side_effect=[[], [candidato]])
        ocr = ReconhecedorTesseract("por+eng", 20, localizador=lambda _: [],
                                    localizador_glifos=localizar, recuperar_glifos=True)
        ocr.reconhecer = Mock(return_value=ResultadoOcr("sem_texto", None))
        ocr.reconhecer_caractere = Mock(return_value="P")
        self.assertEqual(ocr.reconhecer_cena(im),
                         ResultadoOcr("texto_encontrado", "P", (((10,15,50,60), "P"),)))

    def test_nao_substitui_texto_ja_encontrado(self):
        ocr = ReconhecedorTesseract("por+eng", 20, localizador=lambda _: [],
                                    localizador_glifos=lambda _: [], recuperar_glifos=True)
        ocr.reconhecer = Mock(return_value=ResultadoOcr("texto_encontrado", "CASA"))
        with patch.object(ocr, "recuperar_caractere") as recuperar:
            self.assertEqual(ocr.reconhecer_cena(Image.new("RGB", (100,100))).texto, "CASA")
            recuperar.assert_not_called()

    @unittest.skipUnless(OPENCV, "OpenCV ausente neste interpretador (presente na imagem do worker)")
    def test_falha_de_ocr_nao_vira_texto(self):
        im = Image.new("RGB", (100,100))
        candidato = CandidataGlifos((30,35,70,80), 1, im)
        ocr = ReconhecedorTesseract("por+eng", 20, localizador_glifos=lambda _: [candidato])
        ocr.reconhecer_caractere = Mock(return_value=None)
        self.assertEqual(ocr.recuperar_caractere(im), ResultadoOcr("erro", None))

    @unittest.skipUnless(OPENCV, "OpenCV ausente neste interpretador (presente na imagem do worker)")
    def test_controle_liso_sem_texto(self):
        ocr = ReconhecedorTesseract("por+eng", 20, recuperar_glifos=True)
        self.assertEqual(ocr.recuperar_caractere(Image.new("RGB", (1280,720), (217,217,217))),
                         ResultadoOcr("sem_texto", None))
