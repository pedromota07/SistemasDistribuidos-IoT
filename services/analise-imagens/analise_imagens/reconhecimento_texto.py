"""Tesseract OCR como processo filho, com idioma explícito, tempo limite e saída limitada.

A saída é pedida em TSV (uma linha por palavra, com confiança 0–100). Palavras abaixo
do limiar são descartadas: textura de folhas ou ruído não vira "texto encontrado".
"""
from dataclasses import dataclass
from io import BytesIO
import os
import re
import subprocess

from analise_imagens.falhas import FalhaPermanente

LIMITE_CARACTERES = 10_000
LIMITE_BYTES_SAIDA = 256 * 1024


@dataclass(frozen=True)
class ResultadoOcr:
    estado: str            # texto_encontrado | sem_texto | erro
    texto: str | None


def filtrar_tsv(tsv, limiar):
    """Reconstrói linhas com as palavras de confiança ≥ limiar (nível 5 do TSV do Tesseract)."""
    linhas = {}
    for registro in tsv.splitlines()[1:]:
        campos = registro.split("\t")
        if len(campos) != 12 or campos[0] != "5":
            continue
        try:
            confianca = float(campos[10])
        except ValueError:
            continue
        palavra = campos[11].strip()
        if palavra and confianca >= limiar:
            linhas.setdefault(tuple(campos[1:5]), []).append(palavra)
    return "\n".join(" ".join(palavras) for palavras in linhas.values())


def normalizar_texto(bruto):
    # Remove caracteres de controle (exceto quebra de linha) e espaços repetidos; nada é inventado.
    texto = re.sub(r"[^\S\n]+", " ", re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", bruto))
    texto = "\n".join(linha.strip() for linha in texto.splitlines() if linha.strip())
    return texto[:LIMITE_CARACTERES]


class ReconhecedorTesseract:
    def __init__(self, idiomas, tempo_limite, executor=subprocess.run, limiar_confianca=60):
        self.idiomas = idiomas
        self.tempo_limite = tempo_limite
        self.limiar_confianca = limiar_confianca
        self.executor = executor
        self.versao = None
        # Uma thread por processo Tesseract: tempo previsível com o limite de CPU do contêiner.
        self.ambiente = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OMP_THREAD_LIMIT": "1", "LC_ALL": "C.UTF-8"}

    def verificar(self):
        """Confere binário e idiomas instalados; não presume que os pacotes existam."""
        try:
            versao = self.executor(["tesseract", "--version"], capture_output=True, timeout=10, env=self.ambiente)
            idiomas = self.executor(["tesseract", "--list-langs"], capture_output=True, timeout=10, env=self.ambiente)
        except (OSError, subprocess.TimeoutExpired):
            raise FalhaPermanente("tesseract_ausente") from None
        if versao.returncode != 0 or idiomas.returncode != 0:
            raise FalhaPermanente("tesseract_ausente")
        primeira = (versao.stdout or versao.stderr).decode("utf-8", "replace").splitlines()
        self.versao = (primeira[0].strip() if primeira else "tesseract")[:64]
        instalados = set(idiomas.stdout.decode("utf-8", "replace").split())
        if set(self.idiomas.split("+")) - instalados:
            raise FalhaPermanente("idioma_ocr_ausente")
        return self

    def reconhecer(self, imagem):
        """`imagem` PIL; devolve texto_encontrado, sem_texto ou erro (nunca levanta por OCR)."""
        if imagem.width < 1 or imagem.height < 1:
            return ResultadoOcr("erro", None)
        # Regiões pequenas são ampliadas 2× para melhorar a leitura de etiquetas.
        if min(imagem.width, imagem.height) < 200:
            imagem = imagem.resize((imagem.width * 2, imagem.height * 2))
        fluxo = BytesIO()
        imagem.convert("RGB").save(fluxo, format="PNG")
        try:
            processo = self.executor(["tesseract", "stdin", "stdout", "-l", self.idiomas, "--psm", "3", "tsv"],
                                     input=fluxo.getvalue(), capture_output=True, timeout=self.tempo_limite,
                                     env=self.ambiente)
        except subprocess.TimeoutExpired:
            return ResultadoOcr("erro", None)     # o processo filho é encerrado pelo subprocess.run
        except OSError:
            return ResultadoOcr("erro", None)
        if processo.returncode != 0 or len(processo.stdout) > LIMITE_BYTES_SAIDA:
            return ResultadoOcr("erro", None)
        texto = normalizar_texto(filtrar_tsv(processo.stdout.decode("utf-8", "replace"), self.limiar_confianca))
        return ResultadoOcr("texto_encontrado", texto) if texto else ResultadoOcr("sem_texto", None)
