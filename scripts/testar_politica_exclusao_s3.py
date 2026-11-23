"""Testa a política Deny s3:DeleteObject numa instância SeaweedFS descartável.

Cria uma rede Docker interna própria e um contêiner SeaweedFS com a MESMA imagem
do Compose, dados em tmpfs e credenciais aleatórias de uso único. Ao final remove
apenas esses dois recursos criados aqui. O gateway real e o bucket fotos-dev não
são acessados.
"""
import json
from pathlib import Path
import secrets
import subprocess
import sys
import uuid

RAIZ = Path(__file__).resolve().parents[1]
IMAGEM = ("chrislusf/seaweedfs:4.54@sha256:"
          "4b42c212543a0acd4c0e675215ecdcaf62a186ef98def76c7e12701871222d15")


def docker(*argumentos, entrada=None):
    return subprocess.run(["docker", *argumentos], capture_output=True, text=True, input=entrada,
                          encoding="utf-8", errors="replace", timeout=300, cwd=RAIZ)


def main():
    imagem_validacao = docker("compose", "--profile", "tools", "config", "--images", "infra-validation")
    imagens = imagem_validacao.stdout.splitlines()
    if imagem_validacao.returncode or len(imagens) != 1:
        raise SystemExit("Imagem do serviço infra-validation não identificada.")
    if docker("image", "inspect", imagens[0]).returncode:
        raise SystemExit("Prepare a imagem com docker compose --profile tools build infra-validation.")
    sufixo = uuid.uuid4().hex[:12]
    rede, servidor = "sonda-politica-" + sufixo, "sonda-seaweedfs-" + sufixo
    credenciais = {nome: [secrets.token_hex(16), secrets.token_hex(32)] for nome in ("admin", "escritor", "leitor")}
    configuracao = {"identities": [
        {"name": "admin", "credentials": [dict(zip(("accessKey", "secretKey"), credenciais["admin"]))],
         "actions": ["Admin:sonda-politica", "Read:sonda-politica", "List:sonda-politica", "Write:sonda-politica"]},
        {"name": "escritor", "credentials": [dict(zip(("accessKey", "secretKey"), credenciais["escritor"]))],
         "actions": ["Write:sonda-politica"]},
        {"name": "leitor", "credentials": [dict(zip(("accessKey", "secretKey"), credenciais["leitor"]))],
         "actions": ["Read:sonda-politica"]},
    ]}
    if docker("network", "create", "--internal", rede).returncode:
        raise SystemExit("Rede descartável não criada.")
    try:
        # A configuração entra por variável e é escrita no tmpfs do próprio contêiner.
        iniciar = docker("run", "-d", "--rm", "--name", servidor, "--network", rede, "--tmpfs", "/data",
                         "-e", "CONFIG_S3=" + json.dumps(configuracao), "--entrypoint", "sh", IMAGEM, "-c",
                         'printf "%s" "$CONFIG_S3" > /data/s3.json && exec weed server -dir=/data -s3 '
                         '-s3.port=8333 -s3.config=/data/s3.json -master.volumeSizeLimitMB=16 -volume.max=16')
        if iniciar.returncode:
            raise SystemExit("Instância descartável não iniciada.")
        sonda = docker("run", "--rm", "--network", rede,
                       "-e", f"ENDPOINT_DESCARTAVEL=http://{servidor}:8333",
                       "-e", "CREDENCIAIS_DESCARTAVEIS=" + json.dumps(credenciais),
                       "-v", f"{RAIZ / 'infra/validation/sonda_politica_exclusao.py'}:/sonda.py:ro",
                       "-v", f"{RAIZ / 'infra/validation/politica_bucket_fotografias.py'}:/politica_bucket_fotografias.py:ro",
                       "--entrypoint", "python", imagens[0], "-B", "/sonda.py")
        linhas = [l for l in sonda.stdout.splitlines() if l.startswith("{")]
        resultado = json.loads(linhas[-1]) if linhas else {"erro": "sem_saida"}
        resultado["imagem"] = IMAGEM
        print(json.dumps(resultado, indent=2))
        pasta = RAIZ / ".local"
        pasta.mkdir(exist_ok=True)
        (pasta / f"sonda-politica-exclusao-{sufixo}.json").write_text(json.dumps(resultado, indent=2) + "\n", encoding="utf-8")
        return 0 if sonda.returncode == 0 and resultado.get("aprovado") is True else 1
    finally:
        docker("stop", servidor)      # --rm remove o contêiner descartável
        docker("network", "rm", rede)


if __name__ == "__main__":
    sys.exit(main())
