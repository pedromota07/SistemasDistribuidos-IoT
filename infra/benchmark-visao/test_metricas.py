"""Testes das métricas da Etapa 4:  python -B -m pytest infra/benchmark-visao/test_metricas.py"""
import metricas


def item(identificador, categoria, caixas=(), grupo=False):
    return {"id": identificador, "categoria": categoria, "quantidade_vasos": len(caixas),
            "vasos": [{"caixa_rel": list(c), "grupo": grupo} for c in caixas]}


def predicao(identificador, *deteccoes):
    return {"id": identificador, "deteccoes": [{"classe": c, "confianca": s, "caixa_rel": list(b)} for c, s, b in deteccoes]}


CAIXA = (0.1, 0.1, 0.5, 0.5)


def test_presenca_conta_confusao_por_imagem():
    itens = [item("a", "vaso_de_planta", [CAIXA]), item("b", "objeto_semelhante"), item("c", "vaso_de_planta", [CAIXA])]
    predicoes = [predicao("a", ("vaso", 0.9, CAIXA)), predicao("b", ("vaso", 0.4, CAIXA), ("copo", 0.99, CAIXA)), predicao("c")]
    r = metricas.presenca(predicoes, itens, {"vaso"}, 0.5)
    assert (r["tp"], r["fp"], r["fn"], r["tn"]) == (1, 0, 1, 1)
    assert metricas.presenca(predicoes, itens, {"vaso"}, 0.3)["fp"] == 1


def test_limiar_escolhido_maximiza_f1_e_prefere_o_maior_no_empate():
    itens = [item("a", "vaso_de_planta", [CAIXA]), item("b", "objeto_semelhante")]
    predicoes = [predicao("a", ("vaso", 0.8, CAIXA)), predicao("b", ("vaso", 0.3, CAIXA))]
    assert metricas.escolher_limiar(predicoes, itens, {"vaso"}) == 0.8


def test_ap_perfeita_e_falso_positivo():
    itens = [item("a", "vaso_de_planta", [CAIXA])]
    assert metricas.ap_caixas([predicao("a", ("vaso", 0.9, CAIXA))], itens, {"vaso"}, 0.5) == 1.0
    errada = predicao("a", ("vaso", 0.95, (0.6, 0.6, 0.9, 0.9)), ("vaso", 0.9, CAIXA))
    assert 0.4 < metricas.ap_caixas([errada], itens, {"vaso"}, 0.5) < 0.6


def test_caixa_de_grupo_nao_pune_deteccoes_dentro_dela():
    itens = [item("a", "vaso_de_planta", [(0.0, 0.0, 1.0, 1.0)], grupo=True)]
    r = metricas.presenca([predicao("a", ("vaso", 0.9, CAIXA))], itens, {"vaso"}, 0.5)
    assert r["tp"] == 1
    assert metricas.ap_caixas([predicao("a", ("vaso", 0.9, CAIXA))], itens, {"vaso"}, 0.5) == 0.0  # sem verdade individual
    assert metricas.erro_contagem([predicao("a")], itens, {"vaso"}, 0.5) == 0.0                     # imagem ignorada


def test_cer_wer_normalizam_acentos_e_caixa():
    assert metricas.cer("Fé em ação", "FE EM ACAO") == 0.0
    assert metricas.cer("UVA", "UYA") == 1 / 3
    assert metricas.wer("O AMOR CRESCE AQUI", "AMOR CRESCE") == 0.5
    assert metricas.revocacao_palavras("CASA", "lixo CASA 123") == 1.0
    assert metricas.cer("CASA", "") == 1.0


def test_mediana_e_p95():
    mediana, p95 = metricas.mediana_p95([1, 2, 3, 4])
    assert mediana == 2.5 and abs(p95 - 3.85) < 1e-9
    assert metricas.mediana_p95([]) == (0.0, 0.0)
