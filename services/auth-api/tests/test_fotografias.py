"""Rotas de fotografias com JWT real, repositório em memória e S3 simulado."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import secrets
import threading
import unittest
from unittest.mock import Mock, patch
import uuid

from botocore.exceptions import ClientError, EndpointConnectionError
from fastapi.testclient import TestClient
import psycopg

from auth_service.armazenamento_fotografias import (
    ArmazenamentoFotografias, ConfiguracaoArmazenamento, Credencial,
)
from auth_service.banco_dados import obter_repositorio
from auth_service.fotografias import LIMITE_BYTES_ARQUIVO
from auth_service.main import app
from auth_service.repositorio_fotografias import COLUNAS_RESERVA, ReservaDuplicada
from auth_service.servico_fotografias import ServicoFotografias
from auth_service.tokens import Configuracao, ConfiguracaoUsuarios, configuracao_usuarios, emitir_token, emitir_token_usuario
from apoio_imagens import gerar_imagem, png_com_dimensoes_declaradas
from test_autenticacao import RepositorioMemoria


def erro_s3(codigo):
    return ClientError({"Error": {"Code": str(codigo)}, "ResponseMetadata": {"HTTPStatusCode": codigo}}, "op")


class S3Simulado:
    """Reproduz o necessário do gateway: PUT condicional, GET e negativas."""

    def __init__(self, objetos, pode_ler=True, pode_escrever=True):
        self.objetos = objetos
        self.pode_ler = pode_ler
        self.pode_escrever = pode_escrever
        self.falha = None
        self.chamadas = []

    def _verificar(self, operacao, permitido):
        self.chamadas.append(operacao)
        if self.falha:
            raise self.falha
        if not permitido:
            raise erro_s3(403)

    def put_object(self, Bucket, Key, Body, ContentType, ContentLength, Metadata, IfNoneMatch):
        self._verificar("put_object", self.pode_escrever)
        if IfNoneMatch == "*" and Key in self.objetos:
            raise erro_s3(412)
        self.objetos[Key] = {"conteudo": bytes(Body), "tipo": ContentType, "metadados": dict(Metadata)}

    def get_object(self, Bucket, Key):
        self._verificar("get_object", self.pode_ler)
        if Key not in self.objetos:
            raise erro_s3(404)
        objeto = self.objetos[Key]
        return {"Body": BytesIO(objeto["conteudo"]), "ContentLength": len(objeto["conteudo"]),
                "Metadata": objeto["metadados"]}


class RepositorioFotografiasMemoria:
    def __init__(self):
        self.linhas = {}
        self.trava = threading.Lock()
        self.falhar_conclusao = False

    def reservar(self, registro):
        with self.trava:
            chave = registro["chave_idempotencia"]
            if chave and any(l["usuario_id"] == registro["usuario_id"] and l["chave_idempotencia"] == chave
                             for l in self.linhas.values()):
                raise ReservaDuplicada()
            linha = {coluna: registro[coluna] for coluna in COLUNAS_RESERVA}
            linha.update(estado_armazenamento="reservado", erro_armazenamento=None, armazenado_em=None,
                         estado_analise="pendente", criado_em=datetime.now(timezone.utc) - timedelta(hours=1),
                         versao_objeto=None)
            self.linhas[linha["foto_id"]] = linha
            return dict(linha)

    def obter(self, foto_id):
        linha = self.linhas.get(str(foto_id))
        return dict(linha) if linha else None

    def obter_por_idempotencia(self, usuario_id, chave):
        return next((dict(l) for l in self.linhas.values()
                     if l["usuario_id"] == str(usuario_id) and l["chave_idempotencia"] == chave), None)

    def marcar_armazenada(self, foto_id, versao_objeto=None):
        if self.falhar_conclusao:
            raise psycopg.OperationalError("conexao perdida com detalhe-privado")
        linha = self.linhas[str(foto_id)]
        if linha["estado_armazenamento"] != "armazenado":
            linha.update(estado_armazenamento="armazenado", armazenado_em=datetime.now(timezone.utc),
                         erro_armazenamento=None, versao_objeto=versao_objeto)
        return dict(linha)

    def marcar_erro(self, foto_id, codigo):
        linha = self.linhas[str(foto_id)]
        if linha["estado_armazenamento"] != "armazenado":
            linha.update(estado_armazenamento="erro", erro_armazenamento=codigo)

    def listar_pendentes(self, idade_minima_segundos=60, limite=100):
        return [dict(l) for l in self.linhas.values() if l["estado_armazenamento"] != "armazenado"][:limite]


class BaseFotografias(unittest.TestCase):
    def setUp(self):
        self.usuarios = RepositorioMemoria()
        self.configuracao_humana = ConfiguracaoUsuarios(secrets.token_hex(32))
        self.administrador = self.usuarios.criar("administrador", "nao-utilizado", "administrador")
        self.cliente_humano = self.usuarios.criar("pessoa", "nao-utilizado")
        app.dependency_overrides[obter_repositorio] = lambda: self.usuarios
        app.dependency_overrides[configuracao_usuarios] = lambda: self.configuracao_humana
        self.objetos = {}
        self.s3_escrita = S3Simulado(self.objetos, pode_ler=False)
        self.s3_leitura = S3Simulado(self.objetos, pode_escrever=False)
        configuracao = ConfiguracaoArmazenamento("http://seaweedfs:8333", "fotos-dev", "originais",
                                                 Credencial("e" * 20, "e" * 40), Credencial("l" * 20, "l" * 40))
        self.armazenamento = ArmazenamentoFotografias(configuracao, self.s3_escrita, self.s3_leitura)
        self.repositorio = RepositorioFotografiasMemoria()
        self.servico = ServicoFotografias(self.repositorio, self.armazenamento)
        self.substituicao = patch("auth_service.rotas_fotografias.obter_servico_fotografias", return_value=self.servico)
        self.substituicao.start()
        self.cliente = TestClient(app)

    def tearDown(self):
        self.cliente.close()
        self.substituicao.stop()
        app.dependency_overrides.clear()

    def cabecalho(self, usuario=None, **extras):
        token = emitir_token_usuario(self.configuracao_humana, usuario or self.administrador)
        return {"Authorization": "Bearer " + token, **extras}

    def enviar(self, conteudo, nome="foto.jpg", tipo="image/jpeg", cabecalho=None, campo="arquivo"):
        return self.cliente.post("/api/fotografias", headers=self.cabecalho() if cabecalho is None else cabecalho,
                                 files={campo: (nome, conteudo, tipo)})


class TestAutorizacaoFotografias(BaseFotografias):
    def test_administrador_envia_e_cliente_recebe_403(self):
        resposta = self.enviar(gerar_imagem("JPEG"))
        self.assertEqual(resposta.status_code, 201)
        self.assertEqual(resposta.headers["location"], "/api/fotografias/" + resposta.json()["foto_id"])
        negado = self.enviar(gerar_imagem("JPEG"), cabecalho=self.cabecalho(self.cliente_humano))
        self.assertEqual(negado.status_code, 403)
        self.assertEqual(len(self.objetos), 1)

    def test_401_ausente_invalido_expirado_servico_e_inativo(self):
        servico = Configuracao("servico-teste", "c" * 64, "d" * 128, "emissor", "servicos")
        expirado = emitir_token_usuario(self.configuracao_humana, self.administrador,
                                        datetime.now(timezone.utc) - timedelta(hours=1))
        for cabecalho in ({}, {"Authorization": "Bearer invalido"}, {"Authorization": "Bearer " + expirado},
                          {"Authorization": "Bearer " + emitir_token(servico, ["sensores:ler"])}):
            self.assertEqual(self.enviar(gerar_imagem("JPEG"), cabecalho=cabecalho).status_code, 401)
        cabecalho = self.cabecalho()
        self.administrador["ativo"] = False
        self.assertEqual(self.enviar(gerar_imagem("JPEG"), cabecalho=cabecalho).status_code, 401)
        self.assertEqual(self.s3_escrita.chamadas, [])
        self.assertEqual(self.repositorio.linhas, {})

    def test_consulta_e_download_para_os_dois_papeis_e_401_sem_token(self):
        conteudo = gerar_imagem("PNG")
        foto_id = self.enviar(conteudo, "foto.png", "image/png").json()["foto_id"]
        for usuario in (self.cliente_humano, self.administrador):
            metadados = self.cliente.get(f"/api/fotografias/{foto_id}", headers=self.cabecalho(usuario))
            self.assertEqual(metadados.status_code, 200)
            arquivo = self.cliente.get(f"/api/fotografias/{foto_id}/arquivo", headers=self.cabecalho(usuario))
            self.assertEqual(arquivo.status_code, 200)
            self.assertEqual(arquivo.content, conteudo)
            self.assertEqual(arquivo.headers["content-type"], "image/png")
            self.assertEqual(arquivo.headers["etag"], '"' + hashlib.sha256(conteudo).hexdigest() + '"')
            self.assertEqual(arquivo.headers["x-content-type-options"], "nosniff")
            self.assertIn("attachment", arquivo.headers["content-disposition"])
        for caminho in (f"/api/fotografias/{foto_id}", f"/api/fotografias/{foto_id}/arquivo"):
            self.assertEqual(self.cliente.get(caminho).status_code, 401)

    def test_inexistente_404_e_identificador_malformado_422(self):
        self.assertEqual(self.cliente.get(f"/api/fotografias/{uuid.uuid4()}", headers=self.cabecalho()).status_code, 404)
        self.assertEqual(self.cliente.get(f"/api/fotografias/{uuid.uuid4()}/arquivo", headers=self.cabecalho()).status_code, 404)
        self.assertEqual(self.cliente.get("/api/fotografias/../usuarios", headers=self.cabecalho()).status_code, 404)
        self.assertEqual(self.cliente.get("/api/fotografias/nao-uuid", headers=self.cabecalho()).status_code, 422)


class TestValidacaoArquivo(BaseFotografias):
    def test_jpeg_e_png_validos_preservam_bytes_e_hash(self):
        for formato, nome, tipo in (("JPEG", "a.jpeg", "image/jpeg"), ("PNG", "b.PNG", "image/png"), ("JPEG", "sem_extensao", None)):
            conteudo = gerar_imagem(formato, (120, 80), ruido=True)
            resposta = self.enviar(conteudo, nome, tipo or "application/octet-stream")
            self.assertEqual(resposta.status_code, 201)
            dados = resposta.json()
            linha = self.repositorio.linhas[dados["foto_id"]]
            self.assertEqual(self.objetos[linha["chave_objeto"]]["conteudo"], conteudo)
            self.assertEqual(dados["sha256"], hashlib.sha256(conteudo).hexdigest())
            self.assertEqual((dados["tamanho_bytes"], dados["largura"], dados["altura"]), (len(conteudo), 120, 80))
            self.assertEqual((dados["estado_armazenamento"], dados["estado_analise"]), ("armazenado", "pendente"))
            self.assertNotIn("chave_objeto", dados)

    def test_limite_exato_aceito_e_acima_rejeitado_413(self):
        base = gerar_imagem("JPEG")
        # JPEG com bytes após o marcador EOI: imagem válida com exatamente 8 MiB.
        exato = base + b"\x00" * (LIMITE_BYTES_ARQUIVO - len(base))
        self.assertEqual(self.enviar(exato).status_code, 201)
        resposta = self.enviar(exato + b"\x00")
        self.assertEqual(resposta.status_code, 413)
        self.assertEqual(resposta.json()["detail"]["codigo"], "arquivo_grande")
        self.assertEqual(len(self.objetos), 1)

    def test_corpo_grande_e_content_length_mentiroso(self):
        corpo = b"--x\r\nContent-Disposition: form-data; name=\"arquivo\"; filename=\"a.jpg\"\r\n\r\n" + b"a" * (LIMITE_BYTES_ARQUIVO + 70_000)
        cabecalho = self.cabecalho(**{"Content-Type": "multipart/form-data; boundary=x"})
        self.assertEqual(self.cliente.post("/api/fotografias", headers=cabecalho, content=corpo).status_code, 413)

        def fluxo():
            for _ in range(200):
                yield b"a" * 65536
        cabecalho["Content-Length"] = "100"
        self.assertEqual(self.cliente.post("/api/fotografias", headers=cabecalho, content=fluxo()).status_code, 413)

    def test_formato_alegado_divergente_e_nao_suportado(self):
        jpeg, png = gerar_imagem("JPEG"), gerar_imagem("PNG")
        casos = [(jpeg, "foto.png", "image/jpeg"), (jpeg, "foto.jpg", "image/png"), (png, "foto.jpg", "image/png"),
                 (jpeg, "foto.gif", "image/jpeg"), (gerar_imagem("GIF"), "foto.gif", "image/gif"),
                 (gerar_imagem("BMP"), "foto.bmp", "image/bmp"), (b"texto simples", "foto.jpg", "image/jpeg"),
                 (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "foto.png", "image/png")]
        for conteudo, nome, tipo in casos:
            with self.subTest(nome=nome, tipo=tipo):
                self.assertEqual(self.enviar(conteudo, nome, tipo).status_code, 415)
        self.assertEqual(self.objetos, {})
        self.assertEqual(self.repositorio.linhas, {})

    def test_corrompido_vazio_e_truncado(self):
        jpeg = gerar_imagem("JPEG", (200, 200), ruido=True)
        png = bytearray(gerar_imagem("PNG", (32, 32), ruido=True))
        png[60] ^= 0xFF   # altera dados comprimidos: CRC do bloco IDAT deixa de conferir
        for conteudo, nome, esperado in ((jpeg[: len(jpeg) // 2], "a.jpg", 422), (bytes(png), "a.png", 422),
                                         (b"", "a.jpg", 422), (jpeg[:300], "a.jpg", 415)):
            with self.subTest(nome=nome, tamanho=len(conteudo)):
                self.assertEqual(self.enviar(conteudo, nome, "application/octet-stream").status_code, esperado)
        self.assertEqual(self.objetos, {})

    def test_dimensoes_desproporcionais_e_bomba_de_descompressao(self):
        casos = [gerar_imagem("PNG", (1100, 100)), png_com_dimensoes_declaradas(7000, 7000),
                 png_com_dimensoes_declaradas(12001, 2000), png_com_dimensoes_declaradas(60000, 60000)]
        for conteudo in casos:
            resposta = self.enviar(conteudo, "a.png", "image/png")
            self.assertEqual(resposta.status_code, 422)
            self.assertEqual(resposta.json()["detail"]["codigo"], "dimensoes_nao_permitidas")
        self.assertEqual(self.enviar(gerar_imagem("PNG", (1000, 100)), "a.png", "image/png").status_code, 201)

    def test_nome_malicioso_nao_define_chave_nem_aparece_em_resposta_ou_log(self):
        nome = "..\\..//etc/passwd%00<script>.png"
        with self.assertLogs("uvicorn.error", level="INFO") as registros:
            resposta = self.enviar(gerar_imagem("PNG"), nome, "image/png")
        self.assertEqual(resposta.status_code, 201)
        dados = resposta.json()
        chave = self.repositorio.linhas[dados["foto_id"]]["chave_objeto"]
        self.assertEqual(chave, f"originais/{self.administrador['identificador']}/{dados['foto_id']}.png")
        texto = resposta.text + "\n".join(registros.output)
        for proibido in ("passwd", "script", "..", chave):
            self.assertNotIn(proibido, texto)

    def test_multipart_malformado(self):
        imagem = gerar_imagem("JPEG")
        self.assertEqual(self.enviar(imagem, campo="outro").status_code, 422)
        duas = self.cliente.post("/api/fotografias", headers=self.cabecalho(),
                                 files=[("arquivo", ("a.jpg", imagem, "image/jpeg")), ("arquivo", ("b.jpg", imagem, "image/jpeg"))])
        self.assertEqual(duas.status_code, 422)
        campo_texto = self.cliente.post("/api/fotografias", headers=self.cabecalho(), data={"arquivo": "x"})
        self.assertIn(campo_texto.status_code, (415, 422))
        self.assertEqual(self.cliente.post("/api/fotografias", headers=self.cabecalho(), json={"arquivo": "x"}).status_code, 415)
        truncado = b"--x\r\nContent-Disposition: form-data; name=\"arquivo\"; filename=\"a.jpg\"\r\n\r\n" + imagem
        cabecalho = self.cabecalho(**{"Content-Type": "multipart/form-data; boundary=x"})
        self.assertEqual(self.cliente.post("/api/fotografias", headers=cabecalho, content=truncado).status_code, 422)
        self.assertEqual(self.objetos, {})


class TestHorariosNaResposta(BaseFotografias):
    def test_exif_com_e_sem_fuso_ausente_e_invalido(self):
        casos = [({0x9003: "2026:01:01 21:30:00", 0x9011: "-03:00", 0x9291: "5"}, "exif_com_fuso",
                  "2026-01-01T21:30:00.500000", "-03:00", "2026-01-02T00:30:00.500000Z"),
                 ({0x9003: "2026:01:01 21:30:00"}, "exif_sem_fuso", "2026-01-01T21:30:00", None, None),
                 (None, "ausente", None, None, None),
                 ({0x9003: "2026:02:30 10:00:00", 0x9011: "-03:00"}, "invalido", None, None, None)]
        for exif, fonte, local, offset, instante_utc in casos:
            with self.subTest(fonte=fonte):
                dados = self.enviar(gerar_imagem("JPEG", exif=exif)).json()
                self.assertEqual((dados["fonte_horario"], dados["capturada_em_local"], dados["offset_captura"],
                                  dados["capturada_em_utc"]), (fonte, local, offset, instante_utc))
                self.assertTrue(dados["enviada_em"].endswith("Z"))
                self.assertNotEqual(dados["enviada_em"], dados["capturada_em_utc"])

    def test_resposta_nao_expoe_gps_ou_aparelho(self):
        exif = {0x9003: "2026:01:01 10:00:00", 0xA431: "NUMERO-SERIE-PRIVADO", 0xA434: "LENTE-PRIVADA"}
        resposta = self.enviar(gerar_imagem("JPEG", exif=exif))
        self.assertNotIn("PRIVAD", resposta.text)
        linha = self.repositorio.linhas[resposta.json()["foto_id"]]
        self.assertNotIn("PRIVAD", repr(linha))


class TestFalhasEIdempotencia(BaseFotografias):
    def test_s3_indisponivel_registra_erro_sem_apagar(self):
        self.s3_escrita.falha = EndpointConnectionError(endpoint_url="http://seaweedfs:8333")
        resposta = self.enviar(gerar_imagem("JPEG"))
        self.assertEqual(resposta.status_code, 503)
        detalhe = resposta.json()["detail"]
        self.assertEqual(detalhe["codigo"], "armazenamento_indisponivel")
        linha = self.repositorio.linhas[detalhe["foto_id"]]
        self.assertEqual((linha["estado_armazenamento"], linha["erro_armazenamento"]), ("erro", "armazenamento_indisponivel"))
        self.assertNotIn("seaweedfs", resposta.text)

    def test_falha_sql_apos_s3_preserva_objeto_e_repeticao_conclui(self):
        conteudo = gerar_imagem("JPEG")
        chave = {"Idempotency-Key": "envio-" + uuid.uuid4().hex}
        self.repositorio.falhar_conclusao = True
        falha = self.enviar(conteudo, cabecalho=self.cabecalho(**chave))
        self.assertEqual(falha.status_code, 503)
        detalhe = falha.json()["detail"]
        self.assertEqual(detalhe["codigo"], "registro_pendente")
        self.assertNotIn("detalhe-privado", falha.text)
        linha = self.repositorio.linhas[detalhe["foto_id"]]
        self.assertEqual(linha["estado_armazenamento"], "reservado")
        self.assertEqual(self.objetos[linha["chave_objeto"]]["conteudo"], conteudo)
        self.repositorio.falhar_conclusao = False
        repeticao = self.enviar(conteudo, cabecalho=self.cabecalho(**chave))
        self.assertEqual(repeticao.status_code, 200)
        self.assertEqual((repeticao.json()["foto_id"], repeticao.json()["estado_armazenamento"]), (detalhe["foto_id"], "armazenado"))
        self.assertEqual(len(self.objetos), 1)
        self.assertIn("put_object", self.s3_escrita.chamadas)

    def test_reconciliacao_conclui_sem_reenvio_e_nao_apaga(self):
        self.repositorio.falhar_conclusao = True
        foto_id = self.enviar(gerar_imagem("JPEG")).json()["detail"]["foto_id"]
        self.repositorio.falhar_conclusao = False
        self.s3_escrita.falha = EndpointConnectionError(endpoint_url="http://x")
        sem_objeto = self.enviar(gerar_imagem("PNG"), "a.png", "image/png").json()["detail"]["foto_id"]
        self.assertEqual(self.servico.reconciliar_pendentes(), {"concluidas": 1, "sem_objeto": 1, "falhas": 0})
        self.assertEqual(self.repositorio.linhas[foto_id]["estado_armazenamento"], "armazenado")
        self.assertEqual(self.repositorio.linhas[sem_objeto]["estado_armazenamento"], "erro")
        self.assertEqual(len(self.repositorio.linhas), 2)

    def test_idempotencia_mesmo_conteudo_conflito_e_chave_invalida(self):
        conteudo = gerar_imagem("JPEG")
        chave = {"Idempotency-Key": "chave-" + uuid.uuid4().hex}
        primeiro = self.enviar(conteudo, cabecalho=self.cabecalho(**chave))
        segundo = self.enviar(conteudo, cabecalho=self.cabecalho(**chave))
        self.assertEqual((primeiro.status_code, segundo.status_code), (201, 200))
        self.assertEqual(primeiro.json()["foto_id"], segundo.json()["foto_id"])
        conflito = self.enviar(gerar_imagem("PNG"), "a.png", "image/png", cabecalho=self.cabecalho(**chave))
        self.assertEqual(conflito.status_code, 409)
        self.assertEqual(conflito.json()["detail"]["codigo"], "idempotencia_conflitante")
        self.assertEqual(self.enviar(conteudo, cabecalho=self.cabecalho(**{"Idempotency-Key": "curta"})).status_code, 422)
        # Sem chave: duas fotos distintas (não há deduplicação automática por hash).
        self.assertNotEqual(self.enviar(conteudo).json()["foto_id"], self.enviar(conteudo).json()["foto_id"])
        self.assertEqual(len(self.objetos), 3)

    def test_corrida_com_mesma_chave_resulta_em_uma_fotografia(self):
        conteudo = gerar_imagem("JPEG")
        chave = {"Idempotency-Key": "corrida-" + uuid.uuid4().hex}
        resultados = []

        def enviar():
            # Sem `with`: o lifespan exigiria a configuração OAuth2 de produção.
            cliente = TestClient(app)
            try:
                resultados.append(cliente.post("/api/fotografias", headers=self.cabecalho(**chave),
                                               files={"arquivo": ("a.jpg", conteudo, "image/jpeg")}))
            finally:
                cliente.close()
        tarefas = [threading.Thread(target=enviar) for _ in range(4)]
        for tarefa in tarefas:
            tarefa.start()
        for tarefa in tarefas:
            tarefa.join()
        self.assertEqual(sorted(r.status_code for r in resultados), [200, 200, 200, 201])
        self.assertEqual(len({r.json()["foto_id"] for r in resultados}), 1)
        self.assertEqual((len(self.repositorio.linhas), len(self.objetos)), (1, 1))

    def test_repeticao_concluida_recusa_bytes_divergentes_sem_alterar_reserva(self):
        conteudo = gerar_imagem("JPEG")
        cabecalho = self.cabecalho(**{"Idempotency-Key": "integridade-" + uuid.uuid4().hex})
        primeiro = self.enviar(conteudo, cabecalho=cabecalho)
        self.assertEqual(primeiro.status_code, 201)
        foto_id = primeiro.json()["foto_id"]
        linha = self.repositorio.linhas[foto_id]
        objeto = self.objetos[linha["chave_objeto"]]
        adulterado = bytes([conteudo[0] ^ 1]) + conteudo[1:]
        objeto["conteudo"] = adulterado

        repeticao = self.enviar(conteudo, cabecalho=cabecalho)
        self.assertEqual(repeticao.status_code, 500)
        self.assertEqual(repeticao.json()["detail"]["codigo"], "inconsistencia_armazenamento")
        self.assertEqual(linha["estado_armazenamento"], "armazenado")
        self.assertEqual(objeto["conteudo"], adulterado)
        self.assertEqual(len(self.repositorio.linhas), 1)

    def test_objeto_existente_com_conteudo_diferente_nao_e_sobrescrito(self):
        conteudo = gerar_imagem("JPEG")
        chave = {"Idempotency-Key": "existente-" + uuid.uuid4().hex}
        self.s3_escrita.falha = EndpointConnectionError(endpoint_url="http://x")
        foto_id = self.enviar(conteudo, cabecalho=self.cabecalho(**chave)).json()["detail"]["foto_id"]
        linha = self.repositorio.linhas[foto_id]
        self.objetos[linha["chave_objeto"]] = {"conteudo": b"outro", "tipo": "image/jpeg", "metadados": {"sha256": "0" * 64}}
        self.s3_escrita.falha = None
        resposta = self.enviar(conteudo, cabecalho=self.cabecalho(**chave))
        self.assertEqual((resposta.status_code, resposta.json()["detail"]["codigo"]), (500, "inconsistencia_armazenamento"))
        self.assertEqual(self.objetos[linha["chave_objeto"]]["conteudo"], b"outro")

    def test_retomada_e_reconciliacao_recusam_bytes_divergentes_com_metadados_iguais(self):
        conteudo = gerar_imagem("JPEG")
        cabecalho = self.cabecalho(**{"Idempotency-Key": "integridade-" + uuid.uuid4().hex})
        self.repositorio.falhar_conclusao = True
        pendente = self.enviar(conteudo, cabecalho=cabecalho)
        self.assertEqual(pendente.status_code, 503)
        foto_id = pendente.json()["detail"]["foto_id"]
        linha = self.repositorio.linhas[foto_id]
        objeto = self.objetos[linha["chave_objeto"]]
        adulterado = bytes([conteudo[0] ^ 1]) + conteudo[1:]
        objeto["conteudo"] = adulterado
        self.repositorio.falhar_conclusao = False

        self.assertEqual(self.servico.reconciliar_pendentes()["concluidas"], 0)
        self.assertEqual(linha["estado_armazenamento"], "reservado")
        resposta = self.enviar(conteudo, cabecalho=cabecalho)
        self.assertEqual(resposta.status_code, 500)
        self.assertEqual(resposta.json()["detail"]["codigo"], "inconsistencia_armazenamento")
        self.assertEqual(linha["estado_armazenamento"], "erro")
        self.assertEqual(objeto["conteudo"], adulterado)
        self.assertEqual(len(self.repositorio.linhas), 1)

    def test_download_pendente_divergente_e_s3_indisponivel(self):
        self.repositorio.falhar_conclusao = True
        pendente = self.enviar(gerar_imagem("JPEG")).json()["detail"]["foto_id"]
        self.repositorio.falhar_conclusao = False
        self.assertEqual(self.cliente.get(f"/api/fotografias/{pendente}/arquivo", headers=self.cabecalho()).status_code, 409)
        foto_id = self.enviar(gerar_imagem("JPEG")).json()["foto_id"]
        linha = self.repositorio.linhas[foto_id]
        self.objetos[linha["chave_objeto"]]["conteudo"] = b"adulterado"
        resposta = self.cliente.get(f"/api/fotografias/{foto_id}/arquivo", headers=self.cabecalho())
        self.assertEqual((resposta.status_code, resposta.json()["detail"]["codigo"]), (500, "inconsistencia_armazenamento"))
        self.s3_leitura.falha = EndpointConnectionError(endpoint_url="http://seaweedfs:8333")
        indisponivel = self.cliente.get(f"/api/fotografias/{foto_id}/arquivo", headers=self.cabecalho())
        self.assertEqual(indisponivel.status_code, 503)
        self.assertNotIn("seaweedfs", indisponivel.text)

    def test_api_usa_identidades_separadas(self):
        self.enviar(gerar_imagem("JPEG"))
        self.assertEqual(set(self.s3_escrita.chamadas), {"put_object"})
        self.assertEqual(set(self.s3_leitura.chamadas), {"get_object"})
        self.assertFalse(any(hasattr(ArmazenamentoFotografias, nome) for nome in ("excluir", "apagar", "delete", "remover")))


class TestFotografiasProtegidas(BaseFotografias):
    def setUp(self):
        super().setUp()
        self.bucket = "fotos-protegidas"
        self.armazenamento.configuracao = replace(self.armazenamento.configuracao, bucket_protegido=self.bucket,
                                                  retencao_dias=7)
        self.escritor = self.armazenamento.escrita = Mock()
        self.leitor = self.armazenamento.leitura = Mock()
        self.escritor.put_object.return_value = {"VersionId": "original"}
        self.conteudo = gerar_imagem("JPEG")
        self.leitor.get_object.side_effect = self.resposta_s3

    def resposta_s3(self, **opcoes):
        self.assertEqual(opcoes["Bucket"], self.bucket)
        linha = next(iter(self.repositorio.linhas.values()))
        agora = datetime.now(timezone.utc)
        return {"VersionId": opcoes["VersionId"], "Body": BytesIO(self.conteudo), "ContentLength": len(self.conteudo),
                "Metadata": {"sha256": linha["sha256"], "foto-id": linha["foto_id"]},
                "LastModified": agora + timedelta(seconds=13), "ObjectLockMode": "COMPLIANCE",
                "ObjectLockRetainUntilDate": agora + timedelta(days=7)}

    def test_confirma_versao_da_resposta_e_repete_leitura_fixada(self):
        cabecalho = self.cabecalho(**{"Idempotency-Key": "versao-de-prova"})
        envio = self.enviar(self.conteudo, cabecalho=cabecalho)
        self.assertEqual(envio.status_code, 201)
        self.assertEqual(envio.json()["versao_objeto"], "original")
        self.assertNotIn("bucket_objeto", envio.json())
        self.assertEqual(self.enviar(self.conteudo, cabecalho=cabecalho).status_code, 200)
        download = self.cliente.get(envio.json()["arquivo"], headers=cabecalho)
        self.assertEqual(download.content, self.conteudo)
        self.assertEqual(self.escritor.put_object.call_count, 1)
        self.assertEqual([c.kwargs["VersionId"] for c in self.leitor.get_object.call_args_list], ["original"] * 3)

    def test_recusa_put_sem_version_id_real(self):
        self.escritor.put_object.return_value = {"VersionId": "null"}
        resp = self.enviar(self.conteudo)
        self.assertEqual(resp.status_code, 500)
        self.assertIsNone(next(iter(self.repositorio.linhas.values()))["versao_objeto"])
        self.leitor.get_object.assert_not_called()

    def test_recusa_versao_sem_retencao_compliance(self):
        self.leitor.get_object.side_effect = lambda **args: {**self.resposta_s3(**args), "ObjectLockMode": "GOVERNANCE"}
        resp = self.enviar(self.conteudo)
        self.assertEqual(resp.status_code, 500)
        self.assertIsNone(next(iter(self.repositorio.linhas.values()))["versao_objeto"])

    def test_repeticao_sem_referencia_nao_consulta_o_get_comum(self):
        self.repositorio.falhar_conclusao = True
        cabecalho = self.cabecalho(**{"Idempotency-Key": "reserva-de-prova"})
        self.assertEqual(self.enviar(self.conteudo, cabecalho=cabecalho).status_code, 503)
        self.escritor.put_object.side_effect = erro_s3(412)
        self.leitor.get_object.reset_mock()
        resp = self.enviar(self.conteudo, cabecalho=cabecalho)
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["detail"]["codigo"], "registro_pendente")
        self.leitor.get_object.assert_not_called()
