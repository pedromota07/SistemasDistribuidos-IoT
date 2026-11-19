"""Integração ASGI/PostgreSQL real em banco exclusivo, preservado após os testes."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/auth-api"))
from fastapi.testclient import TestClient
from psycopg import sql
import psycopg

from auth_service.administracao import criar_primeiro_administrador
from auth_service.banco_dados import conectar_banco, RepositorioUsuarios, obter_repositorio
from auth_service.limitacao import LimitadorTentativas, obter_limitador
from auth_service.main import app, configuracao
from auth_service.migracoes import aplicar_migracao
from auth_service.senhas import gerar_hash_senha, verificar_senha
from auth_service.tokens import Configuracao, ConfiguracaoUsuarios, configuracao_usuarios, emitir_token_usuario
from auth_service.usuarios import AdministradorExistente, CriacaoUsuario, UsuarioDuplicado


class TestIntegracaoUsuarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nome_banco = "teste_usuarios_" + uuid.uuid4().hex
        print("Banco isolado criado para provas, sem remoção posterior: " + cls.nome_banco, flush=True)
        with conectar_banco(migracao=True) as conexao:
            cls.provas_anteriores = conexao.execute("SELECT * FROM infra_validation.probes ORDER BY run_id").fetchall()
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
            conexao.execute("CREATE SCHEMA infra_validation; CREATE TABLE infra_validation.probes (identificador integer PRIMARY KEY, marcador text NOT NULL)")
            conexao.execute("INSERT INTO infra_validation.probes VALUES (1,'preservar-dado-preexistente')")
            cls.primeira_aplicacao = aplicar_migracao(conexao)
            cls.segunda_aplicacao = aplicar_migracao(conexao)
        cls.repositorio = RepositorioUsuarios()
        cls.senha_administrador = secrets.token_hex(16)
        cls.administrador = criar_primeiro_administrador(cls.repositorio, CriacaoUsuario(
            nome_usuario="administrador_teste", senha=cls.senha_administrador))
        cls.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32), audiencia="pessoas-teste-isolado")
        cls.configuracao_servico = Configuracao("servico-teste", secrets.token_hex(32), secrets.token_hex(64), "emissor-teste", "servico-teste")
        app.dependency_overrides[obter_repositorio] = lambda: cls.repositorio
        app.dependency_overrides[configuracao_usuarios] = lambda: cls.configuracao_humana
        app.dependency_overrides[configuracao] = lambda: cls.configuracao_servico
        cls.limitador = LimitadorTentativas(limite=1000)
        app.dependency_overrides[obter_limitador] = lambda: cls.limitador

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        cls.ambiente.stop()
        with conectar_banco(migracao=True) as conexao:
            assert cls.provas_anteriores == conexao.execute("SELECT * FROM infra_validation.probes ORDER BY run_id").fetchall()
        print("Provas anteriores da infraestrutura preservadas; banco de testes mantido.", flush=True)

    def setUp(self):
        self.cliente = TestClient(app)

    def tearDown(self):
        self.cliente.close()

    def entrar(self, nome_usuario, senha):
        resposta = self.cliente.post("/autenticacao/entrar", json={"nome_usuario": nome_usuario, "senha": senha})
        self.assertEqual(resposta.status_code, 200)
        return {"Authorization": "Bearer " + resposta.json()["access_token"]}

    def nova_conta(self, papel="cliente"):
        senha = secrets.token_hex(16)
        usuario = self.repositorio.criar("pessoa_" + uuid.uuid4().hex[:12], gerar_hash_senha(senha), papel)
        return usuario, senha

    def test_migracao_reexecucao_e_preservacao(self):
        self.assertTrue(self.primeira_aplicacao)
        self.assertFalse(self.segunda_aplicacao)
        with conectar_banco(migracao=True) as conexao:
            self.assertEqual(conexao.execute("SELECT marcador FROM infra_validation.probes WHERE identificador=1").fetchone()["marcador"], "preservar-dado-preexistente")
            self.assertEqual(conexao.execute("SELECT count(*) AS total FROM app.migracoes").fetchone()["total"], 1)
        with tempfile.TemporaryDirectory() as diretorio:
            # Mesmo número de versão (002), conteúdo diferente: precisa bloquear.
            caminho = Path(diretorio) / "002_criar_usuarios.sql"
            caminho.write_text("SELECT 1", encoding="utf-8")
            with conectar_banco(migracao=True) as conexao, self.assertRaises(ValueError):
                aplicar_migracao(conexao, caminho)

    def test_bootstrap_administrador_e_duplicacao(self):
        self.assertEqual(self.administrador["papel"], "administrador")
        with self.assertRaises(AdministradorExistente):
            criar_primeiro_administrador(self.repositorio, CriacaoUsuario(nome_usuario="outro_admin", senha=secrets.token_hex(16)))
        self.assertIsNone(self.repositorio.obter_por_login("outro_admin"))

    def test_persistencia_normalizacao_unicidade_e_hash(self):
        usuario, senha = self.nova_conta()
        outra_conexao = RepositorioUsuarios()
        persistido = outra_conexao.obter_por_login(" " + usuario["nome_usuario"].upper() + " ")
        self.assertTrue(persistido["identificador"] == usuario["identificador"])
        self.assertTrue(verificar_senha(senha, persistido["senha_hash"]))
        self.assertTrue(persistido["senha_hash"] != senha)
        with self.assertRaises(UsuarioDuplicado):
            self.repositorio.criar(usuario["nome_usuario"].upper(), persistido["senha_hash"])

    def test_api_admin_cliente_e_dados_publicos(self):
        cabecalho_admin = self.entrar("administrador_teste", self.senha_administrador)
        nome_usuario = "api_" + uuid.uuid4().hex[:12]
        senha = secrets.token_hex(16)
        resposta = self.cliente.post("/usuarios", headers=cabecalho_admin,
                                     json={"nome_usuario": nome_usuario, "senha": senha})
        self.assertEqual(resposta.status_code, 201)
        self.assertNotIn("senha_hash", resposta.json())
        cabecalho_cliente = self.entrar(nome_usuario, senha)
        proprio = self.cliente.get("/usuarios/eu", headers=cabecalho_cliente)
        self.assertEqual(proprio.status_code, 200)
        self.assertEqual(proprio.json()["nome_usuario"], nome_usuario)
        self.assertNotIn("senha_hash", proprio.json())
        proibida = self.cliente.post("/usuarios", headers=cabecalho_cliente,
                                    json={"nome_usuario": "nao_criar", "senha": senha, "papel": "administrador"})
        self.assertEqual(proibida.status_code, 403)
        self.assertIsNone(self.repositorio.obter_por_login("nao_criar"))

    def test_desativacao_revoga_token_e_login(self):
        usuario, senha = self.nova_conta()
        cabecalho = self.entrar(usuario["nome_usuario"], senha)
        cabecalho_admin = self.entrar("administrador_teste", self.senha_administrador)
        for ativo in (False, True):
            resposta = self.cliente.patch("/usuarios/" + str(usuario["identificador"]), headers=cabecalho_admin,
                                         json={"ativo": ativo, "papel": "cliente"})
            self.assertEqual(resposta.status_code, 200)
            self.assertEqual(self.cliente.get("/usuarios/eu", headers=cabecalho).status_code, 401)
            if not ativo:
                self.assertEqual(self.cliente.post("/autenticacao/entrar", json={"nome_usuario": usuario["nome_usuario"], "senha": senha}).status_code, 401)
        self.entrar(usuario["nome_usuario"], senha)

    def test_mudanca_de_papel_revoga_e_restringe(self):
        usuario, senha = self.nova_conta("administrador")
        cabecalho_antigo = self.entrar(usuario["nome_usuario"], senha)
        self.repositorio.alterar_estado(usuario["identificador"], True, "cliente")
        self.assertEqual(self.cliente.get("/usuarios/eu", headers=cabecalho_antigo).status_code, 401)
        cabecalho_atual = self.entrar(usuario["nome_usuario"], senha)
        self.assertEqual(self.cliente.post("/usuarios", headers=cabecalho_atual,
                                          json={"nome_usuario": "negado", "senha": senha}).status_code, 403)

    def test_conta_operacional_sem_ddl_exclusao_ou_superusuario(self):
        with conectar_banco() as conexao:
            privilegios = conexao.execute("SELECT rolsuper,rolcreatedb,rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone()
            self.assertTrue(not any(privilegios.values()))
            dados = conexao.execute("SELECT has_schema_privilege('app','CREATE') AS criar, has_table_privilege('app.usuarios','DELETE') AS excluir, has_table_privilege('app.migracoes','UPDATE') AS migrar").fetchone()
            self.assertTrue(not any(dados.values()))

    def test_consulta_sensores_com_login_real_e_fonte_local_de_teste(self):
        """Login no PostgreSQL isolado → rota → adaptador real → InfluxDB simulado em loopback."""
        recebidos = []
        dados_csv = (Path(__file__).resolve().parents[2] / "services/auth-api/tests/dados/leituras.csv").read_bytes()

        class FonteLocalTeste(BaseHTTPRequestHandler):
            def do_POST(self):
                corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                recebidos.append((self.command, self.path.split("?")[0], corpo["query"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.end_headers()
                self.wfile.write(dados_csv)

            def log_message(self, format, *args):
                pass

        servidor = ThreadingHTTPServer(("127.0.0.1", 0), FonteLocalTeste)
        tarefa = Thread(target=servidor.serve_forever, daemon=True)
        tarefa.start()
        ambiente_leitura = patch.dict(os.environ, {
            "URL_INFLUX_LEITURA": "http://127.0.0.1:" + str(servidor.server_port),
            "ORGANIZACAO_INFLUX_LEITURA": "organizacao_teste", "BUCKET_INFLUX_LEITURA": "bucket_teste",
            "MEDICAO_INFLUX_LEITURA": "medidas_teste", "TOKEN_INFLUX_LEITURA": secrets.token_hex(32),
        })
        ambiente_leitura.start()
        try:
            # Fusos distintos: [-03:00 21h, +02:00 02h20) equivale a [00:00Z, 00:20Z).
            parametros = {"inicio": "2025-12-31T21:00:00-03:00", "fim": "2026-01-01T02:20:00+02:00"}
            usuario, senha = self.nova_conta()
            for cabecalho in (self.entrar(usuario["nome_usuario"], senha),
                              self.entrar("administrador_teste", self.senha_administrador)):
                resposta = self.cliente.get("/api/sensores/leituras", params=parametros, headers=cabecalho)
                self.assertEqual(resposta.status_code, 200)
                dados = resposta.json()
                self.assertEqual((dados["inicio"], dados["fim"], dados["quantidade"], dados["campos_ausentes"]),
                                 ("2026-01-01T00:00:00Z", "2026-01-01T00:20:00Z", 5, []))
                pressao = next(leitura for leitura in dados["leituras"] if leitura["campo"] == "pressure")
                self.assertEqual((pressao["instante"], pressao["valor"]), ("2026-01-01T00:00:01Z", 101325))
                self.assertIn(None, [leitura["valor"] for leitura in dados["leituras"]])
            self.assertEqual(self.cliente.get("/api/sensores/leituras", params=parametros).status_code, 401)
            self.assertEqual(len(recebidos), 2)
            for metodo, caminho, consulta in recebidos:
                self.assertEqual((metodo, caminho), ("POST", "/api/v2/query"))
                self.assertIn("range(start: 2026-01-01T00:00:00Z, stop: 2026-01-01T00:20:00Z)", consulta)
        finally:
            ambiente_leitura.stop()
            servidor.shutdown()
            servidor.server_close()
            tarefa.join(timeout=2)

    def test_constraints_de_papel_e_login_no_banco(self):
        for nome_usuario, papel in (("INVALIDO", "cliente"), ("papel_invalido", "superadministrador")):
            with self.assertRaises(psycopg.errors.CheckViolation):
                with conectar_banco() as conexao:
                    conexao.execute("INSERT INTO app.usuarios(identificador,nome_usuario,senha_hash,papel) VALUES (%s,%s,%s,%s)",
                                    (uuid.uuid4(), nome_usuario, self.administrador["senha_hash"], papel))



class ResultadoSeguro(unittest.TextTestResult):
    def _exc_info_to_string(self, erro, teste):
        return erro[0].__name__ + ": detalhes omitidos para não expor senha, hash ou token."


if __name__ == "__main__":
    conjunto = unittest.defaultTestLoader.loadTestsFromTestCase(TestIntegracaoUsuarios)
    resultado = unittest.TextTestRunner(verbosity=2, resultclass=ResultadoSeguro).run(conjunto)
    print(json.dumps({"banco_teste": getattr(TestIntegracaoUsuarios, "nome_banco", None),
                      "testes_executados": resultado.testsRun, "sucesso": resultado.wasSuccessful(),
                      "dados_preservados": True}))
    sys.exit(0 if resultado.wasSuccessful() else 1)
