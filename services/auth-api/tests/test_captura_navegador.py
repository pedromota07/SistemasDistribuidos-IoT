"""Etapa 2: fotografia capturada pela câmera no navegador com horário declarado.

Usa a mesma infraestrutura de test_fotografias (JWT real, repositório em memória, S3 simulado).
"""
from datetime import datetime, timedelta, timezone
import hashlib
import unittest
import uuid

from auth_service.consulta_painel import item_de_linha
from auth_service.fotografias import CABECALHO_HORARIO_DECLARADO, FotografiaPublica
from auth_service.horario_captura import (
    HorarioCaptura, HorarioDeclarado, HorarioDeclaradoInvalido, combinar_horario, interpretar_horario_declarado,
    verificar_plausibilidade,
)
from apoio_imagens import gerar_imagem
from test_fotografias import BaseFotografias

AGORA = datetime(2026, 12, 2, 17, 3, 30, tzinfo=timezone.utc)
DECLARADO = "2026-12-02T14:03:21.120-03:00"          # 17:03:21.120 UTC, 9 s antes do recebimento
DECLARADO_UTC = "2026-12-02T17:03:21.120000Z"
EXIF_COM_FUSO = {0x9003: "2026:11:20 09:00:00", 0x9011: "-03:00"}


class TestInterpretacaoHorarioDeclarado(unittest.TestCase):
    def test_formatos_validos_normalizam_utc_e_preservam_offset(self):
        casos = {
            "2026-12-02T14:03:21-03:00": (datetime(2026, 12, 2, 17, 3, 21, tzinfo=timezone.utc), "-03:00"),
            "2026-12-02T14:03:21.123456789-03:00": (datetime(2026, 12, 2, 17, 3, 21, 123456, tzinfo=timezone.utc), "-03:00"),
            "2026-12-02T17:03:21.5Z": (datetime(2026, 12, 2, 17, 3, 21, 500000, tzinfo=timezone.utc), "+00:00"),
            "2026-12-03T01:48:21+08:45": (datetime(2026, 12, 2, 17, 3, 21, tzinfo=timezone.utc), "+08:45"),
            "2026-12-03T07:03:21+14:00": (datetime(2026, 12, 2, 17, 3, 21, tzinfo=timezone.utc), "+14:00"),
            "2026-12-02T05:03:21-12:00": (datetime(2026, 12, 2, 17, 3, 21, tzinfo=timezone.utc), "-12:00"),
        }
        for texto, (instante, offset) in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(interpretar_horario_declarado(texto), HorarioDeclarado(instante, offset))

    def test_formatos_e_fusos_invalidos(self):
        invalidos = [
            "", "agora", "2026-12-02 14:03:21-03:00", "2026-12-02T14:03:21",           # sem T / sem fuso
            "2026-12-02T14:03-03:00", "2026-12-02t14:03:21z", "1733155401",             # incompleto, minúsculas, epoch
            "2026-13-02T14:03:21-03:00", "2026-02-30T14:03:21-03:00", "2026-12-02T24:00:00Z",
            "2026-12-02T14:03:60Z",                                                     # segundo bissexto não aceito
            "2026-12-02T14:03:21-00:00",                                                # fuso desconhecido (RFC 3339)
            "2026-12-02T14:03:21+15:00", "2026-12-02T14:03:21-13:00", "2026-12-02T14:03:21+03:07",
            "2026-12-02T14:03:21+0300", "2026-12-02T14:03:21.-03:00", "2026-12-02T14:03:21.1234567890Z",
            "２０２６-12-02T14:03:21Z", "2026-12-02T14:03:21-03:00 ", " 2026-12-02T14:03:21-03:00",
            "2026-12-02T14:03:21-03:00" + "0" * 30,
        ]
        for texto in invalidos:
            with self.subTest(texto=texto), self.assertRaises(HorarioDeclaradoInvalido) as contexto:
                interpretar_horario_declarado(texto)
            self.assertEqual(contexto.exception.codigo, "horario_declarado_invalido")

    def test_plausibilidade_em_relacao_ao_recebimento(self):
        for deslocamento, aceito in ((timedelta(0), True), (timedelta(minutes=5), True), (timedelta(minutes=5, seconds=1), False),
                                     (-timedelta(hours=24), True), (-timedelta(hours=24, seconds=1), False),
                                     (timedelta(days=365), False), (-timedelta(days=3650), False)):
            with self.subTest(deslocamento=deslocamento):
                declarado = HorarioDeclarado(AGORA + deslocamento, "-03:00")
                if aceito:
                    verificar_plausibilidade(declarado, AGORA)
                else:
                    with self.assertRaises(HorarioDeclaradoInvalido) as contexto:
                        verificar_plausibilidade(declarado, AGORA)
                    self.assertEqual(contexto.exception.codigo, "horario_declarado_implausivel")

    def test_combinacao_nunca_substitui_exif(self):
        declarado = interpretar_horario_declarado(DECLARADO)
        exif = HorarioCaptura("exif_com_fuso", datetime(2026, 11, 20, 9), "-03:00", datetime(2026, 11, 20, 12, tzinfo=timezone.utc))
        self.assertIs(combinar_horario(exif, None), exif)
        for fonte in ("exif_com_fuso", "exif_sem_fuso", "invalido"):
            with self.subTest(fonte=fonte), self.assertRaises(HorarioDeclaradoInvalido) as contexto:
                combinar_horario(HorarioCaptura(fonte), declarado)
            self.assertEqual(contexto.exception.codigo, "horario_captura_contraditorio")
        combinado = combinar_horario(HorarioCaptura("ausente"), declarado)
        self.assertEqual(combinado, HorarioCaptura("navegador_declarado", captura_declarada_utc=declarado.instante_utc,
                                                   offset_captura_declarada="-03:00"))
        self.assertIsNone(combinado.capturada_em_utc)


class BaseCaptura(BaseFotografias):
    def setUp(self):
        super().setUp()
        self.servico.relogio = lambda: AGORA

    def capturar(self, conteudo=None, horario=DECLARADO, usuario=None, **extras):
        cabecalhos = {CABECALHO_HORARIO_DECLARADO: horario, **extras} if horario is not None else extras
        return self.enviar(conteudo or gerar_imagem("JPEG", (96, 64), ruido=True), "captura-camera.jpg",
                           cabecalho=self.cabecalho(usuario, **cabecalhos))

    def sem_efeitos(self):
        self.assertEqual(self.repositorio.linhas, {})
        self.assertEqual(self.objetos, {})


class TestEnvioCapturaNavegador(BaseCaptura):
    def test_upload_tradicional_sem_metadados_novos_mantem_contrato(self):
        dados = self.enviar(gerar_imagem("JPEG", exif=EXIF_COM_FUSO)).json()
        self.assertEqual(dados["fonte_horario"], "exif_com_fuso")
        self.assertEqual((dados["captura_declarada_utc"], dados["offset_captura_declarada"]), (None, None))
        sem_exif = self.enviar(gerar_imagem("PNG"), "a.png", "image/png").json()
        self.assertEqual((sem_exif["fonte_horario"], sem_exif["capturada_em_utc"], sem_exif["captura_declarada_utc"]),
                         ("ausente", None, None))
        self.assertEqual(sem_exif["enviada_em"], "2026-12-02T17:03:30Z")

    def test_captura_com_horario_valido_registra_fonte_propria(self):
        conteudo = gerar_imagem("JPEG", (96, 64), ruido=True)
        resposta = self.capturar(conteudo)
        self.assertEqual(resposta.status_code, 201, resposta.text)
        dados = resposta.json()
        self.assertEqual(dados["fonte_horario"], "navegador_declarado")
        self.assertEqual((dados["captura_declarada_utc"], dados["offset_captura_declarada"]), (DECLARADO_UTC, "-03:00"))
        # Campos de EXIF continuam vazios: o horário do aparelho não é apresentado como EXIF.
        self.assertEqual((dados["capturada_em_local"], dados["offset_captura"], dados["capturada_em_utc"]), (None, None, None))
        self.assertEqual(dados["enviada_em"], "2026-12-02T17:03:30Z")
        # Bytes e hash preservados exatamente como recebidos.
        linha = self.repositorio.linhas[dados["foto_id"]]
        self.assertEqual(self.objetos[linha["chave_objeto"]]["conteudo"], conteudo)
        self.assertEqual(dados["sha256"], hashlib.sha256(conteudo).hexdigest())
        self.assertEqual(linha["captura_declarada_utc"], datetime(2026, 12, 2, 17, 3, 21, 120000, tzinfo=timezone.utc))

    def test_png_capturado_e_horario_em_utc(self):
        dados = self.enviar(gerar_imagem("PNG"), "captura.png", "image/png",
                            cabecalho=self.cabecalho(**{CABECALHO_HORARIO_DECLARADO: "2026-12-02T17:00:00Z"})).json()
        self.assertEqual((dados["fonte_horario"], dados["captura_declarada_utc"], dados["offset_captura_declarada"]),
                         ("navegador_declarado", "2026-12-02T17:00:00Z", "+00:00"))

    def test_exif_valido_preservado_e_ausencia_de_exif(self):
        exif = self.enviar(gerar_imagem("JPEG", exif=EXIF_COM_FUSO)).json()
        self.assertEqual((exif["fonte_horario"], exif["capturada_em_utc"]), ("exif_com_fuso", "2026-11-20T12:00:00Z"))
        ausente = self.enviar(gerar_imagem("JPEG")).json()
        self.assertEqual((ausente["fonte_horario"], ausente["capturada_em_utc"], ausente["captura_declarada_utc"]),
                         ("ausente", None, None))

    def test_horario_invalido_ou_implausivel_rejeitado_sem_efeitos(self):
        for texto, codigo in (("2026-12-02T14:03:21", "horario_declarado_invalido"),
                              ("2026-12-02T14:03:21-00:00", "horario_declarado_invalido"),
                              ("2026-12-02T14:03:21+15:00", "horario_declarado_invalido"),
                              ("x" * 200, "horario_declarado_invalido"),
                              ("2026-12-02T14:20:00-03:00", "horario_declarado_implausivel"),    # 16 min no futuro
                              ("2026-11-30T14:03:21-03:00", "horario_declarado_implausivel"),    # 2 dias antes
                              ("1970-01-01T00:00:00Z", "horario_declarado_implausivel")):
            with self.subTest(texto=texto):
                resposta = self.capturar(horario=texto)
                self.assertEqual(resposta.status_code, 422)
                self.assertEqual(resposta.json()["detail"]["codigo"], codigo)
        self.sem_efeitos()

    def test_exif_e_horario_declarado_contraditorios(self):
        for exif in (EXIF_COM_FUSO, {0x9003: "2026:11:20 09:00:00"}, {0x9003: "2026:02:30 10:00:00"}):
            with self.subTest(exif=exif):
                resposta = self.capturar(gerar_imagem("JPEG", exif=exif))
                self.assertEqual(resposta.status_code, 422)
                self.assertEqual(resposta.json()["detail"]["codigo"], "horario_captura_contraditorio")
        self.sem_efeitos()

    def test_reenvio_idempotente_preserva_registro_e_recusa_horario_diferente(self):
        conteudo = gerar_imagem("JPEG", (96, 64), ruido=True)
        chave = {"Idempotency-Key": "captura-" + uuid.uuid4().hex}
        primeiro = self.capturar(conteudo, **chave)
        segundo = self.capturar(conteudo, **chave)
        self.assertEqual((primeiro.status_code, segundo.status_code), (201, 200))
        self.assertEqual(primeiro.json(), segundo.json())
        original = dict(self.repositorio.linhas[primeiro.json()["foto_id"]])
        for horario in ("2026-12-02T14:03:25.000-03:00", "2026-12-02T17:03:21.120Z", None):
            with self.subTest(horario=horario):
                conflito = self.capturar(conteudo, horario=horario, **chave)
                self.assertEqual(conflito.status_code, 409)
                self.assertEqual(conflito.json()["detail"]["codigo"], "idempotencia_conflitante")
        self.assertEqual(self.repositorio.linhas[primeiro.json()["foto_id"]], original)
        self.assertEqual(len(self.repositorio.linhas), 1)
        self.assertEqual(len(self.objetos), 1)

    def test_reenvio_apos_janela_de_plausibilidade_retoma_mesmo_registro(self):
        conteudo = gerar_imagem("JPEG", (96, 64), ruido=True)
        chave = {"Idempotency-Key": "captura-" + uuid.uuid4().hex}
        primeiro = self.capturar(conteudo, **chave).json()
        self.servico.relogio = lambda: AGORA + timedelta(days=3)
        repeticao = self.capturar(conteudo, **chave)
        self.assertEqual(repeticao.status_code, 200)
        self.assertEqual(repeticao.json()["foto_id"], primeiro["foto_id"])
        self.assertEqual(repeticao.json()["enviada_em"], primeiro["enviada_em"])

    def test_upload_tradicional_repetido_com_horario_declarado_e_conflito(self):
        conteudo = gerar_imagem("JPEG")
        chave = {"Idempotency-Key": "galeria-" + uuid.uuid4().hex}
        self.assertEqual(self.enviar(conteudo, cabecalho=self.cabecalho(**chave)).status_code, 201)
        self.assertEqual(self.capturar(conteudo, **chave).status_code, 409)

    def test_permissoes_preservadas(self):
        negado = self.capturar(usuario=self.cliente_humano)
        self.assertEqual(negado.status_code, 403)
        negado_invalido = self.capturar(usuario=self.cliente_humano, horario="invalido")
        self.assertEqual(negado_invalido.status_code, 403)
        sem_token = self.cliente.post("/api/fotografias", headers={CABECALHO_HORARIO_DECLARADO: DECLARADO},
                                      files={"arquivo": ("a.jpg", gerar_imagem("JPEG"), "image/jpeg")})
        self.assertEqual(sem_token.status_code, 401)
        self.sem_efeitos()
        self.assertEqual(self.capturar().status_code, 201)

    def test_persistencia_e_recuperacao_dos_metadados(self):
        foto_id = self.capturar().json()["foto_id"]
        for usuario in (self.administrador, self.cliente_humano):
            dados = self.cliente.get(f"/api/fotografias/{foto_id}", headers=self.cabecalho(usuario)).json()
            self.assertEqual((dados["fonte_horario"], dados["captura_declarada_utc"], dados["offset_captura_declarada"]),
                             ("navegador_declarado", DECLARADO_UTC, "-03:00"))
        # Listagem/histórico: mesma serialização a partir da linha do banco.
        linha = {**self.repositorio.linhas[foto_id], "quantidade_deteccoes": None, "texto_ocr_encontrado": None,
                 "versoes_disponiveis": []}
        item = item_de_linha(linha).model_dump(mode="json")
        self.assertEqual((item["fonte_horario"], item["captura_declarada_utc"], item["offset_captura_declarada"],
                          item["capturada_em_utc"]), ("navegador_declarado", DECLARADO_UTC, "-03:00", None))

    def test_registro_legado_sem_colunas_novas_continua_serializavel(self):
        foto_id = self.enviar(gerar_imagem("JPEG")).json()["foto_id"]
        legado = {chave: valor for chave, valor in self.repositorio.linhas[foto_id].items()
                  if chave not in ("captura_declarada_utc", "offset_captura_declarada")}
        publico = FotografiaPublica.de_registro(legado).model_dump(mode="json")
        self.assertEqual((publico["captura_declarada_utc"], publico["offset_captura_declarada"]), (None, None))


class TestMigracaoHorarioNavegador(unittest.TestCase):
    """Conferência estática da migração; a aplicação real é validada em banco de prova."""

    def setUp(self):
        from pathlib import Path
        candidatos = [pai / "infra" / "postgres" / "migracoes" for pai in Path(__file__).resolve().parents]
        candidatos.append(Path("/migracoes"))
        self.migracoes = next((caminho for caminho in candidatos if caminho.is_dir()), None)
        if self.migracoes is None:
            self.skipTest("Diretório de migrações não montado neste ambiente.")

    def test_migracao_008_aditiva_e_posterior(self):
        arquivos = [arquivo.name for arquivo in sorted(self.migracoes.glob("*.sql"))]
        self.assertIn("008_horario_captura_navegador.sql", arquivos)
        self.assertGreater(arquivos.index("008_horario_captura_navegador.sql"), arquivos.index("007_indices_listagem_fotografias.sql"))
        texto = (self.migracoes / "008_horario_captura_navegador.sql").read_text(encoding="utf-8")
        self.assertIn("navegador_declarado", texto)
        self.assertNotRegex(texto.upper(), r"\b(DROP TABLE|DROP COLUMN|DELETE FROM|TRUNCATE|UPDATE APP\.)")
