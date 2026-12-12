"""Lê o título de um anúncio e separa artista, álbum e características.

As duas lojas escrevem títulos de jeitos diferentes:

- Locomotiva: "CD OASIS - DEFINITELY MAYBE (USADO/IMP)"
- Sebo Mosaico: "CD - Rush - Power Windows - Importado - 1985 - Seminovo"
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Titulo:
    artista: str = ""
    album: str = ""
    estado: str = "?"          # "usado", "novo" ou "?"
    importado: Optional[bool] = None
    duplo: bool = False
    digipack: bool = False
    slipcase: bool = False
    lacrado: bool = False
    box: bool = False
    extras: List[str] = field(default_factory=list)


# ---------------------------------------------------------------- normalização

def sem_acentos(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    )


def normalizar(texto: str) -> str:
    """Forma usada para comparar nomes entre lojas e com a wishlist."""
    t = sem_acentos(texto or "").lower()
    t = t.replace("&", " and ").replace("+", " and ")
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)          # tira o que está entre parênteses
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^the ", "", t)
    t = re.sub(r"\bs t\b", "", t).strip()            # "S/T" vira vazio
    return t


# ------------------------------------------------------------------ Locomotiva

_MARCAS_LOCOMOTIVA = {
    "USADO": ("estado", "usado"),
    "NOVO": ("estado", "novo"),
    "LACRADO": ("lacrado", True),
    "LACR": ("lacrado", True),
    "LAC": ("lacrado", True),
    "IMP": ("importado", True),
    "IMPORTADO": ("importado", True),
    "DUPLO": ("duplo", True),
    "DIGIPACK": ("digipack", True),
    "DIGIPAK": ("digipack", True),
    "SLIPCASE": ("slipcase", True),
}

_NOTAS = {"NM", "VG", "VG+", "EX", "M", "MINT", "G", "G+"}
_GRUPO = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")


def _marcas(texto: str) -> List[str]:
    return [p.strip().upper() for p in re.split(r"[/,]", texto) if p.strip()]


def _aplicar(t: Titulo, nome: str, valor) -> None:
    if nome == "estado":
        # "USADO" vence "NOVO" se os dois aparecerem
        if t.estado != "usado":
            t.estado = valor
    else:
        setattr(t, nome, valor)


def ler_titulo_locomotiva(titulo: str) -> Titulo:
    t = Titulo(importado=False)
    texto = re.sub(r"\s+", " ", titulo or "").strip()

    m = re.match(r"^(CD|BOX)\s+", texto, re.I)
    if m:
        t.box = m.group(1).upper() == "BOX"
        texto = texto[m.end():]

    # Parêntese que ficou aberto no fim ("(NOVO/LACR")
    if texto.count("(") > texto.count(")"):
        texto = texto + ")"

    album = texto
    ultimo_fim_marca = None
    for grupo in _GRUPO.finditer(texto):
        conteudo = grupo.group(1) if grupo.group(1) is not None else grupo.group(2)
        partes = _marcas(conteudo)
        conhecidas = [p for p in partes if p in _MARCAS_LOCOMOTIVA or p in _NOTAS]
        if re.search(r"\b\d+\s*X?\s*CDS?\b", conteudo, re.I):
            t.duplo = True
        if conhecidas:
            for p in conhecidas:
                if p in _MARCAS_LOCOMOTIVA:
                    _aplicar(t, *_MARCAS_LOCOMOTIVA[p])
            album = album.replace(grupo.group(0), " ", 1)
            ultimo_fim_marca = grupo.end()

    # Texto solto depois das marcas: "SLIDE PACK", "DUPLO", "THE KILLERS"
    if ultimo_fim_marca is not None:
        solto = texto[ultimo_fim_marca:].strip()
        if solto and "(" not in solto:
            t.extras.append(solto)
            up = solto.upper()
            if "DUPLO" in up:
                t.duplo = True
            if "DIGIPA" in up:
                t.digipack = True
            if "SLIPCASE" in up or "SLIDE PACK" in up:
                t.slipcase = True
            album = re.sub(r"\s+", " ", album).strip()
            if album.upper().endswith(up):
                album = album[: -len(solto)]

    album = re.sub(r"\s+", " ", album).strip()
    partes = re.split(r"\s*-\s+", album, maxsplit=1)
    if len(partes) == 2 and partes[0].strip():
        t.artista, t.album = partes[0].strip(), partes[1].strip()
    else:
        t.album = album
    t.album = t.album.strip(" -")
    if t.lacrado and t.estado == "?":
        t.estado = "novo"
    return t


# ---------------------------------------------------------------- Sebo Mosaico

_ESTADO_SEBO = {
    "seminovo": "usado", "semin": "usado", "seminov": "usado", "semi": "usado",
    "usado": "usado", "novo": "novo", "lacrado": "novo",
}
_ORIGEM_SEBO = {
    "nacional": False, "nacio": False, "nac": False,
    "importado": True, "import": True, "imp": True, "importad": True,
}
_GENEROS_SEBO = {"rock", "pop", "jazz", "blues", "mpb", "rap", "reggae", "soul", "funk",
                 "country", "eletronica", "classica", "gospel", "trilha", "metal"}


def _token_sebo(token: str) -> Optional[tuple]:
    limpo = sem_acentos(token).lower().strip(" .")
    if limpo in _ESTADO_SEBO:
        return ("estado", _ESTADO_SEBO[limpo])
    if limpo in _ORIGEM_SEBO:
        return ("importado", _ORIGEM_SEBO[limpo])
    if limpo.startswith("made in"):
        return ("importado", True)
    if re.fullmatch(r"(19|20)\d\d", limpo):
        return ("ano", limpo)
    if limpo in _GENEROS_SEBO:
        return ("genero", limpo)
    if limpo in {"lacrado", "lacr"}:
        return ("lacrado", True)
    if limpo in {"digipack", "digipak"}:
        return ("digipack", True)
    return None


def ler_titulo_sebo(titulo: str, url: str = "") -> Titulo:
    t = Titulo()
    tokens = [p.strip() for p in re.split(r"\s+-\s+", titulo or "") if p.strip()]
    if tokens:
        primeiro = sem_acentos(tokens[0]).lower()
        if primeiro.startswith(("cd", "box")):
            t.duplo = "duplo" in primeiro or "triplo" in primeiro
            t.box = primeiro.startswith("box")
            tokens = tokens[1:]

    nomes = []
    for i, token in enumerate(tokens):
        marca = _token_sebo(token)
        # Só vale como marca depois do artista e do primeiro pedaço do álbum
        if marca and i >= 1:
            nome, valor = marca
            if nome == "estado":
                t.estado = valor
            elif nome == "importado":
                t.importado = valor
            elif nome in ("lacrado", "digipack"):
                setattr(t, nome, valor)
            continue
        nomes.append(token)

    if len(nomes) >= 2:
        t.artista = nomes[0]
        t.album = " - ".join(nomes[1:])
    elif nomes:
        t.album = nomes[0]

    # O link completa o que o título cortou
    slug = sem_acentos(url).lower()
    if t.estado == "?":
        if "seminovo" in slug or "-semi" in slug or "usado" in slug:
            t.estado = "usado"
        elif re.search(r"-novo(-|/|$)", slug) or "lacrado" in slug:
            t.estado = "novo"
    if t.importado is None:
        if "importado" in slug or "-import" in slug or "-imp-" in slug:
            t.importado = True
        elif "nacional" in slug or "-nacio" in slug:
            t.importado = False
    if "duplo" in slug:
        t.duplo = True
    if t.lacrado and t.estado == "?":
        t.estado = "novo"
    return t
