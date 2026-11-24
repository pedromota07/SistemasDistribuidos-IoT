"""Acesso parametrizado; cada operação usa transação/conexão própria."""
from functools import lru_cache
import os
from pathlib import Path
import uuid

import psycopg
from psycopg.rows import dict_row

from auth_service.usuarios import AdministradorExistente, UsuarioDuplicado, normalizar_login


def conectar_banco(*, migracao=False):
    arquivo_senha = (
        "/run/secrets/metadata_admin_password" if migracao
        else "/run/secrets/metadata_app_password"
    )
    return psycopg.connect(
        host=os.getenv("HOST_BANCO_METADADOS", "metadata-db"),
        dbname=os.getenv("NOME_BANCO_METADADOS", "agricultura"),
        user="metadata_admin" if migracao else "metadata_app",
        password=Path(arquivo_senha).read_text(encoding="utf-8").strip(),
        connect_timeout=5, row_factory=dict_row,
        options="-c statement_timeout=5000 -c lock_timeout=5000",
    )


class RepositorioUsuarios:
    def __init__(self, conexao=conectar_banco):
        self.conexao = conexao

    def obter_por_login(self, nome_usuario):
        with self.conexao() as conexao:
            return conexao.execute("SELECT * FROM app.usuarios WHERE nome_usuario=%s",
                                   (normalizar_login(nome_usuario),)).fetchone()

    def obter_por_identificador(self, identificador):
        with self.conexao() as conexao:
            return conexao.execute("SELECT * FROM app.usuarios WHERE identificador=%s",
                                   (identificador,)).fetchone()

    def criar(self, nome_usuario, senha_hash, papel="cliente", *, primeiro_administrador=False):
        nome_usuario = normalizar_login(nome_usuario)
        if papel not in ("cliente", "administrador"):
            raise ValueError("Papel inválido.")
        try:
            with self.conexao() as conexao:
                if primeiro_administrador:
                    conexao.execute("SELECT pg_advisory_xact_lock(74209004)")
                    if conexao.execute("SELECT 1 FROM app.usuarios WHERE papel='administrador' LIMIT 1").fetchone():
                        raise AdministradorExistente()
                    papel = "administrador"
                return conexao.execute(
                    "INSERT INTO app.usuarios(identificador,nome_usuario,senha_hash,papel) "
                    "VALUES (%s,%s,%s,%s) RETURNING *",
                    (uuid.uuid4(), nome_usuario, senha_hash, papel),
                ).fetchone()
        except psycopg.errors.UniqueViolation:
            raise UsuarioDuplicado() from None

    def listar(self, limite=50, apos=None, papel=None, ativo=None):
        """Página por (criado_em, identificador); apos = (criado_em, identificador) do último item."""
        filtros, parametros = [], {"limite": limite + 1}
        if papel:
            filtros.append("papel = %(papel)s")
            parametros["papel"] = papel
        if ativo is not None:
            filtros.append("ativo = %(ativo)s")
            parametros["ativo"] = ativo
        if apos:
            filtros.append("(criado_em, identificador) > (%(apos_criado)s, %(apos_id)s)")
            parametros.update(apos_criado=apos[0], apos_id=apos[1])
        onde = (" WHERE " + " AND ".join(filtros)) if filtros else ""
        with self.conexao() as conexao:
            return conexao.execute(
                "SELECT identificador, nome_usuario, papel, ativo, criado_em, atualizado_em FROM app.usuarios"
                f"{onde} ORDER BY criado_em, identificador LIMIT %(limite)s", parametros).fetchall()

    def alterar_estado(self, identificador, ativo, papel):
        with self.conexao() as conexao:
            return conexao.execute(
                "UPDATE app.usuarios SET ativo=%s,papel=%s WHERE identificador=%s RETURNING *",
                (ativo, papel, identificador),
            ).fetchone()


@lru_cache
def obter_repositorio():
    return RepositorioUsuarios()
