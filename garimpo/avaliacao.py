"""Diz se o preço de cada anúncio está bom e cruza com a wishlist e a coleção."""
from __future__ import annotations

import bisect
import csv
import io
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, Iterable, List, Optional, Tuple

from .historico import _mediana, chave
from .lojas import Anuncio
from .titulo import normalizar

NOMES_LOJAS = {"locomotiva": "Locomotiva", "sebo_mosaico": "Sebo Mosaico"}
NA_LOJA = {"locomotiva": "na Locomotiva", "sebo_mosaico": "no Sebo Mosaico"}
DA_LOJA = {"locomotiva": "da Locomotiva", "sebo_mosaico": "do Sebo Mosaico"}


def classe_estado(estado: str) -> str:
    return "novo" if estado == "novo" else "usado"


def dinheiro(valor: Optional[float]) -> str:
    if valor is None:
        return ""
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@dataclass
class Avaliacao:
    rotulo: str                     # "Barato", "Na média", "Caro" (ou "... para a loja")
    base: str                       # de onde veio a comparação, em palavras
    referencia: Optional[float]     # preço de referência
    desconto: float                 # 0,25 = 25% abaixo da referência
    menor_visto: Optional[float] = None
    baixou_de: Optional[float] = None
    primeira_vez: Optional[str] = None


# ------------------------------------------------------------------- avaliação

def avaliar(anuncios: List[Anuncio], resumo: Dict[Tuple[str, str], dict],
            antigos: Dict[str, list], limites: dict) -> Dict[Tuple[str, str], Avaliacao]:
    barato_ate = limites.get("barato_ate", 0.85)
    caro_acima = limites.get("caro_acima_de", 1.15)
    p_barato = limites.get("percentil_barato_loja", 0.25)
    p_caro = limites.get("percentil_caro_loja", 0.75)

    # Mesmo CD (artista + álbum), por estado e por formato
    por_cd: Dict[str, List[Anuncio]] = {}
    grupos_loja: Dict[tuple, List[float]] = {}
    # Os esgotados também entram: mostram quanto a loja costuma cobrar
    for a in anuncios:
        k = chave(a.info.artista, a.info.album)
        if a.info.album and k != "|":
            por_cd.setdefault(k, []).append(a)
        g = _grupo_loja(a)
        grupos_loja.setdefault(g, []).append(a.preco)
    for precos in grupos_loja.values():
        precos.sort()

    resultado: Dict[Tuple[str, str], Avaliacao] = {}
    for a in anuncios:
        k = chave(a.info.artista, a.info.album)
        hist = resumo.get((a.loja, a.id), {})
        menor = hist.get("menor")
        anterior = hist.get("anterior")
        baixou_de = anterior if anterior is not None and a.preco < anterior else None

        ref, n_ref, onde = _referencia_do_cd(a, por_cd.get(k, []), antigos.get(k, []))
        if ref:
            razao = a.preco / ref
            if razao <= barato_ate:
                rotulo = "Barato"
            elif razao > caro_acima:
                rotulo = "Caro"
            else:
                rotulo = "Na média"
            if n_ref == 1:
                base = f"Mesmo CD {onde}: {dinheiro(ref)}"
            else:
                base = f"Mesmo CD em {n_ref} anúncios ({onde}): mediana {dinheiro(ref)}"
            desconto = 1 - razao
        else:
            precos = grupos_loja.get(_grupo_loja(a), [a.preco])
            ref = _mediana(precos)
            posicao = bisect.bisect_left(precos, a.preco) / max(len(precos), 1)
            if posicao <= p_barato and a.preco < ref:
                rotulo = "Barato para a loja"
            elif posicao >= p_caro and a.preco > ref:
                rotulo = "Caro para a loja"
            else:
                rotulo = "Na média da loja"
            base = f"Não achei o mesmo CD. {_nome_grupo(a)} {DA_LOJA[a.loja]}: mediana {dinheiro(ref)}"
            desconto = 1 - a.preco / ref if ref else 0.0

        if baixou_de:
            base += f". Baixou de {dinheiro(baixou_de)}"
        resultado[(a.loja, a.id)] = Avaliacao(
            rotulo, base, ref, round(desconto, 3), menor, baixou_de, hist.get("primeira")
        )
    return resultado


def _grupo_loja(a: Anuncio) -> tuple:
    return (a.loja, a.lista, classe_estado(a.info.estado), bool(a.info.importado),
            a.info.duplo or a.info.box)


def _nome_grupo(a: Anuncio) -> str:
    estado = "Novos" if classe_estado(a.info.estado) == "novo" else "Usados"
    origem = "importados" if a.info.importado else "nacionais"
    formato = " duplos ou box" if (a.info.duplo or a.info.box) else ""
    return f"{estado} {origem}{formato}"


def _referencia_do_cd(a: Anuncio, iguais: List[Anuncio], antigos: list):
    """Mediana do mesmo CD em outros anúncios: agora nas duas lojas e os que já saíram."""
    estado = classe_estado(a.info.estado)
    formato = a.info.duplo or a.info.box

    def compativel(estado_b, imp_b, formato_b, estrito):
        if classe_estado(estado_b) != estado or bool(formato_b) != bool(formato):
            return False
        if estrito and a.info.importado is not None and imp_b is not None:
            return bool(imp_b) == bool(a.info.importado)
        return True

    for estrito in (True, False):
        precos, lojas = [], set()
        for b in iguais:
            if (b.loja, b.id) == (a.loja, a.id):
                continue
            if compativel(b.info.estado, b.info.importado, b.info.duplo or b.info.box, estrito):
                precos.append(b.preco)
                lojas.add(NA_LOJA[b.loja] + (" agora" if b.disponivel else ", esgotado"))
        for r in antigos:
            if compativel(r["estado"], r["importado"], r["duplo"], estrito):
                valores = [float(x) for x in str(r["precos"]).split(",") if x]
                if valores:
                    precos.append(_mediana(valores))
                    lojas.add("vendido antes " + NA_LOJA[r["loja"]])
        if precos:
            return _mediana(precos), len(precos), " e ".join(sorted(lojas))
    return None, 0, ""


# ------------------------------------------------------------ wishlist e coleção

@dataclass
class Desejo:
    artista: str
    album: str
    estado: str = "qualquer"        # "usado", "novo" ou "qualquer"
    preco_planilha: Optional[float] = None
    notas: str = ""
    linha: int = 0
    achados: List[Anuncio] = field(default_factory=list)
    ja_tem: bool = False            # o CD já está no colecao.csv


def _linhas_csv(caminho: str) -> List[Dict[str, str]]:
    """Lê um CSV salvo à mão no Excel ou no Numbers.

    O Excel em português separa as colunas com ";" e pode salvar em Windows-1252;
    o "CSV UTF-8" dele começa com um BOM. Os três jeitos funcionam aqui.
    """
    with open(caminho, "rb") as f:
        bruto = f.read()
    try:
        texto = bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            texto = bruto.decode("cp1252")
        except UnicodeDecodeError:
            # Cinco bytes não existem no cp1252; o latin-1 lê qualquer byte
            texto = bruto.decode("latin-1")
    primeira = texto.split("\n", 1)[0]
    separador = ";" if primeira.count(";") > primeira.count(",") else ","
    leitor = csv.DictReader(io.StringIO(texto, newline=""), delimiter=separador)
    if leitor.fieldnames:
        leitor.fieldnames = [(c or "").strip().lower() for c in leitor.fieldnames]
    return list(leitor)


def _preco_da_planilha(texto: str) -> Optional[float]:
    """"28", "28,50", "28.5", "R$ 1.234,56", "1.234" ou "1,234.56".
    O que não é número (como "#VALUE!") fica vazio."""
    t = re.sub(r"[^\d,.]", "", texto or "")
    if "," in t and "." in t:
        # O separador que vem por último é o dos centavos
        decimal = "," if t.rfind(",") > t.rfind(".") else "."
        milhar = "." if decimal == "," else ","
        t = t.replace(milhar, "").replace(decimal, ".")
    elif "," in t:
        t = t.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")          # "1.234" é mil duzentos e trinta e quatro
    try:
        return float(t) if t else None
    except ValueError:
        return None


def ler_wishlist(caminho: str) -> List[Desejo]:
    desejos = []
    for i, linha in enumerate(_linhas_csv(caminho), start=2):
        album = (linha.get("album") or "").strip()
        if not album:
            continue
        texto_preco = (linha.get("preco_planilha_antiga") or "").strip()
        preco = _preco_da_planilha(texto_preco)
        if texto_preco and preco is None:
            print(f"  Wishlist, linha {i}: o preço \"{texto_preco}\" não é um número. Ficou vazio.")
        desejos.append(Desejo(
            artista=(linha.get("artista") or "").strip(),
            album=album,
            estado=(linha.get("estado") or "qualquer").strip().lower() or "qualquer",
            preco_planilha=preco,
            notas=(linha.get("notas") or "").strip(),
            linha=i,
        ))
    return desejos


def ler_colecao(caminho: str) -> List[Tuple[str, str]]:
    itens = []
    for linha in _linhas_csv(caminho):
        album = (linha.get("album") or "").strip()
        if album:
            itens.append(((linha.get("artista") or "").strip(), album))
    return itens


def _parecido(a: str, b: str, minimo: float, cortado: bool = True) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    # Títulos cortados pela loja ("Live In Chicag")
    menor, maior = sorted((a, b), key=len)
    if cortado and len(menor) >= 8 and maior.startswith(menor):
        return True
    return SequenceMatcher(None, a, b).ratio() >= minimo


_JUNTOS = re.compile(r"\s*(?:\+|&|/|,|;|\bfeat\b\.?|\bft\b\.?|\bfeaturing\b|\bwith\b|\bvs\b\.?|\bx\b)\s*", re.I)


def mesmo_artista(a: str, b: str) -> bool:
    na, nb = normalizar(a), normalizar(b)
    if not na or not nb:
        return False
    # Nomes curtos precisam ser quase iguais: "Green Day" não é "Green Gay"
    if _parecido(na, nb, 0.85 if min(len(na), len(nb)) >= 10 else 0.93, cortado=False):
        return True
    # Parcerias: "BRUNO MARS + ANDERSON PAAK" tem "Bruno Mars", mas "The White Stripes"
    # não tem "White" e "The Garbage And The Flowers" não é "Garbage"
    (curto, _), (longo, longo_cru) = sorted(((na, a), (nb, b)), key=lambda t: len(t[0]))
    partes = [normalizar(p) for p in _JUNTOS.split(longo_cru)]
    if len(partes) > 1 and any(p == curto for p in partes):
        return True
    # "Elvis Costello And The Attractions" é Elvis Costello (só com nome de duas palavras ou mais)
    return " " in curto and longo.startswith(curto + " and ")


def mesmo_cd(artista: str, album: str, anuncio: Anuncio) -> bool:
    album_n = normalizar(album)
    album_b = normalizar(anuncio.info.album)
    # "S/T" e o álbum com o nome da banda são o mesmo disco
    if artista.strip():
        album_n = album_n or normalizar(artista)
        album_b = album_b or normalizar(anuncio.info.artista)
    if not album_n:
        return False
    if artista.strip():
        return mesmo_artista(artista, anuncio.info.artista) and _parecido(album_n, album_b, 0.85)
    # Sem artista (vieram assim da planilha antiga): só um título bem igual
    return len(album_n) >= 4 and _parecido(album_n, album_b, 0.93)


def marcar_ja_tem(desejos: List[Desejo], colecao: List[Tuple[str, str]]) -> None:
    """Desejos que você já comprou (estão no colecao.csv) não viram oferta."""
    for d in desejos:
        d.ja_tem = bool(d.artista.strip()) and any(
            mesmo_artista(art, d.artista) and _parecido(normalizar(alb), normalizar(d.album), 0.85)
            for art, alb in colecao)


def casar_wishlist(desejos: List[Desejo], anuncios: Iterable[Anuncio]) -> None:
    disponiveis = [a for a in anuncios if a.disponivel]
    for d in desejos:
        if d.ja_tem:
            d.achados = []
            continue
        d.achados = [a for a in disponiveis if mesmo_cd(d.artista, d.album, a)
                     and (d.estado == "qualquer" or classe_estado(a.info.estado) == d.estado
                          or d.estado not in ("usado", "novo"))]


def na_colecao(colecao: List[Tuple[str, str]], anuncio: Anuncio) -> bool:
    return any(mesmo_cd(art, alb, anuncio) for art, alb in colecao)


def filtro_de_artistas(nomes: List[str]):
    """Diz se um artista está na lista, com memória (os mesmos nomes se repetem muito)."""
    exatos = {normalizar(n) for n in nomes}
    memoria: Dict[str, bool] = {}

    def curte(artista: str) -> bool:
        k = normalizar(artista)
        if k not in memoria:
            memoria[k] = bool(k) and (k in exatos or any(mesmo_artista(n, artista) for n in nomes))
        return memoria[k]
    return curte


def casar_albuns(albuns: List[Tuple[str, str, int]], anuncios: Iterable[Anuncio],
                 colecao: List[Tuple[str, str]], fora: set) -> List[Tuple[str, str, int, List[Anuncio]]]:
    """Para cada álbum que você ouve, os anúncios à venda dele que você ainda não tem."""
    por_inicio: Dict[str, List[Anuncio]] = {}
    for a in anuncios:
        if a.disponivel and (a.loja, a.id) not in fora:
            por_inicio.setdefault(normalizar(a.info.artista)[:3], []).append(a)
    saida = []
    for artista, album, pontos in albuns:
        if any(mesmo_artista(art, artista) and _parecido(normalizar(alb), normalizar(album), 0.85)
               for art, alb in colecao):
            continue
        candidatos = por_inicio.get(normalizar(artista)[:3], [])
        achados = [a for a in candidatos if mesmo_cd(artista, album, a)]
        if achados:
            saida.append((artista, album, pontos, achados))
    return saida


def artistas_que_voce_curte(desejos: List[Desejo], colecao: List[Tuple[str, str]]) -> List[str]:
    nomes = [d.artista for d in desejos if d.artista] + [art for art, _ in colecao if art]
    return sorted({n for n in nomes if normalizar(n)})
