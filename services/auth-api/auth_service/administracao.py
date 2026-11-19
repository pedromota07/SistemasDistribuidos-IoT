"""Bootstrap local: entrada por stdin, nenhuma senha em argumentos ou saída."""
import json
import sys

from auth_service.banco_dados import RepositorioUsuarios
from auth_service.senhas import gerar_hash_senha
from auth_service.usuarios import CriacaoUsuario, AdministradorExistente, UsuarioDuplicado


def criar_primeiro_administrador(repositorio, dados_entrada):
    return repositorio.criar(dados_entrada.nome_usuario,
                             gerar_hash_senha(dados_entrada.senha.get_secret_value()),
                             primeiro_administrador=True)


def main():
    # Limite adicional para o canal local; nunca imprimir os dados de entrada.
    entrada = sys.stdin.buffer.read(4097)
    if len(entrada) > 4096:
        raise ValueError("Entrada local excedeu o limite.")
    dados_entrada = CriacaoUsuario.model_validate(json.loads(entrada))
    criar_primeiro_administrador(RepositorioUsuarios(), dados_entrada)
    print("Primeiro administrador criado. Credenciais não exibidas.")


if __name__ == "__main__":
    try:
        main()
    except (AdministradorExistente, UsuarioDuplicado):
        raise SystemExit("Bootstrap recusado: administrador ou login já existente; nenhuma conta sobrescrita.") from None
    except Exception:
        raise SystemExit("Bootstrap não concluído; confira entrada, migração e conexão local. Nenhum dado sensível exibido.") from None
