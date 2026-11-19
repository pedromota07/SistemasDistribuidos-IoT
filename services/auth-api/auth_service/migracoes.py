"""Migrações explícitas, transacionais, versionadas e protegidas contra alteração.

Cada arquivo `NNN_descricao.sql` de /migracoes é aplicado uma vez, em ordem,
dentro de uma transação, e seu SHA-256 fica em app.migracoes. Reexecutar é
seguro; um arquivo já aplicado com conteúdo diferente bloqueia a execução.
"""
import hashlib
from pathlib import Path
import re

from psycopg import sql

from auth_service.banco_dados import conectar_banco

DIRETORIO_MIGRACOES = Path("/migracoes")
PADRAO_ARQUIVO = re.compile(r"(\d{3})_[a-z0-9_]+\.sql")


def versao_do_arquivo(caminho):
    correspondencia = PADRAO_ARQUIVO.fullmatch(caminho.name)
    if not correspondencia:
        raise ValueError("Nome de migração fora do padrão NNN_descricao.sql.")
    return int(correspondencia[1])


def aplicar_migracao(conexao, caminho=DIRETORIO_MIGRACOES / "002_criar_usuarios.sql"):
    versao = versao_do_arquivo(caminho)
    conteudo = caminho.read_bytes()
    resumo = hashlib.sha256(conteudo).hexdigest()
    with conexao.transaction():
        conexao.execute("SELECT pg_advisory_xact_lock(74209003)")
        conexao.execute("CREATE TABLE IF NOT EXISTS app.migracoes "
                        "(versao integer PRIMARY KEY, resumo_sha256 text NOT NULL, aplicada_em timestamptz NOT NULL DEFAULT now())")
        anterior = conexao.execute("SELECT resumo_sha256 FROM app.migracoes WHERE versao=%s", (versao,)).fetchone()
        if anterior:
            if anterior["resumo_sha256"] != resumo:
                raise ValueError("Migração já aplicada tem conteúdo diferente; nenhuma atualização automática.")
            return False
        conexao.execute(conteudo.decode("utf-8"))
        conexao.execute("INSERT INTO app.migracoes(versao,resumo_sha256) VALUES (%s,%s)", (versao, resumo))
        return True


def aplicar_migracoes(conexao, diretorio=DIRETORIO_MIGRACOES):
    """Aplica todas as migrações pendentes em ordem; devolve {versao: aplicada_agora}."""
    arquivos = sorted(diretorio.glob("*.sql"), key=versao_do_arquivo)
    versoes = [versao_do_arquivo(arquivo) for arquivo in arquivos]
    if len(versoes) != len(set(versoes)):
        raise ValueError("Versões de migração duplicadas.")
    return {versao_do_arquivo(arquivo): aplicar_migracao(conexao, arquivo) for arquivo in arquivos}


SEGREDO_SENHA_WORKER = Path("/run/secrets/metadata_worker_password")


def definir_senha_worker(conexao, caminho=SEGREDO_SENHA_WORKER):
    """Define a senha do papel metadata_worker (criado pela migração 004) a partir do secret.

    Instruções utilitárias não aceitam parâmetros: o valor é validado (hexadecimal ≥ 64)
    e composto como literal SQL escapado; o registro do comando fica desativado na sessão.
    """
    if not caminho.exists():
        return False
    senha = caminho.read_text(encoding="utf-8").strip()
    if len(senha) < 64 or any(c not in "0123456789abcdef" for c in senha):
        raise ValueError("Senha do worker precisa ser hexadecimal forte.")
    with conexao.transaction():
        conexao.execute("SET LOCAL log_statement = 'none'")
        conexao.execute(sql.SQL("ALTER ROLE metadata_worker WITH LOGIN PASSWORD {}").format(sql.Literal(senha)))
    return True


if __name__ == "__main__":
    try:
        with conectar_banco(migracao=True) as conexao:
            resultado = aplicar_migracoes(conexao)
            senha_definida = definir_senha_worker(conexao)
        for versao, aplicada in resultado.items():
            print(f"Migração {versao:03d}: " + ("aplicada." if aplicada else "já aplicada; conteúdo conferido e dados preservados."))
        print("Senha do worker: " + ("definida a partir do secret (valor não exibido)." if senha_definida else "secret ausente; não alterada."))
    except Exception:
        raise SystemExit("Migração não concluída; detalhes SQL/configuração omitidos para proteger dados.") from None
