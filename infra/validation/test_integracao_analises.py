"""Integração da análise: PostgreSQL isolado + SeaweedFS real + código real do worker.

Detector e OCR são SIMULADOS aqui (a inferência real roda no contêiner do worker,
fase separada de scripts/validar_analises.py). Nada é apagado: banco, linhas e
objetos (prefixo testes/<uuid>/) permanecem como evidência.

Modos:
  (sem argumentos)                      executa os testes
  verificar <banco> <foto_id>...        confere resultados gravados pelo worker REAL
"""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "services/auth-api"))
sys.path.insert(0, str(RAIZ / "services/analise-imagens"))
from fastapi.testclient import TestClient
from PIL import Image
from psycopg import sql
import psycopg

from auth_service.armazenamento_fotografias import (
    SEGREDO_ESCRITA, SEGREDO_LEITURA, ArmazenamentoFotografias, ConfiguracaoArmazenamento, Credencial,
)
from auth_service.banco_dados import RepositorioUsuarios, conectar_banco, obter_repositorio
from auth_service.consulta_analises import RepositorioConsultaAnalises
from auth_service.limitacao import LimitadorTentativas, obter_limitador
from auth_service.main import app
from auth_service.migracoes import aplicar_migracoes, definir_senha_worker
from auth_service.repositorio_fotografias import RepositorioFotografias, versao_pipeline_configurada
from auth_service.senhas import gerar_hash_senha
from auth_service.servico_fotografias import ServicoFotografias
from auth_service.tokens import ConfiguracaoUsuarios, configuracao_usuarios
from analise_imagens.configuracao import ConfiguracaoWorker, credencial_leitura, senha_banco
from analise_imagens.deteccao_objetos import Deteccao
from analise_imagens.falhas import FalhaTransitoria
from analise_imagens.leitor_fotografias import LeitorFotografias, criar_cliente_leitura
from analise_imagens.processador_imagens import ProcessadorImagens, ResultadoAnalise
from analise_imagens.reconhecimento_texto import ResultadoOcr
from analise_imagens.repositorio_analises import RepositorioAnalises, conectar
from analise_imagens.tarefas_analise import WorkerAnalise

ENDPOINT = os.getenv("ENDPOINT_S3_FOTOGRAFIAS", "http://seaweedfs:8333")
BUCKET = os.getenv("BUCKET_FOTOGRAFIAS", "fotos-dev")
AMOSTRAS = Path("/amostras")
VERSAO = versao_pipeline_configurada()


def gerar_imagem(formato="JPEG", tamanho=(120, 90), cor=(35, 145, 60)):
    fluxo = BytesIO()
    Image.new("RGB", tamanho, cor).save(fluxo, format=formato)
    return fluxo.getvalue()


class DetectorSimulado:
    def __init__(self, deteccoes):
        self.deteccoes = deteccoes

    def detectar(self, imagem):
        return list(self.deteccoes)


class OcrSimulado:
    def reconhecer(self, imagem):
        return ResultadoOcr("texto_encontrado", "TEXTO SIMULADO")

    reconhecer_cena = reconhecer      # imagem inteira (pipeline v2); regiões usam reconhecer


class ProcessadorQueFalha:
    def processar(self, conteudo):
        raise FalhaTransitoria("falha_inferencia")


class TestIntegracaoAnalises(unittest.TestCase):
    resumo = {}

    @classmethod
    def setUpClass(cls):
        cls.nome_banco = "teste_analises_" + uuid.uuid4().hex
        cls.prefixo = "testes/" + uuid.uuid4().hex + "/originais"
        print("Banco isolado: " + cls.nome_banco + " | prefixo S3: " + cls.prefixo, flush=True)
        conexao = conectar_banco(migracao=True)
        conexao.autocommit = True
        try:
            conexao.execute("SET statement_timeout = '120s'")
            conexao.execute(sql.SQL("CREATE DATABASE {} OWNER metadata_admin").format(sql.Identifier(cls.nome_banco)))
        finally:
            conexao.close()
        cls.ambiente = patch.dict(os.environ, {"NOME_BANCO_METADADOS": cls.nome_banco})
        cls.ambiente.start()
        with cls.admin() as conexao:
            conexao.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(cls.nome_banco)))
            conexao.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO metadata_app").format(sql.Identifier(cls.nome_banco)))
            conexao.execute("CREATE SCHEMA app; GRANT USAGE ON SCHEMA app TO metadata_app")
            cls.migracoes = aplicar_migracoes(conexao)
            cls.reaplicacao = aplicar_migracoes(conexao)
            definir_senha_worker(conexao)
        cls.usuarios = RepositorioUsuarios()
        cls.senha = secrets.token_hex(16)
        cls.administrador = cls.usuarios.criar("admin_analise", gerar_hash_senha(cls.senha), "administrador")
        cls.usuarios.criar("cliente_analise", gerar_hash_senha(cls.senha), "cliente")
        cls.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32), audiencia="pessoas-teste-analise")
        app.dependency_overrides[obter_repositorio] = lambda: cls.usuarios
        app.dependency_overrides[configuracao_usuarios] = lambda: cls.configuracao_humana
        app.dependency_overrides[obter_limitador] = lambda: LimitadorTentativas(limite=1000)
        configuracao_s3 = ConfiguracaoArmazenamento(ENDPOINT, BUCKET, cls.prefixo, Credencial.de_arquivo(SEGREDO_ESCRITA),
                                                    Credencial.de_arquivo(SEGREDO_LEITURA))
        cls.armazenamento = ArmazenamentoFotografias(configuracao_s3)
        cls.servico = ServicoFotografias(RepositorioFotografias(), cls.armazenamento)
        cls.patches = [patch("auth_service.rotas_fotografias.obter_servico_fotografias", side_effect=lambda: cls.servico),
                       patch("auth_service.rotas_fotografias.obter_repositorio_analises", side_effect=lambda: RepositorioConsultaAnalises())]
        for substituicao in cls.patches:
            substituicao.start()
        cls.senha_worker = senha_banco()
        chave, segredo = credencial_leitura()
        cls.leitor = LeitorFotografias(criar_cliente_leitura(ENDPOINT, chave, segredo), BUCKET)
        cls.base_worker = replace(ConfiguracaoWorker.ambiente(), nome_banco=cls.nome_banco,
                                  espera_base_retentativa=1, espera_maxima_retentativa=2)

    @classmethod
    def tearDownClass(cls):
        for substituicao in cls.patches:
            substituicao.stop()
        app.dependency_overrides.clear()
        cls.ambiente.stop()

    @staticmethod
    def admin():
        return conectar_banco(migracao=True)

    def setUp(self):
        self.cliente = TestClient(app)

    def tearDown(self):
        self.cliente.close()

    # ---------- utilidades ----------
    def entrar(self, nome="admin_analise"):
        resposta = self.cliente.post("/autenticacao/entrar", json={"nome_usuario": nome, "senha": self.senha})
        self.assertEqual(resposta.status_code, 200)
        return {"Authorization": "Bearer " + resposta.json()["access_token"]}

    def enviar(self, conteudo, cabecalho=None, nome="a.jpg", tipo="image/jpeg"):
        return self.cliente.post("/api/fotografias", headers=cabecalho or self.entrar(),
                                 files={"arquivo": (nome, conteudo, tipo)})

    def configuracao(self, rotulo, **valores):
        return replace(self.base_worker, versao_pipeline=f"teste-{rotulo}-{uuid.uuid4().hex[:8]}",
                       dono=f"teste-{rotulo}:{uuid.uuid4().hex[:8]}", **valores)

    def repositorio(self, configuracao):
        return RepositorioAnalises(lambda: conectar(configuracao, self.senha_worker), configuracao)

    def foto_direta(self, estado="armazenado", sha=None, tamanho=10, conteudo_objeto=None):
        """Linha inserida pelo administrador (simula foto anterior à migração 004).

        Sem `conteudo_objeto`, a chave não tem objeto no S3 (cenário de objeto ausente).
        """
        foto_id = uuid.uuid4()
        usuario = self.administrador["identificador"]
        chave = f"{self.prefixo}/{usuario}/{foto_id}.jpg"
        if conteudo_objeto is not None:
            self.armazenamento.gravar(chave, conteudo_objeto, "image/jpeg", foto_id,
                                      hashlib.sha256(conteudo_objeto).hexdigest())
            tamanho = len(conteudo_objeto)
        with self.admin() as conexao:
            conexao.execute(
                "INSERT INTO app.fotografias(foto_id,usuario_id,chave_objeto,mime,tamanho_bytes,sha256,largura,altura,"
                "enviada_em,fonte_horario,estado_armazenamento,armazenado_em,erro_armazenamento) "
                "VALUES (%s,%s,%s,'image/jpeg',%s,%s,10,10,now(),'ausente',%s,%s,%s)",
                (foto_id, usuario, chave, tamanho, sha or "0" * 64, estado,
                 datetime.now(timezone.utc) if estado == "armazenado" else None,
                 "armazenamento_indisponivel" if estado == "erro" else None))
        return str(foto_id)

    def tarefa_direta(self, foto_id, versao, maximo=3):
        with self.admin() as conexao:
            conexao.execute("INSERT INTO app.tarefas_analise(foto_id, versao_pipeline, maximo_tentativas) VALUES (%s,%s,%s)",
                            (foto_id, versao, maximo))

    def consultar(self, consulta, parametros=()):
        with self.admin() as conexao:
            return conexao.execute(consulta, parametros).fetchall()

    # ---------- testes ----------
    def test_01_migracao_004_aditiva_e_reexecucao(self):
        self.assertEqual(self.migracoes, {2: True, 3: True, 4: True, 5: True, 6: True, 7: True, 8: True, 9: True})
        self.assertEqual(self.reaplicacao, dict.fromkeys(self.migracoes, False))

    def test_02_upload_enfileira_na_mesma_transacao(self):
        resposta = self.enviar(gerar_imagem())
        self.assertEqual(resposta.status_code, 201)
        foto_id = resposta.json()["foto_id"]
        [linha] = self.consultar("SELECT f.estado_armazenamento, f.estado_analise, t.estado, t.tentativas, t.versao_pipeline "
                                 "FROM app.fotografias f JOIN app.tarefas_analise t USING (foto_id) WHERE f.foto_id=%s", (foto_id,))
        self.assertEqual(tuple(linha.values()), ("armazenado", "pendente", "pendente", 0, VERSAO))

    def test_03_falha_no_insert_da_tarefa_desfaz_confirmacao_e_retomada_enfileira(self):
        cabecalho = {**self.entrar(), "Idempotency-Key": "atomico-" + uuid.uuid4().hex}
        conteudo = gerar_imagem(cor=(200, 10, 10))
        with self.admin() as conexao:
            conexao.execute("REVOKE INSERT ON app.tarefas_analise FROM metadata_app")
        try:
            falha = self.enviar(conteudo, cabecalho)
        finally:
            with self.admin() as conexao:
                conexao.execute("GRANT INSERT (foto_id, versao_pipeline, maximo_tentativas) ON app.tarefas_analise TO metadata_app")
        self.assertEqual((falha.status_code, falha.json()["detail"]["codigo"]), (503, "registro_pendente"))
        foto_id = falha.json()["detail"]["foto_id"]
        [linha] = self.consultar("SELECT estado_armazenamento FROM app.fotografias WHERE foto_id=%s", (foto_id,))
        self.assertEqual(linha["estado_armazenamento"], "reservado")      # UPDATE desfeito junto com o INSERT
        self.assertEqual(self.consultar("SELECT 1 FROM app.tarefas_analise WHERE foto_id=%s", (foto_id,)), [])
        retomada = self.enviar(conteudo, cabecalho)
        self.assertEqual((retomada.status_code, retomada.json()["estado_armazenamento"]), (200, "armazenado"))
        self.assertEqual(len(self.consultar("SELECT 1 FROM app.tarefas_analise WHERE foto_id=%s", (foto_id,))), 1)

    def test_04_reconciliacao_backfill_idempotente(self):
        configuracao = self.configuracao("backfill")
        repositorio = self.repositorio(configuracao)
        armazenada, reservada, com_erro = self.foto_direta(), self.foto_direta("reservado"), self.foto_direta("erro")
        primeira = repositorio.reconciliar_tarefas()
        segunda = repositorio.reconciliar_tarefas()
        self.assertGreaterEqual(primeira, 1)
        self.assertEqual(segunda, 0)
        tarefas = {str(l["foto_id"]) for l in self.consultar(
            "SELECT foto_id FROM app.tarefas_analise WHERE versao_pipeline=%s", (configuracao.versao_pipeline,))}
        self.assertIn(armazenada, tarefas)
        self.assertNotIn(reservada, tarefas)
        self.assertNotIn(com_erro, tarefas)
        self.assertEqual(len(tarefas), primeira)

    def test_04b_enfileira_uma_foto_preservando_resultado_anterior(self):
        alvo, outra, reservada = self.foto_direta(), self.foto_direta(), self.foto_direta("reservado")
        anterior = replace(self.base_worker, versao_pipeline="yolov8s-coco-tesseract-v3")
        self.tarefa_direta(alvo, anterior.versao_pipeline)
        repositorio_anterior = self.repositorio(anterior)
        tarefa, _ = repositorio_anterior.reclamar_tarefa()
        self.assertTrue(repositorio_anterior.concluir(tarefa, ResultadoAnalise(10, 10, []), []))
        consulta = "SELECT resultado_id, estado_ocr FROM app.resultados_analise WHERE foto_id=%s AND versao_pipeline=%s"
        parametros = (alvo, anterior.versao_pipeline)
        resultado_anterior = self.consultar(consulta, parametros)
        self.assertEqual(len(resultado_anterior), 1)

        atual = self.configuracao("versao-atual", reconciliar_fotografias=False)
        repositorio = self.repositorio(atual)
        self.assertEqual(repositorio.reconciliar_tarefas(uuid.UUID(alvo)), 1)
        self.assertEqual(repositorio.reconciliar_tarefas(uuid.UUID(alvo)), 0)
        self.assertEqual(repositorio.reconciliar_tarefas(uuid.UUID(reservada)), 0)
        self.assertEqual(repositorio.reconciliar_tarefas(uuid.uuid4()), 0)
        tarefas = self.consultar("SELECT foto_id FROM app.tarefas_analise WHERE versao_pipeline=%s",
                                 (atual.versao_pipeline,))
        self.assertEqual([str(linha["foto_id"]) for linha in tarefas], [alvo])
        self.assertNotIn(outra, [str(linha["foto_id"]) for linha in tarefas])
        self.assertEqual(self.consultar(consulta, parametros), resultado_anterior)
        rota = f"/api/fotografias/{alvo}/analise"
        cabecalho = self.entrar()
        historica = self.cliente.get(rota, headers=cabecalho, params={"versao_pipeline": anterior.versao_pipeline})
        self.assertEqual(historica.status_code, 200)
        self.assertEqual(historica.json()["versao_pipeline"], anterior.versao_pipeline)
        self.assertEqual(historica.json()["resultado"]["estado_ocr"], "nao_executado")
        padrao = self.cliente.get(rota, headers=cabecalho).json()
        self.assertEqual(padrao, historica.json())

    def test_05_dois_workers_concorrentes_nao_pegam_a_mesma_tarefa(self):
        configuracao = self.configuracao("concorrencia")
        fotos = [self.foto_direta() for _ in range(8)]
        for foto_id in fotos:
            self.tarefa_direta(foto_id, configuracao.versao_pipeline)
        reclamadas = {"a": [], "b": []}
        barreira = threading.Barrier(2)

        def reclamar(nome):
            repositorio = self.repositorio(replace(configuracao, dono=f"worker-{nome}"))
            barreira.wait()
            while (item := repositorio.reclamar_tarefa()) is not None:
                reclamadas[nome].append(str(item[0]["foto_id"]))
        tarefas = [threading.Thread(target=reclamar, args=(n,)) for n in reclamadas]
        for tarefa in tarefas:
            tarefa.start()
        for tarefa in tarefas:
            tarefa.join()
        self.assertEqual(set(reclamadas["a"]) & set(reclamadas["b"]), set())
        self.assertEqual(sorted(reclamadas["a"] + reclamadas["b"]), sorted(fotos))
        TestIntegracaoAnalises.resumo["concorrencia"] = {k: len(v) for k, v in reclamadas.items()}

    def test_06_queda_apos_reclamar_reserva_expira_e_outro_retoma(self):
        configuracao = self.configuracao("queda", duracao_reserva=10)
        foto_id = self.foto_direta()
        self.tarefa_direta(foto_id, configuracao.versao_pipeline)
        primeiro = self.repositorio(replace(configuracao, dono="worker-que-caiu"))
        segundo = self.repositorio(replace(configuracao, dono="worker-substituto"))
        tarefa_a, _ = primeiro.reclamar_tarefa()
        self.assertIsNone(segundo.reclamar_tarefa())          # reserva válida: ninguém mais pega
        [foto] = self.consultar("SELECT estado_analise FROM app.fotografias WHERE foto_id=%s", (foto_id,))
        self.assertEqual(foto["estado_analise"], "processando")
        with self.admin() as conexao:   # simula a passagem do tempo sem esperar a duração real
            conexao.execute("UPDATE app.tarefas_analise SET reserva_expira_em=now()-interval '1 second' WHERE tarefa_id=%s",
                            (tarefa_a["tarefa_id"],))
        tarefa_b, _ = segundo.reclamar_tarefa()
        self.assertEqual((tarefa_b["tarefa_id"], tarefa_b["tentativas"], tarefa_b["dono_reserva"]),
                         (tarefa_a["tarefa_id"], 2, "worker-substituto"))
        resultado = ProcessadorImagens(DetectorSimulado([]), OcrSimulado()).processar(gerar_imagem())
        self.assertFalse(primeiro.concluir(tarefa_a, resultado, []))   # worker antigo perdeu a reserva
        self.assertTrue(segundo.concluir(tarefa_b, resultado, []))
        self.assertEqual(len(self.consultar("SELECT 1 FROM app.resultados_analise WHERE foto_id=%s", (foto_id,))), 1)

    def test_07_tentativas_finitas_e_reserva_esgotada(self):
        configuracao = self.configuracao("tentativas")
        foto_id = self.foto_direta()
        self.tarefa_direta(foto_id, configuracao.versao_pipeline, maximo=2)
        worker = WorkerAnalise(self.repositorio(configuracao), self.leitor, ProcessadorQueFalha(), configuracao)
        estados = []
        prazo = time.monotonic() + 15
        while time.monotonic() < prazo:
            estado = worker.processar_proxima()
            if estado is None:
                [linha] = self.consultar("SELECT estado FROM app.tarefas_analise WHERE foto_id=%s AND versao_pipeline=%s",
                                         (foto_id, configuracao.versao_pipeline))
                if linha["estado"] == "erro":
                    break
                time.sleep(0.5)
                continue
            estados.append(estado)
        [linha] = self.consultar("SELECT estado, tentativas, erro_codigo FROM app.tarefas_analise "
                                 "WHERE foto_id=%s AND versao_pipeline=%s", (foto_id, configuracao.versao_pipeline))
        self.assertEqual(estados, ["erro"])  # objeto inexistente → permanente na 1ª tentativa
        # Falha transitória real: usa foto com objeto existente.
        resposta = self.enviar(gerar_imagem(cor=(1, 2, 3)))
        foto_real = resposta.json()["foto_id"]
        self.tarefa_direta(foto_real, configuracao.versao_pipeline, maximo=2)
        estados = []
        prazo = time.monotonic() + 20
        while time.monotonic() < prazo and len(estados) < 2:
            estado = worker.processar_proxima()
            if estado is None:
                time.sleep(0.3)
            else:
                estados.append(estado)
        self.assertEqual(estados, ["pendente", "erro"])
        self.assertIsNone(worker.processar_proxima())
        [linha] = self.consultar("SELECT estado, tentativas, erro_codigo FROM app.tarefas_analise "
                                 "WHERE foto_id=%s AND versao_pipeline=%s", (foto_real, configuracao.versao_pipeline))
        self.assertEqual(tuple(linha.values()), ("erro", 2, "falha_inferencia"))
        # Reserva expirada sem tentativas restantes vira erro (sem ficar 'processando' para sempre).
        foto_esgotada = self.foto_direta()
        self.tarefa_direta(foto_esgotada, configuracao.versao_pipeline, maximo=1)
        tarefa, _ = self.repositorio(configuracao).reclamar_tarefa()
        with self.admin() as conexao:
            conexao.execute("UPDATE app.tarefas_analise SET reserva_expira_em=now()-interval '1 second' WHERE tarefa_id=%s",
                            (tarefa["tarefa_id"],))
        self.assertEqual(self.repositorio(configuracao).encerrar_reservas_esgotadas(), 1)
        [linha] = self.consultar("SELECT t.estado, t.erro_codigo, f.estado_analise FROM app.tarefas_analise t "
                                 "JOIN app.fotografias f USING (foto_id) WHERE t.tarefa_id=%s", (tarefa["tarefa_id"],))
        self.assertEqual(tuple(linha.values()), ("erro", "reserva_expirada", "erro"))

    def test_08_repeticao_nao_duplica_resultado(self):
        configuracao = self.configuracao("repeticao")
        foto_id = self.foto_direta()
        self.tarefa_direta(foto_id, configuracao.versao_pipeline)
        repositorio = self.repositorio(configuracao)
        tarefa, _ = repositorio.reclamar_tarefa()
        resultado = ProcessadorImagens(DetectorSimulado([Deteccao("cup", 0.9, 1, 1, 50, 50)]), OcrSimulado()).processar(gerar_imagem())
        self.assertTrue(repositorio.concluir(tarefa, resultado, resultado.deteccoes))
        self.assertFalse(repositorio.concluir(tarefa, resultado, resultado.deteccoes))   # reentrega
        self.assertEqual(len(self.consultar("SELECT 1 FROM app.resultados_analise WHERE foto_id=%s AND versao_pipeline=%s",
                                            (foto_id, configuracao.versao_pipeline))), 1)
        self.assertEqual(len(self.consultar("SELECT 1 FROM app.deteccoes_analise WHERE foto_id=%s AND versao_pipeline=%s",
                                            (foto_id, configuracao.versao_pipeline))), 1)
        with self.assertRaises(psycopg.errors.RaiseException), self.admin() as conexao:
            conexao.execute("UPDATE app.tarefas_analise SET estado='pendente', concluido_em=NULL WHERE tarefa_id=%s",
                            (tarefa["tarefa_id"],))

    def test_09_objeto_ausente_ou_adulterado_e_erro_permanente_sem_apagar(self):
        configuracao = self.configuracao("integridade")
        original = gerar_imagem(cor=(9, 9, 9))
        ausente = self.foto_direta()                                          # linha sem objeto no S3
        adulterada = self.foto_direta(sha="f" * 64, conteudo_objeto=original)  # objeto ≠ hash registrado
        [real] = self.consultar("SELECT chave_objeto, tamanho_bytes FROM app.fotografias WHERE foto_id=%s", (adulterada,))
        for foto_id in (ausente, adulterada):
            self.tarefa_direta(foto_id, configuracao.versao_pipeline)
        worker = WorkerAnalise(self.repositorio(configuracao), self.leitor,
                               ProcessadorImagens(DetectorSimulado([]), OcrSimulado()), configuracao)
        # Sem reconciliação aqui: só as duas tarefas criadas acima estão na fila desta versão.
        estados = []
        while (estado := worker.processar_proxima()) is not None:
            estados.append(estado)
        self.assertEqual(estados, ["erro", "erro"])
        codigos = {str(l["foto_id"]): l["erro_codigo"] for l in self.consultar(
            "SELECT foto_id, erro_codigo FROM app.tarefas_analise WHERE versao_pipeline=%s AND estado='erro'",
            (configuracao.versao_pipeline,))}
        self.assertEqual(codigos, {ausente: "objeto_ausente", adulterada: "objeto_divergente"})
        self.assertEqual(self.leitor.ler({"chave_objeto": real["chave_objeto"], "tamanho_bytes": real["tamanho_bytes"],
                                          "sha256": hashlib.sha256(original).hexdigest()}), original)

    def test_10_ponta_a_ponta_com_detector_simulado_e_consulta_api(self):
        foto_id = self.enviar(gerar_imagem(tamanho=(200, 150))).json()["foto_id"]
        cabecalho_cliente = self.entrar("cliente_analise")
        pendente = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=cabecalho_cliente).json()
        self.assertEqual((pendente["estado_analise"], pendente["tarefa"]["estado"], pendente["resultado"]),
                         ("pendente", "pendente", None))
        configuracao = replace(self.base_worker, versao_pipeline=VERSAO, dono="worker-simulado:" + uuid.uuid4().hex[:6])
        processador = ProcessadorImagens(DetectorSimulado([Deteccao("potted plant", 0.88, 10, 20, 120, 140)]), OcrSimulado())
        WorkerAnalise(self.repositorio(configuracao), self.leitor, processador, configuracao, "simulado").executar(
            uma_vez=True, dormir=lambda s: None)
        resposta = self.cliente.get(f"/api/fotografias/{foto_id}/analise", headers=cabecalho_cliente)
        corpo = resposta.json()
        self.assertEqual((resposta.status_code, corpo["estado_analise"], corpo["tarefa"]["estado"]), (200, "concluido", "concluido"))
        self.assertEqual(corpo["resultado"]["deteccoes"][0]["classe"], "potted plant")
        self.assertEqual(corpo["resultado"]["estado_ocr"], "texto_encontrado")
        for interno in ("chave_objeto", "dono_reserva", self.prefixo, "worker-simulado"):
            self.assertNotIn(interno, resposta.text)
        self.assertEqual(self.cliente.get(f"/api/fotografias/{foto_id}/analise").status_code, 401)
        self.assertEqual(self.cliente.get(f"/api/fotografias/{uuid.uuid4()}/analise", headers=cabecalho_cliente).status_code, 404)

    def test_11_privilegios_minimos_do_worker_e_da_api(self):
        with conectar(self.base_worker, self.senha_worker) as conexao:
            privilegios = conexao.execute(
                "SELECT has_table_privilege('app.usuarios','SELECT') AS usuarios, "
                "has_column_privilege('app.fotografias','usuario_id','SELECT') AS dono_foto, "
                "has_column_privilege('app.fotografias','capturada_em_utc','SELECT') AS horario_exif, "
                "has_column_privilege('app.fotografias','estado_analise','UPDATE') AS atualizar_foto, "
                "has_table_privilege('app.tarefas_analise','DELETE') AS excluir_tarefa, "
                "has_table_privilege('app.resultados_analise','UPDATE') AS alterar_resultado, "
                "has_schema_privilege('app','CREATE') AS ddl").fetchone()
            papel = conexao.execute("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone()
        self.assertFalse(any(privilegios.values()), privilegios)
        self.assertFalse(any(papel.values()))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), conectar(self.base_worker, self.senha_worker) as conexao:
            conexao.execute("SELECT * FROM app.usuarios")
        with conectar_banco() as conexao:
            api = conexao.execute(
                "SELECT has_column_privilege('app.tarefas_analise','estado','UPDATE') AS alterar_tarefa, "
                "has_table_privilege('app.resultados_analise','INSERT') AS gravar_resultado").fetchone()
        self.assertFalse(any(api.values()))
        objeto = self.consultar("SELECT chave_objeto FROM app.fotografias WHERE estado_armazenamento='armazenado' "
                                "AND chave_objeto LIKE %s LIMIT 1", (self.prefixo + "%",))[0]["chave_objeto"]
        try:
            with urlopen(Request(f"{ENDPOINT}/{BUCKET}/{objeto}"), timeout=10) as resposta:
                anonimo = resposta.status
        except HTTPError as erro:
            anonimo = erro.code
        self.assertEqual(anonimo, 403)

    def test_13_limite_configurado_persistido_e_preservado(self):
        with patch.dict(os.environ, {"MAXIMO_TENTATIVAS_ANALISE": "2"}):
            repositorio_api = RepositorioFotografias()
        with patch.object(self.servico, "repositorio", repositorio_api):
            resposta = self.enviar(gerar_imagem(cor=(31, 52, 79)))
        self.assertEqual(resposta.status_code, 201)
        foto_id = resposta.json()["foto_id"]
        [linha] = self.consultar("SELECT maximo_tentativas FROM app.tarefas_analise WHERE foto_id=%s", (foto_id,))
        self.assertEqual(linha["maximo_tentativas"], 2)

        configuracao = self.configuracao("limite", maximo_tentativas=4)
        repositorio = self.repositorio(configuracao)
        self.assertEqual(repositorio.reconciliar_tarefas(uuid.UUID(foto_id)), 1)
        [linha] = self.consultar("SELECT maximo_tentativas FROM app.tarefas_analise WHERE foto_id=%s AND versao_pipeline=%s",
                                 (foto_id, configuracao.versao_pipeline))
        self.assertEqual(linha["maximo_tentativas"], 4)
        # Trocar a configuração só afeta novas tarefas, não reabre nem modifica as existentes.
        self.repositorio(replace(configuracao, maximo_tentativas=9)).reconciliar_tarefas()
        [linha] = self.consultar("SELECT maximo_tentativas FROM app.tarefas_analise WHERE foto_id=%s AND versao_pipeline=%s",
                                 (foto_id, configuracao.versao_pipeline))
        self.assertEqual(linha["maximo_tentativas"], 4)

        # Uma tarefa com limite 2 esgota exatamente na segunda falha transitória.
        isolada = self.configuracao("esgotamento", maximo_tentativas=2)
        tarefa_foto = self.foto_direta()
        self.tarefa_direta(tarefa_foto, isolada.versao_pipeline, maximo=2)
        executor = self.repositorio(isolada)
        primeira, _ = executor.reclamar_tarefa()
        self.assertEqual(executor.registrar_falha(primeira, "falha_inferencia", False), "pendente")
        with self.admin() as conexao:
            conexao.execute("UPDATE app.tarefas_analise SET proxima_execucao=now() WHERE tarefa_id=%s", (primeira["tarefa_id"],))
        segunda, _ = executor.reclamar_tarefa()
        self.assertEqual(executor.registrar_falha(segunda, "falha_inferencia", False), "erro")
        self.assertIsNone(executor.reclamar_tarefa())

    def test_12_preparar_fotos_para_inferencia_real(self):
        """Envia amostras reais (se montadas) e deixa as tarefas pendentes para o worker REAL."""
        if not AMOSTRAS.is_dir():
            self.skipTest("amostras não montadas")
        enviados = {}
        for caminho in sorted(AMOSTRAS.glob("*.jpg")) + sorted(AMOSTRAS.glob("*.png")):
            tipo = "image/png" if caminho.suffix == ".png" else "image/jpeg"
            resposta = self.enviar(caminho.read_bytes(), nome=caminho.name, tipo=tipo)
            self.assertEqual(resposta.status_code, 201)
            enviados[caminho.name] = resposta.json()["foto_id"]
        TestIntegracaoAnalises.resumo["fotos_inferencia_real"] = enviados


def verificar(nome_banco, fotos):
    """Após o worker REAL: confere tarefa concluída, resultado persistido e resposta da API."""
    os.environ["NOME_BANCO_METADADOS"] = nome_banco
    usuarios = RepositorioUsuarios()
    configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32), audiencia="pessoas-verificacao")
    app.dependency_overrides[obter_repositorio] = lambda: usuarios
    app.dependency_overrides[configuracao_usuarios] = lambda: configuracao_humana
    from auth_service.tokens import emitir_token_usuario
    cliente_humano = usuarios.obter_por_login("cliente_analise")
    cabecalho = {"Authorization": "Bearer " + emitir_token_usuario(configuracao_humana, cliente_humano)}
    saida = {"banco_teste": nome_banco, "fotos": {}}
    with patch("auth_service.rotas_fotografias.obter_repositorio_analises", return_value=RepositorioConsultaAnalises()):
        cliente = TestClient(app)
        for nome, foto_id in fotos.items():
            resposta = cliente.get(f"/api/fotografias/{foto_id}/analise", headers=cabecalho)
            corpo = resposta.json()
            saida["fotos"][nome] = {"http": resposta.status_code, "estado_analise": corpo.get("estado_analise"),
                                    "tarefa": corpo.get("tarefa"), "resultado": corpo.get("resultado")}
        cliente.close()
    saida["sucesso"] = all(f["http"] == 200 and f["estado_analise"] == "concluido" and f["resultado"] for f in saida["fotos"].values())
    print(json.dumps(saida, ensure_ascii=False))
    return saida["sucesso"]


class ResultadoSeguro(unittest.TextTestResult):
    def _exc_info_to_string(self, erro, teste):
        if os.getenv("DETALHAR_FALHAS") == "1":
            return super()._exc_info_to_string(erro, teste)
        return erro[0].__name__ + ": detalhes omitidos para não expor senha, token ou chave."


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "verificar":
        fotos = json.loads(sys.argv[3])
        sys.exit(0 if verificar(sys.argv[2], fotos) else 1)
    conjunto = unittest.defaultTestLoader.loadTestsFromTestCase(TestIntegracaoAnalises)
    resultado = unittest.TextTestRunner(verbosity=2, resultclass=ResultadoSeguro).run(conjunto)
    print(json.dumps({"banco_teste": getattr(TestIntegracaoAnalises, "nome_banco", None),
                      "prefixo_s3": getattr(TestIntegracaoAnalises, "prefixo", None),
                      "testes_executados": resultado.testsRun, "sucesso": resultado.wasSuccessful(),
                      **TestIntegracaoAnalises.resumo}))
    sys.exit(0 if resultado.wasSuccessful() else 1)
