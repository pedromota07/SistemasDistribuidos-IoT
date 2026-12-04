"""Compara modos de OCR no conjunto de domínio, usando o CÓDIGO DO WORKER sem alteração.

Roda num contêiner descartável da imagem atual do worker (--network none, raiz somente leitura):
nada é instalado nela e nenhum banco/bucket é acessado. Grava as leituras brutas e o tempo de
cada modo; as métricas (CER/WER) são calculadas fora, por resumir_ocr.py.

Modos:
- producao_det:    pipeline v3 atual (OCR só quando o YOLO detecta cup/vase/potted plant ≥ 0,35);
- producao_sempre: mesmo pipeline com OCR_SEM_DETECCAO=1 (OCR independente da detecção);
- psm{3,6,11,12}_{original,clahe,otsu}: uma chamada do Tesseract na imagem inteira (≤ 1600 px),
  filtro de confiança 60, com pré-processamento genérico (nenhum ajuste para vasos específicos).

  PYTHONPATH=/app python -B avaliar_ocr.py <dominio.json> <dir_imagens> <saida.json>
"""
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image

from analise_imagens.deteccao_objetos import DetectorYolo
from analise_imagens.processador_imagens import ProcessadorImagens, orientacao_exif, orientar
from analise_imagens.reconhecimento_texto import LADO_MAXIMO_OCR, ReconhecedorTesseract, filtrar_tsv, normalizar_texto

PSMS = (3, 6, 11, 12)


def preprocessar(imagem, modo):
    escala = min(1.0, LADO_MAXIMO_OCR / max(imagem.size))
    if escala < 1:
        imagem = imagem.resize((round(imagem.width * escala), round(imagem.height * escala)), Image.LANCZOS)
    if modo == "original":
        return imagem
    cinza = cv2.cvtColor(np.asarray(imagem.convert("RGB")), cv2.COLOR_RGB2GRAY)
    if modo == "clahe":
        saida = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(cinza)
    else:  # otsu
        _, saida = cv2.threshold(cv2.GaussianBlur(cinza, (3, 3), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return Image.fromarray(saida)


def texto_resultado(resultado):
    partes = []
    for ocr in [resultado.ocr_imagem, *resultado.ocr_regioes]:
        if ocr is not None and ocr.estado == "texto_encontrado" and ocr.texto:
            partes.append(ocr.texto)
    return "\n".join(partes)


def main():
    manifesto, dir_imagens, saida = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), Path(sys.argv[2]), Path(sys.argv[3])
    configuracao = SimpleNamespace(caminho_modelo=Path("/modelos/yolov8s.pt"),
                                   sha256_modelo="1f47a78bf100391c2a140b7ac73a1caae18c32779be7d310658112f7ac9aa78a",
                                   threads_inferencia=2, tamanho_inferencia=640, limiar_confianca=0.35,
                                   classes_interesse=("cup", "vase", "potted plant"))
    detector = DetectorYolo(configuracao).carregar()
    reconhecedor = ReconhecedorTesseract("por+eng", 20, limiar_confianca=60).verificar()
    processadores = {"producao_det": ProcessadorImagens(detector, reconhecedor, 10, ocr_sem_deteccao=False),
                     "producao_sempre": ProcessadorImagens(detector, reconhecedor, 10, ocr_sem_deteccao=True)}
    registros = []
    for item in manifesto["itens"]:
        conteudo = (dir_imagens / item["arquivo"]).read_bytes()
        leituras, tempos = {}, {}
        for nome, processador in processadores.items():
            inicio = time.perf_counter()
            resultado = processador.processar(conteudo)
            tempos[nome] = round((time.perf_counter() - inicio) * 1000, 1)
            leituras[nome] = texto_resultado(resultado)
            if nome == "producao_det":
                leituras["_deteccoes_producao"] = [d.classe for d in resultado.deteccoes]
        em_pe = orientar(Image.open(dir_imagens / item["arquivo"]).convert("RGB"), orientacao_exif(conteudo))
        for modo in ("original", "clahe", "otsu"):
            preparada = preprocessar(em_pe, modo)
            for psm in PSMS:
                nome = f"psm{psm}_{modo}"
                inicio = time.perf_counter()
                tsv = reconhecedor.executar(preparada, psm)
                tempos[nome] = round((time.perf_counter() - inicio) * 1000, 1)
                leituras[nome] = "" if tsv is None else normalizar_texto(filtrar_tsv(tsv, 60))
        registros.append({"id": item["id"], "leituras": leituras, "tempos_ms": tempos})
        print(item["cena"], {k: v[:30] for k, v in leituras.items() if k.startswith("producao")}, flush=True)
    saida.write_text(json.dumps({"tesseract": reconhecedor.versao, "registros": registros}, ensure_ascii=False, indent=1),
                     encoding="utf-8")


if __name__ == "__main__":
    main()
