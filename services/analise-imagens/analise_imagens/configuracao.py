"""Configuração do worker, validada na partida. Somente nomes de variáveis ficam no Compose."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import socket
import uuid

SEGREDO_LEITURA_S3 = Path("/run/secrets/seaweed_leitura_fotografias")
SEGREDO_SENHA_BANCO = Path("/run/secrets/metadata_worker_password")
# Credenciais que o worker NUNCA pode receber: escrita/exclusão S3 e administrador do SeaweedFS.
SEGREDOS_PROIBIDOS = (Path("/run/secrets/seaweed_escrita_fotografias"), Path("/run/secrets/seaweed_s3"),
                      Path("/run/secrets/metadata_admin_password"), Path("/run/secrets/metadata_app_password"))
CLASSES_PADRAO = ("cup", "vase", "potted plant")
SUFIXOS_OCR = ("-ocr-det", "-ocr-sempre")


@dataclass(frozen=True)
class PerfilDeteccao:
    """Modelo, classes e limiar padrão de uma versão base do pipeline (variáveis podem sobrescrever)."""
    arquivo: str
    sha256: str
    classes: tuple
    limiar: float


# v3 (professor): YOLOv8s COCO; classes cup/vase/potted plant.
PERFIL_COCO_V3 = PerfilDeteccao("yolov8s.pt", "1f47a78bf100391c2a140b7ac73a1caae18c32779be7d310658112f7ac9aa78a",
                                CLASSES_PADRAO, 0.35)
# v4 (Etapa 4): YOLO-World v2-s com vocabulário fixado no build (ferramentas/fixar_vocabulario.py).
# As classes de interesse são só o vaso; vase/cup/mug/bowl existem no modelo para absorver objetos
# parecidos e são descartadas. Limiar 0,05 aprovado na Etapa 4 (F1 0,905 no teste do Open Images).
VERSAO_VASOS_V4 = "yoloworld-s-vasos-tesseract-v4"
PERFIL_VASOS_V4 = PerfilDeteccao("yolo-vasos-v4.pt", "e64dae8dfd6060d281dffb8e08b5c768e5ca719b4e4ced1a3ea9f182a1f80951",
                                 ("flower pot", "plant pot", "planter"), 0.05)
VERSAO_VASOS_V41 = "yoloworld-s-vasos-tesseract-v4.1"
PERFIS_DETECCAO = {VERSAO_VASOS_V4: PERFIL_VASOS_V4, VERSAO_VASOS_V41: PERFIL_VASOS_V4}


def ocr_glifos_ampliado(versao):
    """Ativa o novo OCR apenas na versão que identifica o comportamento."""
    return versao.removesuffix("-ocr-det").removesuffix("-ocr-sempre") == VERSAO_VASOS_V41


def perfil_deteccao(versao):
    """Perfil da versão base; bases sem perfil próprio usam o YOLOv8s COCO da v3."""
    for sufixo in SUFIXOS_OCR:
        versao = versao.removesuffix(sufixo)
    return PERFIS_DETECCAO.get(versao, PERFIL_COCO_V3)


class ConfiguracaoInvalida(Exception):
    """Mensagem constante, sem valores de configuração."""


def inteiro(nome, padrao, minimo, maximo):
    try:
        valor = int(os.getenv(nome) or str(padrao))
    except ValueError:
        raise ConfiguracaoInvalida(nome) from None
    if not minimo <= valor <= maximo:
        raise ConfiguracaoInvalida(nome)
    return valor


def decimal(nome, padrao, minimo, maximo):
    # Vazio = padrão: o Compose repassa a variável sem valor para valer o padrão do perfil.
    try:
        valor = float(os.getenv(nome) or str(padrao))
    except ValueError:
        raise ConfiguracaoInvalida(nome) from None
    if not minimo < valor < maximo:
        raise ConfiguracaoInvalida(nome)
    return valor


def booleano(nome, padrao):
    valor = os.getenv(nome, "1" if padrao else "0")
    if valor not in ("0", "1"):
        raise ConfiguracaoInvalida(nome)
    return valor == "1"


def versao_pipeline_configurada(ocr_sem_deteccao):
    versao = os.getenv("VERSAO_PIPELINE_ANALISE", "yolov8s-coco-tesseract-v3")
    sufixo = SUFIXOS_OCR[1 if ocr_sem_deteccao else 0]
    if not versao.endswith(SUFIXOS_OCR):
        versao += sufixo
    if (not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", versao) or not versao.endswith(sufixo)
            or versao.removesuffix(sufixo) in ("yolov8s-coco-tesseract-v1", "yolov8s-coco-tesseract-v2")):
        raise ConfiguracaoInvalida("VERSAO_PIPELINE_ANALISE")
    return versao


def identificador_worker():
    # Hostname do contêiner + sufixo aleatório: distingue réplicas e reinícios.
    base = re.sub(r"[^A-Za-z0-9._-]", "-", socket.gethostname())[:60] or "worker"
    return f"{base}:{uuid.uuid4().hex[:12]}"


@dataclass(frozen=True)
class ConfiguracaoWorker:
    versao_pipeline: str
    caminho_modelo: Path
    sha256_modelo: str
    nome_modelo: str
    limiar_confianca: float
    tamanho_inferencia: int
    classes_interesse: tuple
    idiomas_ocr: str
    tempo_limite_ocr: int
    limiar_confianca_ocr: int
    maximo_regioes_ocr: int
    duracao_reserva: int
    maximo_tentativas: int
    espera_base_retentativa: int
    espera_maxima_retentativa: int
    intervalo_ociosidade: float
    intervalo_reconciliacao: int
    endpoint_s3: str
    bucket: str
    host_banco: str
    nome_banco: str
    threads_inferencia: int
    ocr_sem_deteccao: bool = False
    dono: str = field(default_factory=identificador_worker)
    reconciliar_fotografias: bool = False

    @classmethod
    def ambiente(cls):
        ocr_sem_deteccao = booleano("OCR_SEM_DETECCAO", False)
        versao = versao_pipeline_configurada(ocr_sem_deteccao)
        perfil = perfil_deteccao(versao)
        idiomas = os.getenv("IDIOMAS_OCR") or "por+eng"
        classes = tuple(c.strip() for c in (os.getenv("CLASSES_INTERESSE") or ",".join(perfil.classes)).split(",") if c.strip())
        sha256 = os.getenv("SHA256_MODELO_YOLO") or perfil.sha256
        caminho = Path(os.getenv("CAMINHO_MODELO_YOLO") or f"/modelos/{perfil.arquivo}")
        if (not re.fullmatch(r"[a-z]{3}(\+[a-z]{3}){0,3}", idiomas)
                or not classes or any(not re.fullmatch(r"[a-z][a-z ]{0,39}", c) for c in classes)
                or not re.fullmatch(r"[0-9a-f]{64}", sha256) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", caminho.name)):
            raise ConfiguracaoInvalida("parametros")
        # Com OCR condicionado à detecção, as classes definem quando há OCR: ficam as do perfil.
        if not ocr_sem_deteccao and set(classes) != set(perfil.classes):
            raise ConfiguracaoInvalida("CLASSES_INTERESSE")
        return cls(
            versao_pipeline=versao, caminho_modelo=caminho, sha256_modelo=sha256, nome_modelo=caminho.name,
            limiar_confianca=decimal("LIMIAR_CONFIANCA_YOLO", perfil.limiar, 0, 1),
            tamanho_inferencia=inteiro("TAMANHO_INFERENCIA_YOLO", 640, 320, 1280),
            classes_interesse=classes, idiomas_ocr=idiomas,
            tempo_limite_ocr=inteiro("TEMPO_LIMITE_OCR_SEGUNDOS", 20, 1, 120),
            limiar_confianca_ocr=inteiro("LIMIAR_CONFIANCA_OCR", 60, 0, 100),
            maximo_regioes_ocr=inteiro("MAXIMO_REGIOES_OCR", 10, 0, 50),
            duracao_reserva=inteiro("DURACAO_RESERVA_SEGUNDOS", 300, 10, 3600),
            maximo_tentativas=inteiro("MAXIMO_TENTATIVAS_ANALISE", 3, 1, 10),
            espera_base_retentativa=inteiro("ESPERA_BASE_RETENTATIVA_SEGUNDOS", 30, 1, 3600),
            espera_maxima_retentativa=inteiro("ESPERA_MAXIMA_RETENTATIVA_SEGUNDOS", 900, 1, 86400),
            intervalo_ociosidade=decimal("INTERVALO_OCIOSIDADE_SEGUNDOS", 5, 0, 600),
            intervalo_reconciliacao=inteiro("INTERVALO_RECONCILIACAO_SEGUNDOS", 300, 10, 86400),
            endpoint_s3=os.getenv("ENDPOINT_S3_FOTOGRAFIAS", "http://seaweedfs:8333"),
            bucket=os.getenv("BUCKET_FOTOGRAFIAS", "fotos-dev"),
            host_banco=os.getenv("HOST_BANCO_METADADOS", "metadata-db"),
            nome_banco=os.getenv("NOME_BANCO_METADADOS", "agricultura"),
            threads_inferencia=inteiro("THREADS_INFERENCIA", 2, 1, 16),
            ocr_sem_deteccao=ocr_sem_deteccao,
            reconciliar_fotografias=booleano("RECONCILIAR_TAREFAS_ANALISE", False),
        )


def conferir_segredos(proibidos=SEGREDOS_PROIBIDOS):
    """Recusa iniciar se alguma credencial de escrita/administração estiver montada."""
    presentes = [caminho.name for caminho in proibidos if caminho.exists()]
    if presentes:
        raise ConfiguracaoInvalida("segredo_proibido_montado")


def credencial_leitura(caminho=SEGREDO_LEITURA_S3):
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        chave, segredo = dados["accessKey"], dados["secretKey"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ConfiguracaoInvalida("credencial_s3") from None
    if not all(isinstance(v, str) and 16 <= len(v) <= 256 for v in (chave, segredo)):
        raise ConfiguracaoInvalida("credencial_s3")
    return chave, segredo


def senha_banco(caminho=SEGREDO_SENHA_BANCO):
    try:
        return caminho.read_text(encoding="utf-8").strip()
    except OSError:
        raise ConfiguracaoInvalida("senha_banco") from None
