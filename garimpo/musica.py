"""Artistas que você mais ouve, lidos das exportações do Apple Music e do Spotify.

Coloque na pasta `musica/` (ela não vai para o GitHub):
- Apple Music: o arquivo que o app Música exporta em Arquivo > Biblioteca >
  Exportar Biblioteca (um .xml).
- Spotify: os .json do pacote que o Spotify manda por email quando você pede
  "Baixar seus dados" na página de privacidade da conta (YourLibrary.json,
  StreamingHistory_music_*.json ou Streaming_History_Audio_*.json).
"""
from __future__ import annotations

import functools
import glob
import json
import os
import plistlib
import re
from collections import Counter
from typing import Dict, List, Tuple

from .titulo import normalizar

_VARIOS = re.compile(r"^\s*(various artists|v[aá]rios artistas|v\.?a\.?)\s*$", re.I)

# Uma música conta como ouvida no Spotify a partir de 30 segundos
_MS_MINIMO = 30_000


@functools.lru_cache(maxsize=4)
def _faixas_do_xml(caminho: str, _modificado: float) -> tuple:
    # A biblioteca do Apple Music pode ter dezenas de MB: lê uma vez só para os
    # artistas e para os álbuns (a data de modificação renova a leitura)
    with open(caminho, "rb") as f:
        dados = plistlib.load(f)
    return tuple((dados.get("Tracks") or {}).values())


def _faixas_apple_music(caminho: str) -> tuple:
    return _faixas_do_xml(caminho, os.path.getmtime(caminho))


def ler_apple_music(caminho: str) -> Counter:
    contagem: Counter = Counter()
    for faixa in _faixas_apple_music(caminho):
        artista = faixa.get("Album Artist") or ""
        # Em coletâneas o artista do álbum é "Various Artists": vale o da faixa
        if not artista.strip() or faixa.get("Compilation") or _VARIOS.match(artista):
            artista = faixa.get("Artist") or ""
        if not artista.strip() or _VARIOS.match(artista) or faixa.get("Podcast") \
                or faixa.get("Movie"):
            continue
        # Estar na biblioteca já conta 1; cada vez que tocou soma mais 1; favorita soma 5
        pontos = 1 + int(faixa.get("Play Count") or 0)
        if faixa.get("Loved") or faixa.get("Favorited"):
            pontos += 5
        contagem[artista.strip()] += pontos
    return contagem


_SINGLE = re.compile(r"\s-\s(single|ep)\s*$", re.I)


def ler_albuns_apple_music(caminho: str) -> Counter:
    """Pontos por álbum (artista, álbum), com a mesma conta dos artistas.

    Ficam de fora singles, EPs e coletâneas de vários artistas, que não viram CD para
    procurar nas lojas.
    """
    contagem: Counter = Counter()
    for faixa in _faixas_apple_music(caminho):
        album = (faixa.get("Album") or "").strip()
        artista = (faixa.get("Album Artist") or faixa.get("Artist") or "").strip()
        if not album or not artista or _SINGLE.search(album) or _VARIOS.match(artista) \
                or faixa.get("Compilation") or faixa.get("Podcast") or faixa.get("Movie"):
            continue
        pontos = 1 + int(faixa.get("Play Count") or 0)
        if faixa.get("Loved") or faixa.get("Favorited"):
            pontos += 5
        contagem[(artista, album)] += pontos
    return contagem


_EDICAO = re.compile(r"\s*[\(\[][^\)\]]*(deluxe|remaster|edition|edição|anniversary|expanded|"
                     r"version|bonus|special)[^\)\]]*[\)\]]", re.I)


def _nome_limpo(album: str) -> str:
    """Tira "(Deluxe Edition)", "[2004 Remaster]" e afins do nome que aparece na planilha."""
    return _EDICAO.sub("", album).strip() or album


def albuns_ouvidos(pasta: str, minimo: int = 15, maximo: int = 300) -> List[Tuple[str, str, int]]:
    """Os álbuns que você mais ouve: (artista, álbum, pontos), do mais ouvido para o menos."""
    pontos: Counter = Counter()
    nomes: Dict[Tuple[str, str], Tuple[str, str]] = {}
    if not os.path.isdir(pasta):
        return []
    for arq in sorted(glob.glob(os.path.join(pasta, "**", "*.xml"), recursive=True)):
        try:
            c = ler_albuns_apple_music(arq)
        except Exception:
            continue  # o aviso já sai na leitura dos artistas
        for (artista, album), n in c.items():
            k = (normalizar(artista), normalizar(album))
            if k[0] and k[1]:
                pontos[k] += n
                nomes.setdefault(k, (artista, _nome_limpo(album)))
    ordem = sorted(pontos.items(), key=lambda kv: -kv[1])
    return [(nomes[k][0], nomes[k][1], n) for k, n in ordem if n >= minimo][:maximo]


def ler_spotify(caminho: str) -> Counter:
    with open(caminho, "r", encoding="utf-8") as f:
        dados = json.load(f)
    contagem: Counter = Counter()
    if isinstance(dados, dict):  # YourLibrary.json
        for faixa in dados.get("tracks") or []:
            if faixa.get("artist"):
                contagem[faixa["artist"].strip()] += 1
        for album in dados.get("albums") or []:
            if album.get("artist"):
                contagem[album["artist"].strip()] += 3
        for artista in dados.get("artists") or []:
            nome = artista.get("name") if isinstance(artista, dict) else artista
            if nome:
                contagem[str(nome).strip()] += 3
        return contagem
    for item in dados if isinstance(dados, list) else []:
        if not isinstance(item, dict):
            continue
        nome = item.get("artistName") or item.get("master_metadata_album_artist_name")
        ms = item.get("msPlayed", item.get("ms_played", 0)) or 0
        if nome and ms >= _MS_MINIMO:
            contagem[nome.strip()] += 1
    return contagem


def artistas_ouvidos(pasta: str) -> Tuple[Dict[str, int], Dict[str, str], List[str]]:
    """Junta as fontes. Devolve (pontos por nome normalizado, nome para mostrar, avisos)."""
    pontos: Counter = Counter()
    nomes: Dict[str, str] = {}
    avisos: List[str] = []
    if not os.path.isdir(pasta):
        return {}, {}, avisos
    arquivos = sorted(glob.glob(os.path.join(pasta, "**", "*.xml"), recursive=True)
                      + glob.glob(os.path.join(pasta, "**", "*.json"), recursive=True))
    for arq in arquivos:
        base = os.path.basename(arq).lower()
        try:
            if base.endswith(".xml"):
                c = ler_apple_music(arq)
            elif base.startswith(("yourlibrary", "streaminghistory", "streaming_history_audio")):
                c = ler_spotify(arq)
            else:
                continue
        except Exception as erro:
            avisos.append(f"Não consegui ler {os.path.basename(arq)} ({erro})")
            continue
        for nome, n in c.items():
            k = normalizar(nome)
            if not k:
                continue
            pontos[k] += n
            nomes.setdefault(k, nome)
    return dict(pontos), nomes, avisos


def vezes_tocadas(pasta: str) -> Dict[str, int]:
    """Quantas vezes cada artista tocou de verdade (nome normalizado → vezes).

    Apple Music: a soma do Play Count das faixas. Spotify: cada play de 30 s ou mais
    no histórico. Diferente dos pontos, não conta biblioteca nem favoritas."""
    vezes: Counter = Counter()
    if not os.path.isdir(pasta):
        return {}
    arquivos = sorted(glob.glob(os.path.join(pasta, "**", "*.xml"), recursive=True)
                      + glob.glob(os.path.join(pasta, "**", "*.json"), recursive=True))
    for arq in arquivos:
        base = os.path.basename(arq).lower()
        try:
            if base.endswith(".xml"):
                with open(arq, "rb") as f:
                    dados = plistlib.load(f)
                for faixa in (dados.get("Tracks") or {}).values():
                    artista = faixa.get("Album Artist") or ""
                    if not artista.strip() or faixa.get("Compilation") or _VARIOS.match(artista):
                        artista = faixa.get("Artist") or ""
                    n = int(faixa.get("Play Count") or 0)
                    if n and artista.strip() and not _VARIOS.match(artista) \
                            and not faixa.get("Podcast") and not faixa.get("Movie"):
                        vezes[normalizar(artista)] += n
            elif base.startswith(("streaminghistory", "streaming_history_audio")):
                for nome, n in ler_spotify(arq).items():
                    vezes[normalizar(nome)] += n
        except Exception:
            continue   # o aviso já sai na leitura dos artistas
    vezes.pop("", None)
    return dict(vezes)


def principais(pontos: Dict[str, int], nomes: Dict[str, str], minimo: int,
               maximo: int) -> List[str]:
    """Os artistas que você mais ouve, do mais ouvido para o menos."""
    ordem = sorted(pontos.items(), key=lambda kv: -kv[1])
    return [nomes[k] for k, n in ordem if n >= minimo][:maximo]
