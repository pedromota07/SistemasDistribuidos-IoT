"""Build do benchmark: baixa pesos oficiais, aquece codificadores de texto e grava SHA256SUMS."""
import hashlib
import os
from pathlib import Path
import sys

from ultralytics import YOLO

destino = Path(sys.argv[1])
os.chdir(destino)
FECHADOS = ["yolov8s.pt", "yolo11s.pt", "yolo26s.pt"]
ABERTOS = ["yolov8s-worldv2.pt", "yoloe-11s-seg.pt", "yoloe-26s-seg.pt"]
disponiveis = []
for nome in FECHADOS + ABERTOS:
    try:
        modelo = YOLO(nome)
        if nome in ABERTOS:
            modelo.set_classes(["flower pot"]) if "world" in nome else modelo.set_classes(["flower pot"], modelo.get_text_pe(["flower pot"]))
        disponiveis.append(nome)
    except Exception as erro:  # registra e segue: um peso indisponível não invalida os demais
        print(f"indisponivel {nome}: {type(erro).__name__}: {erro}", file=sys.stderr)
linhas = []
for arquivo in sorted(p for p in destino.rglob("*") if p.is_file() and p.suffix in (".pt", ".ts")):
    linhas.append(f"{hashlib.sha256(arquivo.read_bytes()).hexdigest()}  {arquivo.relative_to(destino)}")
for raiz in (Path(os.environ["HOME"]) / ".cache",):
    for arquivo in sorted(p for p in raiz.rglob("*") if p.is_file() and p.suffix in (".pt", ".ts")):
        linhas.append(f"{hashlib.sha256(arquivo.read_bytes()).hexdigest()}  {arquivo}")
(destino / "SHA256SUMS").write_text("\n".join(linhas) + "\n")
print("\n".join(linhas))
print("modelos:", disponiveis)
