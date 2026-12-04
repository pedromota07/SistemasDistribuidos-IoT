"""Estratégias de OCR DEPOIS de uma detecção válida (OCR estritamente condicionado ao YOLO).

Roda num contêiner descartável da imagem do worker, com o detector configurado pelas variáveis do
worker (VERSAO_PIPELINE_ANALISE etc.). Sem detecção válida, nenhuma estratégia executa o OCR e a
leitura é vazia (equivale a `nao_executado` / `sem_deteccao_relevante`). Nada de banco ou bucket.

Estratégias (todas genéricas; nenhuma conhece os vasos do acervo):
- cena_e_regioes:  pipeline atual — cena inteira (psm 3 + linhas + glifos) e cada região (psm 3)
                   com o texto localizado na cena atribuído à região;
- cena:            só a cena inteira (psm 3 + linhas + glifos);
- regioes:         só os recortes das detecções (margem 10 %, psm 3);
- regioes_locais:  recorte com margem de 25 %, ampliado até 1600 px no lado maior, e a mesma
                   localização de linhas e glifos da cena aplicada DENTRO do recorte.

  python -B avaliar_ocr_condicionado.py <dominio.json> <dir_imagens> <saida.json>
"""
import json
from pathlib import Path
import sys
import time

from PIL import Image

from analise_imagens.configuracao import ConfiguracaoWorker
from analise_imagens.deteccao_objetos import DetectorYolo
from analise_imagens.processador_imagens import ProcessadorImagens, orientacao_exif, orientar, recortar
from analise_imagens.reconhecimento_texto import LADO_MAXIMO_OCR, ReconhecedorTesseract

MARGEM_LOCAL = 0.25


def recorte_local(imagem, deteccao):
    largura, altura = deteccao.x_max - deteccao.x_min, deteccao.y_max - deteccao.y_min
    caixa = (int(max(0, deteccao.x_min - largura * MARGEM_LOCAL)), int(max(0, deteccao.y_min - altura * MARGEM_LOCAL)),
             int(min(imagem.width, deteccao.x_max + largura * MARGEM_LOCAL + 0.999)),
             int(min(imagem.height, deteccao.y_max + altura * MARGEM_LOCAL + 0.999)))
    recorte = imagem.crop(caixa)
    escala = LADO_MAXIMO_OCR / max(recorte.size)
    if escala > 1:
        recorte = recorte.resize((round(recorte.width * escala), round(recorte.height * escala)), Image.LANCZOS)
    return recorte


def textos(*resultados):
    return "\n".join(r.texto for r in resultados if r is not None and r.estado == "texto_encontrado" and r.texto)


def main():
    manifesto = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    dir_imagens, saida = Path(sys.argv[2]), Path(sys.argv[3])
    configuracao = ConfiguracaoWorker.ambiente()
    if configuracao.ocr_sem_deteccao:
        raise SystemExit("esta avaliação exige OCR_SEM_DETECCAO=0")
    detector = DetectorYolo(configuracao).carregar()
    reconhecedor = ReconhecedorTesseract(configuracao.idiomas_ocr, configuracao.tempo_limite_ocr,
                                         limiar_confianca=configuracao.limiar_confianca_ocr).verificar()
    atual = ProcessadorImagens(detector, reconhecedor, configuracao.maximo_regioes_ocr, ocr_sem_deteccao=False)
    registros = []
    for item in manifesto["itens"]:
        conteudo = (dir_imagens / item["arquivo"]).read_bytes()
        em_pe = orientar(Image.open(dir_imagens / item["arquivo"]).convert("RGB"), orientacao_exif(conteudo))
        deteccoes = detector.detectar(em_pe)[: configuracao.maximo_regioes_ocr]
        leituras, tempos = {}, {}

        def medir(nome, funcao):
            inicio = time.perf_counter()
            leituras[nome] = funcao() if deteccoes else ""          # sem detecção: OCR não executa
            tempos[nome] = round((time.perf_counter() - inicio) * 1000, 1)

        def cena_e_regioes():
            resultado = atual.processar(conteudo)
            return textos(resultado.ocr_imagem, *resultado.ocr_regioes)

        medir("cena_e_regioes", cena_e_regioes)
        medir("cena", lambda: textos(reconhecedor.reconhecer_cena(em_pe)))
        medir("regioes", lambda: textos(*(reconhecedor.reconhecer(recortar(em_pe, d)) for d in deteccoes)))
        medir("regioes_locais", lambda: textos(*(reconhecedor.reconhecer_cena(recorte_local(em_pe, d)) for d in deteccoes)))
        registros.append({"id": item["id"], "deteccoes": len(deteccoes), "leituras": leituras, "tempos_ms": tempos})
        print(item["cena"], len(deteccoes), {k: v.replace("\n", " | ")[:28] for k, v in leituras.items()}, flush=True)
    saida.write_text(json.dumps({"versao_pipeline": configuracao.versao_pipeline, "registros": registros},
                                ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
