"""Testes de token e autorização sem rede e sem usar segredos reais."""

from datetime import datetime, timedelta, timezone
import unittest

import jwt
from fastapi.security import HTTPBasicCredentials

from auth_service.main import credencial_valida
from auth_service.tokens import (
    Configuracao, ESCOPO_ADMIN, ESCOPO_LEITURA, emitir_token, verificar_token,
)


class TestAutenticacao(unittest.TestCase):
    def setUp(self):
        self.config = Configuracao(
            client_id="cliente-teste",
            client_secret="a" * 64,
            jwt_secret="b" * 128,
            issuer="emissor-teste",
            audience="recurso-teste",
        )

    def test_configuracao_exige_segredos_fortes(self):
        self.config.validar()
        for campo, valor in (("client_secret", "x"), ("jwt_secret", "x")):
            with self.subTest(campo=campo), self.assertRaises(ValueError):
                Configuracao(**{**self.config.__dict__, campo: valor}).validar()

    def test_credenciais_basicas_constantes(self):
        self.assertTrue(credencial_valida(HTTPBasicCredentials(
            username="cliente-teste", password="a" * 64
        ), self.config))
        self.assertFalse(credencial_valida(HTTPBasicCredentials(
            username="cliente-teste", password="incorreta"
        ), self.config))
        self.assertFalse(credencial_valida(HTTPBasicCredentials(
            username="outro", password="a" * 64
        ), self.config))
        self.assertFalse(credencial_valida(None, self.config))

    def test_emissao_e_validacao(self):
        token = emitir_token(self.config, [ESCOPO_LEITURA])
        dados = verificar_token(self.config, token)
        self.assertEqual(dados["iss"], self.config.issuer)
        self.assertEqual(dados["aud"], self.config.audience)
        self.assertEqual(dados["sub"], self.config.client_id)
        self.assertEqual(dados["scope"], ESCOPO_LEITURA)
        self.assertEqual(dados["exp"] - dados["iat"], 900)
        self.assertTrue(dados["jti"])

    def test_nao_emite_escopo_administrativo(self):
        with self.assertRaises(ValueError):
            emitir_token(self.config, [ESCOPO_ADMIN])

    def test_nao_emite_token_sem_escopo(self):
        with self.assertRaises(ValueError):
            emitir_token(self.config, [])

    def test_rejeita_assinatura_errada(self):
        token = emitir_token(self.config, [ESCOPO_LEITURA])
        outro = Configuracao(**{**self.config.__dict__, "jwt_secret": "c" * 128})
        with self.assertRaises(jwt.PyJWTError):
            verificar_token(outro, token)

    def test_rejeita_expirado(self):
        token = emitir_token(
            self.config, [ESCOPO_LEITURA],
            instante=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        with self.assertRaises(jwt.ExpiredSignatureError):
            verificar_token(self.config, token)

    def test_rejeita_emitido_no_futuro(self):
        token = emitir_token(
            self.config, [ESCOPO_LEITURA],
            instante=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        with self.assertRaises(jwt.ImmatureSignatureError):
            verificar_token(self.config, token)

    def test_rejeita_audience_errada(self):
        token = emitir_token(self.config, [ESCOPO_LEITURA])
        outro = Configuracao(**{**self.config.__dict__, "audience": "outra-api"})
        with self.assertRaises(jwt.InvalidAudienceError):
            verificar_token(outro, token)

    def test_rejeita_issuer_errado(self):
        token = emitir_token(self.config, [ESCOPO_LEITURA])
        outro = Configuracao(**{**self.config.__dict__, "issuer": "outro-emissor"})
        with self.assertRaises(jwt.InvalidIssuerError):
            verificar_token(outro, token)

    def test_rejeita_algoritmo_none(self):
        token = jwt.encode(
            {
                "iss": self.config.issuer, "aud": self.config.audience,
                "sub": self.config.client_id, "iat": 1, "nbf": 1,
                "exp": 9999999999, "jti": "falso",
                "scope": ESCOPO_LEITURA,
            },
            key=None,
            algorithm="none",
        )
        with self.assertRaises(jwt.PyJWTError):
            verificar_token(self.config, token)

    def test_rejeita_claim_obrigatoria_ausente(self):
        token = jwt.encode(
            {
                "iss": self.config.issuer, "aud": self.config.audience,
                "sub": self.config.client_id, "iat": 1, "nbf": 1,
                "exp": 9999999999, "scope": ESCOPO_LEITURA,
            },
            self.config.jwt_secret,
            algorithm="HS256",
        )
        with self.assertRaises(jwt.MissingRequiredClaimError):
            verificar_token(self.config, token)


if __name__ == "__main__":
    unittest.main()
