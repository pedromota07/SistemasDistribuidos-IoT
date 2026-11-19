"""Processador com detector e OCR SIMULADOS: OCR só quando há detecção relevante."""
from io import BytesIO
import struct
import unittest
import zlib

from PIL import Image

from analise_imagens.deteccao_objetos import Deteccao
from analise_imagens.falhas import FalhaPermanente
from analise_imagens.processador_imagens import ProcessadorImagens, abrir_imagem, recortar
from analise_imagens.reconhecimento_texto import ResultadoOcr


def imagem_bytes(formato="JPEG", tamanho=(320, 240)):
    fluxo = BytesIO()
    Image.new("RGB", tamanho, (30, 120, 60)).save(fluxo, format=formato)
    return fluxo.getvalue()


class DetectorFalso:
    def __init__(self, deteccoes):
        self.deteccoes = deteccoes

    def detectar(self, imagem):
        return list(self.deteccoes)


class OcrFalso:
    def __init__(self, resultados=None):
        self.resultados = list(resultados or [])
        self.chamadas = []

    def reconhecer(self, imagem):
        self.chamadas.append(imagem.size)
        return self.resultados.pop(0) if self.resultados else ResultadoOcr("sem_texto", None)


class TestProcessador(unittest.TestCase):
    def test_zero_deteccoes_nao_executa_ocr_e_e_valido(self):
        ocr = OcrFalso()
        resultado = ProcessadorImagens(DetectorFalso([]), ocr).processar(imagem_bytes())
        self.assertEqual((resultado.deteccoes, resultado.estado_ocr, ocr.chamadas), ([], "nao_executado", []))
        self.assertFalse(resultado.houve_erro_ocr)

    def test_ocr_imagem_e_regioes_quando_ha_deteccao(self):
        deteccoes = [Deteccao("cup", 0.9, 10, 10, 110, 90), Deteccao("vase", 0.6, 200, 50, 300, 230)]
        ocr = OcrFalso([ResultadoOcr("texto_encontrado", "LOTE 7"), ResultadoOcr("sem_texto", None),
                        ResultadoOcr("texto_encontrado", "A1")])
        resultado = ProcessadorImagens(DetectorFalso(deteccoes), ocr).processar(imagem_bytes())
        self.assertEqual(resultado.estado_ocr, "texto_encontrado")
        self.assertEqual([r.estado for r in resultado.ocr_regioes], ["sem_texto", "texto_encontrado"])
        self.assertEqual(ocr.chamadas[0], (320, 240))
        self.assertEqual(len(ocr.chamadas), 3)

    def test_limite_de_regioes_e_erro_de_ocr_marcado(self):
        deteccoes = [Deteccao("cup", 0.9, i * 10, 0, i * 10 + 9, 9) for i in range(3)]
        ocr = OcrFalso([ResultadoOcr("erro", None)])
        resultado = ProcessadorImagens(DetectorFalso(deteccoes), ocr, maximo_regioes_ocr=1).processar(imagem_bytes())
        self.assertEqual(resultado.ocr_regioes[1:], [None, None])
        self.assertTrue(resultado.houve_erro_ocr)

    def test_recorte_com_margem_dentro_da_imagem(self):
        imagem = Image.new("RGB", (100, 100))
        regiao = recortar(imagem, Deteccao("cup", 0.9, 0, 0, 100, 50))
        self.assertEqual(regiao.size, (100, 55))

    def test_imagem_invalida_e_permanente(self):
        png = bytearray(imagem_bytes("PNG", (8, 8)))
        png[16:24] = struct.pack(">II", 7000, 7000)
        png[29:33] = struct.pack(">I", zlib.crc32(bytes(png[12:29])) & 0xFFFFFFFF)
        jpeg = imagem_bytes("JPEG", (400, 400))
        for conteudo in (b"", b"texto", imagem_bytes("GIF"), bytes(png), jpeg[:200], imagem_bytes("PNG", (1100, 100))):
            with self.assertRaises(FalhaPermanente):
                abrir_imagem(conteudo)

    def test_png_e_jpeg_validos_em_rgb(self):
        for formato in ("PNG", "JPEG"):
            self.assertEqual(abrir_imagem(imagem_bytes(formato)).mode, "RGB")
