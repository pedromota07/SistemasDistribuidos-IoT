"""Tesseract OCR como processo filho, com idioma explícito, tempo limite e saída limitada.

A saída é pedida em TSV (uma linha por palavra, com confiança 0–100). Palavras abaixo
do limiar são descartadas: textura de folhas ou ruído não vira "texto encontrado".

Fotografias de cena (pipeline v2): o Tesseract é um OCR de documentos e, com `--psm 3`
sobre a foto inteira, não segmenta etiquetas pequenas no meio da cena (devolve zero
palavras, antes de qualquer filtro). Por isso `reconhecer_cena` soma ao OCR da imagem
inteira o OCR de *linhas candidatas* localizadas por gradiente morfológico (OpenCV, já
instalado pelo Ultralytics). As linhas são empilhadas numa única imagem e lidas numa
única chamada `--psm 11` (texto esparso); cada palavra volta à sua linha pela posição.

Pipeline v3: o localizador por gradiente foi calibrado para texto impresso pequeno (bordas
densas) e rejeita letras grandes manuscritas ou de fita: o traço fino/grosso numa área grande
tem densidade de bordas 0,03–0,22 (< 0,25), e letras soltas não formam linha (`w < 1,5·h`).
`localizar_glifos` acrescenta candidatas por *componentes de tinta* (escura sobre fundo claro e
uniforme), agrupadas em palavras. Cada candidata é lida a partir da MÁSCARA dos seus glifos
(tinta preta sobre branco, sem a vizinhança): palavra com `--psm 7`; glifo isolado com
`--psm 10` e `--psm 8`, aceito só se as duas leituras concordarem num caractere com confiança alta.
"""
from dataclasses import dataclass
from io import BytesIO
import os
import re
import subprocess

from PIL import Image

from analise_imagens.falhas import FalhaPermanente

LIMITE_CARACTERES = 10_000
LIMITE_BYTES_SAIDA = 256 * 1024
# Localização de linhas: lado máximo analisado, número de candidatas e altura de leitura.
LADO_LOCALIZACAO = 1600
# psm 3 em fotos de 12 MP levava ~18 s (limite: 20 s) e lia o mesmo texto que em 1600 px
# nas amostras medidas; texto pequeno é coberto pelas linhas candidatas, recortadas do original.
LADO_MAXIMO_OCR = 1600
MAXIMO_LINHAS = 24
ALTURA_LINHA_OCR = 48
LARGURA_MAXIMA_LINHA = 2400
ESPACO_MONTAGEM = 32
ALFANUMERICO = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]")
# Glifos grandes (v3). Medidas com as fotografias reais e controles negativos do relatório
# Amostras de validação do OCR: letras reais têm contraste 62–160 e ruído de fundo 5–17;
# piso/folhagem/madeira passam da geometria, mas com fundo ruidoso ou baixo contraste.
LADO_GLIFOS = 1000
MAXIMO_CANDIDATOS_GLIFOS = 4
# Letras menores que isso viram máscara ilegível; texto pequeno é tarefa de localizar_linhas.
ALTURA_MINIMA_GLIFO_PX = 16
ALTURA_GLIFO_OCR = 64
CONTRASTE_MINIMO_GLIFO = 60
RUIDO_MAXIMO_GLIFO = 25
# Glifo isolado (um caractere) exige mais: o falso "A" (conf 94,6 com psm 10 e 8) observado
# numa mancha de sol no piso tinha ruído 22,5 e encostava na borda da imagem.
ALTURA_MINIMA_CARACTERE = 0.05
RUIDO_MAXIMO_CARACTERE = 18
CONFIANCA_MINIMA_CARACTERE = 85
CARACTERE_ACEITO = re.compile(r"[A-Z0-9]")


@dataclass(frozen=True)
class ResultadoOcr:
    estado: str            # texto_encontrado | sem_texto | erro
    texto: str | None
    # (caixa, texto) das candidatas aceitas, em pixels da imagem analisada: permite atribuir
    # o texto de uma candidata à detecção que a contém. Não é persistido.
    trechos: tuple = ()


@dataclass(frozen=True)
class CandidataGlifos:
    caixa: tuple           # (x0, y0, x1, y1) na imagem analisada
    glifos: int
    imagem: object         # máscara dos glifos (tinta preta sobre branco) pronta para o Tesseract


def palavras_tsv(tsv):
    """(chave da linha, palavra, confiança, centro vertical) de cada palavra (nível 5) do TSV."""
    for registro in tsv.splitlines()[1:]:
        campos = registro.split("\t")
        if len(campos) != 12 or campos[0] != "5":
            continue
        try:
            confianca = float(campos[10])
            centro = int(campos[7]) + int(campos[9]) / 2
        except ValueError:
            continue
        palavra = campos[11].strip()
        if palavra:
            yield tuple(campos[1:5]), palavra, confianca, centro


def filtrar_tsv(tsv, limiar):
    """Reconstrói linhas com as palavras de confiança ≥ limiar (nível 5 do TSV do Tesseract)."""
    linhas = {}
    for chave, palavra, confianca, _ in palavras_tsv(tsv):
        if confianca >= limiar:
            linhas.setdefault(chave, []).append(palavra)
    return "\n".join(" ".join(palavras) for palavras in linhas.values())


def linha_plausivel(palavras, limiar):
    """Texto de uma linha candidata, ou "" se ela não sustenta texto real.

    Recortes de textura (folhas, piso, grade) produzem símbolos e sílabas de 1–2 caracteres
    com confiança alta ("|", "=", "Ao", "xd"). Uma linha só é aceita se tiver ao menos uma
    palavra com 3+ caracteres alfanuméricos acima do limiar; dentro dela, ficam as palavras
    acima do limiar que são majoritariamente alfanuméricas.
    """
    aceitas = []
    for palavra, confianca in palavras:
        letras = len(ALFANUMERICO.findall(palavra))
        if confianca >= limiar and letras >= 1 and letras >= 0.6 * len(palavra):
            aceitas.append(palavra)
    if not any(len(ALFANUMERICO.findall(p)) >= 3 for p in aceitas):
        return ""
    return " ".join(aceitas)


def localizar_linhas(imagem, lado=LADO_LOCALIZACAO, maximo=MAXIMO_LINHAS):
    """Caixas (x0, y0, x1, y1) de prováveis linhas de texto, maiores primeiro.

    Gradiente morfológico realça bordas de caracteres; o fechamento horizontal une letras
    vizinhas numa linha; contornos com proporção e densidade de texto viram candidatas.
    """
    import cv2
    import numpy as np

    cinza = np.asarray(imagem.convert("L"))
    escala = min(1.0, lado / max(cinza.shape))
    if escala < 1:
        cinza = cv2.resize(cinza, None, fx=escala, fy=escala, interpolation=cv2.INTER_AREA)
    altura, largura = cinza.shape
    gradiente = cv2.morphologyEx(cinza, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    _, binaria = cv2.threshold(gradiente, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    unida = cv2.morphologyEx(binaria, cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, largura // 80), 1)))
    # RETR_LIST (não EXTERNAL): a borda de uma etiqueta/placa não pode esconder o texto dentro dela.
    contornos, _ = cv2.findContours(unida, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    integral = cv2.integral(binaria // 255)     # densidade de bordas de qualquer caixa em O(1)
    caixas = []
    for contorno in contornos:
        x, y, w, h = cv2.boundingRect(contorno)
        if h < 8 or h > 0.2 * altura or w < 1.5 * h or w > 0.9 * largura:
            continue
        bordas = integral[y + h, x + w] - integral[y, x + w] - integral[y + h, x] + integral[y, x]
        if 0.25 <= bordas / (w * h) <= 0.9:
            caixas.append((w * h, (x / escala, y / escala, (x + w) / escala, (y + h) / escala)))
    caixas.sort(key=lambda item: (-item[0], item[1]))
    unicas = []
    for _, caixa in caixas:                 # contornos interno/externo da mesma linha: uma leitura só
        if not any(all(abs(a - b) <= 4 / escala for a, b in zip(caixa, outra)) for outra in unicas):
            unicas.append(caixa)
    return unicas[:maximo]


def vizinhos(a, b):
    """Glifos alinhados (sobreposição vertical ≥ 50 %), de altura semelhante e próximos na horizontal."""
    menor, maior = min(a["h"], b["h"]), max(a["h"], b["h"])
    sobreposicao = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    distancia = max(a["x"], b["x"]) - min(a["x"] + a["w"], b["x"] + b["w"])
    return sobreposicao >= 0.5 * menor and maior <= 2 * menor and distancia <= 1.2 * maior


def localizar_glifos(imagem, lado=LADO_GLIFOS, maximo=MAXIMO_CANDIDATOS_GLIFOS):
    """Candidatas de palavras grandes e caracteres isolados, a partir de componentes de tinta.

    Máximo RGB como luminância: tinta escura continua escura, pauta azul e fundo colorido ficam
    claros. Limiar adaptativo → componentes conexos; um glifo precisa de geometria de letra, não
    encostar na borda, contrastar com o fundo ao redor e ter fundo uniforme. Glifos vizinhos
    formam uma palavra. Um glifo sozinho só é candidato se for grande, com fundo bem uniforme e
    sem nenhuma forma de letra vizinha (senão seria a única letra legível de uma palavra maior).
    """
    import cv2
    import numpy as np
    from PIL import ImageOps

    rgb = np.asarray(imagem.convert("RGB"))
    escala = min(1.0, lado / max(rgb.shape[:2]))
    if escala < 1:
        rgb = cv2.resize(rgb, None, fx=escala, fy=escala, interpolation=cv2.INTER_AREA)
    cinza = np.ascontiguousarray(rgb.max(axis=2))
    altura, largura = cinza.shape
    lado_maior = max(altura, largura)
    bloco = max(31, (min(altura, largura) // 6) | 1)
    tinta = cv2.adaptiveThreshold(cinza, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, bloco, 15)
    quantidade, rotulos, estatisticas, _ = cv2.connectedComponentsWithStats(tinta, connectivity=8)
    formas, glifos = [], []
    for indice in range(1, quantidade):
        x, y, w, h, area = (int(valor) for valor in estatisticas[indice])
        if (h < max(ALTURA_MINIMA_GLIFO_PX, 0.025 * lado_maior) or h > 0.5 * altura or w > 0.5 * largura
                or not 0.12 <= w / h <= 1.8 or not 0.08 <= area / (w * h) <= 0.7):
            continue
        if x == 0 or y == 0 or x + w >= largura or y + h >= altura:
            continue                     # cortada pela borda: nem lida, nem vizinha de um glifo
        forma = {"indice": indice, "x": x, "y": y, "w": w, "h": h}
        formas.append(forma)
        margem = max(2, h // 6)
        y0, y1 = max(0, y - margem), min(altura, y + h + margem)
        x0, x1 = max(0, x - margem), min(largura, x + w + margem)
        janela = cinza[y0:y1, x0:x1]
        proprio = rotulos[y0:y1, x0:x1] == indice
        fundo = janela[~proprio & (tinta[y0:y1, x0:x1] == 0)]
        if fundo.size < 20:
            continue
        forma["contraste"] = float(np.median(fundo)) - float(np.median(janela[proprio]))
        forma["ruido"] = float(np.std(fundo))
        if forma["contraste"] >= CONTRASTE_MINIMO_GLIFO and forma["ruido"] <= RUIDO_MAXIMO_GLIFO:
            glifos.append(forma)
    grupos = []
    for glifo in sorted(glifos, key=lambda g: g["x"]):
        grupo = next((g for g in grupos if vizinhos(g[-1], glifo)), None)
        if grupo is None:
            grupos.append([glifo])
        else:
            grupo.append(glifo)
    candidatas = []
    for grupo in grupos:
        if len(grupo) == 1:
            glifo = grupo[0]
            if (glifo["h"] < ALTURA_MINIMA_CARACTERE * lado_maior or glifo["ruido"] > RUIDO_MAXIMO_CARACTERE
                    or any(forma is not glifo and vizinhos(forma, glifo) for forma in formas)):
                continue
        x0, y0 = min(g["x"] for g in grupo), min(g["y"] for g in grupo)
        x1, y1 = max(g["x"] + g["w"] for g in grupo), max(g["y"] + g["h"] for g in grupo)
        margem = max(2, int(0.2 * (y1 - y0)))
        recorte = np.isin(rotulos[max(0, y0 - margem):y1 + margem, max(0, x0 - margem):x1 + margem],
                          [g["indice"] for g in grupo])
        mascara = Image.fromarray(np.where(recorte, 0, 255).astype(np.uint8))
        fator = min(ALTURA_GLIFO_OCR / (y1 - y0), LARGURA_MAXIMA_LINHA / mascara.width)
        mascara = mascara.resize((max(1, round(mascara.width * fator)), max(1, round(mascara.height * fator))),
                                 Image.LANCZOS)
        caixa = (x0 / escala, y0 / escala, x1 / escala, y1 / escala)
        candidatas.append(((x1 - x0) * (y1 - y0), CandidataGlifos(caixa, len(grupo), ImageOps.expand(mascara, 16, fill=255))))
    candidatas.sort(key=lambda item: (-item[0], item[1].caixa))
    return [candidata for _, candidata in candidatas[:maximo]]


def recorte_linha(imagem, caixa, altura_alvo=ALTURA_LINHA_OCR):
    """Recorte com margem, redimensionado para a altura de linha que o Tesseract lê melhor."""
    x0, y0, x1, y1 = caixa
    margem = 0.25 * (y1 - y0)
    recorte = imagem.crop((int(max(0, x0 - margem)), int(max(0, y0 - margem)),
                           int(min(imagem.width, x1 + margem + 0.999)), int(min(imagem.height, y1 + margem + 0.999))))
    fator = min(6.0, max(0.25, altura_alvo / max(1.0, y1 - y0)))
    if recorte.width * fator > LARGURA_MAXIMA_LINHA:
        fator = LARGURA_MAXIMA_LINHA / recorte.width
    if abs(fator - 1) > 0.05:
        recorte = recorte.resize((max(1, round(recorte.width * fator)), max(1, round(recorte.height * fator))),
                                 Image.LANCZOS)
    return recorte


def montar_linhas(recortes, espaco=ESPACO_MONTAGEM):
    """Empilha os recortes sobre fundo branco; devolve a montagem e a faixa vertical de cada um."""
    largura = max(r.width for r in recortes) + 2 * espaco
    altura = sum(r.height for r in recortes) + espaco * (len(recortes) + 1)
    montagem = Image.new("RGB", (largura, altura), "white")
    faixas, topo = [], espaco
    for recorte in recortes:
        montagem.paste(recorte.convert("RGB"), (espaco, topo))
        faixas.append((topo - espaco / 2, topo + recorte.height + espaco / 2))
        topo += recorte.height + espaco
    return montagem, faixas


def palavras_por_faixa(tsv, faixas):
    """Agrupa (palavra, confiança) do TSV da montagem pela linha candidata de origem."""
    grupos = [[] for _ in faixas]
    for _, palavra, confianca, centro in palavras_tsv(tsv):
        for indice, (inicio, fim) in enumerate(faixas):
            if inicio <= centro < fim:
                grupos[indice].append((palavra, confianca))
                break
    return grupos


def contido(trecho, texto):
    """Trecho já presente no texto. Trecho curto (1–2 caracteres) só conta como palavra inteira:
    o "A" isolado não está "contido" em "CASA"."""
    chave = lambda valor: "".join(ALFANUMERICO.findall(valor)).casefold()
    if len(chave(trecho)) < 3:
        return chave(trecho) in {chave(palavra) for palavra in texto.split()}
    return chave(trecho) in chave(texto)


def normalizar_texto(bruto):
    # Remove caracteres de controle (exceto quebra de linha) e espaços repetidos; nada é inventado.
    texto = re.sub(r"[^\S\n]+", " ", re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", bruto))
    texto = "\n".join(linha.strip() for linha in texto.splitlines() if linha.strip())
    return texto[:LIMITE_CARACTERES]


class ReconhecedorTesseract:
    def __init__(self, idiomas, tempo_limite, executor=subprocess.run, limiar_confianca=60,
                 localizador=localizar_linhas, localizador_glifos=localizar_glifos, recuperar_glifos=False):
        self.idiomas = idiomas
        self.tempo_limite = tempo_limite
        self.limiar_confianca = limiar_confianca
        self.executor = executor
        self.localizador = localizador
        self.localizador_glifos = localizador_glifos
        self.recuperar_glifos = recuperar_glifos
        self.versao = None
        # Uma thread por processo Tesseract: tempo previsível com o limite de CPU do contêiner.
        self.ambiente = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OMP_THREAD_LIMIT": "1", "LC_ALL": "C.UTF-8"}

    def verificar(self):
        """Confere binário e idiomas instalados; não presume que os pacotes existam."""
        try:
            versao = self.executor(["tesseract", "--version"], capture_output=True, timeout=10, env=self.ambiente)
            idiomas = self.executor(["tesseract", "--list-langs"], capture_output=True, timeout=10, env=self.ambiente)
        except (OSError, subprocess.TimeoutExpired):
            raise FalhaPermanente("tesseract_ausente") from None
        if versao.returncode != 0 or idiomas.returncode != 0:
            raise FalhaPermanente("tesseract_ausente")
        primeira = (versao.stdout or versao.stderr).decode("utf-8", "replace").splitlines()
        self.versao = (primeira[0].strip() if primeira else "tesseract")[:64]
        instalados = set(idiomas.stdout.decode("utf-8", "replace").split())
        if set(self.idiomas.split("+")) - instalados:
            raise FalhaPermanente("idioma_ocr_ausente")
        return self

    def executar(self, imagem, psm):
        """TSV bruto do Tesseract, ou None em falha/tempo esgotado/saída excessiva."""
        fluxo = BytesIO()
        imagem.convert("RGB").save(fluxo, format="PNG")
        try:
            processo = self.executor(["tesseract", "stdin", "stdout", "-l", self.idiomas, "--psm", str(psm), "tsv"],
                                     input=fluxo.getvalue(), capture_output=True, timeout=self.tempo_limite,
                                     env=self.ambiente)
        except (subprocess.TimeoutExpired, OSError):
            return None                           # o processo filho é encerrado pelo subprocess.run
        if processo.returncode != 0 or len(processo.stdout) > LIMITE_BYTES_SAIDA:
            return None
        return processo.stdout.decode("utf-8", "replace")

    def reconhecer(self, imagem):
        """`imagem` PIL; devolve texto_encontrado, sem_texto ou erro (nunca levanta por OCR)."""
        if imagem.width < 1 or imagem.height < 1:
            return ResultadoOcr("erro", None)
        # Amplia etiquetas pequenas respeitando o teto inclusive em recortes estreitos.
        ampliacao = 2 if min(imagem.size) < 200 else 1
        escala = min(ampliacao, LADO_MAXIMO_OCR / max(imagem.size))
        if escala != 1:
            imagem = imagem.resize((max(1, round(imagem.width * escala)), max(1, round(imagem.height * escala))),
                                   Image.LANCZOS)
        tsv = self.executar(imagem, 3)
        if tsv is None:
            return ResultadoOcr("erro", None)
        texto = normalizar_texto(filtrar_tsv(tsv, self.limiar_confianca))
        return ResultadoOcr("texto_encontrado", texto) if texto else ResultadoOcr("sem_texto", None)

    def palavras(self, imagem, psm):
        """(palavra, confiança) do TSV, ou None em falha do Tesseract."""
        tsv = self.executar(imagem, psm)
        return None if tsv is None else [(palavra, confianca) for _, palavra, confianca, _ in palavras_tsv(tsv)]

    def reconhecer_caractere(self, imagem):
        """Um caractere (maiúscula ou dígito) lido igual por `--psm 10` e `--psm 8`, ambos com
        confiança ≥ CONFIANCA_MINIMA_CARACTERE; "" sem leitura segura; None em falha."""
        leituras = []
        for psm in (10, 8):
            palavras = self.palavras(imagem, psm)
            if palavras is None:
                return None
            if len(palavras) != 1:
                return ""
            palavra, confianca = palavras[0]
            caractere = "".join(ALFANUMERICO.findall(palavra))
            if confianca < max(CONFIANCA_MINIMA_CARACTERE, self.limiar_confianca) or not CARACTERE_ACEITO.fullmatch(caractere):
                return ""                         # sem segunda chamada: não há o que confirmar
            leituras.append(caractere)
        return leituras[0] if leituras[0] == leituras[1] else ""

    def reconhecer_candidata(self, candidata):
        """Texto aceito de uma candidata de glifos ("" se nenhum), ou None em falha."""
        if candidata.glifos == 1:
            return self.reconhecer_caractere(candidata.imagem)
        palavras = self.palavras(candidata.imagem, 7)
        return None if palavras is None else linha_plausivel(palavras, self.limiar_confianca)

    def recuperar_caractere(self, imagem):
        """Segunda tentativa apenas quando o OCR de cena não encontrou texto.

        Margens permitem localizar glifos grandes; normalização compensa sombras.
        Preserva os limiares e a concordância PSM 10/8. Caixas retornam ao
        espaço original; os pixels da fotografia armazenada não são alterados.
        """
        import cv2
        import numpy as np
        from PIL import ImageOps

        reduzida = imagem.copy()
        reduzida.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        sx, sy = imagem.width / reduzida.width, imagem.height / reduzida.height
        mx, my = round(reduzida.width * .2), round(reduzida.height * .2)
        margem = ImageOps.expand(reduzida, (mx, my, mx, my), fill=(235, 235, 235))

        def normalizada():
            cinza = np.asarray(reduzida.convert("RGB")).max(axis=2).astype("uint8")
            fundo = cv2.GaussianBlur(cinza, (0, 0), max(12, min(cinza.shape) / 18))
            return Image.fromarray(cv2.divide(cinza, np.maximum(fundo, 1), scale=235)).convert("RGB")

        for tentativa in range(2):
            variante, dx, dy = (margem, mx, my) if tentativa == 0 else (normalizada(), 0, 0)
            for candidata in self.localizador_glifos(variante):
                if candidata.glifos != 1:
                    continue
                x0, y0, x1, y1 = candidata.caixa
                if not (0 <= x0 - dx < x1 - dx <= reduzida.width
                        and 0 <= y0 - dy < y1 - dy <= reduzida.height):
                    continue
                texto = self.reconhecer_caractere(candidata.imagem)
                if texto is None:
                    return ResultadoOcr("erro", None)
                if texto:
                    caixa = tuple(round(v, 1) for v in ((x0-dx)*sx, (y0-dy)*sy, (x1-dx)*sx, (y1-dy)*sy))
                    return ResultadoOcr("texto_encontrado", texto, ((caixa, texto),))
        return ResultadoOcr("sem_texto", None)

    def reconhecer_cena(self, imagem):
        """OCR da imagem inteira + linhas candidatas + glifos grandes.

        Chamadas ao Tesseract: 1 (imagem inteira) + 1 (montagem das linhas, se houver) + até
        2 por candidata de glifos (no máximo MAXIMO_CANDIDATOS_GLIFOS). Texto já presente não se
        repete. Falha em qualquer chamada é `erro` (o worker tenta de novo), nunca texto parcial.
        """
        base = self.reconhecer(imagem)
        if base.estado == "erro":
            return base
        partes = [base.texto] if base.texto else []
        trechos = []

        def acrescentar(caixa, texto):
            if texto:
                trechos.append((tuple(round(valor, 1) for valor in caixa), texto))
                if not contido(texto, "\n".join(partes)):
                    partes.append(texto)

        caixas = self.localizador(imagem)
        if caixas:
            montagem, faixas = montar_linhas([recorte_linha(imagem, caixa) for caixa in caixas])
            tsv = self.executar(montagem, 11)
            if tsv is None:
                return ResultadoOcr("erro", None)
            for caixa, palavras in zip(caixas, palavras_por_faixa(tsv, faixas)):
                acrescentar(caixa, linha_plausivel(palavras, self.limiar_confianca))
        for candidata in self.localizador_glifos(imagem):
            texto = self.reconhecer_candidata(candidata)
            if texto is None:
                return ResultadoOcr("erro", None)
            acrescentar(candidata.caixa, texto)
        texto = normalizar_texto("\n".join(partes))
        if not texto:
            if self.recuperar_glifos:
                return self.recuperar_caractere(imagem)
            return ResultadoOcr("sem_texto", None)
        return ResultadoOcr("texto_encontrado", texto, tuple(trechos))
