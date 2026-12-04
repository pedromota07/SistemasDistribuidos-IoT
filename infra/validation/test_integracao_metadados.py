"""Integração real da Etapa 3: PostgreSQL + SeaweedFS de prova + sensores do InfluxDB remoto
(somente leitura) + InfluxDB de metadados EFÊMERO e isolado (escrita com token de escopo limitado).

Executado por scripts/validar_metadados_influx.py. Nada é gravado no bucket de sensores; o banco
de prova e os objetos de prova são mantidos como evidência, como nas demais validações.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/auth-api"))
from fastapi.testclient import TestClient
from PIL import Image
from psycopg import sql
import psycopg

from auth_service.armazenamento_fotografias import (
    SEGREDO_ESCRITA, SEGREDO_LEITURA, ArmazenamentoFotografias, ConfiguracaoArmazenamento, Credencial,
)
from auth_service.banco_dados import RepositorioUsuarios, conectar_banco, obter_repositorio
from auth_service.cliente_influxdb import ClienteInfluxLeitura, ConfiguracaoLeitura
from auth_service.consulta_sensores import IntervaloConsulta, instante_em_nanos
from auth_service.destino_metadados_influx import DestinoMetadadosInflux, FalhaDestino, MEDICAO, conferir, obter_destino
from auth_service.limitacao import LimitadorTentativas, obter_limitador
from auth_service.main import app
from auth_service.migracoes import aplicar_migracoes
from auth_service.politica_temporal import PoliticaTemporal
from auth_service.repositorio_fotografias import RepositorioFotografias
from auth_service.senhas import gerar_hash_senha
from auth_service.servico_fotografias import ServicoFotografias
from auth_service.sincronizacao_metadados import RepositorioAssociacoes, SincronizadorMetadados
from auth_service.tokens import ConfiguracaoUsuarios, configuracao_usuarios

BUCKET_S3 = os.getenv("BUCKET_FOTOGRAFIAS", "fotos-dev")
ENDPOINT = os.getenv("ENDPOINT_S3_FOTOGRAFIAS", "http://seaweedfs:8333")
EVIDENCIAS = {}


def jpeg(cor=(35, 145, 60)):
    fluxo = BytesIO()
    Image.new("RGB", (128, 96), cor).save(fluxo, format="JPEG")
    return fluxo.getvalue()


def contar_pontos(destino, foto_id):
    """Quantas séries e pontos existem para a foto no bucket de metadados (todas as versões)."""
    consulta = (f'from(bucket: {json.dumps(destino.configuracao.bucket)}) |> range(start: 0)\n'
                f'  |> filter(fn: (r) => r._measurement == "{MEDICAO}" and r.foto_id == {json.dumps(foto_id)})\n'
                '  |> filter(fn: (r) => r._field == "natureza") |> group() |> count()')
    corpo = json.dumps({"query": consulta, "type": "flux", "dialect": {"header": True, "annotations": []}}).encode()
    _, conteudo = destino._requisitar("/api/v2/query", {"org": destino.configuracao.organizacao}, corpo,
                                      "application/json", "application/csv", leitura=True)
    linhas = [linha for linha in conteudo.decode().splitlines() if linha and not linha.startswith(",result")]
    return int(linhas[0].rsplit(",", 1)[1]) if linhas else 0


class TestIntegracaoMetadados(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nome_banco = "teste_metadados_" + uuid.uuid4().hex[:12]
        cls.prefixo = "testes/" + uuid.uuid4().hex[:12] + "/originais"
        print(f"Banco de prova: {cls.nome_banco} | prefixo S3: {cls.prefixo}", flush=True)
        conexao = conectar_banco(migracao=True)
        conexao.autocommit = True
        try:
            conexao.execute(sql.SQL("CREATE DATABASE {} OWNER metadata_admin").format(sql.Identifier(cls.nome_banco)))
        finally:
            conexao.close()
        cls.ambiente = patch.dict(os.environ, {"NOME_BANCO_METADADOS": cls.nome_banco})
        cls.ambiente.start()
        with conectar_banco(migracao=True) as conexao:
            conexao.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(cls.nome_banco)))
            conexao.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO metadata_app").format(sql.Identifier(cls.nome_banco)))
            conexao.execute("CREATE SCHEMA app; GRANT USAGE ON SCHEMA app TO metadata_app")
            cls.migracoes = aplicar_migracoes(conexao)
            cls.migracoes_repetidas = aplicar_migracoes(conexao)
        cls.usuarios = RepositorioUsuarios()
        cls.senha = secrets.token_hex(16)
        cls.usuarios.criar("admin_meta", gerar_hash_senha(cls.senha), "administrador")
        cls.usuarios.criar("cliente_meta", gerar_hash_senha(cls.senha), "cliente")
        app.dependency_overrides[obter_repositorio] = lambda: cls.usuarios
        app.dependency_overrides[configuracao_usuarios] = lambda: ConfiguracaoUsuarios(secrets.token_hex(32), audiencia="pessoas-teste-meta")
        cls.configuracao_jwt = app.dependency_overrides[configuracao_usuarios]()
        app.dependency_overrides[configuracao_usuarios] = lambda: cls.configuracao_jwt
        app.dependency_overrides[obter_limitador] = lambda: LimitadorTentativas(limite=1000)
        configuracao_s3 = ConfiguracaoArmazenamento(ENDPOINT, BUCKET_S3, cls.prefixo, Credencial.de_arquivo(SEGREDO_ESCRITA),
                                                    Credencial.de_arquivo(SEGREDO_LEITURA))
        cls.politica = PoliticaTemporal.ambiente()
        cls.servico = ServicoFotografias(RepositorioFotografias(), ArmazenamentoFotografias(configuracao_s3))
        cls.substituicoes = [patch("auth_service.rotas_fotografias.obter_servico_fotografias", side_effect=lambda: cls.servico),
                             patch("auth_service.rotas_associacao.obter_servico_fotografias", side_effect=lambda: cls.servico)]
        for item in cls.substituicoes:
            item.start()
        cls.repositorio = RepositorioAssociacoes()
        cls.destino = obter_destino()

    @classmethod
    def tearDownClass(cls):
        for item in cls.substituicoes:
            item.stop()
        app.dependency_overrides.clear()
        cls.ambiente.stop()
        print("EVIDENCIAS " + json.dumps(EVIDENCIAS, sort_keys=True), flush=True)

    def setUp(self):
        self.http = TestClient(app)

    def tearDown(self):
        self.http.close()

    def entrar(self, nome):
        resposta = self.http.post("/autenticacao/entrar", json={"nome_usuario": nome, "senha": self.senha})
        self.assertEqual(resposta.status_code, 200)
        return {"Authorization": "Bearer " + resposta.json()["access_token"]}

    def capturar(self, segundos_atras, cor=(35, 145, 60), chave=None, horario=True):
        instante = datetime.now(timezone.utc) - timedelta(seconds=segundos_atras)
        cabecalho = self.entrar("admin_meta")
        if horario:
            cabecalho["X-Horario-Captura-Declarado"] = instante.astimezone(timezone(timedelta(hours=-3))).isoformat(timespec="milliseconds")
        if chave:
            cabecalho["Idempotency-Key"] = chave
        resposta = self.http.post("/api/fotografias", headers=cabecalho, files={"arquivo": ("c.jpg", jpeg(cor), "image/jpeg")})
        self.assertIn(resposta.status_code, (200, 201), resposta.text)
        return resposta.json()

    def linhas(self, foto_id):
        return self.repositorio.obter(foto_id)

    def sincronizador(self, **extras):
        return SincronizadorMetadados(self.repositorio, self.politica, **extras)

    def processar_foto(self, foto_id, sincronizador=None):
        """Processa até a foto indicada sair de 'pendente' disponível."""
        sincronizador = sincronizador or self.sincronizador()
        for _ in range(20):
            estado = sincronizador.processar_proxima()
            linha = next(l for l in self.linhas(foto_id) if l["versao_politica"] == self.politica.versao)
            if linha["estado"] != "pendente" or linha["proxima_execucao"] > datetime.now(timezone.utc) or estado is None:
                return linha
        return linha

    def test_01_migracao_009_aditiva_privilegios(self):
        self.assertTrue(self.migracoes[9] and not any(self.migracoes_repetidas.values()))
        with conectar_banco(migracao=True) as conexao:
            privilegios = conexao.execute(
                "SELECT has_table_privilege('metadata_app','app.associacoes_temporais','DELETE') AS app_excluir, "
                "has_column_privilege('metadata_app','app.associacoes_temporais','foto_id','UPDATE') AS app_foto, "
                "has_table_privilege('metadata_worker','app.associacoes_temporais','SELECT') AS worker_ler").fetchone()
        self.assertEqual(dict(privilegios), {"app_excluir": False, "app_foto": False, "worker_ler": False})
        EVIDENCIAS["migracoes"] = sorted(self.migracoes)

    def test_02_upload_cria_outbox_na_mesma_transacao_e_replay_nao_duplica(self):
        chave = "meta-" + uuid.uuid4().hex
        foto = self.capturar(self.politica.tolerancia_segundos + self.politica.espera_estabilizacao_segundos + 5, chave=chave)
        linhas = self.linhas(foto["foto_id"])
        self.assertEqual([(l["versao_politica"], l["estado"]) for l in linhas], [(self.politica.versao, "pendente")])
        # Mesma chave e bytes com outro horário → 409; o registro e a outbox continuam únicos.
        cabecalho = {**self.entrar("admin_meta"), "Idempotency-Key": chave,
                     "X-Horario-Captura-Declarado": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}
        repetida = self.http.post("/api/fotografias", headers=cabecalho, files={"arquivo": ("c.jpg", jpeg(), "image/jpeg")})
        self.assertEqual((repetida.status_code, repetida.json()["detail"]["codigo"]), (409, "idempotencia_conflitante"))
        self.assertEqual(len(self.linhas(foto["foto_id"])), 1)
        type(self).foto_principal = foto

    def test_03_associacao_com_leituras_reais_e_persistencia_verificada(self):
        foto = self.foto_principal
        linha = self.processar_foto(foto["foto_id"])
        self.assertEqual(linha["estado"], "sincronizado", linha["erro_codigo"])
        snapshot = linha["resultado"]
        self.assertEqual(snapshot["horario"]["confiabilidade"], "declarado_navegador")
        self.assertEqual(snapshot["horario"]["instante_referencia"][:19], foto["captura_declarada_utc"][:19])
        encontradas = {t: g for t, g in snapshot["grandezas"].items() if g["estado"] == "correspondencia_encontrada"}
        self.assertEqual(set(encontradas), {"temperatura", "umidade", "pressao"}, snapshot["grandezas"])
        # Cada leitura associada existe no InfluxDB remoto com o mesmo instante, valor e sensor.
        configuracao = ConfiguracaoLeitura.ambiente()
        for tipo, item in encontradas.items():
            instante = instante_em_nanos(item["instante_leitura"])
            brutas = ClienteInfluxLeitura(configuracao).consultar_medicoes(IntervaloConsulta(instante, instante + 1))
            iguais = [b for b in brutas if b["campo"] == item["campo"] and b["valor"] == item["valor"]
                      and b["marcadores"].get("sensor_id") == item["sensor_id"] and b["marcadores"].get("unidade") == item["unidade"]]
            self.assertTrue(iguais, tipo)
            self.assertLessEqual(abs(item["diferenca_segundos"]), self.politica.tolerancia_segundos)
        pontos = self.destino.ler(foto["foto_id"], snapshot["versao_politica"], int(snapshot["instante_ponto_ns"]))
        self.assertTrue(conferir(snapshot, pontos))
        self.assertEqual(contar_pontos(self.destino, foto["foto_id"]), 4)
        EVIDENCIAS["associacao_real"] = {t: {k: g[k] for k in ("sensor_id", "unidade", "valor", "instante_leitura", "diferenca_segundos")}
                                         for t, g in encontradas.items()}
        EVIDENCIAS["instante_captura"] = snapshot["horario"]["instante_referencia"]
        EVIDENCIAS["versao_politica"] = snapshot["versao_politica"]

    def test_04_regravacao_do_mesmo_snapshot_e_idempotente(self):
        foto = self.foto_principal
        snapshot = next(l for l in self.linhas(foto["foto_id"]) if l["estado"] == "sincronizado")["resultado"]
        self.destino.gravar(snapshot)
        self.destino.gravar(snapshot)
        self.assertEqual(contar_pontos(self.destino, foto["foto_id"]), 4)

    def test_05_influx_indisponivel_e_recuperacao_sem_perda(self):
        foto = self.capturar(self.politica.tolerancia_segundos + self.politica.espera_estabilizacao_segundos + 5, cor=(200, 30, 30))

        def destino_fora():
            with patch.dict(os.environ, {"URL_INFLUX_METADADOS": "http://influxdb-inexistente:8086"}):
                return obter_destino()
        linha = self.processar_foto(foto["foto_id"], self.sincronizador(destino=destino_fora))
        self.assertEqual((linha["estado"], linha["erro_codigo"]), ("pendente", "destino_indisponivel"))
        self.assertIsNotNone(linha["resultado"])
        arquivo = self.http.get(f"/api/fotografias/{foto['foto_id']}/arquivo", headers=self.entrar("cliente_meta"))
        self.assertEqual(arquivo.status_code, 200)            # a foto e o original seguem disponíveis
        with conectar_banco() as conexao:                     # pula a espera de nova tentativa (30 s)
            conexao.execute("UPDATE app.associacoes_temporais SET proxima_execucao=now() WHERE foto_id=%s", (foto["foto_id"],))
        recuperada = self.processar_foto(foto["foto_id"])
        self.assertEqual(recuperada["estado"], "sincronizado")
        self.assertEqual(recuperada["resultado"], linha["resultado"])
        EVIDENCIAS["recuperacao"] = {"erro": linha["erro_codigo"], "tentativas": recuperada["tentativas"]}

    def test_06_falha_entre_influx_e_confirmacao_e_reinicio_do_processo(self):
        foto = self.capturar(self.politica.tolerancia_segundos + self.politica.espera_estabilizacao_segundos + 5, cor=(30, 30, 200))
        sincronizador = self.sincronizador()
        with patch.object(RepositorioAssociacoes, "concluir", side_effect=psycopg.OperationalError("queda simulada")):
            self.assertEqual(sincronizador.processar_proxima(), "banco_indisponivel")
        self.assertEqual(contar_pontos(self.destino, foto["foto_id"]), 4)   # o InfluxDB já aceitou
        with conectar_banco() as conexao:                     # reinício: a reserva expira
            conexao.execute("UPDATE app.associacoes_temporais SET reserva_expira_em=now() - interval '1 second' "
                            "WHERE foto_id=%s", (foto["foto_id"],))
        processo = subprocess.run([sys.executable, "-B", "-m", "auth_service.sincronizacao_metadados", "--uma-vez"],
                                  capture_output=True, text=True, timeout=180, env=os.environ,
                                  cwd=str(Path(__file__).resolve().parents[2] / "services/auth-api"))
        self.assertEqual(processo.returncode, 0, processo.stderr[-500:])
        linha = self.linhas(foto["foto_id"])[0]
        self.assertEqual(linha["estado"], "sincronizado")
        self.assertEqual(contar_pontos(self.destino, foto["foto_id"]), 4)
        EVIDENCIAS["reinicio_processo"] = processo.stdout.strip().splitlines()[-1]

    def test_07_concorrencia_um_unico_registro_logico(self):
        foto = self.capturar(self.politica.tolerancia_segundos + self.politica.espera_estabilizacao_segundos + 5, cor=(90, 90, 90))
        barreira, resultados = threading.Barrier(3), []

        def rodar():
            barreira.wait()
            resultados.append(self.sincronizador().processar_proxima())
        fios = [threading.Thread(target=rodar) for _ in range(3)]
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join()
        self.assertEqual(resultados.count("sincronizado"), 1, resultados)
        self.assertEqual(self.linhas(foto["foto_id"])[0]["estado"], "sincronizado")
        self.assertEqual(contar_pontos(self.destino, foto["foto_id"]), 4)

    def test_08_sem_horario_nao_gera_associacao_falsa(self):
        foto = self.capturar(0, cor=(10, 200, 200), horario=False)
        linha = self.processar_foto(foto["foto_id"])
        self.assertEqual((linha["estado"], linha["resultado"]["estado"]), ("sincronizado", "horario_nao_utilizavel"))
        self.assertTrue(all(g["estado"] == "horario_nao_utilizavel" for g in linha["resultado"]["grandezas"].values()))
        pontos = self.destino.ler(foto["foto_id"], linha["versao_politica"], int(linha["resultado"]["instante_ponto_ns"]))
        self.assertNotIn("valor_leitura", pontos["temperatura"])

    def test_09_nova_politica_gera_nova_versao_sem_apagar_a_anterior(self):
        foto = self.foto_principal
        estreita = PoliticaTemporal(1, True, self.politica.espera_estabilizacao_segundos)
        self.assertGreaterEqual(self.repositorio.reconciliar(estreita.versao), 1)
        sincronizador = SincronizadorMetadados(self.repositorio, estreita)
        for _ in range(10):
            if sincronizador.processar_proxima() is None:
                break
        versoes = {l["versao_politica"]: l for l in self.linhas(foto["foto_id"])}
        self.assertEqual(set(versoes), {self.politica.versao, estreita.versao})
        self.assertEqual(versoes[self.politica.versao]["estado"], "sincronizado")
        estados = {t: g["estado"] for t, g in versoes[estreita.versao]["resultado"]["grandezas"].items()}
        EVIDENCIAS["tolerancia_1s"] = estados
        self.assertEqual(contar_pontos(self.destino, foto["foto_id"]), 8)

    def test_10_api_e_autorizacao(self):
        foto = self.foto_principal
        caminho = f"/api/fotografias/{foto['foto_id']}/associacao-ambiental"
        self.assertEqual(self.http.get(caminho).status_code, 401)
        corpo = self.http.get(caminho, params={"verificar_influx": "true"}, headers=self.entrar("cliente_meta")).json()
        self.assertEqual((corpo["sincronizacao"]["estado"], corpo["persistencia_influx"]["verificacao"]),
                         ("sincronizado", "confirmada"))
        self.assertEqual(len(corpo["versoes_anteriores"]), 1)
        captura = datetime.fromisoformat(foto["captura_declarada_utc"].replace("Z", "+00:00"))
        inicio = (captura - timedelta(minutes=2)).isoformat()
        fim = (captura + timedelta(minutes=2)).isoformat()
        historico = self.http.get("/api/historico-integrado", headers=self.entrar("cliente_meta"),
                                  params={"inicio": inicio, "fim": fim, "tolerancia_segundos": self.politica.tolerancia_segundos}).json()
        correspondencia = next(c for c in historico["correspondencias"] if c["foto_id"] == foto["foto_id"])
        self.assertEqual(correspondencia["confiabilidade_horario"], "declarado_navegador")
        self.assertEqual(historico["sincronizacao"]["fotos"][foto["foto_id"]]["estado"], "sincronizado")
        persistida = corpo["associacao"]["grandezas"]["temperatura"]
        ao_vivo = correspondencia["leituras"]["temperature"]
        self.assertEqual((ao_vivo["instante"], ao_vivo["valor"]), (persistida["instante_leitura"], persistida["valor"]))

    def test_11_snapshot_imutavel_e_sem_exclusao(self):
        foto_id = self.foto_principal["foto_id"]
        with self.assertRaises(psycopg.errors.RaiseException), conectar_banco() as conexao:
            conexao.execute("UPDATE app.associacoes_temporais SET resultado='{}'::jsonb WHERE foto_id=%s", (foto_id,))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), conectar_banco() as conexao:
            conexao.execute("DELETE FROM app.associacoes_temporais WHERE foto_id=%s", (foto_id,))

    def test_12_escopos_reais_escrita_nao_le_e_leitura_nao_grava(self):
        """Como em produção: o token de escrita não comprova nada sozinho e o de leitura não grava."""
        configuracao = self.destino.configuracao
        so_escrita = DestinoMetadadosInflux(replace(configuracao, token="", token_leitura=configuracao.token))
        with self.assertRaises(FalhaDestino) as contexto:
            so_escrita.ler(self.foto_principal["foto_id"], self.politica.versao, 0)
        codigo_leitura = contexto.exception.codigo
        self.assertIn(codigo_leitura, ("acesso_leitura_recusado", "bucket_inacessivel_leitura"))
        so_leitura = DestinoMetadadosInflux(replace(configuracao, token=configuracao.token_leitura, token_leitura=""))
        snapshot = next(l for l in self.linhas(self.foto_principal["foto_id"])
                        if l["versao_politica"] == self.politica.versao)["resultado"]
        with self.assertRaises(FalhaDestino) as contexto:
            so_leitura.gravar(snapshot)
        codigo_escrita = contexto.exception.codigo
        self.assertIn(codigo_escrita, ("acesso_destino_recusado", "bucket_destino_inexistente"))
        # API: só a credencial de leitura é carregada.
        api = obter_destino(exigir_escrita=False).configuracao
        self.assertEqual((api.escrita_configurada, api.leitura_configurada), (False, True))
        EVIDENCIAS["escopos"] = {"token_escrita_lendo": codigo_leitura, "token_leitura_gravando": codigo_escrita}


class ResultadoSeguro(unittest.TextTestResult):
    def _exc_info_to_string(self, erro, teste):
        texto = super()._exc_info_to_string(erro, teste)
        valores = [os.getenv("TOKEN_INFLUX_LEITURA")]
        for arquivo in ("/run/secrets/influx_metadados_escrita", "/run/secrets/influx_metadados_leitura"):
            try:
                valores.append(Path(arquivo).read_text(encoding="utf-8").strip())
            except OSError:
                pass
        for valor in valores:
            if valor:
                texto = texto.replace(valor, "<omitido>")
        return texto


if __name__ == "__main__":
    resultado = unittest.TextTestRunner(verbosity=2, resultclass=ResultadoSeguro).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(TestIntegracaoMetadados))
    sys.exit(0 if resultado.wasSuccessful() else 1)
