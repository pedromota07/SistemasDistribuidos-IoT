import importlib.util
import unittest
from unittest.mock import Mock, patch
from PIL import Image
from analise_imagens.configuracao import ocr_glifos_ampliado, perfil_deteccao, PERFIL_VASOS_V4
from analise_imagens.reconhecimento_texto import ReconhecedorTesseract, ResultadoOcr, CandidataGlifos


OPENCV = importlib.util.find_spec('cv2') is not None and importlib.util.find_spec('numpy') is not None


class TestOcrMargens(unittest.TestCase):
    def test_versao_preserva_perfil_e_isola_comportamento(self):
        self.assertFalse(ocr_glifos_ampliado("yoloworld-s-vasos-tesseract-v4-ocr-det"))
        for sufixo in ("-ocr-det", "-ocr-sempre"):
            versao = "yoloworld-s-vasos-tesseract-v4.1" + sufixo
            self.assertTrue(ocr_glifos_ampliado(versao))
            self.assertIs(perfil_deteccao(versao), PERFIL_VASOS_V4)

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
