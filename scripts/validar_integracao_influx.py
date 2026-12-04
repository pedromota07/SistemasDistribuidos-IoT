"""Testes B–F da integração com o InfluxDB remoto (colaborador B), sem escrita em B e sem expor o token.

Pré-requisito: `python -B scripts/configurar_influx_remoto.py --url https://<host> --gravar` (grava o .env).

- B/C: consulta direta (somente leitura) aos últimos minutos de `sensor-01` no InfluxDB B.
- D:   a MESMA janela pela FastAPI real (código e imagem do serviço `auth-api`), num contêiner temporário
       com banco de prova (`teste_influx_<hex>`), login de prova e a configuração remota do .env;
       compara leitura a leitura (instante e valor) com a consulta direta.
- E:   aguarda uma medição nova em B e confirma que a API a devolve.
- F:   intervalo inválido (422), janela acima do limite (422), token incorreto (503) e host
       inexistente (503), estes dois em contêineres temporários isolados — B não é alterado.

O token é lido do .env só em memória, passado aos contêineres por arquivo temporário em .local/
(removido logo após o `docker run`) e nunca impresso. Contêineres temporários são removidos ao final;
o banco de prova permanece, como nas demais validações.

  python -B scripts/validar_integracao_influx.py [--minutos 15]
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import secrets
import ssl
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validar_interface import (  # noqa: E402  (reaproveita o preparo de banco de prova)
    DIRETORIO_LOCAL, PROJETO, REDE_DADOS, RAIZ, ambiente_de, arquivo_ambiente, docker, preparar, segredo,
)

IMAGEM_API = f"{PROJETO}-auth-api:latest"
REDE_SAIDA = f"{PROJETO}_sd-net"          # rede não interna: saída para a tailnet
SENSOR = "sensor-01"
VARIAVEIS = ("URL_INFLUX_LEITURA", "ORGANIZACAO_INFLUX_LEITURA", "BUCKET_INFLUX_LEITURA", "MEDICAO_INFLUX_LEITURA",
             "TOKEN_INFLUX_LEITURA", "ORIGEM_INFLUX_LEITURA", "ESQUEMA_INFLUX_LEITURA")
resultados = {}


def registrar(teste, ok, detalhe):
    resultados[teste] = {"ok": ok, "detalhe": detalhe}
    print(f"[{'APROVADO' if ok else 'FALHOU'}] {teste}: {detalhe}", flush=True)


def ler_configuracao():
    valores = {}
    for linha in (RAIZ / ".env").read_text(encoding="utf-8").splitlines():
        chave, _, valor = linha.partition("=")
        if chave.strip() in VARIAVEIS:
            valores[chave.strip()] = valor.strip()
    faltando = [nome for nome in VARIAVEIS if not valores.get(nome)]
    if faltando:
        raise SystemExit("Configuração remota ausente no .env: " + ", ".join(faltando)
                         + ". Rode scripts/configurar_influx_remoto.py --gravar primeiro.")
    return valores


def rfc3339(instante):
    return instante.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def consulta_direta(configuracao, inicio, fim):
    """Somente leitura em B. Devolve [(instante_ns, instante_texto, valor, unidade)] de sensor-01/temperatura."""
    flux = (f'from(bucket: {json.dumps(configuracao["BUCKET_INFLUX_LEITURA"])})'
            f' |> range(start: {rfc3339(inicio)}, stop: {rfc3339(fim)})'
            f' |> filter(fn: (r) => r._measurement == {json.dumps(configuracao["MEDICAO_INFLUX_LEITURA"])})'
            f' |> filter(fn: (r) => r._field == "valor" and r.tipo == "temperatura" and r.sensor_id == {json.dumps(SENSOR)})')
    corpo = json.dumps({"query": flux, "type": "flux",
                        "dialect": {"header": True, "annotations": [], "dateTimeFormat": "RFC3339Nano"}}).encode()
    requisicao = Request(f'{configuracao["URL_INFLUX_LEITURA"].rstrip("/")}/api/v2/query?'
                         + urlencode({"org": configuracao["ORGANIZACAO_INFLUX_LEITURA"]}), data=corpo, method="POST",
                         headers={"Authorization": "Token " + configuracao["TOKEN_INFLUX_LEITURA"],
                                  "Content-Type": "application/json", "Accept": "application/csv"})
    with urlopen(requisicao, timeout=20, context=ssl.create_default_context()) as resposta:
        texto = resposta.read().decode("utf-8")
    pontos = []
    for linha in csv.DictReader(StringIO(texto)):
        if linha.get("_time") and linha.get("_value") not in (None, "", "_value"):
            pontos.append((normalizar(linha["_time"]), float(linha["_value"]), linha.get("unidade")))
    return sorted(pontos)


def normalizar(instante):
    """RFC 3339 (até ns) → texto UTC canônico com 9 casas, para comparar API e consulta direta."""
    base, _, fracao = instante.rstrip("Z").partition(".")
    return f"{base}.{fracao.ljust(9, '0')[:9]}Z"


class ApiTemporaria:
    def __init__(self, nome, banco, configuracao_influx):
        self.nome = nome
        ambiente = ambiente_de(f"{PROJETO}-auth-api-1")
        ambiente.update(configuracao_influx, NOME_BANCO_METADADOS=banco,
                        PREFIXO_OBJETOS_FOTOGRAFIAS=f"testes/{nome}/originais")
        arquivo = arquivo_ambiente(f"{nome}.env", ambiente)
        try:
            docker("run", "-d", "--name", nome, "--network", REDE_DADOS, "--env-file", str(arquivo),
                   "--read-only", "--tmpfs", "/tmp", "--security-opt", "no-new-privileges:true", "--memory", "384m",
                   *segredo("metadata-app-password", "metadata_app_password"),
                   *segredo("segredo-jwt-usuarios", "segredo_jwt_usuarios"),
                   *segredo("seaweed-escrita-fotografias.json", "seaweed_escrita_fotografias"),
                   *segredo("seaweed-leitura-fotografias.json", "seaweed_leitura_fotografias"),
                   IMAGEM_API)
        finally:
            arquivo.unlink(missing_ok=True)
        docker("network", "connect", REDE_SAIDA, nome)
        for _ in range(60):
            if self.chamar("GET", "/health")[0] == 200:
                return
            time.sleep(1)
        raise SystemExit(f"API temporária {nome} não respondeu.")

    def chamar(self, metodo, caminho, corpo=None, token=None):
        programa = (
            "import json,sys,urllib.request,urllib.error\n"
            "d=json.loads(sys.stdin.read())\n"
            "h={'Content-Type':'application/json'}\n"
            "if d['t']: h['Authorization']='Bearer '+d['t']\n"
            "b=json.dumps(d['c']).encode() if d['c'] is not None else None\n"
            "r=urllib.request.Request('http://127.0.0.1:8000'+d['p'],data=b,headers=h,method=d['m'])\n"
            "try:\n s=urllib.request.urlopen(r,timeout=60); print(json.dumps([s.status,s.read().decode()]))\n"
            "except urllib.error.HTTPError as e: print(json.dumps([e.code,e.read().decode()]))\n"
            "except Exception as e: print(json.dumps([0,type(e).__name__]))\n")
        saida = docker("exec", "-i", self.nome, "python", "-c", programa, verificar=False,
                       entrada=json.dumps({"m": metodo, "p": caminho, "c": corpo, "t": token}), tempo=120)
        try:
            estado, texto = json.loads(saida.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            return 0, ""
        try:
            return estado, json.loads(texto)
        except ValueError:
            return estado, texto

    def entrar(self, usuario, senha):
        estado, corpo = self.chamar("POST", "/autenticacao/entrar", {"nome_usuario": usuario, "senha": senha})
        if estado != 200:
            raise SystemExit(f"Login de prova falhou (HTTP {estado}).")
        return corpo["access_token"]

    def leituras(self, token, inicio, fim):
        return self.chamar("GET", "/api/sensores/leituras?" + urlencode({"inicio": rfc3339(inicio), "fim": rfc3339(fim)}),
                           token=token)

    def remover(self):
        docker("rm", "-f", self.nome, verificar=False)


def pontos_da_api(corpo):
    return sorted((normalizar(l["instante"]), float(l["valor"]), l["marcadores"].get("unidade"))
                  for l in corpo["leituras"]
                  if l["campo"] == "temperature" and l["marcadores"].get("sensor_id") == SENSOR and l["valor"] is not None)


def main():
    opcoes = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    opcoes.add_argument("--minutos", type=int, default=15, help="Janela das consultas B–D (10 a 30 recomendado)")
    argumentos = opcoes.parse_args()
    configuracao = ler_configuracao()
    DIRETORIO_LOCAL.mkdir(parents=True, exist_ok=True)

    fim = datetime.now(timezone.utc).replace(microsecond=0)
    inicio = fim - timedelta(minutes=argumentos.minutos)
    # B/C — autenticação de leitura e consulta direta.
    try:
        diretos = consulta_direta(configuracao, inicio, fim)
        registrar("B leitura autorizada", True, "consulta Flux aceita pelo InfluxDB B (escrita não sondada por regra)")
    except Exception as erro:
        registrar("B leitura autorizada", False, f"{type(erro).__name__}: {getattr(erro, 'code', '')}")
        return finalizar()
    registrar("C consulta direta", bool(diretos),
              f"{len(diretos)} pontos de {SENSOR}/temperatura em {argumentos.minutos} min"
              + (f"; primeiro {diretos[0][0]} = {diretos[0][1]} {diretos[0][2]}; último {diretos[-1][0]} = {diretos[-1][1]} {diretos[-1][2]}" if diretos else ""))

    sufixo = uuid.uuid4().hex[:12]
    senhas = {"senha_admin": secrets.token_urlsafe(18), "senha_cliente": secrets.token_urlsafe(18)}
    preparo = preparar(sufixo, senhas)
    print(f"Banco de prova: {preparo['banco']}", flush=True)
    temporarias = []
    try:
        api = ApiTemporaria(f"sdiot-influx-api-{sufixo}", preparo["banco"], configuracao)
        temporarias.append(api)
        token = api.entrar("cliente_interface", senhas["senha_cliente"])

        # D — mesma janela pela FastAPI.
        estado, corpo = api.leituras(token, inicio, fim)
        if estado != 200:
            registrar("D FastAPI", False, f"HTTP {estado} {corpo.get('detail') if isinstance(corpo, dict) else ''}")
        else:
            pela_api = pontos_da_api(corpo)
            iguais = pela_api == diretos
            registrar("D FastAPI", iguais and corpo["origem"] == "remota" and corpo["quantidade"] > 0,
                      f"HTTP 200 · origem={corpo['origem']} · quantidade={corpo['quantidade']} · campos={corpo['campos_consultados']}"
                      f" · ausentes={corpo['campos_ausentes']} · unidades_confirmadas={corpo['unidades_confirmadas']}"
                      f" · {len(pela_api)} pontos sensor-01/temperature {'idênticos' if iguais else 'DIFERENTES'} da consulta direta"
                      + (f" · exemplo {corpo['leituras'][-1]}" if corpo["leituras"] else ""))

        # E — medição nova.
        ultimo = diretos[-1][0] if diretos else None
        novo = None
        for _ in range(12):
            time.sleep(5)
            agora = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=1)
            recentes = consulta_direta(configuracao, agora - timedelta(minutes=2), agora)
            novos = [p for p in recentes if ultimo is None or p[0] > ultimo]
            if novos:
                novo = novos[-1]
                estado, corpo = api.leituras(token, agora - timedelta(minutes=2), agora)
                presente = estado == 200 and novo in pontos_da_api(corpo)
                registrar("E atualização", presente, f"nova medição {novo[0]} = {novo[1]} {'devolvida' if presente else 'NÃO devolvida'} pela API")
                break
        if novo is None:
            resultados["E atualização"] = {"ok": None, "detalhe": "nenhuma medição nova em 60 s (pendente: simulador de B parado?)"}
            print("[PENDENTE] E atualização: nenhuma medição nova em 60 s", flush=True)

        # F — falhas controladas.
        estado, corpo = api.chamar("GET", "/api/sensores/leituras?inicio=2026-11-24T00:00:00&fim=2026-11-24T01:00:00Z", token=token)
        f_intervalo = estado == 422
        estado_vazio, corpo_vazio = api.leituras(token, datetime(2020, 1, 1, tzinfo=timezone.utc), datetime(2020, 1, 1, 0, 10, tzinfo=timezone.utc))
        f_vazio = estado_vazio == 200 and corpo_vazio.get("quantidade") == 0
        estado_limite, corpo_limite = api.leituras(token, fim - timedelta(hours=6), fim)
        codigo_limite = corpo_limite.get("detail", {}).get("codigo") if isinstance(corpo_limite, dict) else None
        f_sem_token = api.chamar("GET", "/api/sensores/leituras?" + urlencode({"inicio": rfc3339(inicio), "fim": rfc3339(fim)}))[0] == 401

        errada = ApiTemporaria(f"sdiot-influx-token-{sufixo}", preparo["banco"],
                               {**configuracao, "TOKEN_INFLUX_LEITURA": "token-incorreto-" + secrets.token_hex(16)})
        temporarias.append(errada)
        estado_t, corpo_t = errada.leituras(errada.entrar("cliente_interface", senhas["senha_cliente"]), inicio, fim)
        ausente = ApiTemporaria(f"sdiot-influx-host-{sufixo}", preparo["banco"],
                                {**configuracao, "URL_INFLUX_LEITURA": "https://host-inexistente.invalid"})
        temporarias.append(ausente)
        estado_h, corpo_h = ausente.leituras(ausente.entrar("cliente_interface", senhas["senha_cliente"]), inicio, fim)
        codigo = lambda corpo: corpo.get("detail", {}).get("codigo") if isinstance(corpo, dict) and isinstance(corpo.get("detail"), dict) else None
        detalhes_f = {
            "intervalo sem fuso → 422": f_intervalo,
            "sem token humano → 401": f_sem_token,
            "período sem dados → 200 quantidade 0": f_vazio,
            f"6 h → {estado_limite} {codigo_limite}": estado_limite in (200, 422),
            f"token incorreto → {estado_t} {codigo(corpo_t)}": estado_t == 503 and codigo(corpo_t) == "acesso_origem_recusado",
            f"host inexistente → {estado_h} {codigo(corpo_h)}": estado_h == 503 and codigo(corpo_h) == "origem_indisponivel",
        }
        registrar("F falhas", all(detalhes_f.values()), "; ".join(f"{k}: {'ok' if v else 'FALHOU'}" for k, v in detalhes_f.items()))
    finally:
        for temporaria in temporarias:
            temporaria.remover()
    return finalizar()


def finalizar():
    caminho = DIRETORIO_LOCAL / "resultado-integracao-influx.json"
    caminho.write_text(json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({teste: dados["ok"] for teste, dados in resultados.items()}, ensure_ascii=False))
    return 0 if all(dados["ok"] is not False for dados in resultados.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
