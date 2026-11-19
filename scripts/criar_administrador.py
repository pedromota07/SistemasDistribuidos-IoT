"""Solicita senha sem eco e executa bootstrap local com a conta limitada da API."""
import getpass
import json
from pathlib import Path
import subprocess
import sys
import uuid
import warnings

RAIZ = Path(__file__).resolve().parents[1]


def solicitar_credenciais():
    if not sys.stdin.isatty():
        raise ValueError("Abra um PowerShell interativo para a entrada segura da senha.")
    nome_usuario = input("Nome do primeiro administrador: ").strip()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        senha = getpass.getpass("Senha (mínimo 12 caracteres; máximo 72 bytes UTF-8): ")
        confirmacao = getpass.getpass("Confirme a senha: ")
    if senha != confirmacao or len(senha) < 12 or len(senha.encode("utf-8")) > 72:
        raise ValueError("Senhas não conferem ou estão fora dos limites; nada enviado.")
    return {"nome_usuario": nome_usuario, "senha": senha}


def main():
    dados_entrada = solicitar_credenciais()
    nome_container = "administrador-local-" + uuid.uuid4().hex[:12]
    resultado = subprocess.run(
        ["docker", "compose", "--profile", "infra-v2", "run", "--no-deps", "-T", "--name",
         nome_container, "auth-api", "python", "-B", "-m", "auth_service.administracao"],
        cwd=RAIZ, input=json.dumps(dados_entrada).encode("utf-8"), capture_output=True, timeout=60,
    )
    # Saída resumida própria; não propaga mensagens de ferramentas/configuração.
    if resultado.returncode:
        raise SystemExit("Bootstrap recusado ou indisponível. Confira se já existe administrador e se a migração foi aplicada.")
    print("Administrador criado; senha não exibida. O contêiner encerrado foi preservado.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, getpass.GetPassWarning, subprocess.TimeoutExpired) as erro:
        raise SystemExit("Bootstrap local interrompido com segurança: " + type(erro).__name__) from None
