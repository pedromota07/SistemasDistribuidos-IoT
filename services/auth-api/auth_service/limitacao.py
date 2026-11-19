"""Limite local por IP; não confiar em X-Forwarded-For neste laboratório."""
from threading import Lock
import time


class LimiteExcedido(Exception):
    pass


class LimitadorTentativas:
    def __init__(self, limite=10, janela=60, capacidade=4096, relogio=time.monotonic):
        self.limite = limite
        self.janela = janela
        self.capacidade = capacidade
        self.relogio = relogio
        self.registros = {}
        self.trava = Lock()

    def registrar(self, origem):
        agora = self.relogio()
        with self.trava:
            self.registros = {chave: valor for chave, valor in self.registros.items()
                              if agora - valor[0] < self.janela}
            if origem not in self.registros and len(self.registros) >= self.capacidade:
                raise LimiteExcedido()
            inicio, quantidade = self.registros.get(origem, (agora, 0))
            if quantidade >= self.limite:
                raise LimiteExcedido()
            self.registros[origem] = (inicio, quantidade + 1)


limitador_login = LimitadorTentativas()


def obter_limitador():
    return limitador_login
