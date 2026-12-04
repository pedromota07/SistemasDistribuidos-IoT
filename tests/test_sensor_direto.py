"""Contrato de persistência direta e recuperação de falhas."""
import sys
from pathlib import Path
from datetime import datetime, timezone
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/sensor-simulator"))
sys.path.insert(0, str(ROOT / "services/sensor-ingestor"))
from app.main import persistir_ciclo, configuracao
from app.sensor import simular_ciclo
from ingestion.influx import EscritorInflux
from ingestion.contract import gerar_line_protocol


class TestDireto(unittest.TestCase):
    def eventos(self):
        with patch.dict("os.environ", {}, clear=True):
            sensores, _ = configuracao()
        return simular_ciclo(sensores, 0, datetime(2026,12,4,tzinfo=timezone.utc))

    def test_repeticao_preserva_lote(self):
        escritor = Mock()
        escritor.gravar_lote.side_effect = [URLError("offline"), None]
        parar = Mock()
        parar.is_set.return_value = False
        self.assertTrue(persistir_ciclo(escritor, self.eventos(), parar))
        a, b = [c.args[0] for c in escritor.gravar_lote.call_args_list]
        self.assertEqual(a, b)
        self.assertEqual(len(a), 3)
        self.assertEqual({x.tipo for x in a}, {"temperatura","umidade","pressao"})
        self.assertEqual(len({x.event_id for x in a}), 3)
        self.assertEqual(len({x.instante for x in a}), 1)

    def test_credencial_recusada_nao_repete_indefinidamente(self):
        escritor = Mock()
        escritor.gravar_lote.side_effect = HTTPError("http://influxdb", 401, "Unauthorized", {}, None)
        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            persistir_ciclo(escritor, self.eventos(), threading.Event())
        escritor.gravar_lote.assert_called_once()

    def test_cancelamento_nao_grava(self):
        escritor = Mock()
        parar = threading.Event()
        parar.set()
        self.assertFalse(persistir_ciclo(escritor, self.eventos(), parar))
        escritor.gravar_lote.assert_not_called()

    def test_um_post_para_tres_grandezas(self):
        escritor = EscritorInflux("http://influxdb:8086", "org", "sensores", "teste")
        resposta = Mock()
        resposta.__enter__ = Mock(return_value=Mock(status=204))
        resposta.__exit__ = Mock(return_value=False)
        with patch("ingestion.influx.urlopen", return_value=resposta) as chamada:
            self.assertTrue(persistir_ciclo(escritor, self.eventos(), threading.Event()))
        chamada.assert_called_once()
        req = chamada.call_args.args[0]
        linhas = req.data.decode().splitlines()
        self.assertEqual(len(linhas), 3)
        self.assertTrue(all(l.startswith("leitura_sensor,") and ",origem=simulada " in l for l in linhas))
        self.assertEqual(len({l.rsplit(" ",1)[-1] for l in linhas}), 1)
        self.assertIn("bucket=sensores", req.full_url)
        self.assertEqual(req.get_header("Authorization"), "Token teste")
