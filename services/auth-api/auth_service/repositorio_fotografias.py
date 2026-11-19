"""Persistência de metadados em app.fotografias; a conta da API não exclui linhas."""
from functools import lru_cache

import psycopg

from auth_service.banco_dados import conectar_banco

COLUNAS_RESERVA = (
    "foto_id", "usuario_id", "chave_objeto", "mime", "tamanho_bytes", "sha256", "largura", "altura",
    "enviada_em", "fonte_horario", "capturada_em_local", "offset_captura", "capturada_em_utc",
    "chave_idempotencia",
)


class ReservaDuplicada(Exception):
    """Mesma chave de idempotência do mesmo usuário já reservada (corrida entre envios)."""


class RepositorioFotografias:
    def __init__(self, conexao=conectar_banco):
        self.conexao = conexao

    def reservar(self, registro):
        colunas = ",".join(COLUNAS_RESERVA)
        marcadores = ",".join(["%s"] * len(COLUNAS_RESERVA))
        try:
            with self.conexao() as conexao:
                return conexao.execute(
                    f"INSERT INTO app.fotografias({colunas}) VALUES ({marcadores}) RETURNING *",
                    tuple(registro[coluna] for coluna in COLUNAS_RESERVA),
                ).fetchone()
        except psycopg.errors.UniqueViolation:
            if registro.get("chave_idempotencia"):
                raise ReservaDuplicada() from None
            raise

    def obter(self, foto_id):
        with self.conexao() as conexao:
            return conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()

    def obter_por_idempotencia(self, usuario_id, chave_idempotencia):
        with self.conexao() as conexao:
            return conexao.execute(
                "SELECT * FROM app.fotografias WHERE usuario_id=%s AND chave_idempotencia=%s",
                (usuario_id, chave_idempotencia),
            ).fetchone()

    def marcar_armazenada(self, foto_id):
        with self.conexao() as conexao:
            # Idempotente: repetir sobre uma linha já armazenada só a devolve.
            conexao.execute(
                "UPDATE app.fotografias SET estado_armazenamento='armazenado', armazenado_em=now(), "
                "erro_armazenamento=NULL WHERE foto_id=%s AND estado_armazenamento IN ('reservado','erro')",
                (foto_id,),
            )
            return conexao.execute("SELECT * FROM app.fotografias WHERE foto_id=%s", (foto_id,)).fetchone()

    def marcar_erro(self, foto_id, codigo):
        with self.conexao() as conexao:
            conexao.execute(
                "UPDATE app.fotografias SET estado_armazenamento='erro', erro_armazenamento=%s "
                "WHERE foto_id=%s AND estado_armazenamento <> 'armazenado'",
                (codigo, foto_id),
            )

    def listar_pendentes(self, idade_minima_segundos=60, limite=100):
        with self.conexao() as conexao:
            return conexao.execute(
                "SELECT * FROM app.fotografias WHERE estado_armazenamento <> 'armazenado' "
                "AND criado_em < now() - make_interval(secs => %s) ORDER BY criado_em LIMIT %s",
                (idade_minima_segundos, limite),
            ).fetchall()


@lru_cache
def obter_repositorio_fotografias():
    return RepositorioFotografias()
