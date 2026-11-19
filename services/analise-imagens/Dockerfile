FROM python:3.11-slim@sha256:07d4824036af339fa1b6ef769cc99d9c10a141769538b52b3b597c84f7a7b535

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    YOLO_CONFIG_DIR=/tmp/ultralytics \
    YOLO_OFFLINE=1 \
    OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2 \
    OMP_THREAD_LIMIT=1

# Tesseract e idiomas do sistema operacional; libgl/glib exigidas pelo OpenCV do Ultralytics.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-por tesseract-ocr-eng libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
# PyTorch somente CPU: evita baixar a variante CUDA (vários GB) e não exige GPU.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1+cpu torchvision==0.20.1+cpu \
 && pip install -r requirements.txt \
 && pip check

# Pesos YOLOv8s pré-treinados (COCO, licença AGPL-3.0), baixados no build e conferidos por SHA-256.
# O worker roda sem internet (rede interna): nenhum download em tempo de execução.
ARG URL_PESOS=https://github.com/ultralytics/assets/releases/download/v8.2.0/yolov8s.pt
ARG SHA256_PESOS=1f47a78bf100391c2a140b7ac73a1caae18c32779be7d310658112f7ac9aa78a
RUN mkdir -p /modelos \
 && python -c "import sys,urllib.request; urllib.request.urlretrieve(sys.argv[1], '/modelos/yolov8s.pt')" "$URL_PESOS" \
 && echo "$SHA256_PESOS  /modelos/yolov8s.pt" | sha256sum -c - \
 && chmod 0444 /modelos/yolov8s.pt

# Caches de Matplotlib/fontconfig (importados pelo Ultralytics) no tmpfs: raiz é somente leitura.
ENV HOME=/tmp MPLCONFIGDIR=/tmp/matplotlib XDG_CACHE_HOME=/tmp/cache
COPY analise_imagens ./analise_imagens
COPY tests ./tests
USER 10001:10001
CMD ["python", "-B", "-m", "analise_imagens.main"]
