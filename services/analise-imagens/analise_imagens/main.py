"""Ponto de entrada do worker.

  python -B -m analise_imagens.main                 laço contínuo (serviço do Compose)
  python -B -m analise_imagens.main --uma-vez       esvazia a fila disponível e termina
  python -B -m analise_imagens.main --verificar     confere modelo, idiomas OCR e segredos (sem banco)
  python -B -m analise_imagens.main --prova-real ARQUIVO...   inferência real em arquivos locais (sem banco)
  python -B -m analise_imagens.main --enfileirar-foto UUID    cria tarefa só para a foto selecionada
"""
import argparse
import hashlib
import json
import logging
from pathlib import Path
import signal
import sys
from uuid import UUID

from analise_imagens.configuracao import (
    ConfiguracaoInvalida, ConfiguracaoWorker, conferir_segredos, credencial_leitura, senha_banco, ocr_glifos_ampliado,
)
from analise_imagens.deteccao_objetos import DetectorYolo
from analise_imagens.falhas import FalhaAnalise
from analise_imagens.processador_imagens import ProcessadorImagens
from analise_imagens.reconhecimento_texto import ReconhecedorTesseract


def preparar_processador(configuracao):
    reconhecedor = ReconhecedorTesseract(configuracao.idiomas_ocr, configuracao.tempo_limite_ocr,
                                         limiar_confianca=configuracao.limiar_confianca_ocr,
                                         recuperar_glifos=ocr_glifos_ampliado(configuracao.versao_pipeline)).verificar()
    detector = DetectorYolo(configuracao).carregar()
    return ProcessadorImagens(detector, reconhecedor, configuracao.maximo_regioes_ocr,
                              ocr_sem_deteccao=configuracao.ocr_sem_deteccao), reconhecedor


def prova_real(configuracao, arquivos):
    processador, reconhecedor = preparar_processador(configuracao)
    saida = {"modelo": configuracao.nome_modelo, "modelo_sha256": configuracao.sha256_modelo,
             "versao_tesseract": reconhecedor.versao, "idiomas_ocr": configuracao.idiomas_ocr,
             "limiar_confianca": configuracao.limiar_confianca,
             "limiar_confianca_ocr": configuracao.limiar_confianca_ocr, "classes_interesse": list(configuracao.classes_interesse),
             "versao_pipeline": configuracao.versao_pipeline, "ocr_sem_deteccao": configuracao.ocr_sem_deteccao,
             "imagens": []}
    for caminho in arquivos:
        conteudo = Path(caminho).read_bytes()
        try:
            resultado = processador.processar(conteudo)
            saida["imagens"].append({
                "arquivo": Path(caminho).name, "sha256": hashlib.sha256(conteudo).hexdigest(),
                "largura": resultado.largura, "altura": resultado.altura, "duracao_ms": resultado.duracao_ms,
                "deteccoes": [vars(d) for d in resultado.deteccoes], "estado_ocr": resultado.estado_ocr,
                "texto_ocr": resultado.ocr_imagem.texto if resultado.ocr_imagem else None,
                "ocr_regioes": [vars(r) if r else None for r in resultado.ocr_regioes]})
        except FalhaAnalise as falha:
            saida["imagens"].append({"arquivo": Path(caminho).name, "falha": falha.codigo})
    # Texto apenas de amostras de teste controladas; o worker de produção nunca registra OCR em log.
    print(json.dumps(saida, ensure_ascii=False))


def ocr_direto(configuracao, arquivos):
    """Prova isolada do OCR (sem YOLO): mesmo reconhecimento de cena, orientado pelo EXIF, do worker."""
    from PIL import Image, ImageOps
    reconhecedor = ReconhecedorTesseract(configuracao.idiomas_ocr, configuracao.tempo_limite_ocr,
                                         limiar_confianca=configuracao.limiar_confianca_ocr,
                                         recuperar_glifos=ocr_glifos_ampliado(configuracao.versao_pipeline)).verificar()
    saida = {"versao_tesseract": reconhecedor.versao, "idiomas_ocr": configuracao.idiomas_ocr, "imagens": []}
    for caminho in arquivos:
        with Image.open(caminho) as imagem:
            resultado = reconhecedor.reconhecer_cena(ImageOps.exif_transpose(imagem).convert("RGB"))
        saida["imagens"].append({"arquivo": Path(caminho).name, "estado": resultado.estado, "texto": resultado.texto})
    print(json.dumps(saida, ensure_ascii=False))


def preparar_repositorio(configuracao):
    from analise_imagens.repositorio_analises import RepositorioAnalises, conectar

    senha = senha_banco()
    return RepositorioAnalises(lambda: conectar(configuracao, senha), configuracao)


def enfileirar_foto(configuracao, foto_id):
    import psycopg

    try:
        criadas = preparar_repositorio(configuracao).reconciliar_tarefas(foto_id)
    except psycopg.Error:
        raise SystemExit("Enfileiramento indisponível. Confira o banco e as migrações.") from None
    print(json.dumps({"foto_id": str(foto_id), "versao_pipeline": configuracao.versao_pipeline,
                      "tarefas_criadas": criadas}))


def executar_worker(configuracao, uma_vez):
    from analise_imagens.leitor_fotografias import LeitorFotografias, criar_cliente_leitura
    from analise_imagens.tarefas_analise import WorkerAnalise

    repositorio = preparar_repositorio(configuracao)
    processador, reconhecedor = preparar_processador(configuracao)
    chave, segredo = credencial_leitura()
    leitor = LeitorFotografias(criar_cliente_leitura(configuracao.endpoint_s3, chave, segredo), configuracao.bucket)
    worker = WorkerAnalise(repositorio, leitor, processador, configuracao, reconhecedor.versao)

    def encerrar(_sinal, _quadro):
        worker.parar = True   # termina a tarefa atual e sai; reserva não concluída expira sozinha
    signal.signal(signal.SIGTERM, encerrar)
    signal.signal(signal.SIGINT, encerrar)
    logging.getLogger("analise_imagens").info("worker iniciado dono=%s versao=%s", configuracao.dono, configuracao.versao_pipeline)
    worker.reconciliar_se_necessario(forcar=True)
    processadas = worker.executar(uma_vez=uma_vez)
    print(json.dumps({"processadas": processadas, "versao_pipeline": configuracao.versao_pipeline}))


def main(argumentos=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    analisador = argparse.ArgumentParser(description=__doc__)
    grupo = analisador.add_mutually_exclusive_group()
    grupo.add_argument("--uma-vez", action="store_true")
    grupo.add_argument("--verificar", action="store_true")
    grupo.add_argument("--prova-real", nargs="+", metavar="ARQUIVO")
    grupo.add_argument("--ocr-direto", nargs="+", metavar="ARQUIVO")
    grupo.add_argument("--enfileirar-foto", type=UUID, metavar="UUID")
    opcoes = analisador.parse_args(argumentos)
    try:
        conferir_segredos()
        configuracao = ConfiguracaoWorker.ambiente()
        if opcoes.verificar:
            _, reconhecedor = preparar_processador(configuracao)
            print(json.dumps({"modelo": configuracao.nome_modelo, "modelo_sha256_confere": True,
                              "versao_tesseract": reconhecedor.versao, "idiomas_ocr": configuracao.idiomas_ocr,
                              "segredos_proibidos_ausentes": True}))
        elif opcoes.prova_real:
            prova_real(configuracao, opcoes.prova_real)
        elif opcoes.ocr_direto:
            ocr_direto(configuracao, opcoes.ocr_direto)
        elif opcoes.enfileirar_foto:
            enfileirar_foto(configuracao, opcoes.enfileirar_foto)
        else:
            executar_worker(configuracao, opcoes.uma_vez)
    except ConfiguracaoInvalida as erro:
        raise SystemExit("Configuração recusada: " + str(erro)) from None
    except FalhaAnalise as falha:
        raise SystemExit("Ambiente de análise indisponível: " + falha.codigo) from None
    return 0


if __name__ == "__main__":
    sys.exit(main())
