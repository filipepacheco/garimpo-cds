"""Guarda cada anúncio e o preço dele em cada rodada (SQLite, em dados/)."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

from .lojas import Anuncio
from .titulo import ler_titulo_locomotiva, ler_titulo_sebo, normalizar

ESQUEMA = """
CREATE TABLE IF NOT EXISTS rodadas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inicio TEXT NOT NULL,
    fim TEXT,
    lojas TEXT,
    total INTEGER
);
CREATE TABLE IF NOT EXISTS anuncios (
    loja TEXT NOT NULL,
    id TEXT NOT NULL,
    lista TEXT,
    titulo TEXT,
    url TEXT,
    artista TEXT,
    album TEXT,
    chave TEXT,
    estado TEXT,
    importado INTEGER,
    duplo INTEGER,
    digipack INTEGER,
    slipcase INTEGER,
    box INTEGER,
    primeira_vez TEXT,
    ultima_vez TEXT,
    PRIMARY KEY (loja, id)
);
CREATE TABLE IF NOT EXISTS precos (
    loja TEXT NOT NULL,
    id TEXT NOT NULL,
    rodada INTEGER NOT NULL,
    data TEXT NOT NULL,
    preco REAL NOT NULL,
    preco_antigo REAL,
    disponivel INTEGER,
    PRIMARY KEY (loja, id, rodada)
);
CREATE INDEX IF NOT EXISTS idx_anuncios_chave ON anuncios(chave);
CREATE INDEX IF NOT EXISTS idx_precos_rodada ON precos(rodada);
"""


def chave(artista: str, album: str) -> str:
    art = normalizar(artista)
    # "S/T" vira o nome da banda, para casar com o mesmo disco escrito por extenso
    return f"{art}|{normalizar(album) or art}"


class Historico:
    def __init__(self, caminho: str):
        self.db = sqlite3.connect(caminho)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ESQUEMA)

    def fechar(self) -> None:
        self.db.close()

    # ------------------------------------------------------------- gravação
    def abrir_rodada(self, lojas: Iterable[str], agora: Optional[str] = None) -> int:
        agora = agora or datetime.now().isoformat(timespec="seconds")
        cur = self.db.execute("INSERT INTO rodadas(inicio, lojas) VALUES (?, ?)",
                              (agora, ",".join(lojas)))
        self.db.commit()
        return cur.lastrowid

    def fechar_rodada(self, rodada: int, total: int, agora: Optional[str] = None) -> None:
        agora = agora or datetime.now().isoformat(timespec="seconds")
        self.db.execute("UPDATE rodadas SET fim = ?, total = ? WHERE id = ?",
                        (agora, total, rodada))
        self.db.commit()

    def marcar_esgotado(self, rodada: int, loja: str, id_: str) -> None:
        self.db.execute("UPDATE precos SET disponivel = 0 WHERE rodada = ? AND loja = ? AND id = ?",
                        (rodada, loja, id_))
        self.db.commit()

    def gravar(self, rodada: int, anuncio: Anuncio, data: str) -> None:
        i = anuncio.info
        self.db.execute(
            """INSERT INTO anuncios(loja, id, lista, titulo, url, artista, album, chave,
                   estado, importado, duplo, digipack, slipcase, box, primeira_vez, ultima_vez)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(loja, id) DO UPDATE SET
                   lista=excluded.lista, titulo=excluded.titulo, url=excluded.url,
                   artista=excluded.artista, album=excluded.album, chave=excluded.chave,
                   estado=excluded.estado, importado=excluded.importado,
                   duplo=excluded.duplo, digipack=excluded.digipack,
                   slipcase=excluded.slipcase, box=excluded.box,
                   ultima_vez=excluded.ultima_vez""",
            (anuncio.loja, anuncio.id, anuncio.lista, anuncio.titulo, anuncio.url,
             i.artista, i.album, chave(i.artista, i.album), i.estado,
             None if i.importado is None else int(i.importado), int(i.duplo),
             int(i.digipack), int(i.slipcase), int(i.box), data, data),
        )
        self.db.execute(
            """INSERT OR REPLACE INTO precos(loja, id, rodada, data, preco, preco_antigo, disponivel)
               VALUES (?,?,?,?,?,?,?)""",
            (anuncio.loja, anuncio.id, rodada, data, anuncio.preco, anuncio.preco_antigo,
             int(anuncio.disponivel)),
        )

    def salvar(self) -> None:
        self.db.commit()

    # --------------------------------------------------------------- leitura
    def rodada_anterior(self, rodada: int) -> Optional[int]:
        """A última rodada completa antes desta."""
        linha = self.db.execute(
            "SELECT max(id) FROM rodadas WHERE id < ? AND fim IS NOT NULL", (rodada,)
        ).fetchone()
        return linha[0] if linha and linha[0] else None

    def precos_anteriores(self, rodada: int,
                          lojas: Iterable[str]) -> Dict[Tuple[str, str], sqlite3.Row]:
        """Os preços de cada loja na última rodada completa que leu essa loja.

        Uma rodada só do Sebo não apaga a Locomotiva da comparação da próxima."""
        precos: Dict[Tuple[str, str], sqlite3.Row] = {}
        for loja in lojas:
            linha = self.db.execute(
                """SELECT max(id) FROM rodadas WHERE id < ? AND fim IS NOT NULL
                   AND ',' || lojas || ',' LIKE ?""", (rodada, f"%,{loja},%")
            ).fetchone()
            if linha and linha[0]:
                precos.update({k: r for k, r in self.precos_da_rodada(linha[0]).items()
                               if k[0] == loja})
        return precos

    def ultima_rodada_da_loja(self, rodada: int, loja: str) -> Optional[int]:
        linha = self.db.execute(
            """SELECT max(id) FROM rodadas WHERE id < ? AND fim IS NOT NULL
               AND ',' || lojas || ',' LIKE ?""", (rodada, f"%,{loja},%")
        ).fetchone()
        return linha[0] if linha and linha[0] else None

    def nao_lidos(self, rodada: int, loja: str, desde: Optional[int],
                  vistos: Iterable[Tuple[str, str]], leu_a_loja: bool) -> List[Anuncio]:
        """Anúncios da loja que esta rodada não leu, com o último preço guardado.

        Entram na planilha para ela sair completa. Se a loja foi lida nesta rodada
        (sem os esgotados do fim da lista), o que não apareceu está esgotado."""
        ultima = self.ultima_rodada_da_loja(rodada, loja)
        if ultima is None:
            return []
        desde = min(desde or ultima, ultima)
        vistos = set(vistos)
        linhas = self.db.execute(
            """SELECT p.*, a.lista, a.titulo, a.url, r.inicio
               FROM precos p JOIN anuncios a USING (loja, id) JOIN rodadas r ON r.id = p.rodada
               WHERE p.loja = ? AND p.rodada >= ? AND p.rodada < ?
                 AND p.rodada = (SELECT max(rodada) FROM precos q
                                 WHERE q.loja = p.loja AND q.id = p.id AND q.rodada < ?)""",
            (loja, desde, rodada, rodada),
        ).fetchall()
        anuncios = []
        for r in linhas:
            if (r["loja"], r["id"]) in vistos:
                continue
            info = (ler_titulo_locomotiva(r["titulo"]) if loja == "locomotiva"
                    else ler_titulo_sebo(r["titulo"], r["url"]))
            disponivel = bool(r["disponivel"]) and not leu_a_loja and r["rodada"] == ultima
            anuncios.append(Anuncio(r["loja"], r["lista"], r["id"], r["titulo"], r["url"],
                                    r["preco"], r["preco_antigo"], disponivel, info,
                                    lido_em=r["data"]))
        return anuncios

    def precos_da_rodada(self, rodada: Optional[int]) -> Dict[Tuple[str, str], sqlite3.Row]:
        if rodada is None:
            return {}
        linhas = self.db.execute(
            """SELECT p.*, a.titulo, a.url, a.artista, a.album, a.chave, a.estado
               FROM precos p JOIN anuncios a USING (loja, id) WHERE p.rodada = ?""",
            (rodada,),
        ).fetchall()
        return {(r["loja"], r["id"]): r for r in linhas}

    def historico_do_anuncio(self, loja: str, pid: str) -> List[sqlite3.Row]:
        return self.db.execute(
            "SELECT data, preco FROM precos WHERE loja = ? AND id = ? ORDER BY rodada",
            (loja, pid),
        ).fetchall()

    def resumo_por_anuncio(self) -> Dict[Tuple[str, str], dict]:
        """Menor preço, mediana e primeiro dia visto de cada anúncio."""
        resumo: Dict[Tuple[str, str], dict] = {}
        # Um preço por dia: rodar duas vezes no mesmo dia não conta em dobro
        linhas = self.db.execute(
            """SELECT loja, id, preco, data FROM precos p
               WHERE rodada = (SELECT max(rodada) FROM precos q
                               WHERE q.loja = p.loja AND q.id = p.id AND q.data = p.data)
               ORDER BY loja, id, rodada"""
        ).fetchall()
        for r in linhas:
            k = (r["loja"], r["id"])
            item = resumo.setdefault(k, {"precos": [], "primeira": r["data"]})
            item["precos"].append(r["preco"])
        for item in resumo.values():
            ps = sorted(item["precos"])
            item["menor"] = ps[0]
            item["mediana"] = _mediana(ps)
            item["anterior"] = item["precos"][-2] if len(item["precos"]) > 1 else None
        return resumo

    def anuncios_antigos_por_chave(self, rodada: int) -> Dict[str, List[sqlite3.Row]]:
        """Anúncios que já sumiram das lojas, com a mediana do que custavam.

        Servem de referência: um CD que já passou pelas lojas a R$ 40 diz algo
        sobre um anúncio novo dele a R$ 90.
        """
        linhas = self.db.execute(
            """SELECT a.loja, a.id, a.chave, a.estado, a.importado, a.duplo,
                      group_concat(p.preco) AS precos
               FROM anuncios a JOIN precos p USING (loja, id)
               WHERE p.rodada = (SELECT max(rodada) FROM precos d
                                 WHERE d.loja = p.loja AND d.id = p.id AND d.data = p.data)
                 AND NOT EXISTS (SELECT 1 FROM precos q
                                 WHERE q.loja = a.loja AND q.id = a.id AND q.rodada = ?)
               GROUP BY a.loja, a.id""",
            (rodada,),
        ).fetchall()
        por_chave: Dict[str, List[sqlite3.Row]] = {}
        for r in linhas:
            por_chave.setdefault(r["chave"], []).append(r)
        return por_chave


def _mediana(valores: List[float]) -> float:
    ps = sorted(valores)
    n = len(ps)
    if n == 0:
        return 0.0
    meio = n // 2
    return ps[meio] if n % 2 else (ps[meio - 1] + ps[meio]) / 2
