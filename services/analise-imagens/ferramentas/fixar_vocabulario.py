"""Build da imagem (estágio `vocabulario`): fixa o vocabulário do YOLO-World v2 nos pesos.

Os embeddings de texto (CLIP ViT-B/32) dos prompts são calculados UMA vez aqui e gravados no
modelo; o worker carrega o arquivo resultante sem CLIP e sem internet. A gravação é
determinística (data fixa, sem metadados variáveis; o torch usa o NOME do arquivo dentro do zip,
por isso o nome de saída também é fixo: yolo-vasos-v4.pt), para que o SHA-256 possa ser fixado no
Dockerfile e conferido na partida do worker, como o peso da v3.

Prompts escolhidos na Etapa 4 só no conjunto de desenvolvimento (Open Images V7, validation):
"flower pot", "plant pot" e "planter" são o vaso; "vase", "cup", "mug" e "bowl" absorvem objetos
parecidos e são descartados pelo worker (não estão em CLASSES_INTERESSE).

  python -B fixar_vocabulario.py <yolov8s-worldv2.pt> <saida.pt>
"""
from copy import deepcopy
from pathlib import Path
import sys

import torch
from ultralytics import YOLO

PROMPTS = ("flower pot", "plant pot", "planter", "vase", "cup", "mug", "bowl")
PROMPTS_CATEGORIAS = ("flower pot", "plant pot", "planter", "potted plant", "vase", "cup", "mug", "bowl")
DATA_FIXA = "2026-12-03T00:00:00"


def main():
    origem, saida = sys.argv[1], sys.argv[2]
    torch.manual_seed(0)
    modelo = YOLO(origem)
    prompts = PROMPTS_CATEGORIAS if Path(saida).name == "yolo-categorias.pt" else PROMPTS
    modelo.set_classes(list(prompts))
    # O 8.3.40 guarda o CLIP como submódulo (`clip_model`) para reutilizá-lo: sai antes de gravar,
    # senão o arquivo leva ~300 MB do CLIP e o worker o carregaria sem uso.
    if hasattr(modelo.model, "clip_model"):
        del modelo.model.clip_model
    rede = deepcopy(modelo.model).half()
    rede.names = dict(enumerate(prompts))
    # O caminho de origem iria para o pickle (pt_path e args["model"]) e mudaria o SHA.
    rede.pt_path = Path(origem).name
    if isinstance(getattr(rede, "args", None), dict) and "model" in rede.args:
        rede.args = {**rede.args, "model": Path(origem).name}   # 8.3.40 grava lista; o dicionário é o formato do COCO
    for parametro in rede.parameters():
        parametro.requires_grad_(False)
    torch.save({"model": rede, "date": DATA_FIXA, "version": "fixado", "train_args": {}, "epoch": -1,
                "best_fitness": None, "ema": None, "updates": None, "optimizer": None}, saida)
    print("classes:", list(rede.names.values()))


if __name__ == "__main__":
    main()
