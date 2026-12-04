"""Validação ponta a ponta da interface web em ambiente de prova, sem tocar nos serviços em execução.

Cria (e mantém, sem exclusões, como as demais validações):
- banco de prova `teste_interface_<hex>` no metadata-db, com migrações e duas contas;
- prefixo S3 `testes/<hex>/originais` no bucket configurado;
- contêineres temporários: API (imagem sdiot-interface/auth-api:teste) e Nginx da interface
  (imagem sdiot-interface/interface-web:teste) em 127.0.0.1:8090, numa rede própria;
- worker real (`--uma-vez`) apontado para o banco de prova, entre as duas fases do Playwright.

Os contêineres temporários são parados ao final; banco e objetos de prova permanecem.
Senhas de prova são geradas aqui, passadas por stdin/variável de processo e nunca impressas.

  python -B scripts/validar_interface.py            # constrói imagens, prepara, roda Playwright
  python -B scripts/validar_interface.py --manter   # deixa API e interface de prova no ar para inspeção
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validar_metadados_influx import ALIAS, BUCKET as BUCKET_METADADOS, ORG as ORG_METADADOS, ambiente_api, subir_influx  # noqa: E402

# Etapa 3: política curta para a prova (a de produção usa 600 s + 60 s de estabilização).
POLITICA_PROVA = {"TOLERANCIA_ASSOCIACAO_SEGUNDOS": "30", "ESPERA_ESTABILIZACAO_SEGUNDOS": "5",
                  "CORRELACIONAR_HORARIO_NAVEGADOR": "1"}
DESTINO_PROVA = {"URL_INFLUX_METADADOS": f"http://{ALIAS}:8086", "ORGANIZACAO_INFLUX_METADADOS": ORG_METADADOS,
                 "BUCKET_INFLUX_METADADOS": BUCKET_METADADOS, "ARQUIVO_TOKEN_INFLUX_METADADOS": "/run/secrets/influx_metadados_escrita",
                 "ARQUIVO_TOKEN_INFLUX_METADADOS_LEITURA": "/run/secrets/influx_metadados_leitura"}

RAIZ = Path(__file__).resolve().parents[1]
PROJETO = os.getenv("COMPOSE_PROJECT_NAME", "sistemasdistribuidos-iot")
REDE_DADOS = f"{PROJETO}_infra-v2-net"
REDE_PROVA = "sdiot-interface-teste"
IMAGEM_API = "sdiot-interface/auth-api:teste"
IMAGEM_INTERFACE = "sdiot-interface/interface-web:teste"
IMAGEM_VALIDACAO = f"{PROJETO}-infra-validation:latest"
IMAGEM_WORKER = f"{PROJETO}-analise-imagens:latest"
PORTA_PROVA = os.getenv("PORTA_INTERFACE_PROVA", "8090")
VERSAO_PROVA = os.getenv("VERSAO_PIPELINE_ANALISE", "yoloworld-s-categorias-r2")
PERFIL_PROVA = {"VERSAO_PIPELINE_ANALISE": VERSAO_PROVA, "OCR_SEM_DETECCAO": "0"}
DIRETORIO_LOCAL = RAIZ / ".local" / "validacao-interface"
SEGREDOS = RAIZ / ".secrets"

PREPARO = r'''
import json, sys
from psycopg import sql
from auth_service.banco_dados import RepositorioUsuarios, conectar_banco
from auth_service.migracoes import aplicar_migracoes
from auth_service.senhas import gerar_hash_senha
entrada = json.loads(sys.stdin.read())
banco = entrada["banco"]
conexao = conectar_banco(migracao=True)
conexao.autocommit = True
try:
    conexao.execute(sql.SQL("CREATE DATABASE {} OWNER metadata_admin").format(sql.Identifier(banco)))
finally:
    conexao.close()
import os
os.environ["NOME_BANCO_METADADOS"] = banco
with conectar_banco(migracao=True) as conexao:
    conexao.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(banco)))
    conexao.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO metadata_app").format(sql.Identifier(banco)))
    conexao.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO metadata_worker").format(sql.Identifier(banco)))
    conexao.execute("CREATE SCHEMA IF NOT EXISTS app; GRANT USAGE ON SCHEMA app TO metadata_app")
    migracoes = aplicar_migracoes(conexao)
usuarios = RepositorioUsuarios()
usuarios.criar("admin_interface", gerar_hash_senha(entrada["senha_admin"]), "administrador")
usuarios.criar("cliente_interface", gerar_hash_senha(entrada["senha_cliente"]), "cliente")
print(json.dumps({"banco": banco, "migracoes": sorted(migracoes)}))
'''

VARIANTE = r'''
from importlib.util import find_spec
from pathlib import Path
from PIL import Image
amostra = Path(find_spec("ultralytics").origin).parent / "assets" / "bus.jpg"
with Image.open(amostra) as foto:
    original = foto.convert("RGB")
original.save("/a/casa.jpg", format="JPEG", quality=92)
exif = Image.Exif()
exif[0x0112] = 6                                   # Orientation: exibir girada 90° (horário)
exif[0x8769] = {0x9003: "2026:11:20 09:00:00", 0x9011: "-03:00"}
original.save("/a/casa_orientacao6_exif_fuso.jpg", format="JPEG", quality=92, exif=exif)
'''


def docker(*argumentos, entrada=None, tempo=900, verificar=True):
    resultado = subprocess.run(["docker", *argumentos], cwd=RAIZ, input=entrada, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=tempo)
    if verificar and resultado.returncode:
        # Só a cauda do erro do Docker; nenhum comando com segredo é ecoado.
        raise SystemExit(f"docker {argumentos[0]} falhou: {resultado.stderr.strip()[-600:]}")
    return resultado


def caminho_docker(caminho):
    return str(caminho).replace("\\", "/")


def segredo(nome_arquivo, destino):
    return ["-v", f"{caminho_docker(SEGREDOS / nome_arquivo)}:/run/secrets/{destino}:ro"]


def ambiente_de(conteiner, ignorar=("PATH", "HOME", "HOSTNAME", "LANG", "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256")):
    dados = json.loads(docker("inspect", conteiner).stdout)[0]["Config"]["Env"]
    return dict(item.split("=", 1) for item in dados if item.split("=", 1)[0] not in ignorar)


def arquivo_ambiente(nome, valores):
    caminho = DIRETORIO_LOCAL / nome
    caminho.write_text("".join(f"{chave}={valor}\n" for chave, valor in valores.items()), encoding="utf-8")
    return caminho


def construir():
    print("Construindo imagens de prova...", flush=True)
    docker("build", "-q", "-t", IMAGEM_API, "services/auth-api", tempo=1800)
    docker("build", "-q", "-t", IMAGEM_INTERFACE, "services/interface-web", tempo=1800)


def preparar(sufixo, senhas):
    banco = f"teste_interface_{sufixo}"
    resultado = docker("run", "--rm", "-i", "--network", REDE_DADOS, "--memory", "512m",
                       "-v", f"{caminho_docker(RAIZ / 'services/auth-api')}:/w:ro",
                       "-v", f"{caminho_docker(RAIZ / 'infra/postgres/migracoes')}:/migracoes:ro",
                       *segredo("metadata-admin-password", "metadata_admin_password"),
                       *segredo("metadata-app-password", "metadata_app_password"),
                       "-e", "PYTHONPATH=/w", "-e", "PYTHONDONTWRITEBYTECODE=1", "-w", "/w",
                       IMAGEM_VALIDACAO, "python", "-B", "-c", PREPARO,
                       entrada=json.dumps({"banco": banco, **senhas}))
    return json.loads(resultado.stdout.strip().splitlines()[-1])


def gerar_amostras():
    destino = DIRETORIO_LOCAL / "amostras"
    destino.mkdir(parents=True, exist_ok=True)
    docker("run", "--rm", "--network", "none", "--memory", "256m", "-v", f"{caminho_docker(destino)}:/a",
           IMAGEM_WORKER, "python", "-B", "-c", VARIANTE)
    (destino / "invalido.gif").write_bytes(b"GIF89a" + b"\x00" * 32)
    return destino


def subir(sufixo, banco, arquivo_leitura, sensores_reais=False):
    nome_api = f"sdiot-interface-api-{sufixo}"
    nome_web = f"sdiot-interface-web-{sufixo}"
    if docker("network", "inspect", REDE_PROVA, verificar=False).returncode:
        docker("network", "create", REDE_PROVA)
    ambiente = ambiente_de(f"{PROJETO}-auth-api-1")
    ambiente.update(NOME_BANCO_METADADOS=banco, PREFIXO_OBJETOS_FOTOGRAFIAS=f"testes/{sufixo}/originais",
                    URL_INFLUX_LEITURA="", TOKEN_INFLUX_LEITURA="", BUCKET_FOTOGRAFIAS_PROTEGIDAS="",
                    **POLITICA_PROVA, **DESTINO_PROVA, **PERFIL_PROVA)
    if sensores_reais:
        ambiente.update(ambiente_api())
    env_api = arquivo_ambiente(f"api-{sufixo}.env", ambiente)
    try:
        docker("run", "-d", "--name", nome_api, "--network", REDE_DADOS, "--env-file", str(env_api),
               "--read-only", "--tmpfs", "/tmp", "--security-opt", "no-new-privileges:true", "--memory", "512m",
               *segredo("metadata-app-password", "metadata_app_password"),
               *segredo("segredo-jwt-usuarios", "segredo_jwt_usuarios"),
               *segredo("seaweed-escrita-fotografias.json", "seaweed_escrita_fotografias"),
               *segredo("seaweed-leitura-fotografias.json", "seaweed_leitura_fotografias"),
               # A API só audita: recebe apenas o token de LEITURA do bucket de metadados.
               "-v", f"{caminho_docker(arquivo_leitura)}:/run/secrets/influx_metadados_leitura:ro",
               IMAGEM_API)
    finally:
        env_api.unlink(missing_ok=True)
    docker("network", "connect", REDE_PROVA, nome_api)
    if sensores_reais:
        docker("network", "connect", f"{PROJETO}_sd-net", nome_api)
    configuracao = (RAIZ / "services/interface-web/nginx/interface-web.conf").read_text(encoding="utf-8")
    conf_prova = DIRETORIO_LOCAL / f"nginx-{sufixo}.conf"
    alvo = "server auth-api:8000 resolve;"
    if alvo not in configuracao:   # falha alta: trocar a sintaxe do upstream não pode passar despercebido
        raise SystemExit("upstream da interface mudou; ajuste a substituição em validar_interface.py")
    conf_prova.write_text(configuracao.replace(alvo, f"server {nome_api}:8000 resolve;"), encoding="utf-8")
    docker("run", "-d", "--name", nome_web, "--network", REDE_PROVA, "-p", f"127.0.0.1:{PORTA_PROVA}:8080",
           "--read-only", "--tmpfs", "/tmp", "--security-opt", "no-new-privileges:true", "--memory", "128m",
           "-v", f"{caminho_docker(conf_prova)}:/etc/nginx/conf.d/default.conf:ro", IMAGEM_INTERFACE)
    return nome_api, nome_web


def aguardar_api(nome_api, limite=90):
    for _ in range(limite):
        estado = docker("exec", nome_api, "python", "-c",
                        "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2).status)",
                        verificar=False)
        if estado.returncode == 0:
            return True
        subprocess.run([sys.executable, "-c", "import time; time.sleep(1)"])
    raise SystemExit("API de prova não ficou saudável; veja `docker logs " + nome_api + "`.")


def rodar_worker(banco):
    print("Executando worker real (--uma-vez) no banco de prova…", flush=True)
    ambiente = ambiente_de(f"{PROJETO}-analise-imagens-1")
    ambiente.update(NOME_BANCO_METADADOS=banco, RECONCILIAR_TAREFAS_ANALISE="0", **PERFIL_PROVA)
    env_worker = arquivo_ambiente("worker.env", ambiente)
    try:
        resultado = docker("run", "--rm", "--network", REDE_DADOS, "--env-file", str(env_worker),
                           "--read-only", "--tmpfs", "/tmp:size=256m", "--memory", "2g", "--cpus", "2",
                           "--security-opt", "no-new-privileges:true",
                           *segredo("metadata-worker-password", "metadata_worker_password"),
                           *segredo("seaweed-leitura-fotografias.json", "seaweed_leitura_fotografias"),
                           IMAGEM_WORKER, "python", "-B", "-m", "analise_imagens.main", "--uma-vez", tempo=1200)
    finally:
        env_worker.unlink(missing_ok=True)
    linhas = [linha for linha in resultado.stdout.splitlines() if linha.startswith("{")]
    return json.loads(linhas[-1]) if linhas else {}


def rodar_sincronizador(banco, arquivo_token, arquivo_leitura):
    """Processo real do sincronizador (--uma-vez): sensores reais (somente leitura) → InfluxDB efêmero."""
    print("Executando sincronizador de metadados (--uma-vez) no banco de prova…", flush=True)
    ambiente = {**ambiente_api(), **POLITICA_PROVA, **DESTINO_PROVA, "NOME_BANCO_METADADOS": banco,
                "HOST_BANCO_METADADOS": "metadata-db", "PYTHONDONTWRITEBYTECODE": "1"}
    env = arquivo_ambiente("sincronizador.env", ambiente)
    nome = f"sdiot-sincronizador-prova-{uuid.uuid4().hex[:8]}"
    try:
        docker("create", "--name", nome, "--network", f"{PROJETO}_sd-net", "--env-file", str(env), "--read-only",
               "--tmpfs", "/tmp", "--security-opt", "no-new-privileges:true", "--memory", "256m",
               *segredo("metadata-app-password", "metadata_app_password"),
               "-v", f"{caminho_docker(arquivo_token)}:/run/secrets/influx_metadados_escrita:ro",
               "-v", f"{caminho_docker(arquivo_leitura)}:/run/secrets/influx_metadados_leitura:ro",
               IMAGEM_API, "python", "-B", "-m", "auth_service.sincronizacao_metadados", "--uma-vez")
    finally:
        env.unlink(missing_ok=True)
    try:
        docker("network", "connect", REDE_DADOS, nome)
        resultado = docker("start", "-a", nome, tempo=600)
    finally:
        docker("rm", "-f", nome, verificar=False)
    linhas = [linha for linha in resultado.stdout.splitlines() if linha.startswith("{")]
    return json.loads(linhas[-1]) if linhas else {}


def playwright(fase, credenciais, amostras):
    ambiente = {**os.environ, "URL_INTERFACE": f"http://127.0.0.1:{PORTA_PROVA}",
                "DIRETORIO_AMOSTRAS": str(amostras), "ARQUIVO_ESTADO_E2E": str(DIRETORIO_LOCAL / "estado-e2e.json"),
                **credenciais}
    comando = "npx playwright test --grep @" + fase
    return subprocess.run(comando, cwd=RAIZ / "services/interface-web", env=ambiente, shell=True).returncode


def main():
    opcoes = argparse.ArgumentParser(description=__doc__)
    opcoes.add_argument("--manter", action="store_true")
    opcoes.add_argument("--sem-construir", action="store_true")
    opcoes.add_argument("--sensores-reais", action="store_true", help="Consulta o InfluxDB existente com o token de leitura da API.")
    argumentos = opcoes.parse_args()
    os.environ["E2E_SENSORES_REAIS"] = "1" if argumentos.sensores_reais else "0"
    DIRETORIO_LOCAL.mkdir(parents=True, exist_ok=True)
    sufixo = uuid.uuid4().hex[:12]
    senhas = {"senha_admin": secrets.token_urlsafe(18), "senha_cliente": secrets.token_urlsafe(18)}
    if not argumentos.sem_construir:
        construir()
    preparo = preparar(sufixo, senhas)
    print(f"Banco de prova: {preparo['banco']} · migrações {preparo['migracoes']} · prefixo S3 testes/{sufixo}/", flush=True)
    amostras = gerar_amostras()
    influx = []
    tokens, _ = subir_influx(sufixo, influx)
    arquivo_token = DIRETORIO_LOCAL / f"token-metadados-{sufixo}"
    arquivo_token.write_text(tokens["escrita"], encoding="utf-8")
    arquivo_leitura = DIRETORIO_LOCAL / f"token-metadados-leitura-{sufixo}"
    arquivo_leitura.write_text(tokens["leitura"], encoding="utf-8")
    nome_api, nome_web = subir(sufixo, preparo["banco"], arquivo_leitura, argumentos.sensores_reais)
    resumo = {"banco": preparo["banco"], "prefixo": f"testes/{sufixo}/originais", "fase1": None, "worker": None,
              "sincronizador": None, "fase2": None}
    try:
        aguardar_api(nome_api)
        credenciais = {"E2E_ADMIN_USUARIO": "admin_interface", "E2E_ADMIN_SENHA": senhas["senha_admin"],
                       "E2E_CLIENTE_USUARIO": "cliente_interface", "E2E_CLIENTE_SENHA": senhas["senha_cliente"]}
        resumo["fase1"] = playwright("fase1", credenciais, amostras)
        fim_fase1 = time.monotonic()
        if resumo["fase1"] == 0:
            resumo["worker"] = rodar_worker(preparo["banco"])
            # A captura da fase 1 só pode ser associada após captura + tolerância + estabilização (35 s).
            time.sleep(max(0, 45 - (time.monotonic() - fim_fase1)))
            resumo["sincronizador"] = rodar_sincronizador(preparo["banco"], arquivo_token, arquivo_leitura)
            resumo["fase2"] = playwright("fase2", credenciais, amostras)
    finally:
        if argumentos.manter:
            print(f"Mantidos: {nome_api}, {nome_web} em http://127.0.0.1:{PORTA_PROVA}", flush=True)
        else:
            docker("rm", "-f", nome_api, nome_web, verificar=False)
            for nome in influx:
                docker("rm", "-f", "-v", nome, verificar=False)
            arquivo_token.unlink(missing_ok=True)
            arquivo_leitura.unlink(missing_ok=True)
    print(json.dumps(resumo))
    return 0 if resumo["fase1"] == 0 and resumo["fase2"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
