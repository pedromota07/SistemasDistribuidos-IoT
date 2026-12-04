"""Validação de integração da Etapa 3 sem tocar no InfluxDB de nenhum colaborador.

- Sensores: leituras reais do InfluxDB configurado na API (credencial SOMENTE LEITURA, mesmas
  variáveis do contêiner auth-api em execução). Nada é gravado nele.
- Metadados: um InfluxDB 2.x EFÊMERO criado aqui (rede interna do Compose, sem porta publicada,
  dados em tmpfs), com DOIS tokens como em produção: um só de escrita e outro só de leitura do
  bucket de teste (escopos conferidos antes do uso).
- PostgreSQL/SeaweedFS: banco `teste_metadados_<hex>` e prefixo `testes/<hex>/` (mantidos como evidência).

Credenciais geradas aqui ficam só em arquivos temporários em .local/, removidos ao final; nada é impresso.

  python -B scripts/validar_metadados_influx.py
"""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import uuid

RAIZ = Path(__file__).resolve().parents[1]
PROJETO = os.getenv("COMPOSE_PROJECT_NAME", "sistemasdistribuidos-iot")
REDE_DADOS = f"{PROJETO}_infra-v2-net"
REDE_EXTERNA = f"{PROJETO}_sd-net"
IMAGEM_VALIDACAO = f"{PROJETO}-infra-validation:latest"
IMAGEM_INFLUX = "influxdb:2.7.12"
DIRETORIO_LOCAL = RAIZ / ".local" / "validacao-metadados"
SEGREDOS = RAIZ / ".secrets"
ORG, BUCKET, ALIAS = "metadados_teste", "fotografias_metadados_teste", "influxdb-metadados-teste"
VARIAVEIS_SENSORES = ("URL_INFLUX_LEITURA", "ORGANIZACAO_INFLUX_LEITURA", "BUCKET_INFLUX_LEITURA", "MEDICAO_INFLUX_LEITURA",
                      "TOKEN_INFLUX_LEITURA", "ORIGEM_INFLUX_LEITURA", "ESQUEMA_INFLUX_LEITURA", "CAMPOS_INFLUX_LEITURA",
                      "LIMITE_LEITURAS", "TEMPO_LIMITE_INFLUX_SEGUNDOS", "LIMITE_RESPOSTA_INFLUX_BYTES",
                      "UNIDADES_INFLUX_CONFIRMADAS", "JANELA_CONSULTA_DIAS", "BUCKET_FOTOGRAFIAS")


def docker(*argumentos, entrada=None, verificar=True, tempo=600):
    resultado = subprocess.run(["docker", *argumentos], cwd=RAIZ, input=entrada, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=tempo)
    if verificar and resultado.returncode:
        raise SystemExit(f"docker {argumentos[0]} falhou: {resultado.stderr.strip()[-400:]}")
    return resultado


def caminho(arquivo):
    return str(arquivo).replace("\\", "/")


def arquivo_privado(nome, conteudo):
    DIRETORIO_LOCAL.mkdir(parents=True, exist_ok=True)
    destino = DIRETORIO_LOCAL / nome
    destino.write_text(conteudo, encoding="utf-8")
    return destino


def ambiente_api():
    dados = json.loads(docker("inspect", f"{PROJETO}-auth-api-1").stdout)[0]["Config"]["Env"]
    valores = dict(item.split("=", 1) for item in dados)
    return {nome: valores[nome] for nome in VARIAVEIS_SENSORES if valores.get(nome)}


def subir_influx(sufixo, criados):
    nome = f"sdiot-influx-metadados-{sufixo}"
    senha, admin = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    env = arquivo_privado(f"influx-{sufixo}.env", "".join(f"{k}={v}\n" for k, v in {
        "DOCKER_INFLUXDB_INIT_MODE": "setup", "DOCKER_INFLUXDB_INIT_USERNAME": "prova",
        "DOCKER_INFLUXDB_INIT_PASSWORD": senha, "DOCKER_INFLUXDB_INIT_ORG": ORG,
        "DOCKER_INFLUXDB_INIT_BUCKET": BUCKET, "DOCKER_INFLUXDB_INIT_ADMIN_TOKEN": admin}.items()))
    criados.append(nome)
    try:
        docker("run", "-d", "--name", nome, "--network", REDE_DADOS, "--network-alias", ALIAS, "--env-file", str(env),
               "--tmpfs", "/var/lib/influxdb2", "--tmpfs", "/etc/influxdb2", "--memory", "512m", IMAGEM_INFLUX)
    finally:
        env.unlink(missing_ok=True)
    for _ in range(90):
        pronto = docker("exec", "-e", f"INFLUX_TOKEN={admin}", nome, "influx", "bucket", "list", "--org", ORG,
                        "--name", BUCKET, "--json", verificar=False)
        if pronto.returncode == 0 and pronto.stdout.strip().startswith("["):
            break
        time.sleep(1)
    else:
        raise SystemExit("InfluxDB efêmero não ficou pronto.")
    bucket_id = json.loads(pronto.stdout)[0]["id"]
    tokens, escopos = {}, {}
    for papel, opcao in (("escrita", "--write-bucket"), ("leitura", "--read-bucket")):
        # A imagem oficial reinicia o influxd após o setup inicial: tenta de novo nessa janela.
        for _ in range(30):
            autorizacao = docker("exec", "-e", f"INFLUX_TOKEN={admin}", nome, "influx", "auth", "create", "--org", ORG,
                                 opcao, bucket_id, "--description", f"etapa3-metadados-{papel}", "--json", verificar=False)
            if autorizacao.returncode == 0:
                break
            time.sleep(1)
        else:
            raise SystemExit(f"Não foi possível criar o token de {papel} no InfluxDB efêmero.")
        dados = json.loads(autorizacao.stdout)
        # Formato da CLI 2.7: "acao:orgs/<org>/buckets/<id>".
        permissoes = sorted((p.split(":", 1)[0], p.rsplit("/", 2)[-2], p.rsplit("/", 1)[-1]) for p in dados["permissions"])
        acao = "write" if papel == "escrita" else "read"
        if permissoes != [(acao, "buckets", bucket_id)]:
            raise SystemExit(f"Token de {papel} com escopo inesperado.")
        tokens[papel], escopos[papel] = dados["token"], f"{acao}:buckets"
    return tokens, escopos


def main():
    DIRETORIO_LOCAL.mkdir(parents=True, exist_ok=True)
    sufixo = uuid.uuid4().hex[:10]
    resumo = {"sufixo": sufixo, "influx_efemero": None, "escopo_token": None, "codigo_saida": None}
    influx, nome_teste = [], f"sdiot-validacao-metadados-{sufixo}"
    arquivos = []
    try:
        tokens, escopos = subir_influx(sufixo, influx)
        resumo.update(influx_efemero=IMAGEM_INFLUX, escopo_token=escopos)
        arquivo_token = arquivo_privado(f"token-{sufixo}", tokens["escrita"])
        arquivos.append(arquivo_token)
        arquivo_leitura = arquivo_privado(f"token-leitura-{sufixo}", tokens["leitura"])
        arquivos.append(arquivo_leitura)
        ambiente = {**ambiente_api(), "PYTHONDONTWRITEBYTECODE": "1", "HOST_BANCO_METADADOS": "metadata-db",
                    "ENDPOINT_S3_FOTOGRAFIAS": "http://seaweedfs:8333", "AWS_EC2_METADATA_DISABLED": "true",
                    "URL_INFLUX_METADADOS": f"http://{ALIAS}:8086", "ORGANIZACAO_INFLUX_METADADOS": ORG,
                    "BUCKET_INFLUX_METADADOS": BUCKET, "TOLERANCIA_ASSOCIACAO_SEGUNDOS": "30",
                    "ESPERA_ESTABILIZACAO_SEGUNDOS": "5", "CORRELACIONAR_HORARIO_NAVEGADOR": "1"}
        arquivo_env = arquivo_privado(f"teste-{sufixo}.env", "".join(f"{k}={v}\n" for k, v in ambiente.items()))
        arquivos.append(arquivo_env)
        montagens = []
        for origem, destino in ((RAIZ / "services", "/workspace/services"), (RAIZ / "infra/validation", "/workspace/infra/validation"),
                                (RAIZ / "infra/postgres/migracoes", "/migracoes"), (arquivo_token, "/run/secrets/influx_metadados_escrita"),
                                (arquivo_leitura, "/run/secrets/influx_metadados_leitura"),
                                (SEGREDOS / "metadata-admin-password", "/run/secrets/metadata_admin_password"),
                                (SEGREDOS / "metadata-app-password", "/run/secrets/metadata_app_password"),
                                (SEGREDOS / "seaweed-escrita-fotografias.json", "/run/secrets/seaweed_escrita_fotografias"),
                                (SEGREDOS / "seaweed-leitura-fotografias.json", "/run/secrets/seaweed_leitura_fotografias")):
            montagens += ["-v", f"{caminho(origem)}:{destino}:ro"]
        docker("create", "--name", nome_teste, "--network", REDE_EXTERNA, "--env-file", str(arquivo_env), *montagens,
               "--read-only", "--tmpfs", "/tmp", "--security-opt", "no-new-privileges:true", "--memory", "768m",
               "-w", "/workspace", IMAGEM_VALIDACAO, "python", "-B", "infra/validation/test_integracao_metadados.py")
        arquivo_env.unlink(missing_ok=True)
        docker("network", "connect", REDE_DADOS, nome_teste)
        execucao = docker("start", "-a", nome_teste, verificar=False, tempo=1200)
        saida = execucao.stdout + execucao.stderr
        for linha in saida.splitlines():
            if linha.startswith(("test_", "Ran ", "OK", "FAILED", "Banco de prova", "EVIDENCIAS", "AssertionError", "  File", "Traceback")) or " ... " in linha:
                print(linha, flush=True)
        resumo["codigo_saida"] = execucao.returncode
    finally:
        docker("rm", "-f", nome_teste, verificar=False)
        for nome in influx:
            docker("rm", "-f", "-v", nome, verificar=False)          # efêmero: tmpfs, sem volume nomeado
        for arquivo in arquivos:
            arquivo.unlink(missing_ok=True)
    print(json.dumps(resumo))
    return 0 if resumo["codigo_saida"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
