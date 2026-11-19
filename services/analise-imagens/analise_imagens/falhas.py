"""Classificação de falhas: decide entre nova tentativa (transitória) e erro definitivo (permanente)."""
import re


class FalhaAnalise(Exception):
    """Código constante em minúsculas; nunca carrega texto de exceção externa."""
    permanente = False

    def __init__(self, codigo):
        if not re.fullmatch(r"[a-z_]{1,64}", codigo):
            codigo = "falha_desconhecida"
        self.codigo = codigo
        super().__init__(codigo)


class FalhaTransitoria(FalhaAnalise):
    """Rede, S3 indisponível, timeout: vale tentar de novo, com espera crescente."""


class FalhaPermanente(FalhaAnalise):
    """Objeto ausente/adulterado, imagem inválida, modelo incompatível: repetir não resolve."""
    permanente = True
