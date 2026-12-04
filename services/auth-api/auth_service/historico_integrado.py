"""Correlação temporal foto ↔ sensor por regra explícita, sem interpolação.

Regra: para cada foto com instante de captura utilizável (ver politica_temporal) e para cada
campo, escolhe a leitura bruta de menor |Δt| desde que |Δt| ≤ tolerância. Empate fica com a
leitura anterior à captura. Leituras com valor nulo são ignoradas; nada é interpolado nem médio.
Fotos sem instante utilizável nunca são correlacionadas (o horário de envio não é horário de
captura). A mesma função serve a consulta ao vivo e a associação persistida.
"""
from bisect import bisect_left
from datetime import timezone

from auth_service.consulta_sensores import EPOCA, instante_em_nanos

REGRA_CORRELACAO = "leitura_mais_proxima_por_campo_ate_tolerancia_empate_anterior"


def nanos_de_datetime(valor):
    intervalo = valor.astimezone(timezone.utc) - EPOCA
    return (intervalo.days * 86400 + intervalo.seconds) * 1_000_000_000 + intervalo.microseconds * 1000


class SeriesPorCampo:
    """Leituras válidas ordenadas por instante, uma série por campo (preparo único por consulta)."""

    def __init__(self, leituras, campos):
        self.por_campo = {campo: [] for campo in campos}
        for leitura in leituras:
            if leitura["campo"] in self.por_campo and leitura["valor"] is not None:
                self.por_campo[leitura["campo"]].append((instante_em_nanos(leitura["instante"]), leitura))
        for serie in self.por_campo.values():
            serie.sort(key=lambda par: par[0])
        self.instantes = {campo: [instante for instante, _ in serie] for campo, serie in self.por_campo.items()}

    def mais_proxima(self, campo, alvo_ns, tolerancia_ns):
        serie = self.por_campo[campo]
        posicao = bisect_left(self.instantes[campo], alvo_ns)
        candidatos = []
        if posicao > 0:
            candidatos.append(serie[posicao - 1])          # anterior ou igual
        if posicao < len(serie):
            candidatos.append(serie[posicao])              # posterior ou igual
        melhor = None
        for instante, leitura in candidatos:
            distancia = abs(instante - alvo_ns)
            if distancia > tolerancia_ns:
                continue
            # Empate: a anterior foi adicionada primeiro e só é trocada por distância estritamente menor.
            if melhor is None or distancia < melhor[0]:
                melhor = (distancia, instante, leitura)
        if melhor is None:
            return None
        _, instante, leitura = melhor
        return {"instante": leitura["instante"], "valor": leitura["valor"], "marcadores": leitura["marcadores"],
                "diferenca_segundos": round((instante - alvo_ns) / 1_000_000_000, 3)}

    def associar(self, instante_utc, tolerancia_segundos):
        alvo = nanos_de_datetime(instante_utc)
        tolerancia_ns = tolerancia_segundos * 1_000_000_000
        return {campo: self.mais_proxima(campo, alvo, tolerancia_ns) for campo in self.por_campo}


def correlacionar(fotos, leituras, campos, tolerancia_segundos, instante_de=None):
    """fotos: itens com foto_id; `instante_de(foto)` devolve o datetime UTC de referência ou None.

    Sem `instante_de`, usa capturada_em_utc (comportamento original).
    """
    instante_de = instante_de or (lambda foto: foto.capturada_em_utc)
    series = SeriesPorCampo(leituras, campos)
    correspondencias = []
    for foto in fotos:
        instante = instante_de(foto)
        if instante is None:
            continue
        por_foto = series.associar(instante, tolerancia_segundos)
        correspondencias.append({"foto_id": str(foto.foto_id), "leituras": por_foto,
                                 "campos_sem_correspondencia": [c for c, v in por_foto.items() if v is None]})
    return correspondencias
