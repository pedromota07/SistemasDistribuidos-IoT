"""Regras humanas e regressões HTTP em memória, sem serviços externos."""
from datetime import datetime, timedelta, timezone
import secrets
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
import jwt
import psycopg

from auth_service.main import app, configuracao
from auth_service.banco_dados import obter_repositorio
from auth_service.limitacao import LimitadorTentativas, LimiteExcedido, obter_limitador
from auth_service.senhas import gerar_hash_senha, verificar_senha
from auth_service.tokens import Configuracao, ConfiguracaoUsuarios, configuracao_usuarios, emitir_token, emitir_token_usuario
from auth_service.usuarios import UsuarioDuplicado


class RepositorioMemoria:
    def __init__(self):
        self.usuarios = {}

    def obter_por_login(self, nome_usuario):
        return next((usuario for usuario in self.usuarios.values() if usuario["nome_usuario"] == nome_usuario), None)

    def obter_por_identificador(self, identificador):
        return self.usuarios.get(str(identificador))

    def criar(self, nome_usuario, senha_hash, papel="cliente"):
        if self.obter_por_login(nome_usuario):
            raise UsuarioDuplicado()
        usuario = {"identificador": str(uuid.uuid4()), "nome_usuario": nome_usuario,
                   "senha_hash": senha_hash, "papel": papel, "ativo": True, "versao_token": 1,
                   "criado_em": datetime.now(timezone.utc), "atualizado_em": datetime.now(timezone.utc)}
        self.usuarios[usuario["identificador"]] = usuario
        return usuario

    def alterar_estado(self, identificador, ativo, papel):
        usuario = self.obter_por_identificador(identificador)
        if usuario:
            usuario.update(ativo=ativo, papel=papel, versao_token=usuario["versao_token"] + 1)
        return usuario


class TestSenhas(unittest.TestCase):
    def test_hash_tem_sal_aleatorio_e_custo_doze(self):
        senha = secrets.token_hex(16)
        primeiro = gerar_hash_senha(senha)
        segundo = gerar_hash_senha(senha)
        self.assertTrue(primeiro != segundo and primeiro.startswith("$2b$12$"))
        self.assertTrue(verificar_senha(senha, primeiro))
        self.assertFalse(verificar_senha("incorreta", primeiro))

    def test_limite_de_bytes_nao_trunca_unicode(self):
        senha = "á" * 36
        resumo = gerar_hash_senha(senha)
        self.assertTrue(verificar_senha(senha, resumo))
        self.assertFalse(verificar_senha(senha + "x", resumo))
        with self.assertRaises(ValueError):
            gerar_hash_senha(senha + "x")

    def test_rejeita_senha_curta_e_hash_invalido(self):
        with self.assertRaises(ValueError):
            gerar_hash_senha("curta")
        self.assertFalse(verificar_senha("qualquer", "inválido"))


class TestLimitacao(unittest.TestCase):
    def test_janela_e_capacidade_limitadas(self):
        momento = [0]
        limitador = LimitadorTentativas(limite=2, capacidade=1, relogio=lambda: momento[0])
        limitador.registrar("origem")
        limitador.registrar("origem")
        with self.assertRaises(LimiteExcedido):
            limitador.registrar("origem")
        with self.assertRaises(LimiteExcedido):
            limitador.registrar("outra")
        momento[0] = 60
        limitador.registrar("outra")
        self.assertEqual(len(limitador.registros), 1)


class TestAutenticacaoHumana(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.senha = secrets.token_hex(16)
        cls.resumo_senha = gerar_hash_senha(cls.senha)

    def setUp(self):
        self.repositorio = RepositorioMemoria()
        self.administrador = self.repositorio.criar("administrador", self.resumo_senha, "administrador")
        self.usuario = self.repositorio.criar("cliente", self.resumo_senha)
        self.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32))
        self.configuracao_servico = Configuracao("servico-teste", "c" * 64, "d" * 128, "emissor-servico", "publico-servico")
        self.configuracao_legada = patch("auth_service.main.configuracao", return_value=self.configuracao_servico)
        self.configuracao_legada.start()
        app.dependency_overrides[obter_repositorio] = lambda: self.repositorio
        app.dependency_overrides[configuracao_usuarios] = lambda: self.configuracao_humana
        app.dependency_overrides[configuracao] = lambda: self.configuracao_servico
        self.limitador = LimitadorTentativas(limite=20)
        app.dependency_overrides[obter_limitador] = lambda: self.limitador
        self.cliente = TestClient(app)

    def tearDown(self):
        self.cliente.close()
        self.configuracao_legada.stop()
        app.dependency_overrides.clear()

    def cabecalho(self, usuario=None):
        token_acesso = emitir_token_usuario(self.configuracao_humana, usuario or self.usuario)
        return {"Authorization": "Bearer " + token_acesso}

    def test_login_valido_e_usuario_publico(self):
        resposta = self.cliente.post("/autenticacao/entrar", json={"nome_usuario": " CLIENTE ", "senha": self.senha})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.headers["cache-control"], "no-store")
        dados = resposta.json()
        self.assertEqual(set(dados), {"access_token", "token_type", "expires_in"})
        resposta = self.cliente.get("/usuarios/eu", headers={"Authorization": "Bearer " + dados["access_token"]})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["identificador"], self.usuario["identificador"])
        self.assertEqual(set(resposta.json()), {"identificador", "nome_usuario", "papel", "ativo", "criado_em", "atualizado_em"})

    def test_login_invalido_inativo_e_inexistente_mesma_resposta(self):
        self.usuario["ativo"] = False
        respostas = [self.cliente.post("/autenticacao/entrar", json={"nome_usuario": nome, "senha": senha})
                     for nome, senha in (("administrador", "incorreta"), ("cliente", self.senha), ("ausente", self.senha))]
        self.assertTrue(all(resposta.status_code == 401 for resposta in respostas))
        self.assertTrue(all(resposta.json() == respostas[0].json() for resposta in respostas))

    def test_entrada_invalida_nao_reproduz_senha(self):
        senha = secrets.token_hex(40)
        resposta = self.cliente.post("/autenticacao/entrar", json={"nome_usuario": "cliente", "senha": senha})
        self.assertEqual(resposta.status_code, 422)
        self.assertNotIn(senha, resposta.text)
        resposta = self.cliente.post("/usuarios", headers=self.cabecalho(self.administrador),
                                     json={"nome_usuario": "novo", "senha": "curta"})
        self.assertEqual(resposta.status_code, 422)
        self.assertNotIn("curta", resposta.text)

    def test_token_ausente_malformado_e_adulterado(self):
        token_acesso = emitir_token_usuario(self.configuracao_humana, self.usuario)
        partes = token_acesso.split(".")
        partes[2] = ("A" if partes[2][0] != "A" else "B") + partes[2][1:]
        for cabecalho in ({}, {"Authorization": "Bearer invalido"}, {"Authorization": "Bearer " + ".".join(partes)}):
            self.assertEqual(self.cliente.get("/usuarios/eu", headers=cabecalho).status_code, 401)

    def test_rejeita_claims_e_algoritmo_invalidos(self):
        token_acesso = emitir_token_usuario(self.configuracao_humana, self.usuario)
        originais = jwt.decode(token_acesso, options={"verify_signature": False})
        for alteracao in ({"aud": "outro"}, {"iss": "outro"}, {"tipo": "servico"},
                          {"iat": originais["iat"] + 3600}, {"nbf": originais["nbf"] + 3600},
                          {"exp": originais["iat"] - 1}, {"sub": "invalido"}, {"versao": True}):
            dados = {**originais, **alteracao}
            adulterado = jwt.encode(dados, self.configuracao_humana.segredo, algorithm="HS256")
            self.assertEqual(self.cliente.get("/usuarios/eu", headers={"Authorization": "Bearer " + adulterado}).status_code, 401)
        dados = {chave: valor for chave, valor in originais.items() if chave != "jti"}
        ausente = jwt.encode(dados, self.configuracao_humana.segredo, algorithm="HS256")
        sem_assinatura = jwt.encode(originais, key=None, algorithm="none")
        for invalido in (ausente, sem_assinatura):
            self.assertEqual(self.cliente.get("/usuarios/eu", headers={"Authorization": "Bearer " + invalido}).status_code, 401)

    def test_tokens_humano_e_servico_nao_sao_intercambiaveis(self):
        token_servico = emitir_token(self.configuracao_servico, ["sensores:ler"])
        self.assertEqual(self.cliente.get("/usuarios/eu", headers={"Authorization": "Bearer " + token_servico}).status_code, 401)
        self.assertEqual(self.cliente.get("/api/protegido", headers=self.cabecalho()).status_code, 401)

    def test_cliente_proibido_e_administrador_cria_usuario(self):
        dados = {"nome_usuario": "pessoa", "senha": self.senha, "papel": "administrador"}
        self.assertEqual(self.cliente.post("/usuarios", headers=self.cabecalho(), json=dados).status_code, 403)
        resposta = self.cliente.post("/usuarios", headers=self.cabecalho(self.administrador), json=dados)
        self.assertEqual(resposta.status_code, 201)
        self.assertNotIn("senha_hash", resposta.json())
        self.assertEqual(self.cliente.post("/usuarios", headers=self.cabecalho(self.administrador), json=dados).status_code, 409)

    def test_desativacao_e_reativacao_nao_restauram_token(self):
        cabecalho_antigo = self.cabecalho()
        caminho = "/usuarios/" + self.usuario["identificador"]
        for ativo in (False, True):
            resposta = self.cliente.patch(caminho, headers=self.cabecalho(self.administrador), json={"ativo": ativo, "papel": "cliente"})
            self.assertEqual(resposta.status_code, 200)
            self.assertEqual(self.cliente.get("/usuarios/eu", headers=cabecalho_antigo).status_code, 401)

    def test_papel_atual_do_banco_prevalece_sobre_claim(self):
        cabecalho = self.cabecalho(self.administrador)
        self.administrador["papel"] = "cliente"
        self.assertEqual(self.cliente.post("/usuarios", headers=cabecalho, json={"nome_usuario": "pessoa", "senha": self.senha}).status_code, 403)

    def test_administrador_nao_altera_proprio_estado(self):
        resposta = self.cliente.patch("/usuarios/" + self.administrador["identificador"],
                                     headers=self.cabecalho(self.administrador), json={"ativo": False, "papel": "cliente"})
        self.assertEqual(resposta.status_code, 409)

    def test_limite_de_login_http(self):
        self.limitador.limite = 1
        for esperado in (401, 429):
            resposta = self.cliente.post("/autenticacao/entrar", json={"nome_usuario": "cliente", "senha": "incorreta"})
            self.assertEqual(resposta.status_code, esperado)
        self.assertEqual(resposta.headers["retry-after"], "60")

    def test_banco_indisponivel_nao_vaza_configuracao(self):
        with patch.object(self.repositorio, "obter_por_login", side_effect=psycopg.OperationalError("dado-interno-privado")):
            resposta = self.cliente.post("/autenticacao/entrar", json={"nome_usuario": "cliente", "senha": self.senha})
        self.assertEqual(resposta.status_code, 503)
        self.assertNotIn("dado-interno-privado", resposta.text)

    def test_regressao_http_oauth2_de_servico(self):
        resposta = self.cliente.post("/oauth/token", auth=("servico-teste", "c" * 64), data={"grant_type": "client_credentials"})
        self.assertEqual(resposta.status_code, 200)
        cabecalho = {"Authorization": "Bearer " + resposta.json()["access_token"]}
        self.assertEqual(self.cliente.get("/api/protegido", headers=cabecalho).status_code, 200)
        self.assertEqual(self.cliente.get("/api/administracao", headers=cabecalho).status_code, 403)
        self.assertEqual(self.cliente.get("/api/protegido").status_code, 401)
        self.assertEqual(self.cliente.post("/oauth/token", auth=("servico-teste", "errada"), data={"grant_type": "client_credentials"}).status_code, 401)
        self.assertEqual(self.cliente.post("/oauth/token", auth=("servico-teste", "c" * 64), data={"grant_type": "password"}).status_code, 400)
