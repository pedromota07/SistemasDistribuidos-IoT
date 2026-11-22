"""Tesseract SIMULADO (executor falso), exceto TestTesseractReal: binário real, só na imagem do worker."""
import shutil
import subprocess
import unittest
from io import BytesIO

from PIL import Image

from analise_imagens.falhas import FalhaPermanente
from analise_imagens.reconhecimento_texto import (
    LIMITE_CARACTERES, CandidataGlifos, ReconhecedorTesseract, ResultadoOcr, contido, filtrar_tsv, linha_plausivel,
    localizar_glifos, localizar_linhas, montar_linhas, normalizar_texto, palavras_tsv, recorte_linha,
)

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
        with Image.open(BytesIO(executor.comandos[-1][1]["input"])) as entrada:
            self.assertEqual(entrada.size, (100, 80))
        self.assertEqual(len(normalizar_texto("a" * (LIMITE_CARACTERES + 50))), LIMITE_CARACTERES)
        self.assertEqual(normalizar_texto("a\x00b\x07c"), "abc")

    def test_recorte_estreito_respeita_lado_maximo(self):
        executor = ExecutorFalso()
        ReconhecedorTesseract("eng", 5, executor).reconhecer(Image.new("RGB", (1800, 180)))
        with Image.open(BytesIO(executor.comandos[-1][1]["input"])) as entrada:
            self.assertEqual(entrada.size, (1600, 160))


ERRO = ResultadoOcr("erro", None)


class ExecutorPorPsm:
    """psm 3 = imagem inteira; psm 11 = montagem das linhas candidatas (uma chamada só)."""
    def __init__(self, inteira, montagem=None):
        self.inteira, self.montagem, self.comandos = inteira, montagem, []

    def __call__(self, comando, **opcoes):
        self.comandos.append((comando, opcoes))
        psm = comando[comando.index("--psm") + 1]
        resposta = self.inteira if psm == "3" else self.montagem
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


CAIXAS = [(10.0, 10.0 + 30 * i, 200.0, 30.0 + 30 * i) for i in range(6)]


def tsv_montagem(imagem, linhas):
    """TSV com cada lista de (confiança, palavra) posicionada no centro da faixa da sua linha."""
    _, faixas = montar_linhas([recorte_linha(imagem, c) for c in CAIXAS[:len(linhas)]])
    registros = [CABECALHO]
    for numero, ((inicio, fim), palavras) in enumerate(zip(faixas, linhas), 1):
        for indice, (confianca, texto) in enumerate(palavras, 1):
            topo = int((inicio + fim) / 2) - 5
            registros.append(f"5\t1\t{numero}\t1\t1\t{indice}\t40\t{topo}\t30\t10\t{confianca}\t{texto}")
    return Processo(0, ("\n".join(registros) + "\n").encode())


class TestReconhecimentoCena(unittest.TestCase):
    """Pipeline v2: imagem inteira (psm 3) + montagem das linhas candidatas (psm 11). Tesseract SIMULADO."""

    def setUp(self):
        self.imagem = Image.new("RGB", (900, 1600), "white")

    def reconhecedor(self, executor, linhas):
        return ReconhecedorTesseract("por+eng", 20, executor, localizador=lambda imagem: CAIXAS[:linhas],
                                     localizador_glifos=lambda imagem: [])

    def test_etiqueta_so_aparece_na_linha_candidata(self):
        # Caso real (foto 7b1aae92): psm 3 na foto inteira devolve zero palavras; a linha lê "CACTO".
        executor = ExecutorPorPsm(Processo(0, tsv()), tsv_montagem(self.imagem, [[(93, "CACTO")]]))
        resultado = self.reconhecedor(executor, 1).reconhecer_cena(self.imagem)
        self.assertEqual((resultado.estado, resultado.texto), ("texto_encontrado", "CACTO"))
        self.assertEqual([c[c.index("--psm") + 1] for c, _ in executor.comandos], ["3", "11"])
        self.assertEqual(executor.comandos[-1][1]["timeout"], 20)

    def test_ruido_de_textura_nao_vira_texto(self):
        # Ruído real observado em recortes de folhas/piso: símbolos e sílabas curtas com confiança alta.
        ruidos = [[(89, "|"), (91, "=")], [(68, "Ao"), (77, "AS")], [(63, "xd"), (61, "La")], [(76, "Ed")],
                  [(70, "~~")], [(41, "carente")]]
        executor = ExecutorPorPsm(Processo(0, tsv()), tsv_montagem(self.imagem, ruidos))
        resultado = self.reconhecedor(executor, len(ruidos)).reconhecer_cena(self.imagem)
        self.assertEqual((resultado.estado, resultado.texto), ("sem_texto", None))

    def test_palavras_voltam_a_linha_certa_e_sem_repetir_a_imagem_inteira(self):
        inteira = Processo(0, tsv((1, 95, "ESTUFA"), (1, 93, "A"), (2, 94, "LOTE"), (2, 92, "12")))
        linhas = [[(71, "ESTUF,")], [(90, "LOTE"), (88, "12")], [(92, "TOMATE"), (90, "CEREJA")]]
        executor = ExecutorPorPsm(inteira, tsv_montagem(self.imagem, linhas))
        resultado = self.reconhecedor(executor, 3).reconhecer_cena(self.imagem)
        self.assertEqual(resultado.texto, "ESTUFA A\nLOTE 12\nTOMATE CEREJA")

    def test_sem_candidatas_uma_chamada_e_falhas_sao_erro(self):
        executor = ExecutorPorPsm(Processo(0, tsv((1, 95, "LOTE"), (1, 94, "7"))))
        self.assertEqual(self.reconhecedor(executor, 0).reconhecer_cena(self.imagem).texto, "LOTE 7")
        self.assertEqual(len(executor.comandos), 1)
        for montagem in (Processo(1, b"", b"x"), subprocess.TimeoutExpired("tesseract", 20), OSError()):
            executor = ExecutorPorPsm(Processo(0, tsv((1, 95, "LOTE"))), montagem)
            self.assertEqual(self.reconhecedor(executor, 2).reconhecer_cena(self.imagem), ERRO)
        self.assertEqual(self.reconhecedor(ExecutorPorPsm(Processo(1, b"")), 3).reconhecer_cena(self.imagem), ERRO)

    def test_plausibilidade_recorte_e_montagem(self):
        self.assertEqual(linha_plausivel([("ESTUFA", 95), ("A", 90), ("|", 99)], 60), "ESTUFA A")
        self.assertEqual(linha_plausivel([("CACTO", 59)], 60), "")
        self.assertEqual(linha_plausivel([("ÁGUA", 80)], 60), "ÁGUA")
        linha = recorte_linha(Image.new("RGB", (900, 1600)), (100, 900, 300, 912))   # 12 px → altura ~48
        self.assertEqual(linha.height, 72)                                          # (12 + 2·3 de margem) × 4
        grande = recorte_linha(Image.new("RGB", (4000, 3000)), (0, 0, 3900, 30))      # largura limitada
        self.assertLessEqual(grande.width, 2400)
        montagem, faixas = montar_linhas([Image.new("RGB", (100, 40)), Image.new("RGB", (60, 20))])
        self.assertEqual(montagem.size, (164, 156))
        self.assertEqual(faixas, [(16.0, 88.0), (88.0, 140.0)])


try:
    import cv2  # noqa: F401
    OPENCV = True
except ImportError:
    OPENCV = False


@unittest.skipUnless(OPENCV, "OpenCV ausente neste interpretador (presente na imagem do worker)")
class TestLocalizacaoLinhas(unittest.TestCase):
    """Localizador REAL (OpenCV), sem Tesseract."""

    def test_texto_dentro_de_etiqueta_com_borda_e_imagem_lisa(self):
        from PIL import ImageDraw, ImageFont
        imagem = Image.new("RGB", (900, 1600), (120, 90, 70))
        desenho = ImageDraw.Draw(imagem)
        # A borda da etiqueta não pode esconder a linha (falha observada com contornos só externos).
        desenho.rounded_rectangle((340, 860, 560, 940), radius=20, fill="white")
        fonte = ImageFont.load_default(size=40)
        x0, y0, x1, y1 = desenho.textbbox((360, 878), "CACTO", font=fonte)
        desenho.text((360, 878), "CACTO", fill="black", font=fonte)
        caixas = localizar_linhas(imagem)
        self.assertTrue(any(abs(c[0] - x0) <= 4 and abs(c[1] - y0) <= 4 and abs(c[2] - x1) <= 4 and abs(c[3] - y1) <= 4
                            for c in caixas), caixas)
        self.assertEqual(localizar_linhas(Image.new("RGB", (640, 480), (30, 120, 60))), [])


class ExecutorPorPsmV3:
    """Respostas por psm (3, 11, 7, 10, 8); registra a ordem das chamadas."""
    def __init__(self, respostas):
        self.respostas, self.psms = respostas, []

    def __call__(self, comando, **opcoes):
        psm = comando[comando.index("--psm") + 1]
        self.psms.append(psm)
        resposta = self.respostas.get(psm, Processo(0, tsv()))
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


MASCARA = Image.new("L", (120, 96), 255)
PALAVRA = CandidataGlifos((262.4, 737.6, 657.6, 864.0), 4, MASCARA)
CARACTERE = CandidataGlifos((260.8, 566.4, 641.6, 1008.0), 1, MASCARA)


class TestGlifosGrandes(unittest.TestCase):
    """Pipeline v3: candidatas de glifos lidas por psm 7 (palavra) ou psm 10 + 8 (caractere). Tesseract SIMULADO
    com as leituras observadas nas fotografias reais (docs/relatorio_diagnostico_ocr.md)."""

    def setUp(self):
        self.imagem = Image.new("RGB", (900, 1600), "white")

    def cena(self, respostas, candidatas):
        executor = ExecutorPorPsmV3(respostas)
        reconhecedor = ReconhecedorTesseract("por+eng", 20, executor, localizador=lambda imagem: [],
                                             localizador_glifos=lambda imagem: candidatas)
        return reconhecedor.reconhecer_cena(self.imagem), executor.psms

    def test_casa_manuscrita_psm3_vazio_e_palavra_lida_na_candidata(self):
        # Fato medido: psm 3 na foto inteira = 0 palavras; psm 7 na máscara da palavra = CASA (96).
        resultado, psms = self.cena({"7": Processo(0, tsv((1, 96.1, "CASA")))}, [PALAVRA])
        self.assertEqual((resultado.estado, resultado.texto), ("texto_encontrado", "CASA"))
        self.assertEqual(resultado.trechos, (((262.4, 737.6, 657.6, 864.0), "CASA"),))
        self.assertEqual(psms, ["3", "7"])

    def test_palavra_curta_ou_de_baixa_confianca_descartada(self):
        for leitura in (tsv((1, 96, "AS")), tsv((1, 59, "CASA")), tsv((1, 88, "|"), (1, 90, "=")), tsv()):
            resultado, _ = self.cena({"7": Processo(0, leitura)}, [PALAVRA])
            self.assertEqual((resultado.estado, resultado.texto, resultado.trechos), ("sem_texto", None, ()))

    def test_caractere_isolado_exige_psm10_e_psm8_concordantes(self):
        concordante = {"10": Processo(0, tsv((1, 92.5, "A"))), "8": Processo(0, tsv((1, 95.2, "A")))}
        resultado, psms = self.cena(concordante, [CARACTERE])
        self.assertEqual((resultado.estado, resultado.texto, psms), ("texto_encontrado", "A", ["3", "10", "8"]))
        # Pontuação colada por fiapo de fita ("A,") não muda o caractere lido.
        resultado, _ = self.cena({"10": Processo(0, tsv((1, 92.9, "A,"))), "8": Processo(0, tsv((1, 94.8, "A")))}, [CARACTERE])
        self.assertEqual(resultado.texto, "A")

    def test_caractere_sem_leitura_segura_nao_vira_texto(self):
        casos = [
            ({"10": Processo(0, tsv((1, 92.3, "D"))), "8": Processo(0, tsv((1, 85.7, "P")))}, ["3", "10", "8"]),  # discordam
            ({"10": Processo(0, tsv((1, 80.5, "A")))}, ["3", "10"]),          # confiança < 85: nem chama psm 8
            ({"10": Processo(0, tsv((1, 94.6, "a")))}, ["3", "10"]),          # minúscula isolada (textura)
            ({"10": Processo(0, tsv((1, 90.8, "|")))}, ["3", "10"]),          # símbolo
            ({"10": Processo(0, tsv((1, 95, "A"), (1, 95, "B")))}, ["3", "10"]),  # mais de uma palavra
            ({"10": Processo(0, tsv())}, ["3", "10"]),                        # nenhuma hipótese
        ]
        for respostas, chamadas in casos:
            resultado, psms = self.cena(respostas, [CARACTERE])
            self.assertEqual((resultado.estado, resultado.texto, psms), ("sem_texto", None, chamadas))

    def test_caractere_respeita_limiar_configurado_nas_duas_leituras(self):
        for primeira, segunda, esperado in [(94, 98, ""), (98, 94, ""), (95, 95, "A")]:
            executor = ExecutorPorPsmV3({"10": Processo(0, tsv((1, primeira, "A"))),
                                         "8": Processo(0, tsv((1, segunda, "A")))})
            reconhecedor = ReconhecedorTesseract("por+eng", 20, executor, limiar_confianca=95)
            self.assertEqual(reconhecedor.reconhecer_caractere(MASCARA), esperado)

    def test_falha_em_candidata_e_erro_nunca_texto_parcial(self):
        for falha in (Processo(1, b""), subprocess.TimeoutExpired("tesseract", 20), OSError()):
            resultado, _ = self.cena({"7": Processo(0, tsv((1, 96, "CASA"))), "10": falha}, [PALAVRA, CARACTERE])
            self.assertEqual(resultado, ERRO)

    def test_caractere_isolado_nao_se_perde_dentro_de_palavra_ja_lida(self):
        self.assertFalse(contido("A", "CASA"))
        self.assertTrue(contido("A", "ESTUFA A"))
        self.assertTrue(contido("CASA", "a casa"))
        respostas = {"3": Processo(0, tsv((1, 95, "CASA"))), "10": Processo(0, tsv((1, 96, "A"))), "8": Processo(0, tsv((1, 95, "A")))}
        resultado, _ = self.cena(respostas, [CARACTERE])
        self.assertEqual(resultado.texto, "CASA\nA")

    def test_tsv_confianca_menos_um_e_varios_blocos(self):
        # Nível 5 com conf -1 (palavra vazia/sem reconhecimento) e linhas de blocos diferentes.
        bruto = (CABECALHO + "\n"
                 "1\t1\t0\t0\t0\t0\t0\t0\t900\t1600\t-1\t\n"
                 "5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t-1\t \n"
                 "5\t1\t1\t1\t1\t2\t0\t0\t10\t10\t-1\tlixo\n"
                 "5\t1\t1\t1\t1\t3\t0\t0\t10\t10\t91\tESTUFA\n"
                 "5\t1\t2\t1\t1\t1\t0\t50\t10\t10\t88\tLOTE\n"
                 "5\t1\t2\t1\t1\t2\t0\t50\t10\t10\t59.9\t12\n")
        self.assertEqual([(p, c) for _, p, c, _ in palavras_tsv(bruto)],
                         [("lixo", -1.0), ("ESTUFA", 91.0), ("LOTE", 88.0), ("12", 59.9)])
        self.assertEqual(filtrar_tsv(bruto, 60), "ESTUFA\nLOTE")
        self.assertEqual(filtrar_tsv(bruto, 40), "ESTUFA\nLOTE 12")


def desenhar_cena_casa_e_letra():
    """Cena sintética: piso texturizado, vaso branco com CASA (traço fino) e uma letra A de fita (traço grosso)."""
    import numpy as np
    from PIL import ImageDraw, ImageFont
    gerador = np.random.default_rng(7)
    piso = gerador.normal(150, 35, (1600, 900, 3)).clip(0, 255).astype("uint8")
    imagem = Image.fromarray(piso)
    desenho = ImageDraw.Draw(imagem)
    desenho.rectangle((150, 500, 750, 1000), fill=(238, 238, 236))
    fonte = ImageFont.load_default(size=130)
    desenho.text((230, 560), "CASA", fill=(40, 40, 40), font=fonte)
    caixa_casa = desenho.textbbox((230, 560), "CASA", font=fonte)
    desenho.rectangle((150, 1100, 750, 1550), fill=(240, 240, 240))
    for inicio, fim in (((300, 1500), (450, 1150)), ((450, 1150), (600, 1500)), ((360, 1370), (540, 1370))):
        desenho.line((inicio, fim), fill=(15, 15, 15), width=45)
    return imagem, caixa_casa, (300, 1150, 600, 1500)


@unittest.skipUnless(OPENCV, "OpenCV ausente neste interpretador (presente na imagem do worker)")
class TestLocalizacaoGlifos(unittest.TestCase):
    """Localizador de glifos REAL (OpenCV), sem Tesseract."""

    def test_palavra_fina_e_letra_grossa_localizadas(self):
        imagem, (x0, y0, x1, y1), (ax0, ay0, ax1, ay1) = desenhar_cena_casa_e_letra()
        candidatas = localizar_glifos(imagem)
        palavras = [c for c in candidatas if c.glifos == 4]
        self.assertEqual(len(palavras), 1, candidatas)
        cx0, cy0, cx1, cy1 = palavras[0].caixa
        self.assertTrue(cx0 <= x0 + 10 and cy0 <= y0 + 30 and cx1 >= x1 - 10 and cy1 >= y1 - 10,
                        (palavras[0].caixa, (x0, y0, x1, y1)))
        letras = [c for c in candidatas if c.glifos == 1]
        self.assertEqual(len(letras), 1, candidatas)
        lx0, ly0, lx1, ly1 = letras[0].caixa
        self.assertTrue(abs(lx0 - ax0) < 40 and abs(ly0 - ay0) < 40 and abs(lx1 - ax1) < 40 and abs(ly1 - ay1) < 40,
                        letras[0].caixa)
        self.assertEqual(letras[0].imagem.mode, "L")         # máscara: tinta preta sobre branco

    def test_texturas_lisas_e_bordas_nao_geram_candidatas(self):
        import numpy as np
        from PIL import ImageDraw
        gerador = np.random.default_rng(3)
        for fundo in (gerador.normal(140, 40, (1200, 900, 3)), np.full((600, 800, 3), (30, 120, 60))):
            self.assertEqual(localizar_glifos(Image.fromarray(fundo.clip(0, 255).astype("uint8"))), [])
        imagem = Image.new("RGB", (900, 1600), "white")
        ImageDraw.Draw(imagem).line(((0, 900), (200, 500)), fill="black", width=50)   # forma cortada pela borda
        self.assertEqual(localizar_glifos(imagem), [])

    def test_letra_legivel_de_palavra_maior_nao_e_caractere_isolado(self):
        # Caso CACTO no papel: só o "T" tinha contraste ≥ 60; as vizinhas, não. Ler "T" sozinho seria falso.
        from PIL import ImageDraw, ImageFont
        imagem = Image.new("RGB", (1200, 1600), "white")
        desenho = ImageDraw.Draw(imagem)
        fonte = ImageFont.load_default(size=150)
        desenho.text((200, 700), "CAC", fill=(200, 200, 200), font=fonte)
        x = desenho.textbbox((200, 700), "CAC", font=fonte)[2] + 10
        desenho.text((x, 700), "T", fill=(0, 0, 0), font=fonte)
        desenho.text((desenho.textbbox((x, 700), "T", font=fonte)[2] + 10, 700), "O", fill=(200, 200, 200), font=fonte)
        self.assertEqual([c for c in localizar_glifos(imagem) if c.glifos == 1], [])


TESSERACT = shutil.which("tesseract") is not None


@unittest.skipUnless(OPENCV and TESSERACT, "Tesseract/OpenCV ausentes (presentes na imagem do worker)")
class TestTesseractReal(unittest.TestCase):
    """INFERÊNCIA REAL com o binário Tesseract do worker, em cena sintética (fotos reais não são versionadas)."""

    def test_palavra_e_letra_grandes_reconhecidas_e_imagem_lisa_sem_texto(self):
        reconhecedor = ReconhecedorTesseract("por+eng", 20).verificar()
        imagem, _, _ = desenhar_cena_casa_e_letra()
        resultado = reconhecedor.reconhecer_cena(imagem)
        self.assertEqual(resultado.estado, "texto_encontrado")
        self.assertIn("CASA", resultado.texto.split())
        self.assertIn("A", resultado.texto.split())
        lisa = reconhecedor.reconhecer_cena(Image.new("RGB", (900, 1600), (238, 238, 236)))
        self.assertEqual((lisa.estado, lisa.texto), ("sem_texto", None))
