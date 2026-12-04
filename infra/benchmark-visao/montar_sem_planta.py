"""Subconjuntos de vasos SEM planta anotada (Open Images V7), para medir generalização a vasos vazios.

Positivo: caixa `Flowerpot`, sem `IsDepiction` e sem caixa `Houseplant`/`Plant` na imagem. A ausência de
caixa de planta não garante vaso vazio (a planta pode só não ter sido anotada): é uma aproximação, e
as métricas deste subconjunto são lidas como revocação em vasos sem planta visível anotada.

- desenvolvimento_sem_planta: partição `validation` (pode repetir imagens do desenvolvimento);
- teste_sem_planta: partição `test` (usado uma única vez, com tudo congelado).

  python -B montar_sem_planta.py <dir_openimages> <dir_conjuntos> <dir_imagens>
"""
import collections
import csv
import hashlib
import json
from pathlib import Path
import sys
import urllib.request

from montar_dataset import FLOWERPOT, HOUSEPLANT, PLANT, registro

PARTICOES = {"desenvolvimento_sem_planta": "validation", "teste_sem_planta": "test"}


def main():
    dir_oi, dir_conjuntos, dir_imagens = (Path(a) for a in sys.argv[1:4])
    for conjunto, particao in PARTICOES.items():
        caixas = collections.defaultdict(list)
        for linha in csv.DictReader(open(dir_oi / f"{particao}-annotations-bbox.csv", encoding="utf-8")):
            caixas[linha["ImageID"]].append(linha)
        ids = sorted(i for i, ls in caixas.items()
                     if any(l["LabelName"] == FLOWERPOT for l in ls)
                     and not any(l["IsDepiction"] == "1" for l in ls)
                     and not any(l["LabelName"] in (HOUSEPLANT, PLANT) for l in ls))
        itens = [registro(i, particao, conjunto, caixas[i], True) for i in ids]
        for item in itens:
            destino = dir_imagens / f"{item['id']}.jpg"
            if not destino.exists():
                urllib.request.urlretrieve(item["url"], destino)
            item["sha256"] = hashlib.sha256(destino.read_bytes()).hexdigest()
        (dir_conjuntos / f"{conjunto}.json").write_text(json.dumps(itens, indent=1), encoding="utf-8")
        print(conjunto, len(itens), "imagens,", sum(i["quantidade_vasos"] for i in itens), "caixas")


if __name__ == "__main__":
    main()
