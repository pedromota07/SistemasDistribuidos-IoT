"""Imagens sintéticas para testes; nenhuma fotografia real ou dado pessoal."""
from io import BytesIO
import random
import struct
import zlib

from PIL import Image


def gerar_imagem(formato="JPEG", tamanho=(64, 48), exif=None, ruido=False):
    imagem = Image.new("RGB", tamanho, (35, 145, 60))
    if ruido:
        gerador = random.Random(7)
        imagem.putdata([(gerador.randrange(256), gerador.randrange(256), gerador.randrange(256))
                        for _ in range(tamanho[0] * tamanho[1])])
    parametros = {}
    if exif is not None:
        dados = Image.Exif()
        dados[0x8769] = exif
        parametros["exif"] = dados
    fluxo = BytesIO()
    imagem.save(fluxo, format=formato, **parametros)
    return fluxo.getvalue()


def png_com_dimensoes_declaradas(largura, altura):
    """PNG pequeno cujo IHDR declara outras dimensões (simula bomba de descompressão)."""
    conteudo = bytearray(gerar_imagem("PNG", (8, 8)))
    conteudo[16:24] = struct.pack(">II", largura, altura)
    conteudo[29:33] = struct.pack(">I", zlib.crc32(bytes(conteudo[12:29])) & 0xFFFFFFFF)
    return bytes(conteudo)
