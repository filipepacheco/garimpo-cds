"""Busca as listas de CDs das duas lojas e lê os anúncios de cada página.

Cada loja tem uma função `listar(buscar)` que recebe uma função `buscar(url) -> html`.
Assim os testes passam páginas salvas, e a rodada de verdade passa a internet.
"""
from __future__ import annotations

import html as html_lib
import json
import re
import sys
import threading
import time
import urllib.robotparser
from dataclasses import dataclass
from typing import Callable, Dict, Iterator, List, Optional
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Comment

from .titulo import Titulo, ler_titulo_locomotiva, ler_titulo_sebo

AGENTE = "garimpo-cds/0.1 (uso pessoal, compara precos de CDs uma vez por semana)"


@dataclass
class Anuncio:
    loja: str              # "locomotiva" ou "sebo_mosaico"
    lista: str             # "usados", "novos" ou "cds"
    id: str                # id do produto na loja
    titulo: str
    url: str
    preco: float
    preco_antigo: Optional[float]
    disponivel: bool
    info: Titulo
    lido_em: Optional[str] = None   # preenchido quando vem de uma rodada anterior


# --------------------------------------------------------------- leitura de preço

_PRECO = re.compile(r"R\$\s*([\d.]+,\d{2})")


def ler_precos(texto: str) -> List[float]:
    """Preços de um cartão de produto, sem parcelas ("12 x de R$ 9,00") e sem Pix."""
    precos = []
    for m in _PRECO.finditer(texto):
        antes = texto[max(0, m.start() - 12): m.start()].lower()
        depois = texto[m.end(): m.end() + 16].lower()
        if re.search(r"x\s*de\s*$", antes) or re.search(r"\d+\s*x\s*$", antes):
            continue
        if re.match(r"\s*(com|no|via|à vista no|a vista no)\s+pix", depois):
            continue
        if re.search(r"(acima de|a partir de)\s*$", antes):
            continue
        valor = float(m.group(1).replace(".", "").replace(",", "."))
        precos.append(valor)
    return precos


def _limpar_url(url: str) -> str:
    partes = urlsplit(url)
    return urlunsplit((partes.scheme, partes.netloc, partes.path, "", ""))


_ESGOTADO_ATRIBUTO = re.compile(r"esgotad|sold[\s_-]?out|indispon|sem[\s_-]?estoque|out[\s_-]of[\s_-]stock", re.I)
# Selos da Locomotiva que não querem dizer esgotado
_SELOS_COMUNS = re.compile(r"new-product|sale|frete|zoom", re.I)


def _marca_de_esgotado(bloco) -> bool:
    """A Locomotiva marca o esgotado com um selo em imagem sobre a capa, sem texto.

    O tema deixa um comentário "Marcação do produto esgotado" em todo cartão; o selo,
    quando existe, vem logo depois dele, antes do próximo comentário.
    """
    for comentario in bloco.find_all(string=lambda t: isinstance(t, Comment)):
        if "esgotado" not in comentario.lower():
            continue
        for irmao in comentario.next_siblings:
            if isinstance(irmao, Comment):
                break
            if getattr(irmao, "name", None):
                return True
    for tag in bloco.find_all(True):
        classes = " ".join(tag.get("class") or [])
        if "thumb-stamp" in classes and not _SELOS_COMUNS.search(classes):
            return True
        for atributo in ("src", "class", "data-src"):
            valor = tag.get(atributo)
            if isinstance(valor, list):
                valor = " ".join(valor)
            if valor and _ESGOTADO_ATRIBUTO.search(valor):
                return True
    return False


def ler_cartoes(html, base: str, padrao_id: re.Pattern) -> List[dict]:
    """Acha cada produto da página pelo link dele e lê título, preço e estoque.

    Não depende das classes do tema da loja: sobe a partir do link do produto até
    o bloco que tem o preço e nenhum outro produto.
    """
    sopa = BeautifulSoup(html, "html.parser")
    grupos: Dict[str, list] = {}
    ordem: List[str] = []
    for a in sopa.find_all("a", href=True):
        m = padrao_id.search(a["href"])
        if not m:
            continue
        pid = m.group(1)
        if pid not in grupos:
            grupos[pid] = []
            ordem.append(pid)
        grupos[pid].append(a)

    def ids_em(no) -> set:
        achados = set()
        for a in no.find_all("a", href=True):
            m = padrao_id.search(a["href"])
            if m:
                achados.add(m.group(1))
        return achados

    cartoes = []
    for pid in ordem:
        links = grupos[pid]
        no = links[0]
        bloco = None
        while no.parent is not None and no.parent.name not in ("body", "[document]"):
            no = no.parent
            if ids_em(no) - {pid}:
                break
            if _PRECO.search(no.get_text(" ")):
                bloco = no
        if bloco is None:
            continue

        candidatos = []
        for a in links:
            candidatos.append(a.get_text(" ", strip=True))
            candidatos.append(a.get("title", ""))
            for tag in a.find_all(True):
                candidatos.append(tag.get("title", "") or tag.get("alt", ""))
        for h in bloco.find_all(re.compile(r"^h[1-6]$")):
            candidatos.append(h.get_text(" ", strip=True))
        # O link do título às vezes também tem o preço e as parcelas: corta ali
        limpos = [re.split(r"R\$", c)[0].strip(" -|") for c in candidatos if c]
        titulo = max((c for c in limpos if c), key=len, default="")

        texto = re.sub(r"\s+", " ", bloco.get_text(" "))
        precos = ler_precos(texto)
        if not precos or not titulo:
            continue
        atual = min(precos)
        antigo = max(precos) if max(precos) > atual else None
        esgotado = re.search(r"\b(esgotado|sem estoque|indispon[ií]vel)\b", texto, re.I) \
            or _marca_de_esgotado(bloco)
        cartoes.append({
            "id": pid,
            # Algumas lojas escapam o título duas vezes ("Blackmore&#39;s")
            "titulo": re.sub(r"\s+", " ", html_lib.unescape(titulo)),
            "url": _limpar_url(urljoin(base, links[0]["href"])),
            "preco": atual,
            "preco_antigo": antigo,
            "disponivel": not esgotado,
        })
    return cartoes


# -------------------------------------------------------------------- progresso

_TRAVA_DA_TELA = threading.Lock()
_LINHAS: Dict[str, str] = {}


def progresso(texto: str, fim: bool = False, chave: Optional[str] = None) -> None:
    """Mostra onde a leitura está. No Terminal reescreve a mesma linha; no log, uma linha a cada 10 páginas.
    Com chave, cada loja tem seu pedaço da linha (as duas lojas são lidas ao mesmo tempo)."""
    with _TRAVA_DA_TELA:
        if chave and not fim:
            _LINHAS[chave] = texto
            linha = " | ".join(_LINHAS.values())
        else:
            _LINHAS.pop(chave, None) if chave else None
            linha = texto
        if sys.stdout.isatty():
            sys.stdout.write("\r\033[K" + linha + ("\n" if fim else ""))
            sys.stdout.flush()
        elif fim or re.search(r"página \d*0,", texto):
            print(texto, flush=True)


# ------------------------------------------------------------------------ lojas

LOCOMOTIVA_BASE = "https://www.locomotivadiscos.com.br/"
LOCOMOTIVA_LISTAS = {
    "usados": "cds-usados-ct-434a0",
    "novos": "cds-novos-ct-3afa5",
}
_ID_LOCOMOTIVA = re.compile(r"(?:^|/)pd-([0-9a-f]+)-[^/?#]*\.html", re.I)


_SALTO_DOS_ESGOTADOS = 0x1000


def _numero_do_produto(id_: str) -> Optional[int]:
    try:
        return int(id_, 16)
    except ValueError:
        return None


def listar_locomotiva(buscar: Callable[[str], str], max_paginas: int = 400,
                      listas: Optional[List[str]] = None,
                      chave: str = "Locomotiva",
                      parar_nos_esgotados: bool = False,
                      avisar_no_limite: bool = True) -> Iterator[Anuncio]:
    for lista in listas or list(LOCOMOTIVA_LISTAS):
        caminho = LOCOMOTIVA_LISTAS[lista]
        vistos = set()
        # A loja lista primeiro os CDs em estoque, do mais novo para o mais antigo, e
        # depois os esgotados, de novo do mais novo para o mais antigo. O número do
        # produto vai caindo; quando ele dá um salto para cima, começaram os esgotados.
        anterior: Optional[int] = None
        esgotados = False
        for pagina in range(1, max_paginas + 1):
            url = f"{LOCOMOTIVA_BASE}{caminho}?pageNum={pagina}&sortBy="
            cartoes = ler_cartoes(buscar(url), LOCOMOTIVA_BASE, _ID_LOCOMOTIVA)
            novos = [c for c in cartoes if c["id"] not in vistos]
            if not novos:
                break
            progresso(f"Locomotiva, {lista}: página {pagina}, {len(vistos) + len(novos)} CDs até agora",
                      chave=chave)
            for c in novos:
                vistos.add(c["id"])
                numero = _numero_do_produto(c["id"])
                if (not esgotados and anterior is not None and numero is not None
                        and numero > anterior + _SALTO_DOS_ESGOTADOS):
                    esgotados = True
                    progresso(f"  Locomotiva, {lista}: esgotados a partir da página {pagina}"
                              + (" (ficam para a leitura do mês)" if parar_nos_esgotados else ""),
                              fim=True, chave=chave)
                    if parar_nos_esgotados:
                        break
                if numero is not None:
                    anterior = numero
                info = ler_titulo_locomotiva(c["titulo"])
                if info.estado == "?":
                    info.estado = "usado" if lista == "usados" else "novo"
                yield Anuncio("locomotiva", lista, c["id"], c["titulo"], c["url"],
                              c["preco"], c["preco_antigo"], c["disponivel"] and not esgotados, info)
            if esgotados and parar_nos_esgotados:
                break
        else:
            if avisar_no_limite:
                _avisar_limite(f"Locomotiva, {lista}", max_paginas, chave)


def _avisar_limite(nome: str, max_paginas: int, chave: str) -> None:
    # A última página permitida veio cheia; sem ler a próxima não dá para saber se acabou
    progresso(f"  {nome}: cheguei no limite de {max_paginas} páginas "
              "(max_paginas_por_lista no config.json); pode ter ficado CD de fora",
              fim=True, chave=chave)


SEBO_BASE = "https://www.sebomosaico.com.br/"
_ID_SEBO = re.compile(r"/produtos/([a-z0-9-]+)/?", re.I)


def sebo_url(pagina: int, por_pagina: int = 100, ordem: str = "created-descending") -> str:
    """Lista de CDs do Sebo. Com por_pagina=100 usa o pedido que a própria loja faz
    ao rolar a página (traz 100 CDs de uma vez, em vez de 20)."""
    caminho = "cds/" if pagina == 1 else f"cds/page/{pagina}/"
    if por_pagina == 20:
        return f"{SEBO_BASE}{caminho}?sort_by={ordem}"
    return f"{SEBO_BASE}{caminho}?results_only=true&limit={por_pagina}&sort_by={ordem}"


# A loja (Nuvemshop) só deixa ver os primeiros 10 mil produtos de uma lista.
# Passando disso, o scraper lê de novo do mais antigo para o mais novo até encontrar
# os que já leu: assim cobre até 20 mil CDs.
SEBO_LIMITE_DA_LISTA = 10000


def _html_da_resposta(corpo):
    """O pedido de 100 por vez responde um JSON com o HTML dentro, no campo "html".
    Devolve texto já decodificado como UTF-8 sempre que der, para o BeautifulSoup
    não ter que adivinhar a codificação (e trocar acentos por \ufffd)."""
    if isinstance(corpo, bytes):
        try:
            corpo = corpo.decode("utf-8")
        except UnicodeDecodeError:
            return corpo          # bytes de outra codificação: o BeautifulSoup lê o charset
    inicio = corpo.lstrip()[:1]
    if inicio == "{":
        try:
            dados = json.loads(corpo)
            if isinstance(dados, dict) and isinstance(dados.get("html"), str):
                return dados["html"]
        except ValueError:
            pass
    return corpo


def listar_sebo(buscar: Callable[[str], str], max_paginas: int = 400,
                avisar_no_limite: bool = True) -> Iterator[Anuncio]:
    vistos = set()
    por_pagina = 100
    for ordem in ("created-descending", "created-ascending"):
        if ordem == "created-ascending" and len(vistos) < SEBO_LIMITE_DA_LISTA - por_pagina:
            break   # a lista acabou antes do limite da loja: já leu tudo
        nome = "Sebo Mosaico" if ordem == "created-descending" else "Sebo Mosaico, do mais antigo"
        for pagina in range(1, max_paginas + 1):
            try:
                cartoes = ler_cartoes(_html_da_resposta(buscar(sebo_url(pagina, por_pagina, ordem))),
                                      SEBO_BASE, _ID_SEBO)
            except PermissionError:
                if pagina != 1 or por_pagina == 20 or ordem != "created-descending":
                    raise
                cartoes = []
            if pagina == 1 and not cartoes and por_pagina == 100 and ordem == "created-descending":
                # Se a loja não aceitar o pedido de 100, volta para as páginas normais de 20
                por_pagina = 20
                cartoes = ler_cartoes(_html_da_resposta(buscar(sebo_url(1, 20, ordem))),
                                      SEBO_BASE, _ID_SEBO)
            novos = [c for c in cartoes if c["id"] not in vistos]
            if not novos:
                break   # fim da lista, ou (do mais antigo) chegou nos que já tinha lido
            progresso(f"{nome}: página {pagina}, {len(vistos) + len(novos)} CDs até agora",
                      chave="Sebo Mosaico")
            for c in novos:
                vistos.add(c["id"])
                info = ler_titulo_sebo(c["titulo"], c["url"])
                yield Anuncio("sebo_mosaico", "cds", c["id"], c["titulo"], c["url"],
                              c["preco"], c["preco_antigo"], c["disponivel"], info)
        else:
            if avisar_no_limite:
                _avisar_limite(nome, max_paginas, "Sebo Mosaico")
    if len(vistos) >= 2 * SEBO_LIMITE_DA_LISTA - por_pagina:
        progresso("  Sebo Mosaico: a loja tem mais de 20 mil CDs; alguns do meio ficaram de fora",
                  fim=True, chave="Sebo Mosaico")


_ESGOTADO_NA_PAGINA = re.compile(r"produto\s+esgotado|sem\s+estoque|indispon[ií]vel", re.I)


def esgotado_na_pagina(buscar: Callable[[str], bytes], url: str) -> bool:
    """Abre a página do produto e procura o aviso de esgotado.

    A Locomotiva escreve "Produto esgotado. Clique aqui para ser avisado..." na
    página do CD, mesmo quando a lista não mostra nada em texto.
    """
    corpo = buscar(url)
    if isinstance(corpo, bytes):
        corpo = corpo.decode("utf-8", "replace")
    texto = BeautifulSoup(corpo, "html.parser").get_text(" ")
    return bool(_ESGOTADO_NA_PAGINA.search(texto))


# --------------------------------------------------------------------- internet

class Navegador:
    """Busca páginas com calma e respeitando o robots.txt de cada loja.

    Pode ser usado por várias threads: cada loja tem sua sessão e sua vez, então
    as duas lojas são lidas ao mesmo tempo, mas cada uma recebe no máximo uma
    página a cada `intervalo` segundos."""

    def __init__(self, intervalo: float = 2.0, sessao=None):
        import requests  # só precisa na rodada de verdade

        self._requests = requests
        self.intervalo = intervalo
        self._sessao_fixa = sessao
        self._sessoes: Dict[str, object] = {}
        self._travas: Dict[str, threading.Lock] = {}
        self._trava_geral = threading.Lock()
        self._robots: Dict[str, urllib.robotparser.RobotFileParser] = {}
        self._ultima: Dict[str, float] = {}

    def _da_loja(self, raiz: str):
        with self._trava_geral:
            if raiz not in self._travas:
                self._travas[raiz] = threading.Lock()
                sessao = self._sessao_fixa or self._requests.Session()
                sessao.headers["User-Agent"] = AGENTE
                self._sessoes[raiz] = sessao
            return self._travas[raiz], self._sessoes[raiz]

    def _permitido(self, raiz: str, sessao, url: str) -> bool:
        if raiz not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                resp = sessao.get(raiz + "/robots.txt", timeout=30)
                rp.parse(resp.text.splitlines() if resp.ok else [])
            except Exception:
                rp.parse([])
            self._robots[raiz] = rp
        return self._robots[raiz].can_fetch(AGENTE, url)

    def __call__(self, url: str) -> bytes:
        return self._pedir(url, "")

    def canal(self, nome: str) -> Callable[[str], bytes]:
        """Outra fila na mesma loja: com dois canais, a loja recebe até duas páginas
        por vez, cada canal no seu ritmo (usados e novos da Locomotiva juntos)."""
        return lambda url: self._pedir(url, nome)

    def _pedir(self, url: str, canal: str) -> bytes:
        partes = urlsplit(url)
        raiz = f"{partes.scheme}://{partes.netloc}"
        with self._trava_geral:
            rp_pronto = raiz in self._robots
        if not rp_pronto:
            trava_raiz, sessao_raiz = self._da_loja(raiz)
            with trava_raiz:
                self._permitido(raiz, sessao_raiz, url)
        trava, sessao = self._da_loja(raiz + "#" + canal if canal else raiz)
        with trava:   # uma página por vez em cada canal de cada loja
            return self._buscar(raiz, raiz + "#" + canal if canal else raiz, sessao, url)

    def _buscar(self, raiz: str, fila: str, sessao, url: str) -> bytes:
        if not self._permitido(raiz, sessao, url):
            raise PermissionError(f"O robots.txt da loja não libera {url}")
        espera = self.intervalo - (time.monotonic() - self._ultima.get(fila, 0.0))
        if espera > 0:
            time.sleep(espera)
        ultimo_erro = None
        for tentativa in range(3):
            try:
                resp = sessao.get(url, timeout=45)
                self._ultima[fila] = time.monotonic()
                if resp.status_code == 404:
                    return b""
                resp.raise_for_status()
                # Bytes: o BeautifulSoup lê o charset da própria página
                return resp.content
            except Exception as erro:  # rede instável: espera e tenta de novo
                ultimo_erro = erro
                if tentativa < 2:
                    print(f"\n  A página não abriu ({type(erro).__name__}). Tento de novo em "
                          f"{5 * (tentativa + 1)} s: {url}", flush=True)
                    time.sleep(5 * (tentativa + 1))
        raise RuntimeError(f"Não consegui abrir {url}: {ultimo_erro}")
