"""Confere o compartilhamento sem abrir túneis nem consultar o serviço remoto."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compartilhar_api


class TestCompartilhamento(unittest.TestCase):
    def setUp(self):
        self.cli = self.enterContext(patch.object(compartilhar_api.subprocess, "check_output"))
        self.cli.side_effect = [
            b'Welcome\n{"tunnel":{"tunnelId":"sessao.brs"}}',
            b'{"token":"credencial-de-teste"}',
        ]
        self.comando = self.enterContext(patch.object(compartilhar_api.subprocess, "run"))
        self.hospedar = self.enterContext(patch.object(compartilhar_api.subprocess, "call", return_value=0))
        self.opener = self.enterContext(patch.object(compartilhar_api, "build_opener")).return_value
        self.regra = {"type": "Repositories", "provider": "github", "subjects": ["1459951269"],
                      "scopes": ["connect"]}

    def resposta_com_regras(self, regras):
        corpo = json.dumps({"accessControl": {"entries": regras}})
        self.opener.open.return_value = io.BytesIO(corpo.encode())

    def test_publica_apenas_com_acesso_exato_ao_repositorio(self):
        self.resposta_com_regras([self.regra])
        self.assertEqual(compartilhar_api.hospedar("devtunnel", 8000), 0)
        self.assertEqual(self.cli.call_args_list, [
            call(["devtunnel", "create", "--repo", "pedromota07/SistemasDistribuidos-IoT",
                  "--expiration", "1d", "-j"], timeout=60),
            call(["devtunnel", "token", "sessao.brs", "--scopes", "manage", "-j"], timeout=60),
        ])
        pedido = self.opener.open.call_args.args[0]
        self.assertEqual(pedido.get_method(), "GET")
        self.assertIn("includeAccessControl=true", pedido.full_url)
        self.comando.assert_has_calls([
            call(["devtunnel", "port", "create", "sessao.brs", "-p", "8000", "--protocol", "http"],
                 check=True, timeout=30),
            call(["devtunnel", "delete", "sessao.brs", "--force"], timeout=30),
        ])
        self.hospedar.assert_called_once_with(["devtunnel", "host", "sessao.brs"])

    def test_recusa_repositorio_diferente_ou_escopo_ampliado(self):
        regras_incorretas = [{**self.regra, "subjects": ["123"]},
                            {**self.regra, "scopes": ["connect", "manage"]}]
        for regra in regras_incorretas:
            with self.subTest(regra=regra):
                self.cli.side_effect = [b'{"tunnel":{"tunnelId":"sessao.brs"}}',
                                        b'{"token":"credencial-de-teste"}']
                self.comando.reset_mock()
                self.resposta_com_regras([regra])
                with self.assertRaisesRegex(ValueError, "não confirmou"):
                    compartilhar_api.hospedar("devtunnel", 8000)
                self.comando.assert_called_once_with(["devtunnel", "delete", "sessao.brs", "--force"],
                                                     timeout=30)
        self.hospedar.assert_not_called()

    def test_recusa_acesso_anonimo_mesmo_com_repositorio_exato(self):
        self.resposta_com_regras([self.regra, {"type": "Anonymous", "subjects": [], "scopes": ["connect"]}])
        with self.assertRaisesRegex(ValueError, "não confirmou"):
            compartilhar_api.hospedar("devtunnel", 8000)
        self.comando.assert_called_once_with(["devtunnel", "delete", "sessao.brs", "--force"], timeout=30)
        self.hospedar.assert_not_called()

    def test_recusa_api_publicada_fora_do_loopback(self):
        self.comando.return_value.stdout = "0.0.0.0:8000\n"
        with self.assertRaisesRegex(ValueError, "localhost"):
            compartilhar_api.porta_da_api()
        self.opener.open.assert_not_called()
