"""Escrita síncrona por HTTP na API oficial do InfluxDB 2.x."""

from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ingestion.contract import Leitura, gerar_line_protocol


class EscritorInflux:
    def __init__(self, url: str, org: str, bucket: str, token: str, timeout: float = 5):
        if not all((url, org, bucket, token)):
            raise ValueError("Configuracao incompleta do InfluxDB.")
        self.url = url.rstrip("/") + "/api/v2/write?" + urlencode({
            "org": org, "bucket": bucket, "precision": "ns",
        })
        self.token = token
        self.timeout = timeout

    def gravar(self, leitura: Leitura) -> None:
        req = Request(self.url, data=gerar_line_protocol(leitura).encode("utf-8"),
                      headers={"Authorization": "Token " + self.token,
                               "Content-Type": "text/plain; charset=utf-8"},
                      method="POST")
        with urlopen(req, timeout=self.timeout) as resposta:
            if resposta.status != 204:
                raise RuntimeError(f"InfluxDB respondeu HTTP {resposta.status}.")
