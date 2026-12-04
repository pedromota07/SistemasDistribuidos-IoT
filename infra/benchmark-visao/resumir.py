"""Tabela de métricas de detecção a partir das predições brutas.

O limiar de cada candidato é escolhido SÓ no desenvolvimento (maior F1 de presença) e então
aplicado, congelado, ao teste e ao domínio.

  python -B resumir.py <dir_conjuntos> <dir_resultados> candidato=arquivo_prefixo:classe1,classe2 ...
"@0.35" após as classes fixa o limiar (sem escolha). Ex.: base=base-yolov8s:potted plant,vase  →  lê base-yolov8s-desenvolvimento.json, -teste.json, -dominio.json
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import metricas  # noqa: E402


def carregar(caminho):
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    return dados["itens"] if isinstance(dados, dict) and "itens" in dados else dados


def main():
    dir_conjuntos, dir_resultados = Path(sys.argv[1]), Path(sys.argv[2])
    conjuntos = {nome: carregar(dir_conjuntos / f"{nome}.json") for nome in ("desenvolvimento", "teste", "dominio", "desenvolvimento_sem_planta", "teste_sem_planta")}
    linhas = []
    for especificacao in sys.argv[3:]:
        rotulo, resto = especificacao.split("=", 1)
        prefixo, classes = resto.split(":", 1)
        classes, _, fixo = classes.partition("@")   # "@0.35": limiar fixo (configuração de produção)
        classes = set(classes.split(","))
        arquivo_dev = dir_resultados / f"{prefixo}-desenvolvimento.json"
        if not arquivo_dev.exists():
            continue
        dev = json.loads(arquivo_dev.read_text(encoding="utf-8"))
        limiar = float(fixo) if fixo else metricas.escolher_limiar(dev["predicoes"], conjuntos["desenvolvimento"], classes)
        for nome, itens in conjuntos.items():
            arquivo = dir_resultados / f"{prefixo}-{nome}.json"
            if not arquivo.exists():
                continue
            dados = json.loads(arquivo.read_text(encoding="utf-8"))
            p = dados["predicoes"]
            pres = metricas.presenca(p, itens, classes, limiar)
            caixas = metricas.resumo_caixas(p, itens, classes) if nome in ("desenvolvimento", "teste") else {"ap50": None, "ap50_95": None}
            mediana, p95 = metricas.mediana_p95([x["tempo_ms"] for x in p])
            linhas.append({"candidato": rotulo, "conjunto": nome, "limiar": limiar, **pres, **caixas,
                           "mae_contagem": metricas.erro_contagem(p, itens, classes, limiar),
                           "carga_s": dados["carga_s"], "mediana_ms": mediana, "p95_ms": p95,
                           "pico_mib": dados["pico_memoria_mib"]})
    cabecalho = ["candidato", "conjunto", "limiar", "precisao", "revocacao", "f1", "especificidade",
                 "ap50", "ap50_95", "mae_contagem", "carga_s", "mediana_ms", "p95_ms", "pico_mib", "tp", "fp", "fn", "tn"]
    print("\t".join(cabecalho))
    for linha in linhas:
        print("\t".join("-" if linha[c] is None else (f"{linha[c]:.3f}" if isinstance(linha[c], float) else str(linha[c]))
                        for c in cabecalho))
    (dir_resultados / "resumo_deteccao.json").write_text(json.dumps(linhas, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
