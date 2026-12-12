"""Artistas que você mais ouve, lidos das exportações do Apple Music e do Spotify.

Coloque na pasta `musica/` (ela não vai para o GitHub):
- Apple Music: o arquivo que o app Música exporta em Arquivo > Biblioteca >
  Exportar Biblioteca (um .xml).
- Spotify: os .json do pacote que o Spotify manda por email quando você pede
  "Baixar seus dados" na página de privacidade da conta (YourLibrary.json,
  StreamingHistory_music_*.json ou Streaming_History_Audio_*.json).
"""
from __future__ import annotations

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


def ler_apple_music(caminho: str) -> Counter:
    with open(caminho, "rb") as f:
        dados = plistlib.load(f)
    contagem: Counter = Counter()
    for faixa in (dados.get("Tracks") or {}).values():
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


def principais(pontos: Dict[str, int], nomes: Dict[str, str], minimo: int,
               maximo: int) -> List[str]:
    """Os artistas que você mais ouve, do mais ouvido para o menos."""
    ordem = sorted(pontos.items(), key=lambda kv: -kv[1])
    return [nomes[k] for k, n in ordem if n >= minimo][:maximo]
