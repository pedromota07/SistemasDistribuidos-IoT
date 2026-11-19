"""Validação da imagem, detecção e OCR condicionado à detecção relevante."""
from dataclasses import dataclass, field
from io import BytesIO
import time

from PIL import Image, UnidentifiedImageError

from analise_imagens.falhas import FalhaPermanente

# Mesmos limites da API de upload (services/auth-api/auth_service/fotografias.py).
LIMITE_BYTES = 8 * 1024 * 1024
LIMITE_PIXELS = 40_000_000
LIMITE_LADO = 12_000
LIMITE_PROPORCAO = 10
FORMATOS = {"JPEG", "MPO", "PNG"}
MARGEM_REGIAO = 0.10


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


def recortar(imagem, deteccao):
    margem_x = (deteccao.x_max - deteccao.x_min) * MARGEM_REGIAO
    margem_y = (deteccao.y_max - deteccao.y_min) * MARGEM_REGIAO
    return imagem.crop((int(max(0, deteccao.x_min - margem_x)), int(max(0, deteccao.y_min - margem_y)),
                        int(min(imagem.width, deteccao.x_max + margem_x + 0.999)),
                        int(min(imagem.height, deteccao.y_max + margem_y + 0.999))))


class ProcessadorImagens:
    def __init__(self, detector, reconhecedor, maximo_regioes_ocr=10, relogio=time.monotonic):
        self.detector = detector
        self.reconhecedor = reconhecedor
        self.maximo_regioes_ocr = maximo_regioes_ocr
        self.relogio = relogio

    def processar(self, conteudo):
        inicio = self.relogio()
        imagem = abrir_imagem(conteudo)
        deteccoes = self.detector.detectar(imagem)
        resultado = ResultadoAnalise(imagem.width, imagem.height, deteccoes)
        if deteccoes:
            # OCR só com objeto relevante: imagem inteira + cada região (até o limite configurado).
            resultado.ocr_imagem = self.reconhecedor.reconhecer(imagem)
            resultado.ocr_regioes = [self.reconhecedor.reconhecer(recortar(imagem, d)) if i < self.maximo_regioes_ocr else None
                                     for i, d in enumerate(deteccoes)]
        resultado.duracao_ms = int((self.relogio() - inicio) * 1000)
        return resultado
