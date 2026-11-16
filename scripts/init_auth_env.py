"""Adiciona configuração de autenticação ao .env local sem mudar credenciais existentes."""

from pathlib import Path
import secrets


VALORES_PADRAO = {
    "AUTH_CLIENT_ID": "sd-local-client",
    "AUTH_CLIENT_SECRET": None,
    "AUTH_JWT_SECRET": None,
    "AUTH_ISSUER": "sd-iot-local",
    "AUTH_AUDIENCE": "sd-iot-api",
}


def main():
    arquivo = Path(__file__).resolve().parents[1] / ".env"
    if not arquivo.exists():
        raise SystemExit("Arquivo .env ausente; execute antes: python scripts/init_env.py")
    conteudo = arquivo.read_text(encoding="utf-8")
    presentes = {}
    for linha in conteudo.splitlines():
        if not linha.strip() or linha.lstrip().startswith("#"):
            continue
        if "=" not in linha:
            raise SystemExit("Arquivo .env malformado; corrija-o antes de continuar.")
        chave, valor = linha.split("=", 1)
        if chave in presentes:
            raise SystemExit("Arquivo .env possui chave duplicada.")
        presentes[chave] = valor

    for chave, minimo in (("AUTH_CLIENT_SECRET", 64), ("AUTH_JWT_SECRET", 128)):
        if chave in presentes and (
            len(presentes[chave]) < minimo or presentes[chave].startswith("substituir-")
        ):
            raise SystemExit(f"{chave} ja existe mas esta inseguro; corrija localmente.")

    faltantes = {}
    for chave, valor in VALORES_PADRAO.items():
        if chave not in presentes:
            faltantes[chave] = (
                secrets.token_hex(64 if chave == "AUTH_JWT_SECRET" else 32)
                if valor is None else valor
            )
    if not faltantes:
        print("Configuracao de autenticacao presente; .env nao foi modificado.")
        return
    prefixo = "" if not conteudo or conteudo.endswith("\n") else "\n"
    with arquivo.open("a", encoding="utf-8", newline="\n") as saida:
        saida.write(prefixo + "".join(f"{chave}={valor}\n" for chave, valor in faltantes.items()))
    print(f"Adicionadas {len(faltantes)} variaveis locais de autenticacao, sem mostrar segredos.")


if __name__ == "__main__":
    main()
