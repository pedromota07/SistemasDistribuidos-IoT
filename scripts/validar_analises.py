"""Valida a análise de imagens em quatro fases, sem apagar dados.

1. Integração (validacao-analises): PostgreSQL isolado, SeaweedFS real, detector/OCR SIMULADOS;
   deixa amostras reais enviadas e pendentes.
2. Worker REAL (analise-imagens --uma-vez) sobre o banco isolado: YOLOv8 + Tesseract de verdade.
3. Verificação pela API dos resultados persistidos pelo worker real.
4. Provas diretas no contêiner do worker: --verificar, --prova-real (YOLO+OCR) e --ocr-direto.

As amostras ficam em .local/amostras-analise (ignorado pelo Git).
"""
import json
from pathlib import Path
import subprocess
import uuid

RAIZ = Path(__file__).resolve().parents[1]
AMOSTRAS = RAIZ / ".local" / "amostras-analise"
ASSET_ULTRALYTICS = "/usr/local/lib/python3.11/site-packages/ultralytics/assets/bus.jpg"


def docker(*argumentos, tempo=900):
    return subprocess.run(["docker", *argumentos], cwd=RAIZ, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=tempo)


def ultimo_json(texto):
    linhas = [linha for linha in texto.splitlines() if linha.startswith("{")]
    return json.loads(linhas[-1]) if linhas else {}


def rodar(servico, *comando, perfil="tools", ambiente=(), montar_amostras=True):
    argumentos = ["compose", "--profile", perfil, "run", "--rm", "--no-deps", "--name", f"{servico}-{uuid.uuid4().hex[:10]}"]
    if montar_amostras:
        argumentos += ["-v", f"{AMOSTRAS}:/amostras:ro"]
    for variavel in ambiente:
        argumentos += ["-e", variavel]
    resultado = docker(*argumentos, servico, *comando)
    for linha in resultado.stderr.splitlines():
        if linha.startswith(("test_", "Ran ", "OK", "FAILED")) or " ... " in linha:
            print(linha)
    return resultado.returncode, ultimo_json(resultado.stdout)


def main():
    if not (AMOSTRAS / "coco_000000000139.jpg").exists():
        raise SystemExit("Amostras ausentes em .local/amostras-analise (ver docs/analise_imagens.md).")
    evidencia = {}
    codigo, integracao = rodar("validacao-analises")
    evidencia["integracao"] = {**integracao, "codigo_saida": codigo}
    banco, fotos = integracao.get("banco_teste"), integracao.get("fotos_inferencia_real") or {}
    if codigo == 0 and banco and fotos:
        codigo_worker, worker = rodar("analise-imagens", "python", "-B", "-m", "analise_imagens.main", "--uma-vez",
                                      perfil="infra-v2", ambiente=[f"NOME_BANCO_METADADOS={banco}"], montar_amostras=False)
        evidencia["worker_real"] = {**worker, "codigo_saida": codigo_worker}
        codigo_verificacao, verificacao = rodar("validacao-analises", "python", "-B", "infra/validation/test_integracao_analises.py",
                                                "verificar", banco, json.dumps(fotos))
        evidencia["verificacao_api"] = {**verificacao, "codigo_saida": codigo_verificacao}
    for rotulo, comando in (("verificar", ["--verificar"]),
                            ("prova_real", ["--prova-real", "/amostras/coco_000000000139.jpg", "/amostras/placa_texto.png", ASSET_ULTRALYTICS]),
                            ("ocr_direto", ["--ocr-direto", "/amostras/placa_texto.png"])):
        codigo_prova, prova = rodar("analise-imagens", "python", "-B", "-m", "analise_imagens.main", *comando, perfil="infra-v2")
        evidencia[rotulo] = {**prova, "codigo_saida": codigo_prova}
    pasta = RAIZ / ".local"
    caminho = pasta / ("validacao-analises-" + uuid.uuid4().hex + ".json")
    caminho.write_text(json.dumps(evidencia, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(evidencia, ensure_ascii=False))
    print("Evidência sem segredos: " + str(caminho.relative_to(RAIZ)))
    aprovado = (evidencia["integracao"].get("sucesso") and evidencia.get("verificacao_api", {}).get("sucesso")
                and all(evidencia[r]["codigo_saida"] == 0 for r in ("verificar", "prova_real", "ocr_direto")))
    if not aprovado:
        raise SystemExit("Validação da análise não aprovada; dados de teste mantidos para diagnóstico.")


if __name__ == "__main__":
    main()
