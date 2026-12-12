"""Quantas vezes você ouviu cada artista, pelos scrobbles do Last.fm.

Sem chave, lê as páginas públicas da sua biblioteca
(last.fm/user/USUARIO/library/artists?page=N), sem cookie e sem login, devagar e
respeitando o robots.txt. Com uma chave de API do Last.fm (variável LASTFM_API_KEY ou
arquivo musica/lastfm_api_key.txt), usa a API oficial (user.getTopArtists, período
"overall"). A pasta musica/ não vai para o GitHub.

O resultado fica guardado em musica/lastfm-artistas.json e só é pedido de novo
depois de alguns dias, para não chamar a API a cada rodada.
"""
from __future__ import annotations

import json
import os
import re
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


PAGINA = "https://www.last.fm/user/{usuario}/library/artists?page={pagina}"


def ler_pagina_da_biblioteca(html) -> "tuple[Dict[str, int], int]":
    """Artistas e scrobbles de uma página da biblioteca, e quantas páginas há."""
    from bs4 import BeautifulSoup

    if isinstance(html, bytes):
        html = html.decode("utf-8", "replace")
    sopa = BeautifulSoup(html, "html.parser")
    artistas: Dict[str, int] = {}
    for linha in sopa.select("tr.chartlist-row"):
        nome = linha.select_one("td.chartlist-name a") or linha.select_one(".chartlist-name a")
        conta = (linha.select_one(".chartlist-count-bar-value")
                 or linha.select_one("[class*=count-bar-value]"))
        if not nome or not conta:
            continue
        digitos = re.sub(r"\D", "", conta.get_text(" ").split("scrobble")[0])
        if digitos:
            artistas[nome.get_text(" ", strip=True)] = int(digitos)
    paginas = [int(a.get_text(strip=True)) for a in sopa.select(".pagination-page a, .pagination-page")
               if a.get_text(strip=True).isdigit()]
    return artistas, max(paginas or [1])


def scrobbles_pelas_paginas(usuario: str, buscar: Optional[Callable[[str], bytes]] = None,
                            pasta_debug: Optional[str] = None) -> Dict[str, int]:
    """Lê todas as páginas públicas da biblioteca de artistas do usuário."""
    if buscar is None:
        from .lojas import Navegador
        buscar = Navegador(intervalo=2.0)   # uma página a cada 2 s, com robots.txt
    artistas: Dict[str, int] = {}
    pagina, total = 1, 1
    while pagina <= min(total, 200):
        html = buscar(PAGINA.format(usuario=usuario, pagina=pagina))
        daqui, total = ler_pagina_da_biblioteca(html)
        if not daqui:
            texto = html.decode("utf-8", "replace") if isinstance(html, bytes) else (html or "")
            if "Client Challenge" in texto or "_fs-ch-" in texto:
                raise RuntimeError("o Last.fm respondeu com uma verificação anti-robô em vez da "
                                   "biblioteca. Use a chave de API (veja o README)")
            if pagina == 1:
                if pasta_debug:
                    os.makedirs(pasta_debug, exist_ok=True)
                    with open(os.path.join(pasta_debug, "lastfm-pagina-1.html"), "wb") as f:
                        f.write(html if isinstance(html, bytes) else html.encode("utf-8"))
                raise RuntimeError("não achei artistas na página 1 da biblioteca (salvei "
                                   "musica/lastfm-pagina-1.html para conferir)")
            break
        for nome, n in daqui.items():
            artistas[nome] = artistas.get(nome, 0) + n
        if pagina == 1 or pagina % 10 == 0:
            print(f"  Last.fm: página {pagina} de {total}")
        pagina += 1
    return artistas


LISTAS = ("lastfm-artistas.tsv", "lastfm-artistas.txt", "lastfm-artistas.csv")


def ler_lista(caminho: str) -> Dict[str, int]:
    """Uma lista de artistas e plays que você salvou (posição, artista, plays).

    Aceita colunas separadas por tab ou ponto e vírgula; linhas sem número no fim
    (o cabeçalho) ficam de fora."""
    artistas: Dict[str, int] = {}
    with open(caminho, encoding="utf-8-sig") as f:
        for linha in f:
            linha = linha.strip()
            if not linha:
                continue
            sep = "\t" if "\t" in linha else ";"
            partes = [p.strip() for p in linha.split(sep)]
            if len(partes) < 2 or not re.fullmatch(r"[\d.,]+", partes[-1]):
                continue
            n = int(re.sub(r"\D", "", partes[-1]))
            nome = partes[-2] if len(partes) >= 3 or not partes[0].isdigit() else ""
            if nome and n:
                artistas[nome] = artistas.get(nome, 0) + n
    return artistas


def vezes_por_artista(pasta_musica: str, usuario: str, hoje: Optional[str] = None,
                      a_cada_dias: int = 7,
                      buscar: Optional[Callable[[dict], dict]] = None,
                      buscar_pagina: Optional[Callable[[str], bytes]] = None) -> Dict[str, int]:
    """Scrobbles por nome normalizado, com o arquivo guardado de até `a_cada_dias` dias.

    Com chave de API, usa a API; sem chave, as páginas públicas. Se não der para ler,
    usa o último arquivo guardado, se houver."""
    hoje = hoje or date.today().isoformat()
    for nome_lista in LISTAS:   # uma lista salva por você tem prioridade
        lista = os.path.join(pasta_musica, nome_lista)
        if os.path.exists(lista):
            artistas = ler_lista(lista)
            print(f"  Last.fm: {len(artistas)} artistas da sua lista {nome_lista}.")
            return {normalizar(n): v for n, v in artistas.items() if normalizar(n)}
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
        try:
            if chave:
                artistas = scrobbles_por_artista(usuario, chave, buscar)
            else:
                artistas = scrobbles_pelas_paginas(usuario, buscar_pagina, pasta_musica)
            os.makedirs(pasta_musica, exist_ok=True)
            with open(cache, "w", encoding="utf-8") as f:
                json.dump({"usuario": usuario, "data": hoje, "artistas": artistas}, f,
                          ensure_ascii=False)
            print(f"  Last.fm: {len(artistas)} artistas, "
                  f"{sum(artistas.values())} scrobbles de {usuario}"
                  f" ({'API' if chave else 'páginas públicas'}).")
        except Exception as erro:
            print(f"  Last.fm: não consegui ler ({erro})."
                  + (" Usei o arquivo guardado." if artistas else ""))
    vezes: Dict[str, int] = {}
    for nome, n in (artistas or {}).items():
        k = normalizar(nome)
        if k:
            vezes[k] = vezes.get(k, 0) + int(n)
    return vezes
