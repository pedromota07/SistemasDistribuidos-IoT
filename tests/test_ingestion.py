"""Validação do contrato e da escrita HTTP sem conexão a serviços externos."""

from datetime import datetime, timezone
from pathlib import Path
import json
import math
import sys
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "sensor-ingestor"))
from ingestion.contract import gerar_line_protocol, validar_evento
from ingestion.influx import EscritorInflux


TOPICO = "sensores/sensor-01/leituras"


def evento(**alteracoes):
    dados = {
        "event_id": "f9c8a31f-dd46-4db0-9a53-d159f166333d",
        "sensor_id": "sensor-01",
        "timestamp": "2026-11-16T14:32:05.123Z",
        "tipo": "temperatura",
        "valor": 23.4,
        "unidade": "C",
    }
    dados.update(alteracoes)
    return json.dumps(dados, ensure_ascii=False).encode("utf-8")


class TestContrato(unittest.TestCase):
    def test_valida_evento_e_timestamp_utc(self):
        leitura = validar_evento(TOPICO, evento())
        self.assertEqual(leitura.sensor_id, "sensor-01")
        self.assertEqual(leitura.instante, datetime(2026, 11, 16, 14, 32, 5, 123000, tzinfo=timezone.utc))
        self.assertEqual(str(uuid.UUID(leitura.event_id)), leitura.event_id)

    def test_serializa_line_protocol_sem_uuid_em_tag(self):
        leitura = validar_evento(TOPICO, evento())
        linha = gerar_line_protocol(leitura)
        self.assertEqual(
            linha,
            'leitura_sensor,sensor_id=sensor-01,tipo=temperatura,unidade=C '
            'valor=23.4,event_id="f9c8a31f-dd46-4db0-9a53-d159f166333d" '
            '1794839525123000000',
        )

    def test_origem_simulada_tag_de_baixa_cardinalidade_e_uuid_como_campo(self):
        leitura = validar_evento(TOPICO, evento(origem="simulada", tipo="pressao", unidade="Pa", valor=101325))
        tags, campos, _ = gerar_line_protocol(leitura).split(" ")
        self.assertTrue(tags.endswith(",origem=simulada"))
        self.assertNotIn("event_id", tags)
        self.assertIn(f'event_id="{leitura.event_id}"', campos)
        self.assertIsNone(validar_evento(TOPICO, evento()).origem)
        for origem in ("remota", "", None):
            with self.subTest(origem=origem), self.assertRaises(ValueError):
                validar_evento(TOPICO, evento(origem=origem))

    def test_rejeita_topico_e_sensor_incompativeis(self):
        for topico in ("sensores/xx/leituras", "outro/sensor-01/leituras", "sensores/a/b/leituras"):
            with self.subTest(topico=topico), self.assertRaises(ValueError):
                validar_evento(topico, evento())

    def test_rejeita_mensagem_malformada(self):
        for payload in (b"", b"{", b"[]", b"null", b'{"event_id":"x","event_id":"y"}', b"a" * 2049):
            with self.subTest(payload=payload[:20]), self.assertRaises(ValueError):
                validar_evento(TOPICO, payload)

    def test_rejeita_campos_incorretos(self):
        for key, value in [
            ("event_id", "invalido"), ("sensor_id", "outro"),
            ("timestamp", "2026-11-16T14:32:05"), ("timestamp", "2026-11-16T14:32:05.123-03:00"),
            ("timestamp", "2026-99-16T14:32:05.123Z"),
            ("valor", math.inf), ("valor", math.nan), ("valor", True),
            ("tipo", "a,b"), ("unidade", "C com espaco"),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validar_evento(TOPICO, evento(**{key: value}))

    def test_rejeita_campos_desconhecidos(self):
        self.assertRaises(ValueError, validar_evento, TOPICO, evento(outro="extra"))

    def test_rejeita_numero_extremo(self):
        payload = evento(valor=100)
        payload = payload.replace(b"100", b"9" * 500)
        with self.assertRaises((ValueError, OverflowError)):
            validar_evento(TOPICO, payload)


class Resposta:
    status = 204
    def __enter__(self):
        return self
    def __exit__(self, tipo, valor, traceback):
        return False


class TestInfluxHTTP(unittest.TestCase):
    def test_escrita_usa_timestamp_original_e_token(self):
        leitura = validar_evento(TOPICO, evento())
        cliente = EscritorInflux("http://influxdb:8086", "org teste", "sensores", "token-teste")
        with patch("ingestion.influx.urlopen", return_value=Resposta()) as urlopen:
            cliente.gravar(leitura)
            req = urlopen.call_args.args[0]
            self.assertIn("org=org+teste", req.full_url)
            self.assertIn("precision=ns", req.full_url)
            self.assertEqual(req.get_header("Authorization"), "Token token-teste")
            self.assertEqual(req.data.decode(), gerar_line_protocol(leitura))
            self.assertEqual(urlopen.call_args.kwargs["timeout"], 5)


if __name__ == "__main__":
    unittest.main()
