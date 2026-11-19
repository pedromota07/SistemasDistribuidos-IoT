"""Testes unitarios do contrato de leituras e simulacao, sem rede."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import math
import sys
import unittest
import uuid
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "sensor-simulator"))
from app.sensor import SensorConfig, SensorSimulado, construir_evento
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "sensor-ingestor"))
from ingestion.contract import validar_evento


class RuidoNulo:
    def uniform(self, inicio, fim):
        return 0.0


class TestSensor(unittest.TestCase):
    def test_limites_produtor_compativeis_com_ingestor(self):
        for config in (SensorConfig("sensor-01", "temperatura", "C"),
                       SensorConfig("s" * 64, "t" * 32, "u" * 32),
                       SensorConfig("sensor_02", "umidade-relativa", "%")):
            event = construir_evento(config, 23.4)
            reading = validar_evento(f"sensores/{config.sensor_id}/leituras", json.dumps(event).encode())
            self.assertEqual(reading.sensor_id, config.sensor_id)

    def test_rejeita_id_incompativel_na_origem(self):
        for value in ("", "s" * 65, "sensor/01", "sensor 01"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SensorConfig(value, "temperatura", "C")

    def test_rejeita_tipo_unidade_incompativeis_na_origem(self):
        for value in ("", "t" * 33, "temperatura ambiente", "a,b", "°C"):
            for field in ("tipo", "unidade"):
                args = dict(sensor_id="sensor-01", tipo="temperatura", unidade="C")
                args[field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    SensorConfig(**args)

    def setUp(self):
        self.config = SensorConfig("sensor-01", "temperatura", "C", 23.4, 1.5, 0.05)

    def test_evento_contem_campos_necessarios(self):
        agora = datetime(2026, 11, 16, 14, 32, 5, 123456, timezone.utc)
        evento = construir_evento(self.config, 23.4, instante=agora, event_id="e-001")
        self.assertEqual(evento, {
            "event_id": "e-001", "sensor_id": "sensor-01",
            "timestamp": "2026-11-16T14:32:05.123Z",
            "tipo": "temperatura", "valor": 23.4, "unidade": "C",
        })

    def test_converte_fuso_para_utc(self):
        horario = datetime(2026, 11, 16, 11, 32, 5, tzinfo=timezone(timedelta(hours=-3)))
        evento = construir_evento(self.config, 25.0, instante=horario)
        self.assertEqual(evento["timestamp"], "2026-11-16T14:32:05.000Z")
        uuid.UUID(evento["event_id"])

    def test_rejeita_instante_sem_fuso(self):
        with self.assertRaises(ValueError):
            construir_evento(self.config, 1.0, instante=datetime(2026, 1, 1))

    def test_rejeita_valor_nao_finito(self):
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value), self.assertRaises(ValueError):
                construir_evento(self.config, value)

    def test_sensor_suave_e_reprodutivel_sem_ruido(self):
        tempo = [10.0]
        sensor = SensorSimulado(self.config, clock=lambda: tempo[0], rng=RuidoNulo())
        self.assertAlmostEqual(sensor.ler_sensor(), 23.4)
        tempo[0] = 40.0
        self.assertAlmostEqual(sensor.ler_sensor(), 24.9)
        tempo[0] = 70.0
        self.assertAlmostEqual(sensor.ler_sensor(), 23.4)


if __name__ == "__main__":
    unittest.main()
