"""Ciclo do worker: reclamar → baixar (reader) → validar → YOLO → OCR → persistir.

Semântica: execução *ao menos uma vez* (uma tarefa pode ser processada de novo se o
worker cair depois de reclamá-la), com *efeito lógico idempotente* no banco
(UNIQUE(foto_id, versao_pipeline) e conclusão condicionada à reserva).
"""
import logging
from pathlib import Path
import time

import psycopg

from analise_imagens.falhas import FalhaAnalise, FalhaPermanente, FalhaTransitoria

registro_log = logging.getLogger("analise_imagens")
ARQUIVO_VIVO = Path("/tmp/worker-vivo")


class WorkerAnalise:
    def __init__(self, repositorio, leitor, processador, configuracao, versao_tesseract=None, relogio=time.monotonic):
        self.repositorio = repositorio
        self.leitor = leitor
        self.processador = processador
        self.configuracao = configuracao
        self.versao_tesseract = versao_tesseract
        self.relogio = relogio
        self.ultima_reconciliacao = None
        self.parar = False

    def processar_proxima(self):
        """Processa no máximo uma tarefa. Devolve o estado final, ou None se não havia tarefa."""
        self.repositorio.encerrar_reservas_esgotadas()
        reclamada = self.repositorio.reclamar_tarefa()
        if reclamada is None:
            return None
        tarefa, fotografia = reclamada
        inicio = self.relogio()
        try:
            if fotografia is None or fotografia["estado_armazenamento"] != "armazenado":
                raise FalhaPermanente("fotografia_nao_armazenada")
            conteudo = self.leitor.ler(fotografia)
            resultado = self.processador.processar(conteudo)
            if resultado.houve_erro_ocr and tarefa["tentativas"] < tarefa["maximo_tentativas"]:
                # OCR pode falhar por tempo/recurso: tenta de novo antes de gravar resultado parcial.
                raise FalhaTransitoria("ocr_falhou")
            estado = "erro" if resultado.houve_erro_ocr else "concluido"
            gravou = self.repositorio.concluir(tarefa, resultado, resultado.deteccoes, estado,
                                               "ocr_falhou" if estado == "erro" else None, self.versao_tesseract)
            final = estado if gravou else "reserva_perdida"
        except FalhaAnalise as falha:
            final = self.repositorio.registrar_falha(tarefa, falha.codigo, falha.permanente) or "reserva_perdida"
            self._registrar(tarefa, final, falha.codigo, inicio)
            return final
        except psycopg.Error:
            # Banco indisponível no meio: a reserva expira e outra tentativa retoma a tarefa.
            self._registrar(tarefa, "banco_indisponivel", "banco_indisponivel", inicio)
            return "banco_indisponivel"
        self._registrar(tarefa, final, None, inicio)
        return final

    def _registrar(self, tarefa, estado, codigo, inicio):
        # Somente identificadores e códigos: sem chave S3, texto OCR, EXIF ou credenciais.
        registro_log.info("analise tarefa=%s foto=%s tentativa=%s estado=%s codigo=%s duracao_ms=%d",
                          tarefa["tarefa_id"], tarefa["foto_id"], tarefa["tentativas"], estado, codigo or "-",
                          int((self.relogio() - inicio) * 1000))

    def reconciliar_se_necessario(self, forcar=False):
        if not self.configuracao.reconciliar_fotografias:
            return 0
        agora = self.relogio()
        if forcar or self.ultima_reconciliacao is None or agora - self.ultima_reconciliacao >= self.configuracao.intervalo_reconciliacao:
            criadas = self.repositorio.reconciliar_tarefas()
            self.ultima_reconciliacao = agora
            if criadas:
                registro_log.info("reconciliacao tarefas_criadas=%d", criadas)
            return criadas
        return 0

    def executar(self, uma_vez=False, dormir=time.sleep):
        """Laço principal. `uma_vez`: esvazia a fila disponível e termina (provas e testes)."""
        processadas = 0
        while not self.parar:
            try:
                ARQUIVO_VIVO.touch()
            except OSError:
                pass
            try:
                self.reconciliar_se_necessario()
                estado = self.processar_proxima()
            except psycopg.Error:
                registro_log.warning("banco_indisponivel; nova tentativa após espera")
                estado = None
                if uma_vez:
                    raise
            if estado is None:
                if uma_vez:
                    return processadas
                dormir(self.configuracao.intervalo_ociosidade)
            else:
                processadas += 1
        return processadas
