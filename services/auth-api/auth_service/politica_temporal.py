"""Política explícita e versionada para usar o horário de captura de uma foto na correlação.

Uma única política vale para a consulta ao vivo (histórico integrado) e para a associação
persistida (sincronizador de metadados), para que as duas nunca divirjam em silêncio.

Fontes de horário (fotografias.fonte_horario):
- exif_com_fuso       → correlacionável; confiabilidade "exif_com_fuso" (lida do arquivo).
- navegador_declarado → correlacionável SE a política permitir (padrão: permite); confiabilidade
                        "declarado_navegador" — relógio do aparelho, nunca apresentado como verificado.
- exif_sem_fuso       → não correlacionável: sem fuso não há instante UTC (nada é presumido).
- ausente / invalido  → não correlacionável.
O horário de envio (enviada_em) nunca substitui o de captura.

A versão da política (`versao_politica`) é derivada dos parâmetros. Mudar a tolerância ou a
regra do navegador gera outra versão: associações já calculadas continuam guardadas na versão
anterior e a nova é calculada à parte (rastreável, nada é sobrescrito).
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os

REVISAO_REGRA = "v1"
TOLERANCIA_PADRAO = 600
ESPERA_PADRAO = 60
# Grandezas associadas: campo normalizado da consulta → tipo no contrato de B.
GRANDEZAS = {"temperature": "temperatura", "humidity": "umidade", "pressure": "pressao"}

MOTIVOS_NAO_CORRELACIONAVEL = {
    "exif_sem_fuso": "horario_sem_fuso",
    "ausente": "horario_ausente",
    "invalido": "horario_invalido",
}


class ConfiguracaoPoliticaInvalida(ValueError):
    pass


def _inteiro(nome, padrao, minimo, maximo):
    try:
        valor = int(os.getenv(nome, str(padrao)))
    except ValueError:
        raise ConfiguracaoPoliticaInvalida(nome) from None
    if not minimo <= valor <= maximo:
        raise ConfiguracaoPoliticaInvalida(nome)
    return valor


@dataclass(frozen=True)
class PoliticaTemporal:
    tolerancia_segundos: int = TOLERANCIA_PADRAO
    correlacionar_navegador: bool = True
    # Espera após captura + tolerância antes de calcular: leituras posteriores à captura precisam
    # ter chegado ao InfluxDB (cadência de ~5 s), senão a "mais próxima" seria só a anterior.
    espera_estabilizacao_segundos: int = ESPERA_PADRAO

    def __post_init__(self):
        if not 0 <= self.tolerancia_segundos <= 3600 or not 0 <= self.espera_estabilizacao_segundos <= 3600:
            raise ConfiguracaoPoliticaInvalida("politica")

    @property
    def versao(self):
        return f"assoc-{REVISAO_REGRA}-t{self.tolerancia_segundos}-{'nav' if self.correlacionar_navegador else 'exif'}"

    @classmethod
    def ambiente(cls):
        navegador = os.getenv("CORRELACIONAR_HORARIO_NAVEGADOR", "1")
        if navegador not in ("0", "1"):
            raise ConfiguracaoPoliticaInvalida("CORRELACIONAR_HORARIO_NAVEGADOR")
        return cls(_inteiro("TOLERANCIA_ASSOCIACAO_SEGUNDOS", TOLERANCIA_PADRAO, 0, 3600), navegador == "1",
                   _inteiro("ESPERA_ESTABILIZACAO_SEGUNDOS", ESPERA_PADRAO, 0, 3600))

    def descrever(self):
        return {"versao": self.versao, "tolerancia_segundos": self.tolerancia_segundos,
                "correlacionar_horario_navegador": self.correlacionar_navegador,
                "espera_estabilizacao_segundos": self.espera_estabilizacao_segundos}


@dataclass(frozen=True)
class InstanteReferencia:
    """Instante usado na correlação, ou o motivo de não haver um."""
    instante_utc: datetime | None
    confiabilidade: str | None      # "exif_com_fuso" | "declarado_navegador"
    motivo: str | None              # preenchido quando instante_utc é None

    @property
    def utilizavel(self):
        return self.instante_utc is not None


def _campo(foto, nome):
    return foto.get(nome) if isinstance(foto, dict) else getattr(foto, nome, None)


def instante_referencia(foto, politica):
    """Aceita linha do banco (dict) ou modelo público (ItemFotografia)."""
    fonte = _campo(foto, "fonte_horario")
    if fonte == "exif_com_fuso" and _campo(foto, "capturada_em_utc") is not None:
        return InstanteReferencia(_utc(_campo(foto, "capturada_em_utc")), "exif_com_fuso", None)
    if fonte == "navegador_declarado" and _campo(foto, "captura_declarada_utc") is not None:
        if politica.correlacionar_navegador:
            return InstanteReferencia(_utc(_campo(foto, "captura_declarada_utc")), "declarado_navegador", None)
        return InstanteReferencia(None, None, "horario_navegador_nao_permitido")
    return InstanteReferencia(None, None, MOTIVOS_NAO_CORRELACIONAVEL.get(fonte, "horario_invalido"))


def _utc(valor):
    return valor.astimezone(timezone.utc) if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def disponivel_para_calculo(referencia, politica, agora):
    """Primeiro instante em que a associação pode ser calculada sem perder leituras posteriores."""
    if not referencia.utilizavel:
        return agora
    pronto = referencia.instante_utc + timedelta(seconds=politica.tolerancia_segundos + politica.espera_estabilizacao_segundos)
    return max(agora, pronto)


def agora_utc():
    return datetime.now(timezone.utc)
