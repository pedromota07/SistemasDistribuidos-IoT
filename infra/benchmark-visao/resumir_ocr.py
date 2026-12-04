"""CER/WER por modo de OCR, separado pela partição de cena (desenvolvimento × teste).

O modo é escolhido no desenvolvimento (menor CER médio; empate: maior revocação de palavras)
e só então lido no teste. Imagens sem texto esperado medem caracteres espúrios.

  python -B resumir_ocr.py <dominio.json> <leituras.json>
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import metricas  # noqa: E402


def sem_linhas_repetidas(texto):
    """O pipeline junta OCR da cena e das regiões: a mesma linha aparece 2–3 vezes. Para o CER,
    cada linha distinta conta uma vez (a repetição não é erro de leitura)."""
    vistas = []
    for linha in (texto or "").splitlines():
        if metricas.normalizar(linha) and metricas.normalizar(linha) not in [metricas.normalizar(v) for v in vistas]:
            vistas.append(linha)
    return "\n".join(vistas)


def avaliar(itens, registros, modo):
    cers, wers, revocacoes, espurios, tempos = [], [], [], [], []
    for item in itens:
        leitura = sem_linhas_repetidas(registros[item["id"]]["leituras"][modo])
        tempos.append(registros[item["id"]]["tempos_ms"][modo])
        if item["texto_esperado"]:
            cers.append(min(1.0, metricas.cer(item["texto_esperado"], leitura)))
            wers.append(min(1.0, metricas.wer(item["texto_esperado"], leitura)))
            revocacoes.append(metricas.revocacao_palavras(item["texto_esperado"], leitura))
        else:
            espurios.append(len(metricas.normalizar(leitura)))
    mediana, p95 = metricas.mediana_p95(tempos)
    media = lambda v: sum(v) / len(v) if v else 0.0  # noqa: E731
    return {"cer": media(cers), "wer": media(wers), "revocacao_palavras": media(revocacoes),
            "imagens_com_alguma_palavra": sum(r > 0 for r in revocacoes), "imagens_com_texto": len(revocacoes),
            "espurios_sem_texto": sum(espurios), "mediana_ms": mediana, "p95_ms": p95}


def main():
    dominio = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["itens"]
    dados = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    registros = {r["id"]: r for r in dados["registros"]}
    modos = [m for m in next(iter(registros.values()))["leituras"] if not m.startswith("_")]
    particoes = {p: [i for i in dominio if i["particao_ocr"] == p] for p in ("desenvolvimento", "teste")}
    tabela = {m: {p: avaliar(itens, registros, m) for p, itens in particoes.items()} for m in modos}
    escolhido = min(modos, key=lambda m: (round(tabela[m]["desenvolvimento"]["cer"], 6),
                                          -tabela[m]["desenvolvimento"]["revocacao_palavras"]))
    print(f"{'modo':22} | {'dev CER':>7} {'WER':>5} {'rev':>5} {'ms':>6} | {'teste CER':>9} {'WER':>5} {'rev':>5} "
          f"{'c/pal':>5} {'esp':>4} {'med ms':>7} {'p95 ms':>7}")
    for m in modos:
        d, t = tabela[m]["desenvolvimento"], tabela[m]["teste"]
        print(f"{m:22} | {d['cer']:7.3f} {d['wer']:5.2f} {d['revocacao_palavras']:5.2f} {d['mediana_ms']:6.0f} | "
              f"{t['cer']:9.3f} {t['wer']:5.2f} {t['revocacao_palavras']:5.2f} "
              f"{t['imagens_com_alguma_palavra']:>2}/{t['imagens_com_texto']:<2} {t['espurios_sem_texto']:4d} "
              f"{t['mediana_ms']:7.0f} {t['p95_ms']:7.0f}")
    print("escolhido no desenvolvimento:", escolhido)
    Path(sys.argv[2]).with_name("resumo_ocr.json").write_text(json.dumps({"escolhido": escolhido, "tabela": tabela}, indent=1),
                                                              encoding="utf-8")


if __name__ == "__main__":
    main()
