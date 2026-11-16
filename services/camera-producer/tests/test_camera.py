"""Testes da captura, metadados e upload sem MinIO/MQTT reais."""

from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch, Mock

from PIL import Image

from camera_app.capture import carregar_arquivo, gerar_cena
from camera_app.metadata import criar_metadados, serializar
from camera_app.storage import Armazenamento
from camera_app.main import configuracao


class TestCaptura(unittest.TestCase):
    def setUp(self):
        self.instante = datetime(2026, 11, 16, 12, 30, 1, 123000, tzinfo=timezone.utc)

    def test_cena_simulada_e_jpeg_valido(self):
        conteudo, mime = gerar_cena("camera-01", self.instante)
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(conteudo.startswith(b"\xff\xd8"))
        self.assertLess(len(conteudo), 8 * 1024 * 1024)
        with Image.open(BytesIO(conteudo)) as imagem:
            self.assertEqual(imagem.format, "JPEG")
            self.assertEqual(imagem.size, (640, 360))

    def test_arquivo_png_ou_jpeg_valido(self):
        with tempfile.TemporaryDirectory() as diretorio:
            for formato, mime, nome in (
                ("PNG", "image/png", "foto.png"),
                ("JPEG", "image/jpeg", "foto.jpg"),
            ):
                with self.subTest(formato=formato):
                    destino = Path(diretorio) / nome
                    Image.new("RGB", (8, 8)).save(destino, format=formato)
                    dados, tipo = carregar_arquivo(str(destino))
                    self.assertEqual(tipo, mime)
                    self.assertTrue(dados)

    def test_arquivo_malformado_rejeitado(self):
        with tempfile.TemporaryDirectory() as diretorio:
            foto = Path(diretorio) / "imagem.jpg"
            foto.write_bytes(b"isso nao e jpeg")
            with self.assertRaises(ValueError):
                carregar_arquivo(str(foto))

    def test_metadados_contracto_rastreabilidade_e_utc(self):
        instante = self.instante.astimezone(timezone(timedelta(hours=-3)))
        dados = b"foto-de-teste"
        mid = str(uuid.uuid4())
        obj = criar_metadados("camera-01", instante, dados, "image/jpeg", "arquivo", mid)
        self.assertEqual(obj["event_id"], mid)
        self.assertEqual(obj["camera_id"], "camera-01")
        self.assertEqual(obj["timestamp"], "2026-11-16T12:30:01.123Z")
        self.assertEqual(obj["bucket"], "fotos")
        self.assertEqual(obj["size_bytes"], len(dados))
        self.assertEqual(obj["sha256"], hashlib.sha256(dados).hexdigest())
        self.assertEqual(obj["object_key"], "cameras/camera-01/2026/11/16/" + mid + ".jpg")
        self.assertIn(mid, serializar(obj))

    def test_nao_aceita_timestamp_sem_timezone(self):
        with self.assertRaises(ValueError):
            criar_metadados("camera-01", datetime(2026, 11, 16), b"a", "image/jpeg", "arquivo")

    def test_nao_aceita_imagem_ou_mime_invalido(self):
        for args in (
            ("camera-01", b"", "image/jpeg", "arquivo"),
            ("camera-01", b"x" * (8 * 1024 * 1024 + 1), "image/jpeg", "arquivo"),
            ("camera-01", b"a", "text/plain", "arquivo"),
            ("camera/invalida", b"a", "image/jpeg", "arquivo"),
            ("camera-01", b"a", "image/jpeg", "invalida"),
        ):
            cam, dados, mime, origem = args
            with self.subTest(args=(cam,mime,origem)), self.assertRaises(ValueError):
                criar_metadados(cam, self.instante, dados, mime, origem)

    def test_upload_nao_concede_acl_publica(self):
        dados = b"teste"
        meta = criar_metadados("camera-01", self.instante, dados, "image/jpeg", "arquivo")
        with patch("camera_app.storage.boto3.client") as novo_client:
            storage = Armazenamento("http://minio:9000", "local-usuario", "segredo")
            storage.enviar(dados, meta)
            chamada = novo_client.return_value.put_object.call_args.kwargs
            self.assertEqual(chamada["Bucket"], "fotos")
            self.assertEqual(chamada["Key"], meta["object_key"])
            self.assertEqual(chamada["Body"], dados)
            self.assertEqual(chamada["ContentType"], "image/jpeg")
            self.assertEqual(chamada["Metadata"]["sha256"], meta["sha256"])
            self.assertNotIn("ACL", chamada)

    def test_configuracao_camera_invalida(self):
        with patch.dict("os.environ", {"CAMERA_SOURCE":"other"}):
            with self.assertRaises(ValueError):
                configuracao()
        with patch.dict("os.environ", {"CAMERA_ID":"camera/errada"}):
            with self.assertRaises(ValueError):
                configuracao()


if __name__ == "__main__":
    unittest.main()
