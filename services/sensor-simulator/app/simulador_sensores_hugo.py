#!/usr/bin/env python3
"""Simulador independente para InfluxDB 2.x, compatível com SistemasDistribuidos-IoT.

Python 3.10+, sem dependências externas. Não cria nem apaga buckets ou dados.
Execute: python simulador_sensores_hugo.py --url http://127.0.0.1:8086
O token restrito à escrita será solicitado sem eco.
"""
import argparse
from datetime import datetime, timezone
from getpass import getpass
import math
import os
import random
import re
import signal
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import uuid4

# Base, amplitude, ruído máximo e unidade: mesmos cenários do repositório.
CENARIOS = {
    'temperado': ((23.4, 1.5, .05), (60., 6., .2), (101325., 100., 3.)),
    'quente-umido': ((29., 2., .05), (78., 7., .2), (100900., 120., 3.)),
    'seco': ((27., 3., .05), (35., 5., .2), (101600., 100., 3.)),
}
GRANDEZAS = (('temperatura', 'C'), ('umidade', '%'), ('pressao', 'Pa'))
TRANSITORIOS = {408, 429, 500, 502, 503, 504}


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def destino(url, org, bucket):
    base = url.rstrip('/')
    u = urlsplit(base)
    if not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
        raise ValueError('Use uma URL base sem caminho, credenciais ou parâmetros.')
    if u.scheme != 'https' and not (u.scheme == 'http' and u.hostname in {'localhost', '127.0.0.1', '::1'}):
        raise ValueError('Use HTTPS para servidores remotos; HTTP somente em loopback.')
    if not org.strip() or not bucket.strip():
        raise ValueError('Organização e bucket não podem ficar vazios.')
    return base + '/api/v2/write?' + urlencode({'org': org, 'bucket': bucket, 'precision': 'ns'})


def gerar_lote(sensor, cenario, geradores, segundos, periodo, instante=None):
    instante = (instante or datetime.now(timezone.utc)).astimezone(timezone.utc)
    instante = instante.replace(microsecond=(instante.microsecond // 1000) * 1000)
    ns = int(instante.timestamp()) * 1_000_000_000 + instante.microsecond * 1000
    linhas, valores = [], []
    for (tipo, unidade), (base, amplitude, ruido), rng in zip(GRANDEZAS, CENARIOS[cenario], geradores):
        fase = math.pi if tipo == 'umidade' else 0
        ciclo = periodo * (2 if tipo == 'pressao' else 1)
        valor = round(base + amplitude * math.sin(2 * math.pi * segundos / ciclo + fase) + rng.uniform(-ruido, ruido), 2)
        linhas.append(f'leitura_sensor,sensor_id={sensor},tipo={tipo},unidade={unidade},origem=simulada valor={valor},event_id="{uuid4()}" {ns}')
        valores.append(valor)
    return '\n'.join(linhas).encode('utf-8'), valores, instante


def enviar(url, token, lote, parar):
    tentativa = 0
    opener = build_opener(SemRedirecionamento())
    while not parar.is_set():
        req = Request(url, data=lote, method='POST', headers={
            'Authorization': 'Token ' + token,
            'Content-Type': 'text/plain; charset=utf-8',
        })
        try:
            with opener.open(req, timeout=5) as resposta:
                if resposta.status != 204:
                    raise RuntimeError(f'Resposta inesperada: HTTP {resposta.status}.')
            return True
        except HTTPError as erro:
            if erro.code not in TRANSITORIOS:
                raise RuntimeError(f'InfluxDB recusou a escrita: HTTP {erro.code}. Confira token, organização, bucket e endereço.') from None
            print(f'Falha temporária HTTP {erro.code}; reenviando o mesmo lote.', flush=True)
        except (URLError, OSError, TimeoutError):
            print('Conexão indisponível; reenviando o mesmo lote.', flush=True)
        tentativa += 1
        parar.wait(min(2 ** min(tentativa, 5), 30))
    return False


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url', default='http://127.0.0.1:8086')
    p.add_argument('--org', default='sistemas_distribuidos')
    p.add_argument('--bucket', default='sensores')
    p.add_argument('--sensor', default='sensor-01')
    p.add_argument('--intervalo', type=float, default=5)
    p.add_argument('--periodo', type=float, default=86400)
    p.add_argument('--cenario', choices=CENARIOS, default='temperado')
    p.add_argument('--semente', default='0')
    p.add_argument('--ciclos', type=int, default=0, help='0 = contínuo; 1 = teste de três leituras.')
    a = p.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', a.sensor):
        p.error('Identificador de sensor inválido.')
    if not math.isfinite(a.intervalo) or a.intervalo < .001 or not math.isfinite(a.periodo) or a.periodo < 4 * a.intervalo or a.ciclos < 0:
        p.error('Intervalo, período ou número de ciclos inválido.')
    try:
        url = destino(a.url, a.org, a.bucket)
    except ValueError as e:
        p.error(str(e))
    token = (os.getenv('INFLUXDB_SENSOR_WRITE_TOKEN') or getpass('Token de escrita do bucket (não será exibido): ')).strip()
    if not token:
        p.error('Token de escrita vazio.')
    parar = threading.Event()
    def encerrar(*_):
        parar.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, encerrar)
    geradores = [random.Random(f'{a.semente}:{a.sensor}:{tipo}') for tipo, _ in GRANDEZAS]
    print(f'Simulando {a.sensor} a cada {a.intervalo:g} s em {a.url}, organização {a.org}, bucket {a.bucket}. Ctrl+C para parar.', flush=True)
    ciclo = 0
    try:
        while not parar.is_set() and (a.ciclos == 0 or ciclo < a.ciclos):
            inicio = time.monotonic()
            lote, valores, instante = gerar_lote(a.sensor, a.cenario, geradores, ciclo * a.intervalo, a.periodo)
            if not enviar(url, token, lote, parar):
                break
            print(f'{instante.isoformat(timespec="milliseconds")} | HTTP 204 | {valores[0]:.2f} °C | {valores[1]:.2f} % | {valores[2]/100:.2f} hPa', flush=True)
            ciclo += 1
            if a.ciclos and ciclo >= a.ciclos:
                break
            parar.wait(max(0, a.intervalo - (time.monotonic() - inicio)))
    except RuntimeError as erro:
        print(str(erro), flush=True)
        return 1
    print(f'Encerrado: {ciclo} ciclos confirmados ({3*ciclo} leituras).', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
