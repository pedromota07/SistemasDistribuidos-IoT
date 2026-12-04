# Imagem de benchmark (Etapa 4). Nunca usada pelo docker-compose de produção.
# Pesos baixados no build a partir dos releases oficiais da Ultralytics; SHA-256 gravado em
# /modelos/SHA256SUMS e conferido em toda execução. A avaliação roda com --network none.
FROM python:3.11-slim@sha256:07d4824036af339fa1b6ef769cc99d9c10a141769538b52b3b597c84f7a7b535

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HOME=/opt/cache YOLO_CONFIG_DIR=/opt/cache/ultralytics MPLCONFIGDIR=/tmp/matplotlib \
    OMP_NUM_THREADS=2 MKL_NUM_THREADS=2

RUN apt-get update \
 && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1+cpu torchvision==0.20.1+cpu \
 && pip install -r /tmp/requirements.txt \
 && pip install "git+https://github.com/ultralytics/CLIP.git" \
 && pip freeze > /opt/pip-freeze.txt \
 && pip check

WORKDIR /modelos
COPY preparar_modelos.py /opt/bench/preparar_modelos.py
# Baixa os pesos, aquece os codificadores de texto (CLIP / MobileCLIP) e registra os SHA-256.
RUN python -B /opt/bench/preparar_modelos.py /modelos && chmod -R a+rX /modelos /opt/cache

COPY metricas.py avaliar_deteccao.py /opt/bench/
WORKDIR /opt/bench
USER 10001:10001
