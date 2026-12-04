"""Métricas da Etapa 4 (Python puro, sem dependências): presença por imagem, AP de caixas,
erro de contagem, CER/WER. As predições brutas são gravadas com limiar baixo (0,01) para que o
limiar seja escolhido depois, só no conjunto de desenvolvimento.

Predição: {"id": ..., "deteccoes": [{"classe": str, "confianca": float, "caixa_rel": [x0, y0, x1, y1]}]}
Item anotado: {"id", "categoria", "quantidade_vasos", "vasos": [{"caixa_rel", "grupo"}]}
"""
import re
import unicodedata

LIMIARES_IOU = [round(0.5 + 0.05 * i, 2) for i in range(10)]
GRADE_LIMIARES = [0.01, 0.02, 0.03] + [round(0.05 * i, 2) for i in range(1, 20)]


def deteccoes_validas(predicao, classes, limiar=0.0):
    return [d for d in predicao["deteccoes"] if d["classe"] in classes and d["confianca"] >= limiar]


def positivo(item):
    return item["categoria"] == "vaso_de_planta"


def presenca(predicoes, itens, classes, limiar):
    """Classificação por imagem: há vaso de planta? (positivo = ≥ 1 detecção válida)."""
    por_id = {p["id"]: p for p in predicoes}
    tp = fp = fn = tn = 0
    for item in itens:
        detectou = bool(deteccoes_validas(por_id[item["id"]], classes, limiar))
        if positivo(item):
            tp, fn = tp + detectou, fn + (not detectou)
        else:
            fp, tn = fp + detectou, tn + (not detectou)
    precisao = tp / (tp + fp) if tp + fp else 0.0
    revocacao = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precisao * revocacao / (precisao + revocacao) if precisao + revocacao else 0.0
    especificidade = tn / (tn + fp) if tn + fp else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precisao": precisao, "revocacao": revocacao,
            "f1": f1, "especificidade": especificidade}


def escolher_limiar(predicoes, itens, classes, grade=GRADE_LIMIARES):
    """Limiar de maior F1 de presença (empate: o maior limiar, mais conservador)."""
    return max(grade, key=lambda t: (round(presenca(predicoes, itens, classes, t)["f1"], 6), t))


def iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    uniao = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / uniao if uniao > 0 else 0.0


def contido_em(det, grupo):
    """Fração da área da detecção dentro da caixa de grupo (IoA)."""
    ix = max(0.0, min(det[2], grupo[2]) - max(det[0], grupo[0]))
    iy = max(0.0, min(det[3], grupo[3]) - max(det[1], grupo[1]))
    area = (det[2] - det[0]) * (det[3] - det[1])
    return ix * iy / area if area > 0 else 0.0


def ap_101(revocacoes, precisoes):
    """AP interpolada em 101 pontos (convenção COCO)."""
    for i in range(len(precisoes) - 2, -1, -1):
        precisoes[i] = max(precisoes[i], precisoes[i + 1])
    total, j = 0.0, 0
    for r in [k / 100 for k in range(101)]:
        while j < len(revocacoes) and revocacoes[j] < r:
            j += 1
        total += precisoes[j] if j < len(revocacoes) else 0.0
    return total / 101


def ap_caixas(predicoes, itens, classes, limiar_iou):
    """AP de caixas da classe vaso. Caixas `grupo` (IsGroupOf) agem como "crowd": detecções
    dentro delas (IoA ≥ 0,5) são ignoradas, e elas não entram no total de verdadeiros."""
    por_id = {p["id"]: p for p in predicoes}
    candidatas, total = [], 0
    for item in itens:
        verdade = [v["caixa_rel"] for v in item.get("vasos", []) if not v["grupo"]]
        grupos = [v["caixa_rel"] for v in item.get("vasos", []) if v["grupo"]]
        total += len(verdade)
        usadas = set()
        for d in sorted(deteccoes_validas(por_id[item["id"]], classes), key=lambda d: -d["confianca"]):
            melhor, indice = 0.0, None
            for k, caixa in enumerate(verdade):
                valor = iou(d["caixa_rel"], caixa)
                if k not in usadas and valor > melhor:
                    melhor, indice = valor, k
            if indice is not None and melhor >= limiar_iou:
                usadas.add(indice)
                candidatas.append((d["confianca"], 1))
            elif any(contido_em(d["caixa_rel"], g) >= 0.5 for g in grupos):
                continue
            else:
                candidatas.append((d["confianca"], 0))
    if not total:
        return 0.0
    candidatas.sort(key=lambda c: -c[0])
    acertos = falsos = 0
    revocacoes, precisoes = [], []
    for _, acerto in candidatas:
        acertos, falsos = acertos + acerto, falsos + (1 - acerto)
        revocacoes.append(acertos / total)
        precisoes.append(acertos / (acertos + falsos))
    return ap_101(revocacoes, precisoes)


def resumo_caixas(predicoes, itens, classes):
    valores = [ap_caixas(predicoes, itens, classes, t) for t in LIMIARES_IOU]
    return {"ap50": valores[0], "ap50_95": sum(valores) / len(valores)}


def erro_contagem(predicoes, itens, classes, limiar):
    """Erro absoluto médio do número de vasos (só imagens sem caixa de grupo)."""
    por_id = {p["id"]: p for p in predicoes}
    erros = [abs(len(deteccoes_validas(por_id[i["id"]], classes, limiar)) - i["quantidade_vasos"])
             for i in itens if not any(v["grupo"] for v in i.get("vasos", []))]
    return sum(erros) / len(erros) if erros else 0.0


def normalizar(texto):
    """Maiúsculas, sem acento, só letras/dígitos separados por um espaço."""
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().upper()
    return " ".join(re.findall(r"[A-Z0-9]+", texto))


def levenshtein(a, b):
    anterior = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        atual = [i]
        for j, y in enumerate(b, 1):
            atual.append(min(anterior[j] + 1, atual[j - 1] + 1, anterior[j - 1] + (x != y)))
        anterior = atual
    return anterior[-1]


def cer(referencia, hipotese):
    ref, hip = normalizar(referencia), normalizar(hipotese)
    return levenshtein(ref, hip) / max(1, len(ref))


def wer(referencia, hipotese):
    ref, hip = normalizar(referencia).split(), normalizar(hipotese).split()
    return levenshtein(ref, hip) / max(1, len(ref))


def revocacao_palavras(referencia, hipotese):
    """Fração das palavras esperadas que aparecem na leitura (ordem e ruído não importam)."""
    ref, hip = normalizar(referencia).split(), set(normalizar(hipotese).split())
    return sum(p in hip for p in ref) / len(ref) if ref else 0.0


def mediana_p95(valores):
    ordenados = sorted(valores)
    if not ordenados:
        return 0.0, 0.0
    n = len(ordenados)
    meio = ordenados[n // 2] if n % 2 else (ordenados[n // 2 - 1] + ordenados[n // 2]) / 2
    posicao = 0.95 * (n - 1)
    baixo = int(posicao)
    alto = min(baixo + 1, n - 1)
    return meio, ordenados[baixo] + (ordenados[alto] - ordenados[baixo]) * (posicao - baixo)
