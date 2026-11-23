"""Testes de captura, contrato MQTT e SeaweedFS sem rede externa nem dados reais."""

from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from botocore.exceptions import ClientError
from PIL import Image

from camera_app.capture import carregar_arquivo, gerar_cena
from camera_app.metadata import criar_metadados, serializar
from camera_app.storage import Armazenamento
from camera_app.main import configuracao


def erro_s3(codigo):
    return ClientError({"Error": {"Code": codigo, "Message": "S3 test error"}}, "PutObject")


class S3Falso:
    def __init__(self, versionado=True):
        self.objetos = {}
        self.versoes = {}
        self.versionado = versionado
        self.puts = []
        self.leituras = []

    def put_object(self, **kwargs):
        assert kwargs["IfNoneMatch"] == "*", "A camera nao pode sobrescrever objetos."
        self.puts.append(kwargs)
        chave = kwargs["Key"]
        if chave in self.objetos:
            raise erro_s3("PreconditionFailed")
        versao = uuid.uuid4().hex if self.versionado else None
        dados = {"Body": bytes(kwargs["Body"]), "ContentType": kwargs["ContentType"],
                 "Metadata": kwargs["Metadata"], "VersionId": versao}
        self.objetos[chave] = dados
        if versao:
            self.versoes[versao] = dados
        return {"VersionId": versao} if versao else {}

    def get_object(self, **kwargs):
        self.leituras.append(kwargs)
        dados = self.versoes.get(kwargs["VersionId"]) if "VersionId" in kwargs else self.objetos.get(kwargs["Key"])
        if dados is None:
            raise erro_s3("NoSuchKey")
        return {"Body": BytesIO(dados["Body"]), "Metadata": dict(dados["Metadata"]),
                "ContentType": dados["ContentType"], "VersionId": dados["VersionId"]}


class TestCaptura(unittest.TestCase):
    def setUp(self):
        self.instante = datetime(2026, 11, 16, 12, 30, 1, 123000, tzinfo=timezone.utc)

    def test_cena_simulada_e_jpeg_valido(self):
        conteudo, mime = gerar_cena("camera-01", self.instante)
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(conteudo.startswith(b"\xff\xd8"))
        self.assertLess(len(conteudo), 8 * 1024 * 1024)
        with Image.open(BytesIO(conteudo)) as imagem:
            self.assertEqual((imagem.format, imagem.size), ("JPEG", (640, 360)))

    def test_arquivo_png_ou_jpeg_valido(self):
        with tempfile.TemporaryDirectory() as diretorio:
            for formato, mime, nome in (("PNG", "image/png", "foto.png"), ("JPEG", "image/jpeg", "foto.jpg")):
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

    def test_metadados_contrato_rastreabilidade_e_utc(self):
        instante = self.instante.astimezone(timezone(timedelta(hours=-3)))
        dados = b"foto-de-teste"
        mid = str(uuid.uuid4())
        obj = criar_metadados("camera-01", instante, dados, "image/jpeg", "arquivo", mid,
                             bucket="fotos-originais-protegidas")
        self.assertEqual((obj["event_id"], obj["camera_id"]), (mid, "camera-01"))
        self.assertEqual(obj["timestamp"], "2026-11-16T12:30:01.123Z")
        self.assertEqual(obj["bucket"], "fotos-originais-protegidas")
        self.assertEqual(obj["size_bytes"], len(dados))
        self.assertEqual(obj["sha256"], hashlib.sha256(dados).hexdigest())
        self.assertEqual(obj["object_key"], "cameras/camera-01/2026/11/16/" + mid + ".jpg")
        self.assertIn(mid, serializar(obj))

    def test_rejeita_timestamp_mime_e_bucket_invalidos(self):
        with self.assertRaises(ValueError):
            criar_metadados("camera-01", datetime(2026, 11, 16), b"a", "image/jpeg", "arquivo")
        for args in (
            ("camera-01", b"", "image/jpeg", "arquivo", "fotos-dev"),
            ("camera-01", b"x" * (8 * 1024 * 1024 + 1), "image/jpeg", "arquivo", "fotos-dev"),
            ("camera-01", b"a", "text/plain", "arquivo", "fotos-dev"),
            ("camera/invalida", b"a", "image/jpeg", "arquivo", "fotos-dev"),
            ("camera-01", b"a", "image/jpeg", "invalida", "fotos-dev"),
            ("camera-01", b"a", "image/jpeg", "arquivo", "../fotos"),
        ):
            cam, dados, mime, origem, bucket = args
            with self.subTest(args=(cam,mime,origem,bucket)), self.assertRaises(ValueError):
                criar_metadados(cam, self.instante, dados, mime, origem, bucket=bucket)

    def test_camera_configuracao_invalida(self):
        with patch.dict("os.environ", {"CAMERA_SOURCE":"other"}):
            with self.assertRaises(ValueError):
                configuracao()
        with patch.dict("os.environ", {"CAMERA_ID":"camera/errada"}):
            with self.assertRaises(ValueError):
                configuracao()

    def armazenamento(self, versionado=True, protegido=False):
        falso = S3Falso(versionado)
        instancia = object.__new__(Armazenamento)
        instancia.bucket = "fotos-dev"
        instancia.protegido = protegido
        instancia.escrita = falso
        instancia.leitura = falso
        return instancia, falso

    def test_upload_condicional_preserva_bytes_e_retorna_versao(self):
        armazenamento, s3 = self.armazenamento(protegido=True)
        imagem = b"imagem teste"
        meta = criar_metadados("camera-01", self.instante, imagem, "image/jpeg", "simulada")
        versao = armazenamento.enviar(imagem, meta)
        self.assertEqual(len(versao), 32)
        self.assertEqual(armazenamento.enviar(imagem, meta), versao)
        self.assertEqual(s3.objetos[meta["object_key"]]["Body"], imagem)
        self.assertEqual(len(s3.puts), 2)
        self.assertEqual(s3.leituras[0]["VersionId"], versao)
        self.assertNotIn("ACL", s3.puts[0])

    def test_replay_adulterado_nao_publica_sucesso(self):
        armazenamento, s3 = self.armazenamento(protegido=True)
        imagem = b"original"
        meta = criar_metadados("camera-01", self.instante, imagem, "image/jpeg", "simulada")
        armazenamento.enviar(imagem, meta)
        s3.objetos[meta["object_key"]]["Body"] = b"adulterado"
        with self.assertRaises(ValueError):
            armazenamento.enviar(imagem, meta)

    def test_bucket_protegido_exige_version_id(self):
        armazenamento, _ = self.armazenamento(versionado=False, protegido=True)
        imagem = b"teste"
        meta = criar_metadados("camera-01", self.instante, imagem, "image/jpeg", "simulada")
        with self.assertRaises(ValueError):
            armazenamento.enviar(imagem, meta)

    def test_bucket_nao_pode_ser_trocado(self):
        armazenamento, s3 = self.armazenamento()
        imagem = b"teste"
        meta = criar_metadados("camera-01", self.instante, imagem, "image/jpeg", "simulada", bucket="outro-bucket")
        with self.assertRaises(ValueError):
            armazenamento.enviar(imagem, meta)
        self.assertFalse(s3.puts)

    def test_endpoint_externo_nao_e_permitido(self):
        with self.assertRaises(ValueError):
            Armazenamento("https://exemplo-invalido.com", "fotos-dev")

    def test_credenciais_s3_lidas_de_secrets_sem_admin(self):
        with tempfile.TemporaryDirectory() as tmp:
            escritor = Path(tmp) / "writer.json"
            leitor = Path(tmp) / "reader.json"
            escritor.write_text(json.dumps({"accessKey":"u"*32, "secretKey":"w"*64}))
            leitor.write_text(json.dumps({"accessKey":"r"*32, "secretKey":"s"*64}))
            with patch("camera_app.storage.boto3.client") as novo_client:
                Armazenamento("http://seaweedfs:8333", "fotos-dev",
                              segredo_escrita=escritor, segredo_leitura=leitor)
                self.assertEqual(novo_client.call_count, 2)
                self.assertEqual(novo_client.call_args_list[0].kwargs["aws_access_key_id"], "u"*32)
                self.assertEqual(novo_client.call_args_list[1].kwargs["aws_access_key_id"], "r"*32)
                self.assertNotEqual(novo_client.call_args_list[0].kwargs["aws_access_key_id"], "sd_minio_admin")


if __name__ == "__main__":
    unittest.main()
