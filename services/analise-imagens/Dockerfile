FROM python:3.11-slim@sha256:07d4824036af339fa1b6ef769cc99d9c10a141769538b52b3b597c84f7a7b535 AS vocabulario
# Estágio de build (Etapa 4): fixa o vocabulário do YOLO-World nos pesos. CLIP e git ficam só aqui;
# a imagem final não os contém e o worker continua sem internet.
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HOME=/tmp YOLO_CONFIG_DIR=/tmp/ultralytics YOLO_OFFLINE=1
RUN apt-get update  && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0  && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1+cpu torchvision==0.20.1+cpu  && pip install -r /tmp/requirements.txt  && pip install "git+https://github.com/ultralytics/CLIP.git@7ffa84b3bfa40c42ecc1c77147a855e69cb2dd40"
# Peso oficial YOLO-World v2-s (Ultralytics, AGPL-3.0) conferido por SHA-256 antes do uso.
ARG URL_PESOS_MUNDO=https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8s-worldv2.pt
ARG SHA256_PESOS_MUNDO=9b2c17ab6124a913e9b3a5c170617920d91b0f01111a8479da69f00e2cf27792
# CLIP ViT-B/32 em camada própria (cache): o pacote clip confere o SHA-256 do download e recusa
# arquivo corrompido; tenta de novo até 3 vezes.
RUN for tentativa in 1 2 3; do \
      python -c "import clip; clip.load('ViT-B/32', device='cpu')" && break; \
      rm -f /tmp/.cache/clip/*.pt; [ "$tentativa" = 3 ] && exit 1; sleep 5; \
    done
COPY ferramentas/fixar_vocabulario.py /tmp/fixar_vocabulario.py
RUN mkdir -p /modelos  && python -c "import sys,urllib.request; urllib.request.urlretrieve(sys.argv[1], '/tmp/yolov8s-worldv2.pt')" "$URL_PESOS_MUNDO"  && echo "$SHA256_PESOS_MUNDO  /tmp/yolov8s-worldv2.pt" | sha256sum -c -  && python -B /tmp/fixar_vocabulario.py /tmp/yolov8s-worldv2.pt /modelos/yolo-vasos-v4.pt  && sha256sum /modelos/yolo-vasos-v4.pt

# Perfil ativo (copo, planta em vaso e vaso de planta): mesmo peso de origem, vocabulário próprio.
RUN python -B /tmp/fixar_vocabulario.py /tmp/yolov8s-worldv2.pt /modelos/yolo-categorias.pt  && sha256sum /modelos/yolo-categorias.pt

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

# v4 (Etapa 4): YOLO-World v2-s com vocabulário de vasos fixado no estágio `vocabulario`.
# O SHA fixa o resultado da gravação determinística; o worker confere de novo na partida.
ARG SHA256_PESOS_VASOS=e64dae8dfd6060d281dffb8e08b5c768e5ca719b4e4ced1a3ea9f182a1f80951
ARG SHA256_PESOS_CATEGORIAS=c384648e20ed19bbff3d915a1c466431bc61a6e7251e0553f1406cc7c02d6846
COPY --from=vocabulario /modelos/yolo-categorias.pt /modelos/yolo-categorias.pt
RUN echo "$SHA256_PESOS_CATEGORIAS  /modelos/yolo-categorias.pt" | sha256sum -c -  && chmod 0444 /modelos/yolo-categorias.pt
COPY --from=vocabulario /modelos/yolo-vasos-v4.pt /modelos/yolo-vasos-v4.pt
RUN echo "$SHA256_PESOS_VASOS  /modelos/yolo-vasos-v4.pt" | sha256sum -c -  && chmod 0444 /modelos/yolo-vasos-v4.pt

# Caches de Matplotlib/fontconfig (importados pelo Ultralytics) no tmpfs: raiz é somente leitura.
ENV HOME=/tmp MPLCONFIGDIR=/tmp/matplotlib XDG_CACHE_HOME=/tmp/cache
COPY analise_imagens ./analise_imagens
COPY tests ./tests
USER 10001:10001
CMD ["python", "-B", "-m", "analise_imagens.main"]
