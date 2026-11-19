"""Migração explícita, transacional, versionada e protegida contra alteração."""
import hashlib
from pathlib import Path
from auth_service.banco_dados import conectar_banco


def aplicar_migracao(conexao, caminho=Path("/migracoes/002_criar_usuarios.sql")):
    conteudo = caminho.read_bytes()
    resumo = hashlib.sha256(conteudo).hexdigest()
    with conexao.transaction():
        conexao.execute("SELECT pg_advisory_xact_lock(74209003)")
        conexao.execute("CREATE TABLE IF NOT EXISTS app.migracoes "
                        "(versao integer PRIMARY KEY, resumo_sha256 text NOT NULL, aplicada_em timestamptz NOT NULL DEFAULT now())")
        anterior = conexao.execute("SELECT resumo_sha256 FROM app.migracoes WHERE versao=2").fetchone()
        if anterior:
            if anterior["resumo_sha256"] != resumo:
                raise ValueError("Migração já aplicada tem conteúdo diferente; nenhuma atualização automática.")
            return False
        conexao.execute(conteudo.decode("utf-8"))
        conexao.execute("INSERT INTO app.migracoes(versao,resumo_sha256) VALUES (2,%s)", (resumo,))
        return True


if __name__ == "__main__":
    try:
        with conectar_banco(migracao=True) as conexao:
            aplicada = aplicar_migracao(conexao)
        print("Migração aplicada." if aplicada else "Migração já aplicada; conteúdo conferido e dados preservados.")
    except Exception:
        raise SystemExit("Migração não concluída; detalhes SQL/configuração omitidos para proteger dados.") from None
