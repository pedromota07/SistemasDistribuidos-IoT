"""Integração real: login no PostgreSQL isolado → API → SeaweedFS (prefixo testes/<uuid>/).

Nada é apagado: o banco de prova, as linhas e os objetos permanecem como evidência.
Modo `verificar <banco> <foto_id> <sha256>` confere persistência após reinício.
"""
from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/auth-api"))
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from PIL import Image
from psycopg import sql
import psycopg

from auth_service.armazenamento_fotografias import (
    SEGREDO_ESCRITA, SEGREDO_LEITURA, ArmazenamentoFotografias, ConfiguracaoArmazenamento, Credencial, criar_cliente_s3,
)
from auth_service.banco_dados import RepositorioUsuarios, conectar_banco, obter_repositorio
from auth_service.limitacao import LimitadorTentativas, obter_limitador
from auth_service.main import app
from auth_service.migracoes import aplicar_migracoes
from auth_service.repositorio_fotografias import RepositorioFotografias
from auth_service.senhas import gerar_hash_senha
from auth_service.servico_fotografias import ServicoFotografias
from auth_service.tokens import ConfiguracaoUsuarios, configuracao_usuarios

ENDPOINT = os.getenv("ENDPOINT_S3_FOTOGRAFIAS", "http://seaweedfs:8333")
BUCKET = os.getenv("BUCKET_FOTOGRAFIAS", "fotos-dev")


def gerar_imagem(formato, exif=None, tamanho=(96, 64)):
    imagem = Image.new("RGB", tamanho, (35, 145, 60))
    parametros = {}
    if exif:
        dados = Image.Exif()
        dados[0x8769] = exif
        parametros["exif"] = dados
    fluxo = BytesIO()
    imagem.save(fluxo, format=formato, **parametros)
    return fluxo.getvalue()


def estado_s3(operacao):
    try:
        operacao()
        return 200
    except ClientError as erro:
        return erro.response["ResponseMetadata"]["HTTPStatusCode"]


def estado_anonimo(caminho, metodo="GET", dados=None):
    try:
        with urlopen(Request(ENDPOINT + caminho, method=metodo, data=dados), timeout=10) as resposta:
            return resposta.status
    except HTTPError as erro:
        return erro.code


class FalhaUmaVez(RepositorioFotografias):
    """Simula queda do PostgreSQL exatamente entre o PUT S3 e o UPDATE final."""

    def __init__(self):
        super().__init__()
        self.falhar = False

    def marcar_armazenada(self, foto_id, versao_objeto=None):
        if self.falhar:
            self.falhar = False
            raise psycopg.OperationalError("queda simulada")
        return super().marcar_armazenada(foto_id, versao_objeto)


class TestIntegracaoFotografias(unittest.TestCase):
    resumo = {}

    @classmethod
    def setUpClass(cls):
        cls.nome_banco = "teste_fotografias_" + uuid.uuid4().hex
        cls.prefixo = "testes/" + uuid.uuid4().hex + "/originais"
        print("Banco isolado: " + cls.nome_banco + " | prefixo S3: " + cls.prefixo, flush=True)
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
            cls.primeira = aplicar_migracoes(conexao)
            cls.segunda = aplicar_migracoes(conexao)
        cls.usuarios = RepositorioUsuarios()
        cls.senha = secrets.token_hex(16)
        cls.administrador = cls.usuarios.criar("admin_fotos", gerar_hash_senha(cls.senha), "administrador")
        cls.cliente_humano = cls.usuarios.criar("cliente_fotos", gerar_hash_senha(cls.senha), "cliente")
        cls.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32), audiencia="pessoas-teste-fotos")
        app.dependency_overrides[obter_repositorio] = lambda: cls.usuarios
        app.dependency_overrides[configuracao_usuarios] = lambda: cls.configuracao_humana
        app.dependency_overrides[obter_limitador] = lambda: LimitadorTentativas(limite=1000)
        cls.configuracao_s3 = ConfiguracaoArmazenamento(ENDPOINT, BUCKET, cls.prefixo,
                                                        Credencial.de_arquivo(SEGREDO_ESCRITA),
                                                        Credencial.de_arquivo(SEGREDO_LEITURA))
        cls.repositorio = FalhaUmaVez()
        cls.servico = ServicoFotografias(cls.repositorio, ArmazenamentoFotografias(cls.configuracao_s3))
        cls.substituicao = patch("auth_service.rotas_fotografias.obter_servico_fotografias", side_effect=lambda: cls.servico)
        cls.substituicao.start()
        cls.leitor = criar_cliente_s3(cls.configuracao_s3, cls.configuracao_s3.leitura)
        cls.escritor = criar_cliente_s3(cls.configuracao_s3, cls.configuracao_s3.escrita)

    @classmethod
    def tearDownClass(cls):
        cls.substituicao.stop()
        app.dependency_overrides.clear()
        cls.ambiente.stop()

    def setUp(self):
        self.cliente = TestClient(app)

    def tearDown(self):
        self.cliente.close()

    def entrar(self, nome):
        resposta = self.cliente.post("/autenticacao/entrar", json={"nome_usuario": nome, "senha": self.senha})
        self.assertEqual(resposta.status_code, 200)
        return {"Authorization": "Bearer " + resposta.json()["access_token"]}

    def enviar(self, conteudo, nome, tipo, cabecalho):
        return self.cliente.post("/api/fotografias", headers=cabecalho, files={"arquivo": (nome, conteudo, tipo)})

    def linha(self, foto_id):
        with conectar_banco() as conexao:
            return conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()

    def objeto(self, chave):
        resposta = self.leitor.get_object(Bucket=BUCKET, Key=chave)
        conteudo = resposta["Body"].read()
        resposta["Body"].close()
        return conteudo, resposta

    def test_01_migracoes_aditivas_e_reexecucao(self):
        # Todas as migrações versionadas (002, 003 e as posteriores, como 004) aplicadas uma vez.
        self.assertTrue({2, 3} <= set(self.primeira) and all(self.primeira.values()))
        self.assertEqual(set(self.segunda), set(self.primeira))
        self.assertFalse(any(self.segunda.values()))

    def test_02_admin_envia_jpeg_com_fuso_e_bytes_identicos_no_s3(self):
        conteudo = gerar_imagem("JPEG", {0x9003: "2026:01:01 21:30:00", 0x9011: "-03:00", 0x9291: "25"})
        resposta = self.enviar(conteudo, "../../evil.jpg", "image/jpeg", self.entrar("admin_fotos"))
        self.assertEqual(resposta.status_code, 201)
        dados = resposta.json()
        resumo = hashlib.sha256(conteudo).hexdigest()
        linha = self.linha(dados["foto_id"])
        self.assertEqual((linha["estado_armazenamento"], linha["estado_analise"], linha["sha256"], linha["tamanho_bytes"]),
                         ("armazenado", "pendente", resumo, len(conteudo)))
        self.assertEqual(linha["chave_objeto"], f"{self.prefixo}/{self.administrador['identificador']}/{dados['foto_id']}.jpg")
        self.assertEqual(linha["capturada_em_utc"], datetime(2026, 1, 2, 0, 30, 0, 250000, tzinfo=timezone.utc))
        self.assertEqual((linha["fonte_horario"], linha["offset_captura"]), ("exif_com_fuso", "-03:00"))
        self.assertNotEqual(linha["enviada_em"], linha["capturada_em_utc"])
        baixado, metadados = self.objeto(linha["chave_objeto"])
        self.assertEqual(baixado, conteudo)
        self.assertEqual(hashlib.sha256(baixado).hexdigest(), resumo)
        self.assertEqual(metadados["Metadata"], {"foto-id": dados["foto_id"], "sha256": resumo})
        self.assertEqual(metadados["ContentType"], "image/jpeg")
        TestIntegracaoFotografias.resumo.update(foto_persistencia=dados["foto_id"], sha256_persistencia=resumo)

    def test_03_cliente_403_no_envio_e_le_metadados_e_original(self):
        conteudo = gerar_imagem("PNG", {0x9003: "2026:01:01 21:30:00"})
        dados = self.enviar(conteudo, "a.png", "image/png", self.entrar("admin_fotos")).json()
        self.assertEqual((dados["fonte_horario"], dados["capturada_em_local"], dados["capturada_em_utc"]),
                         ("exif_sem_fuso", "2026-01-01T21:30:00", None))
        cabecalho_cliente = self.entrar("cliente_fotos")
        antes = self.contar()
        self.assertEqual(self.enviar(conteudo, "a.png", "image/png", cabecalho_cliente).status_code, 403)
        self.assertEqual(self.contar(), antes)
        metadados = self.cliente.get(f"/api/fotografias/{dados['foto_id']}", headers=cabecalho_cliente)
        self.assertEqual(metadados.status_code, 200)
        self.assertNotIn("chave_objeto", metadados.json())
        self.assertNotIn(self.prefixo, metadados.text)
        arquivo = self.cliente.get(f"/api/fotografias/{dados['foto_id']}/arquivo", headers=cabecalho_cliente)
        self.assertEqual((arquivo.status_code, arquivo.content), (200, conteudo))
        self.assertEqual(self.cliente.get(f"/api/fotografias/{dados['foto_id']}/arquivo").status_code, 401)
        self.assertEqual(self.cliente.get(f"/api/fotografias/{uuid.uuid4()}", headers=cabecalho_cliente).status_code, 404)

    def contar(self):
        with conectar_banco() as conexao:
            return conexao.execute("SELECT count(*) AS total FROM app.fotografias").fetchone()["total"]

    def test_04_permissoes_s3_anonimo_leitor_e_escritor(self):
        conteudo = gerar_imagem("JPEG")
        dados = self.enviar(conteudo, "a.jpg", "image/jpeg", self.entrar("admin_fotos")).json()
        chave = self.linha(dados["foto_id"])["chave_objeto"]
        inexistente = f"{self.prefixo}/sonda-exclusao-{uuid.uuid4().hex}.jpg"
        resultados = {
            "anonimo_get": estado_anonimo(f"/{BUCKET}/{chave}"),
            "anonimo_list": estado_anonimo(f"/{BUCKET}?list-type=2"),
            "anonimo_put": estado_anonimo(f"/{BUCKET}/{self.prefixo}/anonimo.jpg", "PUT", b"x"),
            "leitor_put": estado_s3(lambda: self.leitor.put_object(Bucket=BUCKET, Key=f"{self.prefixo}/leitor.jpg", Body=b"x")),
            "leitor_delete_inexistente": estado_s3(lambda: self.leitor.delete_object(Bucket=BUCKET, Key=inexistente)),
            "escritor_get": estado_s3(lambda: self.escritor.get_object(Bucket=BUCKET, Key=chave)),
            "escritor_list": estado_s3(lambda: self.escritor.list_objects_v2(Bucket=BUCKET, Prefix=self.prefixo)),
            "escritor_sobrescrever_condicional": estado_s3(lambda: self.escritor.put_object(
                Bucket=BUCKET, Key=chave, Body=b"x", IfNoneMatch="*")),
            "escritor_criar_bucket": estado_s3(lambda: self.escritor.create_bucket(Bucket="fora-" + uuid.uuid4().hex[:12])),
            "escritor_ler_politica": estado_s3(lambda: self.escritor.get_bucket_policy(Bucket=BUCKET)),
            "escritor_alterar_politica": estado_s3(lambda: self.escritor.put_bucket_policy(Bucket=BUCKET, Policy="{}")),
            "escritor_delete_inexistente": estado_s3(lambda: self.escritor.delete_object(Bucket=BUCKET, Key=inexistente)),
        }
        TestIntegracaoFotografias.resumo["permissoes_s3"] = resultados
        for nome in ("anonimo_get", "anonimo_list", "anonimo_put", "leitor_put", "leitor_delete_inexistente",
                     "escritor_get", "escritor_criar_bucket", "escritor_ler_politica", "escritor_alterar_politica"):
            self.assertEqual(resultados[nome], 403, nome)
        self.assertEqual(resultados["escritor_sobrescrever_condicional"], 412)
        self.assertEqual(self.objeto(chave)[0], conteudo)

    def test_05_falha_sql_apos_s3_e_retomada_idempotente(self):
        cabecalho = {**self.entrar("admin_fotos"), "Idempotency-Key": "integracao-" + uuid.uuid4().hex}
        conteudo = gerar_imagem("JPEG", tamanho=(80, 80))
        self.repositorio.falhar = True
        falha = self.enviar(conteudo, "a.jpg", "image/jpeg", cabecalho)
        self.assertEqual(falha.status_code, 503)
        foto_id = falha.json()["detail"]["foto_id"]
        linha = self.linha(foto_id)
        self.assertEqual(linha["estado_armazenamento"], "reservado")
        self.assertEqual(self.objeto(linha["chave_objeto"])[0], conteudo)
        repeticao = self.enviar(conteudo, "a.jpg", "image/jpeg", cabecalho)
        self.assertEqual((repeticao.status_code, repeticao.json()["foto_id"]), (200, foto_id))
        self.assertEqual(self.linha(foto_id)["estado_armazenamento"], "armazenado")

    def test_06_reconciliacao_com_banco_real(self):
        self.repositorio.falhar = True
        foto_id = self.enviar(gerar_imagem("PNG", tamanho=(70, 70)), "a.png", "image/png",
                              self.entrar("admin_fotos")).json()["detail"]["foto_id"]
        self.assertEqual(self.linha(foto_id)["estado_armazenamento"], "reservado")
        resultado = self.servico.reconciliar_pendentes(idade_minima_segundos=0)
        self.assertGreaterEqual(resultado["concluidas"], 1)
        self.assertEqual(self.linha(foto_id)["estado_armazenamento"], "armazenado")

    def test_07_s3_indisponivel_registra_erro(self):
        configuracao = ConfiguracaoArmazenamento("http://127.0.0.1:9", BUCKET, self.prefixo,
                                                 self.configuracao_s3.escrita, self.configuracao_s3.leitura)
        servico = ServicoFotografias(RepositorioFotografias(), ArmazenamentoFotografias(configuracao))
        with patch("auth_service.rotas_fotografias.obter_servico_fotografias", return_value=servico):
            resposta = self.enviar(gerar_imagem("JPEG"), "a.jpg", "image/jpeg", self.entrar("admin_fotos"))
        self.assertEqual(resposta.status_code, 503)
        linha = self.linha(resposta.json()["detail"]["foto_id"])
        self.assertEqual((linha["estado_armazenamento"], linha["erro_armazenamento"]), ("erro", "armazenamento_indisponivel"))

    def test_08_corrida_com_mesma_chave(self):
        cabecalho = {**self.entrar("admin_fotos"), "Idempotency-Key": "corrida-" + uuid.uuid4().hex}
        conteudo = gerar_imagem("JPEG", tamanho=(90, 90))
        respostas = []

        def enviar():
            cliente = TestClient(app)   # sem lifespan: configuração OAuth2 não é necessária aqui
            try:
                respostas.append(cliente.post("/api/fotografias", headers=cabecalho,
                                              files={"arquivo": ("a.jpg", conteudo, "image/jpeg")}))
            finally:
                cliente.close()
        tarefas = [threading.Thread(target=enviar) for _ in range(4)]
        for tarefa in tarefas:
            tarefa.start()
        for tarefa in tarefas:
            tarefa.join()
        self.assertEqual(sorted(r.status_code for r in respostas), [200, 200, 200, 201])
        self.assertEqual(len({r.json()["foto_id"] for r in respostas}), 1)
        with conectar_banco() as conexao:
            total = conexao.execute("SELECT count(*) AS total FROM app.fotografias WHERE chave_idempotencia=%s",
                                    (cabecalho["Idempotency-Key"],)).fetchone()["total"]
        self.assertEqual(total, 1)

    def test_09_privilegios_minimos_e_integridade_no_banco(self):
        foto_id = self.enviar(gerar_imagem("JPEG"), "a.jpg", "image/jpeg", self.entrar("admin_fotos")).json()["foto_id"]
        with conectar_banco() as conexao:
            privilegios = conexao.execute(
                "SELECT has_table_privilege('app.fotografias','DELETE') AS excluir, "
                "has_column_privilege('app.fotografias','sha256','UPDATE') AS alterar_hash, "
                "has_column_privilege('app.fotografias','estado_analise','UPDATE') AS alterar_analise, "
                "has_schema_privilege('app','CREATE') AS criar").fetchone()
            self.assertTrue(not any(privilegios.values()))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), conectar_banco() as conexao:
            conexao.execute("DELETE FROM app.fotografias WHERE foto_id=%s", (foto_id,))
        with self.assertRaises(psycopg.errors.RaiseException), conectar_banco() as conexao:
            conexao.execute("UPDATE app.fotografias SET estado_armazenamento='reservado', armazenado_em=NULL WHERE foto_id=%s", (foto_id,))
        with self.assertRaises(psycopg.errors.CheckViolation), conectar_banco() as conexao:
            linha = conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()
            novo = uuid.uuid4()
            conexao.execute(
                "INSERT INTO app.fotografias(foto_id,usuario_id,chave_objeto,mime,tamanho_bytes,sha256,largura,altura,"
                "enviada_em,fonte_horario,capturada_em_utc) VALUES (%s,%s,%s,'image/jpeg',1,%s,1,1,now(),'ausente',now())",
                (novo, linha["usuario_id"], f"{self.prefixo}/{linha['usuario_id']}/{novo}.jpg", "0" * 64))
        self.assertEqual(self.linha(foto_id)["estado_armazenamento"], "armazenado")

    def test_10_captura_navegador_migracao_008_e_restricoes(self):
        """Etapa 2: horário declarado pelo navegador em colunas próprias, imutável e coerente."""
        admin = self.entrar("admin_fotos")
        conteudo = gerar_imagem("JPEG", tamanho=(128, 96))
        agora = datetime.now(timezone.utc).replace(microsecond=250000)
        declarado = agora.astimezone(timezone(timedelta(hours=-3))).isoformat(timespec="milliseconds")
        chave = {"Idempotency-Key": "captura-" + uuid.uuid4().hex}
        cabecalho = {**admin, "X-Horario-Captura-Declarado": declarado, **chave}
        resposta = self.enviar(conteudo, "captura-camera.jpg", "image/jpeg", cabecalho)
        self.assertEqual(resposta.status_code, 201)
        dados = resposta.json()
        linha = self.linha(dados["foto_id"])
        self.assertEqual((linha["fonte_horario"], linha["offset_captura_declarada"]), ("navegador_declarado", "-03:00"))
        self.assertEqual(linha["captura_declarada_utc"], agora)
        self.assertIsNone(linha["capturada_em_utc"])
        armazenado, _ = self.objeto(linha["chave_objeto"])
        self.assertEqual(hashlib.sha256(armazenado).hexdigest(), linha["sha256"])
        self.assertEqual(armazenado, conteudo)
        # Repetição idempotente devolve o original; horário diferente é recusado sem alterar a linha.
        self.assertEqual(self.enviar(conteudo, "captura-camera.jpg", "image/jpeg", cabecalho).status_code, 200)
        outro = {**cabecalho, "X-Horario-Captura-Declarado": (agora - timedelta(seconds=5)).isoformat()}
        self.assertEqual(self.enviar(conteudo, "captura-camera.jpg", "image/jpeg", outro).status_code, 409)
        self.assertEqual(self.linha(dados["foto_id"]), linha)
        # EXIF + declaração: contraditório, nada é reservado.
        with conectar_banco() as conexao:
            antes = conexao.execute("SELECT count(*) AS n FROM app.fotografias").fetchone()["n"]
        contraditorio = self.enviar(gerar_imagem("JPEG", {0x9003: "2026:01:01 21:30:00", 0x9011: "-03:00"}),
                                    "a.jpg", "image/jpeg", {**admin, "X-Horario-Captura-Declarado": declarado})
        self.assertEqual((contraditorio.status_code, contraditorio.json()["detail"]["codigo"]),
                         (422, "horario_captura_contraditorio"))
        with conectar_banco() as conexao:
            self.assertEqual(conexao.execute("SELECT count(*) AS n FROM app.fotografias").fetchone()["n"], antes)
            privilegios = conexao.execute(
                "SELECT has_column_privilege('app.fotografias','captura_declarada_utc','UPDATE') AS alterar_utc, "
                "has_column_privilege('app.fotografias','offset_captura_declarada','UPDATE') AS alterar_offset").fetchone()
            self.assertTrue(not any(privilegios.values()))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), conectar_banco() as conexao:
            conexao.execute("UPDATE app.fotografias SET captura_declarada_utc=now() WHERE foto_id=%s", (dados["foto_id"],))
        # Restrições do banco: fonte, colunas de EXIF e colunas declaradas precisam ser coerentes.
        base = ("INSERT INTO app.fotografias(foto_id,usuario_id,chave_objeto,mime,tamanho_bytes,sha256,largura,altura,"
                "enviada_em,fonte_horario,capturada_em_local,offset_captura,capturada_em_utc,captura_declarada_utc,"
                "offset_captura_declarada) VALUES (%s,%s,%s,'image/jpeg',1,%s,1,1,now(),%s,%s,%s,%s,%s,%s)")
        incoerentes = [
            ("navegador_declarado", None, None, None, None, None),                       # sem instante declarado
            ("navegador_declarado", None, None, None, agora, None),                      # sem offset
            ("navegador_declarado", None, None, agora, agora, "-03:00"),                 # declarado como EXIF
            ("ausente", None, None, None, agora, "-03:00"),                              # declarado sem a fonte
            ("navegador_declarado", None, None, None, agora, "-3h"),                     # offset malformado
            ("relogio_servidor", None, None, None, None, None),                          # fonte desconhecida
        ]
        for valores in incoerentes:
            with self.subTest(valores=valores[0]), self.assertRaises(psycopg.errors.CheckViolation), conectar_banco() as conexao:
                novo = uuid.uuid4()
                conexao.execute(base, (novo, linha["usuario_id"], f"{self.prefixo}/{linha['usuario_id']}/{novo}.jpg",
                                       "0" * 64, *valores))
        with conectar_banco() as conexao:
            restricoes = {r["conname"] for r in conexao.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid='app.fotografias'::regclass AND contype='c'").fetchall()}
        self.assertIn("fotografia_fonte_horario_valida", restricoes)
        self.assertIn("fotografia_captura_declarada_consistente", restricoes)
        self.assertNotIn("fotografias_fonte_horario_check", restricoes)


def verificar(nome_banco, foto_id, resumo_esperado):
    """Fase pós-reinício: a linha e o objeto continuam íntegros."""
    os.environ["NOME_BANCO_METADADOS"] = nome_banco
    with conectar_banco() as conexao:
        linha = conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()
    configuracao = ConfiguracaoArmazenamento(ENDPOINT, BUCKET, "verificacao",
                                             Credencial.de_arquivo(SEGREDO_ESCRITA), Credencial.de_arquivo(SEGREDO_LEITURA))
    resposta = criar_cliente_s3(configuracao, configuracao.leitura).get_object(Bucket=BUCKET, Key=linha["chave_objeto"])
    conteudo = resposta["Body"].read()
    sucesso = (linha["estado_armazenamento"] == "armazenado" and linha["sha256"] == resumo_esperado
               and hashlib.sha256(conteudo).hexdigest() == resumo_esperado and len(conteudo) == linha["tamanho_bytes"])
    print(json.dumps({"verificacao_pos_reinicio": sucesso, "banco_teste": nome_banco, "foto_id": foto_id,
                      "sha256": resumo_esperado, "tamanho_bytes": len(conteudo)}))
    return sucesso


class ResultadoSeguro(unittest.TextTestResult):
    def _exc_info_to_string(self, erro, teste):
        return erro[0].__name__ + ": detalhes omitidos para não expor senha, token ou chave."


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "verificar":
        try:
            sys.exit(0 if verificar(*sys.argv[2:]) else 1)
        except Exception as erro:
            raise SystemExit("Verificação falhou: " + type(erro).__name__) from None
    conjunto = unittest.defaultTestLoader.loadTestsFromTestCase(TestIntegracaoFotografias)
    resultado = unittest.TextTestRunner(verbosity=2, resultclass=ResultadoSeguro).run(conjunto)
    print(json.dumps({"banco_teste": getattr(TestIntegracaoFotografias, "nome_banco", None),
                      "prefixo_s3": getattr(TestIntegracaoFotografias, "prefixo", None),
                      "testes_executados": resultado.testsRun, "sucesso": resultado.wasSuccessful(),
                      **TestIntegracaoFotografias.resumo}))
    sys.exit(0 if resultado.wasSuccessful() else 1)
