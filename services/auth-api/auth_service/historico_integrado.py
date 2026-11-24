"""Correlação temporal foto ↔ sensor por regra explícita, sem interpolação.

Regra: para cada foto com horário de captura confiável (EXIF com fuso → capturada_em_utc) e
para cada campo, escolhe a leitura de menor |Δt| desde que |Δt| ≤ tolerância. Empate fica com
a leitura anterior à captura. Fotos sem horário confiável nunca são correlacionadas
(o horário de envio não é horário de captura).
"""
from bisect import bisect_left
from datetime import timezone

from auth_service.consulta_sensores import EPOCA, instante_em_nanos

REGRA_CORRELACAO = "leitura_mais_proxima_por_campo_ate_tolerancia_empate_anterior"


def nanos_de_datetime(valor):
    intervalo = valor.astimezone(timezone.utc) - EPOCA
    return (intervalo.days * 86400 + intervalo.seconds) * 1_000_000_000 + intervalo.microseconds * 1000


def correlacionar(fotos, leituras, campos, tolerancia_segundos):
    """fotos: itens com foto_id e capturada_em_utc; leituras: contrato de RespostaSensores."""
    tolerancia_ns = tolerancia_segundos * 1_000_000_000
    por_campo = {campo: [] for campo in campos}
    for leitura in leituras:
        if leitura["campo"] in por_campo and leitura["valor"] is not None:
            por_campo[leitura["campo"]].append((instante_em_nanos(leitura["instante"]), leitura))
    for serie in por_campo.values():
        serie.sort(key=lambda par: par[0])
    instantes_por_campo = {campo: [instante for instante, _ in serie] for campo, serie in por_campo.items()}
    correspondencias = []
    for foto in fotos:
        alvo = nanos_de_datetime(foto.capturada_em_utc)
        por_foto = {}
        for campo, serie in por_campo.items():
            posicao = bisect_left(instantes_por_campo[campo], alvo)
            candidatos = []
            if posicao > 0:
                candidatos.append(serie[posicao - 1])          # anterior ou igual
            if posicao < len(serie):
                candidatos.append(serie[posicao])              # posterior ou igual
            melhor = None
            for instante, leitura in candidatos:
                distancia = abs(instante - alvo)
                if distancia > tolerancia_ns:
                    continue
                # Empate: a anterior foi adicionada primeiro e só é trocada por distância estritamente menor.
                if melhor is None or distancia < melhor[0]:
                    melhor = (distancia, instante, leitura)
            if melhor:
                distancia, instante, leitura = melhor
                por_foto[campo] = {"instante": leitura["instante"], "valor": leitura["valor"],
                                   "marcadores": leitura["marcadores"],
                                   "diferenca_segundos": round((instante - alvo) / 1_000_000_000, 3)}
            else:
                por_foto[campo] = None
        correspondencias.append({"foto_id": str(foto.foto_id), "leituras": por_foto,
                                 "campos_sem_correspondencia": [c for c, v in por_foto.items() if v is None]})
    return correspondencias
