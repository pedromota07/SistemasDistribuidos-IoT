"""Roda UM detector sobre UM manifesto e grava as predições brutas (limiar 0,01) e o desempenho.

Executado só na imagem de benchmark, com --network none, --cpus 2 e limite de memória.
Os pesos são conferidos contra /modelos/SHA256SUMS antes do uso.

  python -B avaliar_deteccao.py --modelo yolov8s.pt --manifesto /dados/conjuntos/desenvolvimento.json \
      --imagens /dados/imagens --saida /saida/yolov8s-dev.json [--prompts "flower pot;planter"]
"""
import argparse
import hashlib
import json
from pathlib import Path
import resource
import time

from PIL import Image, ImageOps

DIR_MODELOS = Path("/modelos")


def conferir_sha(nome, esperado=None):
    if esperado is None:
        somas = dict(reversed(linha.split("  ", 1)) for linha in (DIR_MODELOS / "SHA256SUMS").read_text().splitlines() if linha)
        esperado = somas.get(nome)
    obtido = hashlib.sha256((DIR_MODELOS / nome).read_bytes()).hexdigest()
    if esperado != obtido:
        raise SystemExit(f"pesos divergentes: {nome}")
    return obtido


def pico_memoria_mib():
    """Pico do cgroup do contêiner (inclui tudo) quando disponível; senão, ru_maxrss do processo."""
    for caminho in ("/sys/fs/cgroup/memory.peak", "/sys/fs/cgroup/memory/memory.max_usage_in_bytes"):
        try:
            return int(Path(caminho).read_text()) / 2**20
        except (OSError, ValueError):
            pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def deteccoes_brutas(modelo, imagem, imgsz, tta):
    """[(x0, y0, x1, y1), confiança, classe] em pixels da imagem recebida."""
    resultado = modelo.predict(source=imagem, imgsz=imgsz, conf=0.01, device="cpu", verbose=False,
                               max_det=300, augment=tta)[0]
    if resultado.boxes is None:
        return []
    return [(caixa, float(confianca), resultado.names[int(classe)]) for caixa, confianca, classe in
            zip(resultado.boxes.xyxy.tolist(), resultado.boxes.conf.tolist(), resultado.boxes.cls.tolist())]


def com_contexto(modelo, imagem, imgsz, tta, fator):
    """Passada genérica com mais contexto: a imagem vai ao centro de uma tela `fator` vezes maior
    (cinza 114, o mesmo do letterbox do YOLO), para objetos que ocupam o quadro inteiro."""
    largura, altura = round(imagem.width * fator), round(imagem.height * fator)
    dx, dy = (largura - imagem.width) // 2, (altura - imagem.height) // 2
    tela = Image.new("RGB", (largura, altura), (114, 114, 114))
    tela.paste(imagem, (dx, dy))
    saida = []
    for (x0, y0, x1, y1), confianca, classe in deteccoes_brutas(modelo, tela, imgsz, tta):
        caixa = (max(0, x0 - dx), max(0, y0 - dy), min(imagem.width, x1 - dx), min(imagem.height, y1 - dy))
        if caixa[2] - caixa[0] >= 2 and caixa[3] - caixa[1] >= 2:
            saida.append((caixa, confianca, classe))
    return saida


def suprimir(deteccoes, grupos, iou=0.6):
    """NMS por grupo: classes listadas em `grupos` (ex.: os sinônimos de vaso) competem entre si;
    as demais, só com a própria classe. Distratores nunca suprimem o vaso, nem o contrário."""
    import torch
    from torchvision.ops import batched_nms
    if not deteccoes:
        return []
    rotulos = sorted({grupos.get(c, c) for _, _, c in deteccoes})
    caixas = torch.tensor([d[0] for d in deteccoes], dtype=torch.float32)
    escores = torch.tensor([d[1] for d in deteccoes])
    indices = torch.tensor([rotulos.index(grupos.get(c, c)) for _, _, c in deteccoes])
    return [deteccoes[i] for i in batched_nms(caixas, escores, indices, iou).tolist()]


def carregar_itens(caminho):
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    return dados["itens"] if isinstance(dados, dict) else dados


def main():
    opcoes = argparse.ArgumentParser()
    opcoes.add_argument("--modelo", required=True)
    opcoes.add_argument("--manifesto", required=True)
    opcoes.add_argument("--imagens", required=True, type=Path)
    opcoes.add_argument("--saida", required=True, type=Path)
    opcoes.add_argument("--prompts", default="")
    opcoes.add_argument("--imgsz", type=int, default=640)
    opcoes.add_argument("--threads", type=int, default=2)
    opcoes.add_argument("--sha256", default=None, help="SHA esperado (imagem do worker, sem SHA256SUMS)")
    opcoes.add_argument("--fundir", default="", help="classes sinônimas (vírgula) suprimidas entre si por NMS")
    opcoes.add_argument("--tta", action="store_true", help="test-time augmentation do Ultralytics")
    opcoes.add_argument("--contexto", type=float, default=0.0, help="fator > 1: soma passada com tela ampliada")
    argumentos = opcoes.parse_args()

    import torch
    torch.set_num_threads(argumentos.threads)
    sha = conferir_sha(argumentos.modelo, argumentos.sha256)
    inicio = time.perf_counter()
    from ultralytics import YOLO
    modelo = YOLO(str(DIR_MODELOS / argumentos.modelo))
    prompts = [p.strip() for p in argumentos.prompts.split(";") if p.strip()]
    if prompts:
        if "world" in argumentos.modelo:
            modelo.set_classes(prompts)
        else:
            modelo.set_classes(prompts, modelo.get_text_pe(prompts))
    carga_s = time.perf_counter() - inicio

    grupos = {c.strip(): "vaso" for c in argumentos.fundir.split(",") if c.strip()}
    itens = carregar_itens(argumentos.manifesto)
    predicoes, tempos = [], []
    for indice, item in enumerate(itens):
        arquivo = argumentos.imagens / item.get("arquivo", f"{item['id']}.jpg")
        imagem = ImageOps.exif_transpose(Image.open(arquivo)).convert("RGB")
        if indice == 0:   # aquecimento: fora da medição
            modelo.predict(source=imagem, imgsz=argumentos.imgsz, conf=0.01, device="cpu", verbose=False)
        t0 = time.perf_counter()
        brutas = deteccoes_brutas(modelo, imagem, argumentos.imgsz, argumentos.tta)
        if argumentos.contexto > 1:
            brutas += com_contexto(modelo, imagem, argumentos.imgsz, argumentos.tta, argumentos.contexto)
        if grupos or argumentos.contexto > 1:
            brutas = suprimir(brutas, grupos)
        tempos.append((time.perf_counter() - t0) * 1000)
        deteccoes = [{"classe": classe, "confianca": round(confianca, 4),
                      "caixa_rel": [round(x0 / imagem.width, 5), round(y0 / imagem.height, 5),
                                    round(x1 / imagem.width, 5), round(y1 / imagem.height, 5)]}
                     for (x0, y0, x1, y1), confianca, classe in brutas]
        predicoes.append({"id": item["id"], "deteccoes": deteccoes, "tempo_ms": round(tempos[-1], 1)})

    argumentos.saida.write_text(json.dumps({
        "modelo": argumentos.modelo, "sha256": sha, "prompts": prompts, "imgsz": argumentos.imgsz,
        "fundir": sorted(grupos), "tta": argumentos.tta, "contexto": argumentos.contexto,
        "threads": argumentos.threads, "carga_s": round(carga_s, 3), "pico_memoria_mib": round(pico_memoria_mib(), 1),
        "imagens": len(itens), "predicoes": predicoes}), encoding="utf-8")
    ordenados = sorted(tempos)
    print(f"{argumentos.modelo} {argumentos.manifesto}: carga {carga_s:.2f}s, mediana "
          f"{ordenados[len(ordenados) // 2]:.0f} ms, p95 {ordenados[int(0.95 * (len(ordenados) - 1))]:.0f} ms, "
          f"pico {pico_memoria_mib():.0f} MiB")


if __name__ == "__main__":
    main()
