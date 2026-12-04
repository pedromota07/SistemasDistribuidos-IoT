"""Monta, de forma reproduzível, os conjuntos de avaliação da Etapa 4 a partir do Open Images V7.

Anotações humanas oficiais (caixas e rótulos de imagem verificados), licença CC BY 4.0; imagens
CC BY 2.0 (licença por imagem no Open Images). Nada é anotado por modelo.

- desenvolvimento: partição `validation` do Open Images — escolha de prompts, limiares e modos de OCR;
- teste final: partição `test` — usada uma única vez, depois de congeladas as configurações.
As partições são disjuntas por construção (imagens e fotógrafos diferentes no Open Images).

Positivo: imagem com ≥ 1 caixa `Flowerpot` (vaso de planta) e sem `IsDepiction` (desenho/ilustração).
Negativo: imagem com caixa de objeto semelhante (`Vase`, `Mug`, `Coffee cup`, `Bowl`, `Jug`, `Teapot`), sem
nenhuma caixa ou rótulo humano positivo de `Flowerpot`, `Houseplant` ou `Plant`. Nível `verificado`: Flowerpot
marcado AUSENTE por humano (Confidence = 0); nível `provavel`: apenas não marcado. Verificados entram primeiro;
falsos positivos em negativos prováveis são revisados à parte (podem ser vasos não anotados).

  python -B montar_dataset.py <dir_openimages> <dir_saida> [--semente 20261203]
"""
import argparse
import collections
import csv
import json
from pathlib import Path
import random

FLOWERPOT, HOUSEPLANT, PLANT = "/m/0fm3zh", "/m/03fp41", "/m/05s2s"
DISTRATORES = {"/m/02s195": "Vase", "/m/02jvh9": "Mug", "/m/02p5f1q": "Coffee cup", "/m/04kkgm": "Bowl",
               "/m/08hvt4": "Jug", "/m/01fh4r": "Teapot"}
TAMANHOS = {"desenvolvimento": ("validation", 100, 50), "teste": ("test", 200, 100)}


def carregar(dir_oi, particao):
    caixas = collections.defaultdict(list)
    for linha in csv.DictReader(open(dir_oi / f"{particao}-annotations-bbox.csv", encoding="utf-8")):
        if linha["LabelName"] in (FLOWERPOT, HOUSEPLANT, PLANT) or linha["LabelName"] in DISTRATORES:
            caixas[linha["ImageID"]].append(linha)
    rotulos = collections.defaultdict(dict)
    for linha in csv.DictReader(open(dir_oi / f"{particao}-annotations-human-imagelabels-boxable.csv", encoding="utf-8")):
        if linha["LabelName"] in (FLOWERPOT, HOUSEPLANT, PLANT):
            rotulos[linha["ImageID"]][linha["LabelName"]] = linha["Confidence"]
    return caixas, rotulos


def registro(imagem_id, particao, conjunto, linhas, positivo):
    vasos = [l for l in linhas if l["LabelName"] == FLOWERPOT]
    return {
        "id": imagem_id, "origem": f"openimages-v7/{particao}", "conjunto": conjunto,
        "url": f"https://s3.amazonaws.com/open-images-dataset/{particao}/{imagem_id}.jpg",
        "categoria": "vaso_de_planta" if positivo else "objeto_semelhante",
        "vasos": [{"caixa_rel": [float(l["XMin"]), float(l["YMin"]), float(l["XMax"]), float(l["YMax"])],
                   "grupo": l["IsGroupOf"] == "1", "ocluido": l["IsOccluded"] == "1", "truncado": l["IsTruncated"] == "1"}
                  for l in vasos],
        "quantidade_vasos": len(vasos),
        "tem_planta": any(l["LabelName"] in (HOUSEPLANT, PLANT) for l in linhas),
        "distratores": sorted({DISTRATORES[l["LabelName"]] for l in linhas if l["LabelName"] in DISTRATORES}),
        "texto_esperado": None,   # Open Images não traz transcrição: OCR é avaliado no conjunto de domínio.
    }


def main():
    opcoes = argparse.ArgumentParser()
    opcoes.add_argument("dir_openimages", type=Path)
    opcoes.add_argument("saida", type=Path)
    opcoes.add_argument("--semente", type=int, default=20261203)
    argumentos = opcoes.parse_args()
    gerador = random.Random(argumentos.semente)
    resumo = {}
    for conjunto, (particao, n_pos, n_neg) in TAMANHOS.items():
        caixas, rotulos = carregar(argumentos.dir_openimages, particao)
        positivos = sorted(i for i, ls in caixas.items()
                           if any(l["LabelName"] == FLOWERPOT for l in ls) and not any(l["IsDepiction"] == "1" for l in ls))
        candidatos = sorted(i for i, ls in caixas.items()
                            if any(l["LabelName"] in DISTRATORES for l in ls)
                            and not any(l["LabelName"] in (FLOWERPOT, HOUSEPLANT, PLANT) for l in ls)
                            and all(rotulos[i].get(m, "0") == "0" for m in (FLOWERPOT, HOUSEPLANT, PLANT))
                            and not any(l["IsDepiction"] == "1" for l in ls))
        verificados = [i for i in candidatos if rotulos[i].get(FLOWERPOT) == "0"]
        provaveis = [i for i in candidatos if rotulos[i].get(FLOWERPOT) != "0"]
        escolhidos_pos = gerador.sample(positivos, min(n_pos, len(positivos)))
        escolhidos_neg = verificados[:n_neg] if len(verificados) >= n_neg else (
            verificados + gerador.sample(provaveis, min(n_neg - len(verificados), len(provaveis))))
        itens = [registro(i, particao, conjunto, caixas[i], True) for i in sorted(escolhidos_pos)]
        for i in sorted(escolhidos_neg):
            item = registro(i, particao, conjunto, caixas[i], False)
            item["nivel_negativo"] = "verificado" if i in verificados else "provavel"
            itens.append(item)
        negativos = candidatos
        argumentos.saida.mkdir(parents=True, exist_ok=True)
        (argumentos.saida / f"{conjunto}.json").write_text(json.dumps(itens, indent=1), encoding="utf-8")
        resumo[conjunto] = {"particao": particao, "positivos_disponiveis": len(positivos), "negativos_disponiveis": len(negativos), "negativos_verificados": sum(r.get("nivel_negativo") == "verificado" for r in itens),
                            "positivos": len(escolhidos_pos), "negativos": len(escolhidos_neg),
                            "caixas_vaso": sum(r["quantidade_vasos"] for r in itens),
                            "imagens_com_3_ou_mais_vasos": sum(r["quantidade_vasos"] >= 3 for r in itens),
                            "com_planta": sum(r["tem_planta"] for r in itens if r["categoria"] == "vaso_de_planta")}
    (argumentos.saida / "resumo.json").write_text(json.dumps(resumo, indent=1), encoding="utf-8")
    print(json.dumps(resumo, indent=1))


if __name__ == "__main__":
    main()
