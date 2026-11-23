"""Prova de captura e MQTT com SeaweedFS em projeto Docker isolado.

Nunca usa o Compose principal. Cada execucao cria um nome unico e preserva
os volumes do teste ao encerrar, para auditoria. Nao usa MinIO nem apaga objetos.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
CRIAR_BUCKET = """
import boto3, json, os, pathlib
from botocore.config import Config
documento=json.loads(pathlib.Path('/run/secrets/seaweed_s3').read_text())
cred=next(p['credentials'][0] for p in documento['identities'] if p['name']=='bootstrap')
cliente=boto3.client('s3',endpoint_url='http://seaweedfs:8333',
    aws_access_key_id=cred['accessKey'],aws_secret_access_key=cred['secretKey'],
    region_name='us-east-1',config=Config(signature_version='s3v4',s3={'addressing_style':'path'}))
bucket=os.environ.get('CAMERA_TEST_BUCKET','fotos-dev')
cliente.create_bucket(Bucket=bucket,ObjectLockEnabledForBucket=True)
cliente.put_bucket_versioning(Bucket=bucket,VersioningConfiguration={'Status':'Enabled'})
cliente.put_object_lock_configuration(Bucket=bucket,
    ObjectLockConfiguration={'ObjectLockEnabled':'Enabled',
        'Rule':{'DefaultRetention':{'Mode':'COMPLIANCE','Days':1}}})
cliente.put_bucket_policy(Bucket=bucket,Policy=json.dumps({'Version':'2012-10-17',
    'Statement':[{'Sid':'NegarExclusao','Effect':'Deny','Principal':'*',
        'Action':['s3:DeleteObject','s3:DeleteObjectVersion'],
        'Resource':f'arn:aws:s3:::{bucket}/*'}]}))
conf=cliente.get_object_lock_configuration(Bucket=bucket)['ObjectLockConfiguration']
assert conf['Rule']['DefaultRetention']['Mode']=='COMPLIANCE'
print('Bucket isolado protegido e validado')
"""
CONFERIR = """
import hashlib, json, os, sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import urlopen
from camera_app.storage import cliente_s3, credenciais, SEGREDO_LEITURA
e=json.loads(sys.argv[1]); c=cliente_s3('http://seaweedfs:8333',credenciais(SEGREDO_LEITURA))
args={'Bucket':e['bucket'],'Key':e['object_key']}
if e.get('version_id'): args['VersionId']=e['version_id']
r=c.get_object(**args)
with r['Body'] as corpo: dados=corpo.read(8388609)
assert len(dados)==e['size_bytes'] and hashlib.sha256(dados).hexdigest()==e['sha256']
assert r['Metadata'].get('sha256')==e['sha256']
assert r['Metadata'].get('event-id')==e['event_id']
assert r['ContentType']==e['content_type']
if e.get('version_id'): assert r.get('VersionId')==e['version_id']
url='http://seaweedfs:8333/'+quote(e['bucket']+'/'+e['object_key'])
try:
    with urlopen(url, timeout=8): raise AssertionError('S3 anonimo acessivel')
except HTTPError as exc: assert exc.code==403, f'HTTP anonimo: {exc.code}'
print(json.dumps({'evento':e['event_id'],'sha256_confere':True,'anonimo':403,
    'version_id':e.get('version_id')}))
"""


def comando(args, timeout=120):
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode:
        # Nunca imprimir stderr completo; mensagens Docker podem incluir ambiente.
        raise RuntimeError(f"Comando falhou ({args[0]}), saida {r.returncode}.")
    return r.stdout.strip()


def compose(projeto, *args, timeout=120):
    return comando(["docker", "compose", "-p", projeto, "--profile", "camera",
                    "--profile", "infra-v2", "--profile", "tools", *args], timeout=timeout)


def projeto_livre(nome):
    if not re.fullmatch(r"cameratest[a-z0-9]{8,20}", nome):
        raise ValueError("Nome de projeto de teste invalido.")
    if compose(nome, "ps", "-a", "-q"):
        raise ValueError("Projeto de teste ja tem containers. Nao sera alterado.")
    volumes = comando(["docker", "volume", "ls", "--format", "{{.Name}}"]).splitlines()
    if any(v.startswith(nome + "_") for v in volumes):
        raise ValueError("Projeto de teste ja tem volumes. Nao sera reutilizado.")


def bucket_isolado(projeto):
    # Escolha do bucket do Compose sem imprimir segredos interpolados.
    config = json.loads(compose(projeto, "config", "--format", "json"))
    env = config["services"]["camera-producer"]["environment"]
    bucket = env["CAMERA_BUCKET"]
    if env.get("BUCKET_FOTOGRAFIAS_PROTEGIDAS"):
        raise ValueError("Prova automatica recusada com bucket protegido: use laboratorio especifico.")
    compose(projeto, "run", "--rm", "--no-deps", "-e", f"CAMERA_TEST_BUCKET={bucket}",
            "infra-validation", "python", "-B", "-c", CRIAR_BUCKET, timeout=80)
    return bucket


def capturas(projeto, camera_id, bucket, qtd=2):
    nome = projeto + "-camera-prova"
    topico = f"cameras/{camera_id}/capturas"
    sub = subprocess.Popen(["docker", "compose", "-p", projeto, "exec", "-T",
                            "mosquitto", "mosquitto_sub", "-h", "127.0.0.1",
                            "-q", "1", "-t", topico, "-C", str(qtd), "-W", "80"],
                           cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    iniciado = False
    try:
        time.sleep(2)
        compose(projeto, "run", "-d", "--rm", "--no-deps", "--name", nome,
                "-e", "CAMERA_INTERVAL_SECONDS=3", "-e", f"CAMERA_ID={camera_id}",
                "-e", f"CAMERA_BUCKET={bucket}",
                "-e", f"BUCKET_FOTOGRAFIAS_PROTEGIDAS={bucket}",
                "-e", "CAMERA_SOURCE=simulated", "camera-producer", timeout=50)
        iniciado = True
        eventos, _ = sub.communicate(timeout=95)
        if sub.returncode:
            raise RuntimeError("Mensagens MQTT de camera nao recebidas.")
        dados = [json.loads(linha) for linha in eventos.splitlines() if linha.strip()]
        if len(dados) != qtd:
            raise RuntimeError("Quantidade de capturas incorreta.")
        return dados
    finally:
        if sub.poll() is None:
            sub.kill()
            sub.communicate()
        if iniciado:
            comando(["docker", "stop", "--time", "8", nome], timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executar", action="store_true",
                        help="Autoriza somente objetos sinteticos no projeto de teste novo")
    args = parser.parse_args()
    if not args.executar:
        print("Teste nao iniciado; informe --executar para criar projeto isolado.")
        return
    projeto = "cameratest" + uuid.uuid4().hex[:12]
    projeto_livre(projeto)
    print(f"Projeto isolado: {projeto}", flush=True)
    inicializou = False
    try:
        compose(projeto, "up", "-d", "--build", "--wait",
                "mosquitto", "seaweedfs", timeout=240)
        inicializou = True
        compose(projeto, "build", "camera-producer", "infra-validation", timeout=240)
        bucket = bucket_isolado(projeto)
        camera_id = "teste-cam-" + uuid.uuid4().hex[:12]
        eventos = capturas(projeto, camera_id, bucket, 2)
        for evento in eventos:
            if (evento["bucket"] != bucket or evento["camera_id"] != camera_id
                    or evento["source"] != "simulada" or evento["content_type"] != "image/jpeg"
                    or not evento.get("version_id") or evento["version_id"] == "null"):
                raise RuntimeError("Contrato MQTT ou VersionId protegido invalido.")
            instante = datetime.fromisoformat(evento["timestamp"].replace("Z", "+00:00"))
            if instante.tzinfo is None or abs((datetime.now(timezone.utc)-instante).total_seconds()) > 240:
                raise RuntimeError("Timestamp sem UTC valido.")
            saida = compose(projeto, "run", "--rm", "--no-deps", "camera-producer",
                            "python", "-c", CONFERIR, json.dumps(evento), timeout=65)
            validacao = json.loads(saida)
            if not validacao["sha256_confere"] or validacao["anonimo"] != 403:
                raise RuntimeError("Falha de integridade ou privacidade.")
        print(f"APROVADO: {len(eventos)} imagens sinteticas, MQTT QoS1, Object Lock e VersionId.")
    finally:
        if inicializou:
            try:
                compose(projeto, "stop", "mosquitto", "seaweedfs", timeout=60)
            except Exception:
                print("Aviso: confira os containers do teste antes de encerrar.")
        print(f"Volumes do laboratorio preservados para auditoria: {projeto}")


if __name__ == "__main__":
    main()
