"""Ciclo do worker com repositório, leitor e processador SIMULADOS (lease real é testado na integração)."""
from dataclasses import replace
import hashlib
import json
import unittest
from unittest.mock import patch
import uuid

from analise_imagens.configuracao import ConfiguracaoWorker
from analise_imagens.deteccao_objetos import Deteccao
from analise_imagens.falhas import FalhaPermanente, FalhaTransitoria
from analise_imagens.main import main
from analise_imagens.processador_imagens import ResultadoAnalise
from analise_imagens.reconhecimento_texto import ResultadoOcr
from analise_imagens.repositorio_analises import espera_retentativa
from analise_imagens.tarefas_analise import WorkerAnalise


class RepositorioFalso:
    def __init__(self, tarefas):
        self.tarefas = list(tarefas)
        self.concluidas, self.falhas = [], []
        self.reserva_perdida = False
        self.reconciliacoes = 0

    def encerrar_reservas_esgotadas(self):
        return 0

    def reclamar_tarefa(self):
        if not self.tarefas:
            return None
        tarefa = self.tarefas.pop(0)
        return tarefa, {"foto_id": tarefa["foto_id"], "chave_objeto": "originais/u/f.jpg", "tamanho_bytes": 3,
                        "sha256": hashlib.sha256(b"abc").hexdigest(), "estado_armazenamento": tarefa.get("armazenamento", "armazenado")}

    def concluir(self, tarefa, resultado, deteccoes, estado_final="concluido", erro_codigo=None, versao_tesseract=None):
        if self.reserva_perdida:
            return False
        self.concluidas.append((tarefa["tarefa_id"], estado_final, erro_codigo, len(deteccoes)))
        return True

    def registrar_falha(self, tarefa, codigo, permanente):
        esgotada = permanente or tarefa["tentativas"] >= tarefa["maximo_tentativas"]
        self.falhas.append((tarefa["tarefa_id"], codigo, permanente))
        return "erro" if esgotada else "pendente"

    def reconciliar_tarefas(self):
        self.reconciliacoes += 1
        return 0


class LeitorFalso:
    def __init__(self, falha=None):
        self.falha = falha

    def ler(self, fotografia):
        if self.falha:
            raise self.falha
        return b"abc"


class ProcessadorFalso:
    def __init__(self, resultado=None, falha=None):
        self.resultado, self.falha = resultado, falha

    def processar(self, conteudo):
        if self.falha:
            raise self.falha
        return self.resultado


def tarefa(tentativas=1, maximo=3, **extras):
    return {"tarefa_id": str(uuid.uuid4()), "foto_id": str(uuid.uuid4()), "versao_pipeline": "v1",
            "tentativas": tentativas, "maximo_tentativas": maximo, **extras}


class TestWorker(unittest.TestCase):
    def setUp(self):
        self.configuracao = replace(ConfiguracaoWorker.ambiente(), intervalo_reconciliacao=60)

    def worker(self, repositorio, leitor=None, processador=None):
        return WorkerAnalise(repositorio, leitor or LeitorFalso(), processador or ProcessadorFalso(
            ResultadoAnalise(10, 10, [])), self.configuracao, "tesseract 5")

    def test_zero_deteccoes_conclui(self):
        repositorio = RepositorioFalso([tarefa()])
        self.assertEqual(self.worker(repositorio).processar_proxima(), "concluido")
        self.assertEqual(repositorio.concluidas[0][1:], ("concluido", None, 0))

    def test_sem_tarefa_devolve_none(self):
        self.assertIsNone(self.worker(RepositorioFalso([])).processar_proxima())

    def test_falha_transitoria_volta_para_fila_e_permanente_encerra(self):
        repositorio = RepositorioFalso([tarefa()])
        estado = self.worker(repositorio, LeitorFalso(FalhaTransitoria("armazenamento_indisponivel"))).processar_proxima()
        self.assertEqual((estado, repositorio.falhas[-1][1:]), ("pendente", ("armazenamento_indisponivel", False)))
        repositorio = RepositorioFalso([tarefa()])
        estado = self.worker(repositorio, LeitorFalso(FalhaPermanente("objeto_divergente"))).processar_proxima()
        self.assertEqual((estado, repositorio.falhas[-1][1:]), ("erro", ("objeto_divergente", True)))
        self.assertEqual(repositorio.concluidas, [])

    def test_tentativas_finitas(self):
        repositorio = RepositorioFalso([tarefa(tentativas=3, maximo=3)])
        estado = self.worker(repositorio, processador=ProcessadorFalso(falha=FalhaTransitoria("falha_inferencia"))).processar_proxima()
        self.assertEqual(estado, "erro")

    def test_erro_de_ocr_tenta_de_novo_e_na_ultima_grava_resultado_parcial(self):
        resultado = ResultadoAnalise(10, 10, [Deteccao("cup", 0.9, 0, 0, 5, 5)], ResultadoOcr("erro", None), [ResultadoOcr("erro", None)])
        repositorio = RepositorioFalso([tarefa(tentativas=1), tarefa(tentativas=3)])
        worker = self.worker(repositorio, processador=ProcessadorFalso(resultado))
        self.assertEqual(worker.processar_proxima(), "pendente")
        self.assertEqual(repositorio.falhas[-1][1], "ocr_falhou")
        self.assertEqual(worker.processar_proxima(), "erro")
        self.assertEqual(repositorio.concluidas[-1][1:], ("erro", "ocr_falhou", 1))

    def test_reserva_perdida_nao_grava_e_foto_nao_armazenada_e_permanente(self):
        repositorio = RepositorioFalso([tarefa()])
        repositorio.reserva_perdida = True
        self.assertEqual(self.worker(repositorio).processar_proxima(), "reserva_perdida")
        repositorio = RepositorioFalso([tarefa(armazenamento="reservado")])
        self.assertEqual(self.worker(repositorio).processar_proxima(), "erro")
        self.assertEqual(repositorio.falhas[-1][1:], ("fotografia_nao_armazenada", True))

    def test_laco_uma_vez_reconcilia_e_esvazia_a_fila(self):
        self.configuracao = replace(self.configuracao, reconciliar_fotografias=True)
        repositorio = RepositorioFalso([tarefa(), tarefa()])
        self.assertEqual(self.worker(repositorio).executar(uma_vez=True, dormir=lambda s: None), 2)
        self.assertEqual(repositorio.reconciliacoes, 1)

    def test_reconciliacao_desligada_processa_as_tarefas_ja_enfileiradas(self):
        self.configuracao = replace(self.configuracao, reconciliar_fotografias=False)
        repositorio = RepositorioFalso([tarefa()])
        worker = self.worker(repositorio)
        self.assertEqual(worker.reconciliar_se_necessario(forcar=True), 0)
        self.assertEqual(worker.executar(uma_vez=True), 1)
        self.assertEqual(repositorio.reconciliacoes, 0)

    def test_cli_enfileira_somente_o_uuid_sem_carregar_o_detector(self):
        foto_id = uuid.uuid4()
        # A imagem da suite de testes monta segredos administrativos para outros modulos.
        # Isolar somente o preflight aqui; a checagem de segredos do worker permanece ativa em producao.
        with patch("analise_imagens.main.preparar_repositorio") as preparar, \
                patch("analise_imagens.main.preparar_processador") as inferencia, \
                patch("analise_imagens.main.conferir_segredos") as conferir, \
                patch("builtins.print") as saida:
            preparar.return_value.reconciliar_tarefas.return_value = 1
            self.assertEqual(main(["--enfileirar-foto", str(foto_id)]), 0)
        conferir.assert_called_once_with()
        preparar.return_value.reconciliar_tarefas.assert_called_once_with(foto_id)
        inferencia.assert_not_called()
        retorno = json.loads(saida.call_args.args[0])
        self.assertEqual((retorno["foto_id"], retorno["tarefas_criadas"]), (str(foto_id), 1))

    def test_logs_sem_chave_s3_ou_texto(self):
        resultado = ResultadoAnalise(10, 10, [Deteccao("cup", 0.9, 0, 0, 5, 5)], ResultadoOcr("texto_encontrado", "SEGREDO-OCR"),
                                     [ResultadoOcr("sem_texto", None)])
        repositorio = RepositorioFalso([tarefa()])
        with self.assertLogs("analise_imagens", level="INFO") as registros:
            self.worker(repositorio, processador=ProcessadorFalso(resultado)).processar_proxima()
        texto = "\n".join(registros.output)
        self.assertNotIn("SEGREDO-OCR", texto)
        self.assertNotIn("originais/", texto)

    def test_backoff_exponencial_limitado(self):
        self.assertEqual([espera_retentativa(n, 30, 900) for n in (1, 2, 3, 4, 10)], [30, 60, 120, 240, 900])
