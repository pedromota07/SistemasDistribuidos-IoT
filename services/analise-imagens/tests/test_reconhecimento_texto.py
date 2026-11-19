"""TESSERACT SIMULADO: executor falso; a prova com o binário real é separada (ver relatório)."""
import subprocess
import unittest

from PIL import Image

from analise_imagens.falhas import FalhaPermanente
from analise_imagens.reconhecimento_texto import LIMITE_CARACTERES, ReconhecedorTesseract, filtrar_tsv, normalizar_texto

CABECALHO = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def tsv(*palavras):
    """palavras: (linha, confiança, texto) → bytes no formato TSV do Tesseract."""
    linhas = [CABECALHO] + [f"5\t1\t1\t1\t{linha}\t{indice}\t0\t0\t10\t10\t{confianca}\t{texto}"
                            for indice, (linha, confianca, texto) in enumerate(palavras, 1)]
    return ("\n".join(linhas) + "\n").encode()


class Processo:
    def __init__(self, codigo=0, saida=b"", erro=b""):
        self.returncode, self.stdout, self.stderr = codigo, saida, erro


class ExecutorFalso:
    def __init__(self, ocr=None, idiomas=b"List of available languages (3):\neng\nosd\npor\n", excecao=None):
        self.ocr = ocr or Processo(0, tsv((1, 95, "ESTUFA"), (1, 93, "A")))
        self.idiomas = idiomas
        self.excecao = excecao
        self.comandos = []

    def __call__(self, comando, **opcoes):
        self.comandos.append((comando, opcoes))
        if comando[1] == "--version":
            return Processo(0, b"tesseract 5.3.0\n leptonica-1.82.0\n")
        if comando[1] == "--list-langs":
            return Processo(0, self.idiomas)
        if self.excecao:
            raise self.excecao
        return self.ocr


class TestReconhecimentoTexto(unittest.TestCase):
    def setUp(self):
        self.imagem = Image.new("RGB", (400, 300), "white")

    def test_verifica_binario_e_idiomas(self):
        reconhecedor = ReconhecedorTesseract("por+eng", 5, ExecutorFalso()).verificar()
        self.assertEqual(reconhecedor.versao, "tesseract 5.3.0")
        with self.assertRaises(FalhaPermanente) as contexto:
            ReconhecedorTesseract("por+eng", 5, ExecutorFalso(idiomas=b"eng\nosd\n")).verificar()
        self.assertEqual(contexto.exception.codigo, "idioma_ocr_ausente")
        with self.assertRaises(FalhaPermanente):
            ReconhecedorTesseract("por", 5, ExecutorFalso(excecao=None, idiomas=b"")).verificar()

    def test_texto_encontrado_com_idioma_e_tempo_limite_explicitos(self):
        executor = ExecutorFalso(Processo(0, tsv((1, 96, "ESTUFA"), (1, 91, "A"), (2, 88, "lote"), (2, 90, "12"))))
        resultado = ReconhecedorTesseract("por+eng", 7, executor).reconhecer(self.imagem)
        self.assertEqual((resultado.estado, resultado.texto), ("texto_encontrado", "ESTUFA A\nlote 12"))
        comando, opcoes = executor.comandos[-1]
        self.assertEqual(comando, ["tesseract", "stdin", "stdout", "-l", "por+eng", "--psm", "3", "tsv"])
        self.assertEqual(opcoes["timeout"], 7)
        self.assertEqual(opcoes["env"]["OMP_THREAD_LIMIT"], "1")

    def test_sem_texto_nao_e_erro_nem_inventa(self):
        for saida in (Processo(0, b" \n\x0c"), Processo(0, tsv())):
            resultado = ReconhecedorTesseract("eng", 5, ExecutorFalso(saida)).reconhecer(self.imagem)
            self.assertEqual((resultado.estado, resultado.texto), ("sem_texto", None))

    def test_palavras_de_baixa_confianca_sao_descartadas(self):
        # Ruído real observado num recorte de folhagem ("5a" / "eek:") tem confiança baixa.
        saida = tsv((1, 31, "5a"), (2, 22, "eek:"), (3, 94, "LOTE"), (3, 92, "12"))
        resultado = ReconhecedorTesseract("eng", 5, ExecutorFalso(Processo(0, saida))).reconhecer(self.imagem)
        self.assertEqual((resultado.estado, resultado.texto), ("texto_encontrado", "LOTE 12"))
        so_ruido = ReconhecedorTesseract("eng", 5, ExecutorFalso(Processo(0, tsv((1, 30, "5a"))))).reconhecer(self.imagem)
        self.assertEqual(so_ruido.estado, "sem_texto")
        malformado = CABECALHO + "\nlinha-malformada\n5\t1\t1\t1\t1\t1\t0\t0\t1\t1\tx\ttexto\n"
        self.assertEqual(filtrar_tsv(malformado, 60), "")

    def test_erro_timeout_e_saida_excessiva(self):
        casos = [ExecutorFalso(Processo(1, b"", b"falha")), ExecutorFalso(excecao=subprocess.TimeoutExpired("tesseract", 5)),
                 ExecutorFalso(excecao=OSError()), ExecutorFalso(Processo(0, b"x" * (300 * 1024)))]
        for executor in casos:
            resultado = ReconhecedorTesseract("eng", 5, executor).reconhecer(self.imagem)
            self.assertEqual((resultado.estado, resultado.texto), ("erro", None))

    def test_regiao_pequena_ampliada_e_texto_limitado(self):
        executor = ExecutorFalso()
        ReconhecedorTesseract("eng", 5, executor).reconhecer(Image.new("RGB", (50, 40)))
        self.assertGreater(len(executor.comandos[-1][1]["input"]), 0)
        self.assertEqual(len(normalizar_texto("a" * (LIMITE_CARACTERES + 50))), LIMITE_CARACTERES)
        self.assertEqual(normalizar_texto("a\x00b\x07c"), "abc")
