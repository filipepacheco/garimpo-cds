"""Quantas vezes você ouviu cada artista, pelos scrobbles do Last.fm.

Usa a API oficial (user.getTopArtists, período "overall"), que precisa de uma chave
de API do Last.fm. A chave vem da variável de ambiente LASTFM_API_KEY ou do arquivo
musica/lastfm_api_key.txt (a pasta musica/ não vai para o GitHub).

O resultado fica guardado em musica/lastfm-artistas.json e só é pedido de novo
depois de alguns dias, para não chamar a API a cada rodada.
"""
from __future__ import annotations

import json
import os
import time
from datetime import date
from typing import Callable, Dict, Optional

from .titulo import normalizar

API = "https://ws.audioscrobbler.com/2.0/"
AGENTE = "garimpo-cds/0.1"
POR_PAGINA = 1000          # o máximo que a API aceita
MAX_PAGINAS = 50


def chave_da_api(pasta_musica: str, env: str = "LASTFM_API_KEY") -> str:
    chave = os.environ.get(env, "").strip()
    if chave:
        return chave
    try:
        with open(os.path.join(pasta_musica, "lastfm_api_key.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _buscar_padrao(params: dict) -> dict:
    import requests

    for tentativa in range(3):
        resp = requests.get(API, params=params, headers={"User-Agent": AGENTE}, timeout=30)
        if resp.status_code in (429, 500, 502, 503) and tentativa < 2:
            time.sleep(5 * (tentativa + 1))
            continue
        resp.raise_for_status()
        return resp.json()
    return {}


def scrobbles_por_artista(usuario: str, chave: str,
                          buscar: Optional[Callable[[dict], dict]] = None,
                          intervalo: float = 0.3) -> Dict[str, int]:
    """Todos os artistas do usuário com o número de scrobbles (nome como o Last.fm mostra)."""
    buscar = buscar or _buscar_padrao
    artistas: Dict[str, int] = {}
    pagina, total = 1, 1
    while pagina <= min(total, MAX_PAGINAS):
        dados = buscar({"method": "user.gettopartists", "user": usuario, "api_key": chave,
                        "format": "json", "period": "overall", "limit": POR_PAGINA,
                        "page": pagina})
        if "error" in dados:
            raise RuntimeError(f"Last.fm: {dados.get('message', dados['error'])}")
        bloco = dados.get("topartists") or {}
        itens = bloco.get("artist") or []
        if isinstance(itens, dict):   # uma página com um artista só vem como objeto
            itens = [itens]
        for a in itens:
            nome, n = a.get("name"), int(a.get("playcount") or 0)
            if nome and n:
                artistas[nome] = artistas.get(nome, 0) + n
        total = int((bloco.get("@attr") or {}).get("totalPages") or 1)
        if not itens:
            break
        pagina += 1
        if pagina <= total and intervalo:
            time.sleep(intervalo)
    return artistas


def vezes_por_artista(pasta_musica: str, usuario: str, hoje: Optional[str] = None,
                      a_cada_dias: int = 7,
                      buscar: Optional[Callable[[dict], dict]] = None) -> Dict[str, int]:
    """Scrobbles por nome normalizado, com o arquivo guardado de até `a_cada_dias` dias.

    Sem chave de API ou sem internet, usa o último arquivo guardado, se houver."""
    hoje = hoje or date.today().isoformat()
    cache = os.path.join(pasta_musica, "lastfm-artistas.json")
    guardado = {}
    try:
        with open(cache, encoding="utf-8") as f:
            guardado = json.load(f)
    except (OSError, ValueError):
        pass
    fresco = (guardado.get("usuario") == usuario and guardado.get("data") and
              (date.fromisoformat(hoje) - date.fromisoformat(guardado["data"])).days < a_cada_dias)
    artistas = guardado.get("artistas") if guardado.get("usuario") == usuario else None
    if not fresco:
        chave = chave_da_api(pasta_musica)
        if not chave:
            print("  Last.fm: sem chave de API (LASTFM_API_KEY ou musica/lastfm_api_key.txt)."
                  + (" Usei o arquivo guardado." if artistas else ""))
        else:
            try:
                artistas = scrobbles_por_artista(usuario, chave, buscar)
                os.makedirs(pasta_musica, exist_ok=True)
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump({"usuario": usuario, "data": hoje, "artistas": artistas}, f,
                              ensure_ascii=False)
                print(f"  Last.fm: {len(artistas)} artistas, "
                      f"{sum(artistas.values())} scrobbles de {usuario}.")
            except Exception as erro:
                print(f"  Last.fm: não consegui ler ({erro})."
                      + (" Usei o arquivo guardado." if artistas else ""))
    vezes: Dict[str, int] = {}
    for nome, n in (artistas or {}).items():
        k = normalizar(nome)
        if k:
            vezes[k] = vezes.get(k, 0) + int(n)
    return vezes
