"""Validação da imagem, detecção e OCR (orientados pelo EXIF).

O OCR da imagem inteira roda com detecção relevante e, se `ocr_sem_deteccao` (padrão da v3),
também sem ela: detectar objetos (YOLO) e localizar texto são tarefas diferentes.
"""
from dataclasses import dataclass, field, replace
from io import BytesIO
import time

from PIL import Image, UnidentifiedImageError

from analise_imagens.falhas import FalhaPermanente
from analise_imagens.reconhecimento_texto import ResultadoOcr, contido, normalizar_texto

# Mesmos limites da API de upload (services/auth-api/auth_service/fotografias.py).
LIMITE_BYTES = 8 * 1024 * 1024
LIMITE_PIXELS = 40_000_000
LIMITE_LADO = 12_000
LIMITE_PROPORCAO = 10
FORMATOS = {"JPEG", "MPO", "PNG"}
MARGEM_REGIAO = 0.10
# Tag EXIF Orientation → transformação que põe os pixels armazenados "em pé" (como são exibidos).
TRANSPOSICOES_EXIF = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
                      4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
                      6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE, 8: Image.Transpose.ROTATE_90}


@dataclass
class ResultadoAnalise:
    largura: int
    altura: int
    deteccoes: list
    ocr_imagem: object = None                    # ResultadoOcr ou None (não executado)
    ocr_regioes: list = field(default_factory=list)
    duracao_ms: int = 0

    @property
    def estado_ocr(self):
        return "nao_executado" if self.ocr_imagem is None else self.ocr_imagem.estado

    @property
    def houve_erro_ocr(self):
        return any(r is not None and r.estado == "erro" for r in [self.ocr_imagem, *self.ocr_regioes])


def abrir_imagem(conteudo):
    if not conteudo or len(conteudo) > LIMITE_BYTES:
        raise FalhaPermanente("imagem_invalida")
    try:
        with Image.open(BytesIO(conteudo)) as imagem:
            formato, (largura, altura) = imagem.format, imagem.size
        if (formato not in FORMATOS or min(largura, altura) < 1 or max(largura, altura) > LIMITE_LADO
                or largura * altura > LIMITE_PIXELS or max(largura, altura) > LIMITE_PROPORCAO * min(largura, altura)):
            raise FalhaPermanente("imagem_invalida")
        imagem = Image.open(BytesIO(conteudo))
        imagem.load()
        # Pixels como armazenados (sem aplicar rotação EXIF): coordenadas valem para o original.
        return imagem.convert("RGB")
    except FalhaPermanente:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise FalhaPermanente("imagem_invalida") from None


def orientacao_exif(conteudo):
    """Valor da tag Orientation (1 se ausente ou ilegível); nunca falha a análise por EXIF."""
    try:
        with Image.open(BytesIO(conteudo)) as imagem:
            valor = imagem.getexif().get(274, 1)
        return valor if valor in TRANSPOSICOES_EXIF else 1
    except Exception:
        return 1


def orientar(imagem, orientacao):
    """Pixels armazenados → imagem em pé (como exibida). YOLO e OCR analisam a imagem em pé."""
    transposicao = TRANSPOSICOES_EXIF.get(orientacao)
    return imagem.transpose(transposicao) if transposicao is not None else imagem


def ponto_armazenado(u, v, orientacao, largura, altura):
    """Ponto (u, v) da imagem em pé → (x, y) nos pixels armazenados (largura × altura)."""
    return {1: (u, v), 2: (largura - u, v), 3: (largura - u, altura - v), 4: (u, altura - v),
            5: (v, u), 6: (v, altura - u), 7: (largura - v, altura - u), 8: (largura - v, u)}[orientacao]


def caixa_armazenada(deteccao, orientacao, largura, altura):
    """Contrato do banco/API: caixas em pixels da imagem ARMAZENADA, qualquer que seja o EXIF."""
    if orientacao == 1:
        return deteccao
    x0, y0 = ponto_armazenado(deteccao.x_min, deteccao.y_min, orientacao, largura, altura)
    x1, y1 = ponto_armazenado(deteccao.x_max, deteccao.y_max, orientacao, largura, altura)
    return replace(deteccao, x_min=round(min(x0, x1), 1), y_min=round(min(y0, y1), 1),
                   x_max=round(max(x0, x1), 1), y_max=round(max(y0, y1), 1))


def recortar(imagem, deteccao):
    margem_x = (deteccao.x_max - deteccao.x_min) * MARGEM_REGIAO
    margem_y = (deteccao.y_max - deteccao.y_min) * MARGEM_REGIAO
    return imagem.crop((int(max(0, deteccao.x_min - margem_x)), int(max(0, deteccao.y_min - margem_y)),
                        int(min(imagem.width, deteccao.x_max + margem_x + 0.999)),
                        int(min(imagem.height, deteccao.y_max + margem_y + 0.999))))


def incorporar_trechos(ocr_regiao, trechos, deteccao):
    """Soma ao OCR do recorte o texto das candidatas cujo centro está dentro da detecção.

    O recorte do YOLO enquadra o objeto, não o texto: com `--psm 3` ele devolve zero palavras
    mesmo quando a palavra está na face do vaso (caso CASA). Nada é lido de novo aqui.
    """
    if ocr_regiao is None or ocr_regiao.estado == "erro":
        return ocr_regiao
    partes = [ocr_regiao.texto] if ocr_regiao.texto else []
    for (x0, y0, x1, y1), texto in trechos:
        centro_x, centro_y = (x0 + x1) / 2, (y0 + y1) / 2
        if (deteccao.x_min <= centro_x <= deteccao.x_max and deteccao.y_min <= centro_y <= deteccao.y_max
                and not contido(texto, "\n".join(partes))):
            partes.append(texto)
    if not partes or partes == [ocr_regiao.texto]:
        return ocr_regiao
    return ResultadoOcr("texto_encontrado", normalizar_texto("\n".join(partes)))


class ProcessadorImagens:
    def __init__(self, detector, reconhecedor, maximo_regioes_ocr=10, relogio=time.monotonic, ocr_sem_deteccao=False):
        self.detector = detector
        self.reconhecedor = reconhecedor
        self.maximo_regioes_ocr = maximo_regioes_ocr
        self.relogio = relogio
        self.ocr_sem_deteccao = ocr_sem_deteccao

    def processar(self, conteudo):
        inicio = self.relogio()
        imagem = abrir_imagem(conteudo)
        # Celulares gravam deitado + EXIF Orientation: deitada, a cena perde detecções e o texto
        # vira lixo. Analisa-se em pé; as caixas voltam ao espaço armazenado para persistir.
        orientacao = orientacao_exif(conteudo)
        em_pe = orientar(imagem, orientacao)
        deteccoes_em_pe = self.detector.detectar(em_pe)
        deteccoes = [caixa_armazenada(d, orientacao, imagem.width, imagem.height) for d in deteccoes_em_pe]
        resultado = ResultadoAnalise(imagem.width, imagem.height, deteccoes)
        if deteccoes or self.ocr_sem_deteccao:
            # Imagem inteira (com linhas candidatas e glifos grandes); sem detecção, só se configurado.
            resultado.ocr_imagem = self.reconhecedor.reconhecer_cena(em_pe)
        if deteccoes:
            # Cada região (até o limite configurado): OCR do recorte + texto localizado dentro dela.
            trechos = resultado.ocr_imagem.trechos if resultado.ocr_imagem.estado != "erro" else ()
            resultado.ocr_regioes = [
                incorporar_trechos(self.reconhecedor.reconhecer(recortar(em_pe, d)), trechos, d)
                if i < self.maximo_regioes_ocr else None for i, d in enumerate(deteccoes_em_pe)]
        resultado.duracao_ms = int((self.relogio() - inicio) * 1000)
        return resultado
