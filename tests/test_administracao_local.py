"""Bootstrap exige interação segura, sem senha padrão ou argumentos secretos."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from criar_administrador import solicitar_credenciais


class TestAdministracaoLocal(unittest.TestCase):
    def test_recusa_entrada_nao_interativa(self):
        with patch("criar_administrador.sys.stdin.isatty", return_value=False):
            with self.assertRaises(ValueError):
                solicitar_credenciais()

    def test_nao_aceita_senha_vazia_ou_confirmacao_diferente(self):
        for senhas in (("", ""), ("senha-teste-longa", "outra-senha-longa")):
            with patch("criar_administrador.sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="admin-teste"), patch("criar_administrador.getpass.getpass", side_effect=senhas):
                with self.assertRaises(ValueError):
                    solicitar_credenciais()
