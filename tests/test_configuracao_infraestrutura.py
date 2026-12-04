"""Configuracao segura testada apenas em diretorios temporarios proprios."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from inicializar_ambiente_local import prepare, parse_env, s3_config, SECRET_KEYS, inicializar


class TestConfiguracaoInfra(unittest.TestCase):
    def test_exemplo_distribuido_inicializa_e_preserva_tokens_de_metadados(self):
        modelo = Path(__file__).resolve().parents[1] / ".env.example"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env.example").write_bytes(modelo.read_bytes())
            inicializar(root)
            tokens = [root / ".secrets" / ("influx-metadados-" + papel) for papel in ("escrita", "leitura")]
            for token in tokens:
                self.assertEqual(token.read_bytes(), b"")
                token.write_bytes(b"credencial-de-prova")
            inicializar(root)
            for token in tokens:
                self.assertEqual(token.read_bytes(), b"credencial-de-prova")

    def test_instalacao_nova_aceita_influx_remoto_sem_credenciais(self):
        opcionais = ("URL", "ORGANIZACAO", "BUCKET", "MEDICAO", "TOKEN")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exemplo = root / ".env.example"
            exemplo.write_text(
                "AUTH_ISSUER=local\n"
                + "".join(f"{key}=valor-de-exemplo\n" for key in (
                    "INFLUXDB_PASSWORD", "INFLUXDB_ADMIN_TOKEN",
                    "AUTH_CLIENT_SECRET", "AUTH_JWT_SECRET"))
                + "".join(f"{campo}_INFLUX_LEITURA=\n" for campo in opcionais),
                encoding="utf-8",
            )
            inicializar(root)
            env = root / ".env"
            original = env.read_bytes()
            valores = parse_env(env.read_text(encoding="utf-8"))
            self.assertTrue(all(valores[f"{campo}_INFLUX_LEITURA"] == "" for campo in opcionais))
            inicializar(root)
            self.assertEqual(env.read_bytes(), original)
            self.assertTrue((root / ".secrets" / "seaweed-s3.json").exists())

    def test_instalacao_nova_ainda_recusa_parametro_obrigatorio_vazio(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env.example").write_text("AUTH_ISSUER=\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                inicializar(root)
            self.assertFalse((root / ".env").exists())

    def test_preserva_credenciais_e_reexecucao(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = root / ".env"
            env.write_text("LEGADO=preservar\n", encoding="utf-8")
            prepare(root)
            before = env.read_bytes()
            files = {p.name: p.read_bytes() for p in (root / ".secrets").iterdir()}
            prepare(root)
            self.assertEqual(before, env.read_bytes())
            self.assertEqual(files, {p.name: p.read_bytes() for p in (root / ".secrets").iterdir()})
            values = parse_env(env.read_text(encoding="utf-8"))
            self.assertEqual(values["LEGADO"], "preservar")
            self.assertTrue(all(len(values[k]) == 64 for k in SECRET_KEYS))

    def test_conflito_nao_sobrescreve_arquivo_ou_env(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = root / ".env"
            env.write_text("LEGADO=preservar\n", encoding="utf-8")
            (root / ".secrets").mkdir()
            secret = root / ".secrets" / "metadata-app-password"
            secret.write_text("existente", encoding="utf-8")
            with self.assertRaises(ValueError):
                prepare(root)
            self.assertEqual(env.read_text(), "LEGADO=preservar\n")
            self.assertEqual(secret.read_text(), "existente")

    def test_s3_separa_admin_escritor_leitor_sem_anonimo(self):
        config = s3_config({k: "a" * 64 for k in SECRET_KEYS})
        roles = {i["name"]: i["actions"] for i in config["identities"]}
        self.assertNotIn("anonymous", roles)
        self.assertEqual(roles["uploader"], ["Write:fotos-dev"])
        self.assertEqual(roles["reader"], ["Read:fotos-dev"])
        self.assertTrue(all(":" in action for actions in roles.values() for action in actions))

    def test_bucket_protegido_recebe_escrita_e_preserva_leitura_legada(self):
        config = s3_config({**{k: "a" * 64 for k in SECRET_KEYS}, "BUCKET_FOTOGRAFIAS": "fotos-legadas",
                            "BUCKET_FOTOGRAFIAS_PROTEGIDAS": "fotos-protegidas"})
        roles = {i["name"]: i["actions"] for i in config["identities"]}
        self.assertEqual(roles["uploader"], ["Write:fotos-protegidas"])
        self.assertEqual(roles["reader"], ["Read:fotos-legadas", "Read:fotos-protegidas"])
        self.assertIn("List:fotos-protegidas", roles["bootstrap"])

    def test_api_recebe_somente_escritor_e_leitor_de_fotografias(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text("LEGADO=preservar\n", encoding="utf-8")
            prepare(root)
            values = parse_env((root / ".env").read_text(encoding="utf-8"))
            escrita = json.loads((root / ".secrets" / "seaweed-escrita-fotografias.json").read_text())
            leitura = json.loads((root / ".secrets" / "seaweed-leitura-fotografias.json").read_text())
            self.assertEqual(escrita, {"accessKey": values["SEAWEED_UPLOAD_ACCESS_KEY"],
                                       "secretKey": values["SEAWEED_UPLOAD_SECRET_KEY"]})
            self.assertEqual(leitura, {"accessKey": values["SEAWEED_READ_ACCESS_KEY"],
                                       "secretKey": values["SEAWEED_READ_SECRET_KEY"]})
            texto = json.dumps([escrita, leitura])
            self.assertNotIn(values["SEAWEED_ADMIN_ACCESS_KEY"], texto)
            self.assertNotIn(values["SEAWEED_ADMIN_SECRET_KEY"], texto)

    def test_rejeita_env_duplicado_ou_malformado(self):
        for text in ("A=1\nA=2", "sem delimitador"):
            with self.assertRaises(ValueError):
                parse_env(text)

    def test_camera_seaweedfs_opt_in(self):
        compose = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("\n  seaweedfs:", compose)
        self.assertIn("\n  camera-producer:", compose)
        self.assertIn("seaweed_escrita_fotografias", compose)
        camera = compose.split("\n  camera-producer:\n", 1)[1].split("\n\n", 1)[0]
        self.assertIn("profiles: [camera]", camera)
        self.assertIn("seaweedfs:", camera)
        self.assertIn("seaweed_escrita_fotografias", camera)
        self.assertIn("seaweed_leitura_fotografias", camera)
        self.assertNotIn("metadata_admin_password", camera)
        self.assertIn("infra-v2-net", camera)

    def test_api_e_worker_usam_a_mesma_versao_de_pipeline(self):
        # A API enfileira/consulta e o worker processa: versões diferentes = resultados invisíveis.
        import re
        raiz = Path(__file__).resolve().parents[1]
        compose = (raiz / "docker-compose.yml").read_text(encoding="utf-8")
        [padrao] = re.findall(r"^x-versao-pipeline-analise: &versao_pipeline_analise "
                              r"\$\{VERSAO_PIPELINE_ANALISE:-([a-z0-9._-]+)\}$", compose, re.M)
        for servico in ("auth-api", "analise-imagens", "validacao-analises"):
            bloco = compose.split(f"\n  {servico}:\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn("VERSAO_PIPELINE_ANALISE: *versao_pipeline_analise", bloco)
            self.assertIn("OCR_SEM_DETECCAO: *ocr_sem_deteccao", bloco)
        self.assertEqual(compose.count("${VERSAO_PIPELINE_ANALISE"), 1)
        self.assertIn("x-ocr-sem-deteccao: &ocr_sem_deteccao ${OCR_SEM_DETECCAO:-0}", compose)
        self.assertIn("RECONCILIAR_TAREFAS_ANALISE: ${RECONCILIAR_TAREFAS_ANALISE:-0}", compose)
        api = (raiz / "services/auth-api/auth_service/repositorio_fotografias.py").read_text(encoding="utf-8")
        worker = (raiz / "services/analise-imagens/analise_imagens/configuracao.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'^VERSAO_PIPELINE_PADRAO = "([^"]+)"$', api, re.M), [padrao])
        self.assertEqual(re.findall(r'"VERSAO_PIPELINE_ANALISE", "([^"]+)"', worker), [padrao])
