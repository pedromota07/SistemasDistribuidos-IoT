"""Regras de horário EXIF: nunca inventar fuso nem usar a hora de envio."""
from datetime import datetime, timezone
from io import BytesIO
import unittest

from PIL import Image

from auth_service.horario_captura import extrair_horario_captura, interpretar_horario
from apoio_imagens import gerar_imagem

DATA, OFFSET, SUBSEGUNDO = 0x9003, 0x9011, 0x9291


def horario_da_imagem(conteudo):
    with Image.open(BytesIO(conteudo)) as imagem:
        return extrair_horario_captura(imagem.getexif())


class TestHorarioCaptura(unittest.TestCase):
    def test_com_offset_converte_para_utc_e_preserva_original(self):
        horario = interpretar_horario("2026:01:01 21:30:00", "-03:00")
        self.assertEqual(horario.fonte_horario, "exif_com_fuso")
        self.assertEqual(horario.capturada_em_local, datetime(2026, 1, 1, 21, 30))
        self.assertEqual(horario.offset_captura, "-03:00")
        self.assertEqual(horario.capturada_em_utc, datetime(2026, 1, 2, 0, 30, tzinfo=timezone.utc))

    def test_offset_positivo_e_virada_de_dia(self):
        horario = interpretar_horario("2026:03:01 01:15:00", "+05:45")
        self.assertEqual(horario.capturada_em_utc, datetime(2026, 2, 28, 19, 30, tzinfo=timezone.utc))

    def test_sem_offset_nao_presume_utc_nem_brasilia(self):
        horario = interpretar_horario("2026:01:01 21:30:00")
        self.assertEqual(horario.fonte_horario, "exif_sem_fuso")
        self.assertEqual(horario.capturada_em_local, datetime(2026, 1, 1, 21, 30))
        self.assertIsNone(horario.capturada_em_utc)
        self.assertIsNone(horario.offset_captura)

    def test_offset_ilegivel_ou_desconhecido_vira_sem_fuso(self):
        for offset in ("   :  ", "-00:00", "+15:00", "03:00", "-3:00", b"\xff\xfe", 12):
            with self.subTest(offset=offset):
                horario = interpretar_horario("2026:01:01 21:30:00", offset)
                self.assertEqual((horario.fonte_horario, horario.capturada_em_utc), ("exif_sem_fuso", None))

    def test_fracao_de_segundo(self):
        self.assertEqual(interpretar_horario("2026:01:01 10:00:00", "+00:00", "5").capturada_em_utc.microsecond, 500000)
        self.assertEqual(interpretar_horario("2026:01:01 10:00:00", None, "123456789").capturada_em_local.microsecond, 123456)
        # Fração inválida é ignorada sem descartar a data.
        self.assertEqual(interpretar_horario("2026:01:01 10:00:00", None, "1a").capturada_em_local.microsecond, 0)

    def test_ausente_e_desconhecido(self):
        for valor in (None, "", "    :  :     :  :  ", "0000:00:00 00:00:00", b"\x00" * 20):
            with self.subTest(valor=valor):
                horario = interpretar_horario(valor, "-03:00")
                self.assertEqual(horario.fonte_horario, "ausente")
                self.assertTrue(horario.capturada_em_local is None and horario.capturada_em_utc is None)

    def test_invalido_nao_preenche_captura(self):
        for valor in ("2026-01-01 10:00:00", "2026:13:01 10:00:00", "2026:02:30 10:00:00",
                      "2026:01:01 25:00:00", "texto", b"\xff\xfe", 2026):
            with self.subTest(valor=valor):
                horario = interpretar_horario(valor, "-03:00")
                self.assertEqual(horario.fonte_horario, "invalido")
                self.assertTrue(horario.capturada_em_local is None and horario.offset_captura is None
                                and horario.capturada_em_utc is None)

    def test_valores_com_nul_de_preenchimento(self):
        horario = interpretar_horario(b"2026:01:01 10:00:00\x00", b"-03:00\x00")
        self.assertEqual(horario.fonte_horario, "exif_com_fuso")

    def test_jpeg_e_png_reais_com_exif(self):
        exif = {DATA: "2026:01:01 21:30:00", OFFSET: "-03:00", SUBSEGUNDO: "25"}
        for formato in ("JPEG", "PNG"):
            with self.subTest(formato=formato):
                horario = horario_da_imagem(gerar_imagem(formato, exif=exif))
                self.assertEqual(horario.capturada_em_utc, datetime(2026, 1, 2, 0, 30, 0, 250000, tzinfo=timezone.utc))

    def test_imagem_sem_exif_e_so_data_de_modificacao(self):
        self.assertEqual(horario_da_imagem(gerar_imagem("JPEG")).fonte_horario, "ausente")
        # DateTime (0x0132) do IFD0 é modificação, não captura: continua ausente.
        imagem = Image.new("RGB", (16, 16))
        exif = Image.Exif()
        exif[0x0132] = "2026:01:01 10:00:00"
        fluxo = BytesIO()
        imagem.save(fluxo, format="JPEG", exif=exif)
        self.assertEqual(horario_da_imagem(fluxo.getvalue()).fonte_horario, "ausente")

    def test_digitalizacao_nao_substitui_captura(self):
        self.assertEqual(horario_da_imagem(gerar_imagem("JPEG", exif={0x9004: "2026:01:01 10:00:00"})).fonte_horario, "ausente")

    def test_estrutura_exif_corrompida(self):
        class ExifQuebrado:
            def get_ifd(self, etiqueta):
                raise SyntaxError("corrompido")
        self.assertEqual(extrair_horario_captura(ExifQuebrado()).fonte_horario, "invalido")
        self.assertEqual(extrair_horario_captura(None).fonte_horario, "ausente")
