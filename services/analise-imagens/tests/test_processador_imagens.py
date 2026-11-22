"""Processador com detector e OCR SIMULADOS: OCR com detecção relevante e, se configurado, sem ela."""
from io import BytesIO
import struct
import unittest
import zlib

from PIL import Image

from analise_imagens.deteccao_objetos import Deteccao
from analise_imagens.falhas import FalhaPermanente
from analise_imagens.processador_imagens import (
    ProcessadorImagens, abrir_imagem, caixa_armazenada, incorporar_trechos, orientacao_exif, orientar, recortar,
)
from analise_imagens.reconhecimento_texto import ResultadoOcr


def imagem_bytes(formato="JPEG", tamanho=(320, 240), orientacao=None):
    fluxo = BytesIO()
    opcoes = {}
    if orientacao is not None:
        exif = Image.Exif()
        exif[274] = orientacao
        opcoes["exif"] = exif.tobytes()
    Image.new("RGB", tamanho, (30, 120, 60)).save(fluxo, format=formato, **opcoes)
    return fluxo.getvalue()


class DetectorFalso:
    def __init__(self, deteccoes):
        self.deteccoes = deteccoes
        self.tamanhos = []

    def detectar(self, imagem):
        self.tamanhos.append(imagem.size)
        return list(self.deteccoes)


class OcrFalso:
    def __init__(self, resultados=None):
        self.resultados = list(resultados or [])
        self.chamadas = []

    def reconhecer(self, imagem):
        self.chamadas.append(imagem.size)
        return self.resultados.pop(0) if self.resultados else ResultadoOcr("sem_texto", None)

    reconhecer_cena = reconhecer      # imagem inteira: mesmo registro de chamadas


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

    def test_analise_em_pe_e_caixas_persistidas_no_espaco_armazenado(self):
        # Celular grava 320x240 com Orientation=6: YOLO e OCR veem a foto em pé (240x320).
        em_pe = [Deteccao("vase", 0.9, 0, 0, 100, 50)]
        detector, ocr = DetectorFalso(em_pe), OcrFalso()
        resultado = ProcessadorImagens(detector, ocr).processar(imagem_bytes(orientacao=6))
        self.assertEqual(detector.tamanhos, [(240, 320)])
        self.assertEqual((resultado.largura, resultado.altura), (320, 240))
        self.assertEqual(resultado.deteccoes, [Deteccao("vase", 0.9, 0, 140, 50, 240)])
        self.assertEqual(ocr.chamadas, [(240, 320), (110, 55)])   # imagem em pé + recorte em pé (margem 10%)
        self.assertEqual(orientacao_exif(imagem_bytes(orientacao=1)), 1)
        self.assertEqual(orientacao_exif(imagem_bytes("PNG")), 1)
        self.assertEqual(orientacao_exif(imagem_bytes(orientacao=99)), 1)

    def test_caixa_volta_ao_pixel_armazenado_nas_oito_orientacoes(self):
        armazenada = Image.new("RGB", (7, 5), "black")
        armazenada.putpixel((5, 1), (255, 255, 255))
        for orientacao in range(1, 9):
            em_pe = orientar(armazenada, orientacao)
            [(u, v)] = [(x, y) for x in range(em_pe.width) for y in range(em_pe.height) if em_pe.getpixel((x, y))[0]]
            caixa = caixa_armazenada(Deteccao("cup", 0.5, u, v, u + 1, v + 1), orientacao, 7, 5)
            self.assertEqual((caixa.x_min, caixa.y_min, caixa.x_max, caixa.y_max), (5, 1, 6, 2), orientacao)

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


class TestOcrIndependenteETrechos(unittest.TestCase):
    """Pipeline v3: OCR sem detecção (configurável) e texto localizado atribuído à região que o contém."""

    def test_sem_deteccao_ocr_executado_quando_configurado(self):
        # Caso real 1666b2b0: letra A num vaso que o YOLO não detectou.
        ocr = OcrFalso([ResultadoOcr("texto_encontrado", "A", (((240, 456, 672, 955), "A"),))])
        resultado = ProcessadorImagens(DetectorFalso([]), ocr, ocr_sem_deteccao=True).processar(imagem_bytes())
        self.assertEqual((resultado.estado_ocr, resultado.ocr_imagem.texto, resultado.ocr_regioes), ("texto_encontrado", "A", []))
        self.assertEqual(ocr.chamadas, [(320, 240)])
        vazio = ProcessadorImagens(DetectorFalso([]), OcrFalso(), ocr_sem_deteccao=True).processar(imagem_bytes())
        self.assertEqual((vazio.estado_ocr, vazio.ocr_imagem.texto), ("sem_texto", None))   # executado, nada inventado

    def test_texto_da_candidata_entra_na_regiao_que_o_contem(self):
        # Caso real CASA: psm 3 no recorte do cup = 0 palavras; a palavra localizada está dentro da caixa.
        cup = Deteccao("cup", 0.3509, 71.2, 53.4, 274.9, 224.6)
        cena = ResultadoOcr("texto_encontrado", "CASA", (((100.0, 120.0, 200.0, 150.0), "CASA"),
                                                         ((290.0, 10.0, 318.0, 30.0), "FORA")))
        ocr = OcrFalso([cena, ResultadoOcr("sem_texto", None)])
        resultado = ProcessadorImagens(DetectorFalso([cup]), ocr).processar(imagem_bytes())
        self.assertEqual((resultado.ocr_regioes[0].estado, resultado.ocr_regioes[0].texto), ("texto_encontrado", "CASA"))

    def test_incorporacao_preserva_erro_texto_proprio_e_nao_repete(self):
        deteccao = Deteccao("cup", 0.9, 0, 0, 100, 100)
        trechos = (((10, 10, 50, 30), "CASA"),)
        self.assertEqual(incorporar_trechos(ResultadoOcr("erro", None), trechos, deteccao), ResultadoOcr("erro", None))
        self.assertIsNone(incorporar_trechos(None, trechos, deteccao))
        self.assertEqual(incorporar_trechos(ResultadoOcr("texto_encontrado", "casa"), trechos, deteccao).texto, "casa")
        self.assertEqual(incorporar_trechos(ResultadoOcr("texto_encontrado", "LOTE"), trechos, deteccao).texto, "LOTE\nCASA")
        self.assertEqual(incorporar_trechos(ResultadoOcr("sem_texto", None), (((150, 150, 190, 190), "X1Y"),), deteccao),
                         ResultadoOcr("sem_texto", None))

    def test_erro_no_ocr_da_cena_nao_quebra_regioes(self):
        ocr = OcrFalso([ResultadoOcr("erro", None), ResultadoOcr("sem_texto", None)])
        resultado = ProcessadorImagens(DetectorFalso([Deteccao("cup", 0.9, 0, 0, 50, 50)]), ocr).processar(imagem_bytes())
        self.assertTrue(resultado.houve_erro_ocr)
        self.assertEqual(resultado.ocr_regioes[0].estado, "sem_texto")
