"""Associação ambiental de uma fotografia: snapshot imutável das leituras mais próximas.

O snapshot é calculado uma vez por (foto_id, versao_politica), guardado no PostgreSQL e só então
enviado ao InfluxDB. Uma nova tentativa reenvia o MESMO snapshot (sem recalcular), então leituras
que cheguem depois não produzem uma associação contraditória na mesma versão.

As leituras copiadas são referências às medições originais (sensor, instante e valor como o
InfluxDB os devolveu), nunca medições novas. Unidade e sensor vêm das tags da própria leitura;
sem a tag, ficam nulos (a unidade não é deduzida pelo nome do campo).
"""
from datetime import timezone

from auth_service.historico_integrado import REGRA_CORRELACAO, SeriesPorCampo, nanos_de_datetime
from auth_service.politica_temporal import GRANDEZAS, instante_referencia

ESTADOS_GRANDEZA = ("correspondencia_encontrada", "sem_leitura_na_tolerancia", "horario_nao_utilizavel")
ESTADOS_ASSOCIACAO = ("associada", "sem_correspondencia", "horario_nao_utilizavel")


def texto_utc(valor):
    return None if valor is None else valor.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def calcular_associacao(foto, politica, leituras=(), origem_leituras=None):
    """foto: linha de app.fotografias. leituras: contrato de consulta_sensores (brutas)."""
    referencia = instante_referencia(foto, politica)
    grandezas = {}
    if referencia.utilizavel:
        associadas = SeriesPorCampo(leituras, tuple(GRANDEZAS)).associar(referencia.instante_utc, politica.tolerancia_segundos)
        for campo, tipo in GRANDEZAS.items():
            leitura = associadas[campo]
            if leitura is None:
                grandezas[tipo] = {"estado": "sem_leitura_na_tolerancia", "campo": campo}
                continue
            marcadores = leitura["marcadores"] or {}
            grandezas[tipo] = {
                "estado": "correspondencia_encontrada", "campo": campo,
                "sensor_id": marcadores.get("sensor_id"), "unidade": marcadores.get("unidade"),
                "instante_leitura": leitura["instante"], "valor": leitura["valor"],
                "diferenca_segundos": leitura["diferenca_segundos"],
            }
        encontradas = sum(1 for item in grandezas.values() if item["estado"] == "correspondencia_encontrada")
        estado = "associada" if encontradas else "sem_correspondencia"
        instante_ponto = referencia.instante_utc
    else:
        grandezas = {tipo: {"estado": "horario_nao_utilizavel", "campo": campo} for campo, tipo in GRANDEZAS.items()}
        estado = "horario_nao_utilizavel"
        # Ponto no InfluxDB precisa de um instante determinístico: o de recebimento, identificado como tal.
        instante_ponto = foto["enviada_em"]
    foto_id = str(foto["foto_id"])
    return {
        "versao_politica": politica.versao, "regra": REGRA_CORRELACAO,
        "tolerancia_segundos": politica.tolerancia_segundos,
        "foto": {"foto_id": foto_id, "sha256": foto["sha256"], "referencia": f"/api/fotografias/{foto_id}",
                 "fonte_horario": foto["fonte_horario"], "enviada_em": texto_utc(foto["enviada_em"])},
        "horario": {"utilizavel": referencia.utilizavel, "instante_referencia": texto_utc(referencia.instante_utc),
                    "confiabilidade": referencia.confiabilidade, "motivo": referencia.motivo},
        "estado": estado,
        "origem_leituras": origem_leituras if referencia.utilizavel else None,
        "grandezas": grandezas,
        "instante_ponto": texto_utc(instante_ponto),
        "instante_ponto_ns": nanos_de_datetime(instante_ponto),
        "base_instante_ponto": "captura" if referencia.utilizavel else "recebimento",
    }
