"""Menor preço no Discogs para os CDs da wishlist (opcional, desligado por padrão).

Usa a API oficial com o seu token pessoal (variável de ambiente DISCOGS_TOKEN).
O valor entra só na planilha daquela rodada e não vai para o histórico, porque os
termos da API pedem para não guardar esses dados por mais tempo que o necessário.
O preço do Discogs não inclui frete internacional nem imposto de importação.
"""
from __future__ import annotations

import time
from typing import Optional, Tuple

API = "https://api.discogs.com"
AGENTE = "garimpo-cds/0.1"


class Discogs:
    def __init__(self, token: str, sessao=None, intervalo: float = 1.2):
        import requests

        self.sessao = sessao or requests.Session()
        self.sessao.headers.update({
            "User-Agent": AGENTE,
            "Authorization": f"Discogs token={token}",
        })
        self.intervalo = intervalo
        self._ultima = 0.0

    TENTATIVAS = 3

    def _get(self, caminho: str, **params) -> dict:
        for tentativa in range(1, self.TENTATIVAS + 1):
            espera = self.intervalo - (time.monotonic() - self._ultima)
            if espera > 0:
                time.sleep(espera)
            resp = self.sessao.get(API + caminho, params=params, timeout=30)
            self._ultima = time.monotonic()
            if resp.status_code != 429:
                resp.raise_for_status()
                return resp.json()
            if tentativa < self.TENTATIVAS:
                time.sleep(60)  # limite de pedidos por minuto: espera e tenta de novo
        raise RuntimeError("o Discogs recusou os pedidos (limite por minuto) três vezes seguidas")

    def menor_preco(self, artista: str, album: str) -> Tuple[Optional[float], Optional[str]]:
        """(menor preço em R$, link do lançamento) do primeiro CD que a busca achar."""
        busca = self._get("/database/search", type="release", format="CD",
                          artist=artista, release_title=album, per_page=5)
        resultados = busca.get("results") or []
        if not resultados:
            return None, None
        lancamento = resultados[0]
        stats = self._get(f"/marketplace/stats/{lancamento['id']}", curr_abbr="BRL")
        menor = (stats or {}).get("lowest_price") or {}
        link = "https://www.discogs.com" + lancamento.get("uri", "")
        if menor.get("currency") == "BRL" and menor.get("value") is not None:
            return float(menor["value"]), link
        return None, link
