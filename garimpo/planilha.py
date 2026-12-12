"""Monta a planilha de cada rodada (saidas/cds-AAAA-MM-DD.xlsx)."""
from __future__ import annotations

import os

from typing import Dict, List, Optional, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .avaliacao import (NOMES_LOJAS, Avaliacao, Desejo, classe_estado, filtro_de_artistas,
                        mesmo_artista,
                        na_colecao)
from .lojas import Anuncio
from .titulo import normalizar

REAIS = '"R$" #,##0.00'
ORDEM_ROTULO = {"Barato": 0, "Barato para a loja": 1, "Na média": 2,
                "Na média da loja": 3, "Caro para a loja": 4, "Caro": 5}
CORES = {
    "Barato": "C6EFCE", "Barato para a loja": "E2F5E6",
    "Na média": "FFF2CC", "Na média da loja": "FFF9E6",
    "Caro para a loja": "FDE2E4", "Caro": "FFC7CE",
    "Esgotado": "D9D9D9",
}
NEGRITO = Font(bold=True)
TITULO = Font(bold=True, size=14)
LINK = Font(color="0563C1", underline="single")


def _sim(valor) -> str:
    if valor is None:
        return "?"
    return "Sim" if valor else "Não"


def _estado(a: Anuncio) -> str:
    if a.info.estado == "?":
        return "Usado?" if a.loja == "sebo_mosaico" else "?"
    return a.info.estado.capitalize()


class _Aba:
    def __init__(self, ws, colunas: List[Tuple[str, int, Optional[str]]], linha_inicial=1):
        self.ws = ws
        self.colunas = colunas
        self.linha = linha_inicial
        for i, (nome, largura, _) in enumerate(colunas, start=1):
            c = ws.cell(row=self.linha, column=i, value=nome)
            c.font = NEGRITO
            c.alignment = Alignment(wrap_text=True, vertical="top")
            ws.column_dimensions[get_column_letter(i)].width = largura
        self.cabecalho = self.linha
        self.linha += 1

    def escrever(self, valores: list, rotulo: Optional[str] = None, link: Optional[str] = None):
        for i, valor in enumerate(valores, start=1):
            c = self.ws.cell(row=self.linha, column=i, value=valor)
            formato = self.colunas[i - 1][2]
            if formato == "reais" and isinstance(valor, (int, float)):
                c.number_format = REAIS
            elif formato == "pct" and isinstance(valor, (int, float)):
                c.number_format = "0%"
            elif formato == "avaliacao" and rotulo in CORES:
                c.fill = PatternFill("solid", fgColor=CORES[rotulo])
            elif formato == "link" and link:
                c.hyperlink = link
                c.font = LINK
        self.linha += 1

    def fechar(self):
        ultima = get_column_letter(len(self.colunas))
        if self.linha > self.cabecalho + 1:
            self.ws.auto_filter.ref = f"A{self.cabecalho}:{ultima}{self.linha - 1}"
        self.ws.freeze_panes = f"A{self.cabecalho + 1}"


def _ordem(a: Anuncio, av: Avaliacao, frete: float) -> tuple:
    return (ORDEM_ROTULO.get(av.rotulo, 9), -av.desconto, a.preco + frete)


def montar(caminho: str, data: str, anuncios: List[Anuncio],
           avaliacoes: Dict[Tuple[str, str], Avaliacao], desejos: List[Desejo],
           colecao: List[Tuple[str, str]], curtidos: List[str], mudancas: List[dict],
           config: dict, discogs: Optional[Dict[int, Tuple[Optional[float], Optional[str]]]] = None,
           ouvidos: Optional[Dict[str, int]] = None,
           albuns: Optional[List[Tuple[str, str, int, List[Anuncio]]]] = None,
           tocadas: Optional[Dict[str, int]] = None) -> None:
    fretes = config.get("frete_estimado", {})
    orcamento = float(config.get("orcamento_mensal") or 0)
    max_achados = int(config.get("max_achados", 50))
    discogs = discogs or {}
    data_br = "/".join(reversed(data.split("-")))

    wb = Workbook()

    # ------------------------------------------------------------ Compra do mês
    ws = wb.active
    ws.title = "Compra do mês"
    ws["A1"] = f"Compra do mês: rodada de {data_br}"
    ws["A1"].font = TITULO
    linha_nota = "Ordem: primeiro o que está barato, depois quanto está abaixo da referência."
    if orcamento:
        linha_nota += f" Orçamento do mês: R$ {orcamento:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    ws["A2"] = linha_nota
    trazidos = sorted({(a.loja, a.lido_em) for a in anuncios if a.lido_em})
    if trazidos:
        por_loja: Dict[str, List[str]] = {}
        for loja, quando in trazidos:
            por_loja.setdefault(loja, []).append(quando)
        partes = []
        for loja, datas in por_loja.items():
            de = "/".join(reversed(datas[0].split("-")))
            ate = "/".join(reversed(datas[-1].split("-")))
            partes.append(f"{NOMES_LOJAS.get(loja, loja)} de {de}" + (f" a {ate}" if ate != de else ""))
        ws["A3"] = ("Esta rodada não leu tudo. Os outros CDs entram com o último preço guardado: "
                    + "; ".join(partes) + " (coluna Preço lido em, nas abas das lojas).")
    ws["A4"] = "Da sua wishlist"
    ws["A4"].font = NEGRITO

    colunas_desejo = [
        ("Artista", 24, None), ("Álbum", 32, None), ("Loja", 14, None), ("Estado", 9, None),
        ("Importado", 10, None), ("Preço", 11, "reais"), ("Frete estimado", 11, "reais"),
        ("Total", 11, "reais"), ("Avaliação", 18, "avaliacao"), ("Abaixo da referência", 11, "pct"),
        ("Por quê", 48, None), ("Outras ofertas", 9, None), ("Preço na planilha antiga", 12, "reais"),
        ("Discogs, menor preço", 12, "reais"), ("Cabe no orçamento", 11, None), ("Link", 12, "link"),
    ]
    aba = _Aba(ws, colunas_desejo, linha_inicial=5)
    ofertas = []
    ja_na_lista = set()     # o mesmo anúncio pode casar com duas linhas da wishlist
    for i, d in enumerate(desejos):
        livres = [a for a in d.achados if (a.loja, a.id) not in ja_na_lista]
        if not livres:
            continue
        melhores = sorted(livres, key=lambda a: _ordem(a, avaliacoes[(a.loja, a.id)],
                                                       fretes.get(a.loja, 0) or 0))
        ja_na_lista.add((melhores[0].loja, melhores[0].id))
        ofertas.append((d, i, melhores[0], len(melhores) - 1))
    ofertas.sort(key=lambda t: _ordem(t[2], avaliacoes[(t[2].loja, t[2].id)],
                                      fretes.get(t[2].loja, 0) or 0))
    gasto = 0.0
    for d, i, a, outras in ofertas:
        av = avaliacoes[(a.loja, a.id)]
        frete = float(fretes.get(a.loja, 0) or 0)
        total = a.preco + frete
        cabe = ""
        if orcamento:
            if gasto + total <= orcamento:
                gasto += total
                cabe = "Sim"
            else:
                cabe = "Não"
        dg = discogs.get(i, (None, None))
        aba.escrever([
            d.artista or a.info.artista, d.album, NOMES_LOJAS[a.loja], _estado(a),
            _sim(a.info.importado), a.preco, frete or None, total, av.rotulo,
            av.desconto if av.desconto > 0 else None, av.base, outras or None,
            d.preco_planilha, dg[0], cabe, "Abrir",
        ], rotulo=av.rotulo, link=a.url)
    if not ofertas:
        aba.escrever(["Nenhum CD da wishlist à venda nesta rodada."])
    aba.ws.freeze_panes = "A6"

    # Álbuns que você mais ouve e ainda não tem em CD
    linha = aba.linha + 2
    ws.cell(row=linha, column=1, value="Álbuns que você mais ouve e ainda não tem em CD").font = NEGRITO
    ws.cell(row=linha + 1, column=1,
            value="Da sua biblioteca do Apple Music, do mais ouvido para o menos, com a melhor oferta de cada.")
    colunas_album = [
        ("Artista", 24, None), ("Álbum", 32, None), ("Loja", 14, None), ("Estado", 9, None),
        ("Importado", 10, None), ("Preço", 11, "reais"), ("Avaliação", 18, "avaliacao"),
        ("Abaixo da referência", 11, "pct"), ("Por quê", 48, None),
        ("Vezes que você ouviu", 11, None), ("Outras ofertas", 9, None), ("Link", 12, "link"),
    ]
    aba_albuns = _Aba(ws, colunas_album, linha_inicial=linha + 2)
    mostrados = set()
    # "musica.max_albuns" é quantos álbuns ler da biblioteca; aqui é quantos mostrar
    max_na_planilha = int(config.get("max_albuns_na_planilha", 40))
    for artista, album, pontos, achados_album in (albuns or [])[:max_na_planilha]:
        melhores = sorted(achados_album, key=lambda a: _ordem(a, avaliacoes[(a.loja, a.id)],
                                                              fretes.get(a.loja, 0) or 0))
        a = melhores[0]
        av = avaliacoes[(a.loja, a.id)]
        mostrados.update((x.loja, x.id) for x in achados_album)
        aba_albuns.escrever([artista, album, NOMES_LOJAS[a.loja], _estado(a),
                             _sim(a.info.importado), a.preco, av.rotulo,
                             av.desconto if av.desconto > 0 else None, av.base, pontos,
                             (len(melhores) - 1) or None, "Abrir"],
                            rotulo=av.rotulo, link=a.url)
    if not albuns:
        aba_albuns.escrever(["Nenhum desses álbuns à venda nesta rodada, ou a pasta musica "
                             "está vazia."])

    # Achados de artistas que você curte
    linha = aba_albuns.linha + 2
    ws.cell(row=linha, column=1, value="Achados baratos de artistas que você curte").font = NEGRITO
    ws.cell(row=linha + 1, column=1,
            value="Artistas da sua wishlist, da sua coleção ou que você mais ouve, CDs que você ainda não tem.")
    achados = []
    ouvidos = ouvidos or {}
    curte = filtro_de_artistas(curtidos)
    ids_wishlist = {(a.loja, a.id) for d in desejos for a in d.achados}
    for a in anuncios:
        av = avaliacoes[(a.loja, a.id)]
        if not a.disponivel or not av.rotulo.startswith("Barato"):
            continue
        if (a.loja, a.id) in ids_wishlist or (a.loja, a.id) in mostrados or na_colecao(colecao, a):
            continue
        if curte(a.info.artista):
            achados.append(a)

    def pontos(a: Anuncio) -> int:
        return ouvidos.get(normalizar(a.info.artista), 0)

    def vezes(a: Anuncio) -> int:
        # Quantas vezes o artista tocou (sem os pontos de biblioteca e favoritas)
        return (tocadas or {}).get(normalizar(a.info.artista), 0)
    # Os artistas que você mais ouve vêm primeiro, depois o mais barato
    achados.sort(key=lambda a: (-pontos(a),) + _ordem(a, avaliacoes[(a.loja, a.id)], 0))
    colunas_achado = [
        ("Artista", 24, None), ("Álbum", 32, None), ("Loja", 14, None), ("Estado", 9, None),
        ("Importado", 10, None), ("Preço", 11, "reais"), ("Avaliação", 18, "avaliacao"),
        ("Abaixo da referência", 11, "pct"), ("Por quê", 48, None),
        ("Vezes que você ouviu", 11, None), ("Link", 12, "link"),
    ]
    aba2 = _Aba(ws, colunas_achado, linha_inicial=linha + 2)
    for a in achados[:max_achados]:
        av = avaliacoes[(a.loja, a.id)]
        aba2.escrever([a.info.artista, a.info.album, NOMES_LOJAS[a.loja], _estado(a),
                       _sim(a.info.importado), a.preco, av.rotulo,
                       av.desconto if av.desconto > 0 else None, av.base,
                       vezes(a) or None, "Abrir"],
                      rotulo=av.rotulo, link=a.url)
    if not achados:
        aba2.escrever(["Nenhum achado barato desses artistas nesta rodada."])
    # As larguras valem para a aba toda: ficam as da primeira tabela
    for i, (_, largura, _) in enumerate(colunas_desejo, start=1):
        ws.column_dimensions[get_column_letter(i)].width = largura

    # ----------------------------------------------------------------- Wishlist
    ws = wb.create_sheet("Wishlist")
    aba = _Aba(ws, [
        ("Artista", 26, None), ("Álbum", 34, None), ("Situação", 16, None),
        ("Melhor preço", 12, "reais"), ("Loja", 14, None), ("Avaliação", 18, "avaliacao"),
        ("Preço na planilha antiga", 12, "reais"), ("Notas", 40, None), ("Link", 12, "link"),
    ])
    for d in desejos:
        if d.achados:
            a = sorted(d.achados, key=lambda a: _ordem(a, avaliacoes[(a.loja, a.id)], 0))[0]
            av = avaliacoes[(a.loja, a.id)]
            n = len(d.achados)
            aba.escrever([d.artista, d.album, f"{n} oferta" + ("s" if n > 1 else ""), a.preco,
                          NOMES_LOJAS[a.loja], av.rotulo, d.preco_planilha, d.notas, "Abrir"],
                         rotulo=av.rotulo, link=a.url)
        else:
            aba.escrever([d.artista, d.album, "Já está na coleção" if d.ja_tem else "Não está à venda",
                          None, None, None,
                          d.preco_planilha, d.notas, None])
    aba.fechar()

    # ----------------------------------------------------------------- Mudanças
    ws = wb.create_sheet("Mudanças")
    aba = _Aba(ws, [
        ("O que mudou", 16, None), ("Loja", 14, None), ("Título", 60, None),
        ("Antes", 11, "reais"), ("Agora", 11, "reais"), ("Na wishlist", 10, None),
        ("Link", 12, "link"),
    ])
    if not mudancas:
        aba.escrever(["Primeira rodada: ainda não tem com o que comparar."])
    for m in mudancas:
        aba.escrever([m["tipo"], NOMES_LOJAS.get(m["loja"], m["loja"]), m["titulo"],
                      m.get("antes"), m.get("agora"), "Sim" if m.get("wishlist") else "",
                      "Abrir" if m.get("url") else None], link=m.get("url"))
    aba.fechar()

    # ------------------------------------------------------------- uma por lista
    na_wishlist = {(a.loja, a.id) for d in desejos for a in d.achados}
    listas = [("locomotiva", "usados", "Locomotiva - Usados"),
              ("locomotiva", "novos", "Locomotiva - Novos"),
              ("sebo_mosaico", "cds", "Sebo Mosaico")]
    for loja, lista, nome in listas:
        itens = [a for a in anuncios if a.loja == loja and a.lista == lista]
        if not itens:
            continue
        ws = wb.create_sheet(nome)
        aba = _Aba(ws, [
            ("Título", 56, None), ("Artista", 24, None), ("Álbum", 30, None),
            ("Vezes que você ouviu o artista", 12, None), ("Estado", 9, None), ("Importado", 10, None), ("Duplo ou box", 9, None),
            ("Digipack", 9, None), ("Slipcase", 9, None), ("Preço", 11, "reais"),
            ("Preço antes da promoção", 12, "reais"), ("Avaliação", 18, "avaliacao"),
            ("Por quê", 48, None), ("Menor preço visto", 11, "reais"),
            ("Na loja desde", 12, None), ("Na wishlist", 10, None), ("Link", 12, "link"),
            ("Preço lido em", 12, None),
        ])
        for a in itens:
            av = avaliacoes[(a.loja, a.id)]
            rotulo = av.rotulo if a.disponivel else "Esgotado"
            aba.escrever([
                a.titulo, a.info.artista, a.info.album, vezes(a) or None, _estado(a),
                _sim(a.info.importado),
                _sim(a.info.duplo or a.info.box), _sim(a.info.digipack), _sim(a.info.slipcase),
                a.preco, a.preco_antigo, rotulo, av.base, av.menor_visto,
                "/".join(reversed((av.primeira_vez or data).split("-"))),
                "Sim" if (a.loja, a.id) in na_wishlist else "", "Abrir",
                "/".join(reversed((a.lido_em or data).split("-"))),
            ], rotulo=rotulo, link=a.url)
        aba.fechar()

    _salvar(wb, caminho)


ABAS_DAS_LOJAS = ("Locomotiva - Usados", "Locomotiva - Novos", "Sebo Mosaico")
COLUNA_OUVIDOS = "Vezes que você ouviu o artista"



def _salvar(wb, caminho: str) -> None:
    """Salva num arquivo temporário e troca no fim: se algo parar no meio, a
    planilha antiga continua inteira."""
    temp = caminho + ".salvando.xlsx"
    wb.save(temp)
    os.replace(temp, caminho)

def acrescentar_ouvidos(caminho: str, tocadas: Dict[str, int]) -> int:
    """Põe a coluna de quantas vezes você ouviu o artista numa planilha já pronta.

    Vai no fim de cada aba das lojas, para não mexer nos links. Devolve quantos
    CDs ganharam um número."""
    import zipfile
    from openpyxl import load_workbook
    try:
        wb = load_workbook(caminho)
    except (zipfile.BadZipFile, KeyError) as erro:
        raise ValueError(f"{caminho} não é uma planilha .xlsx inteira ({erro}). Se você abriu "
                         f"e salvou no Numbers ou em outro app, exporte de novo como .xlsx "
                         f"ou use a planilha original da pasta saidas/") from None
    preenchidos = 0
    for nome in ABAS_DAS_LOJAS:
        if nome not in wb.sheetnames:
            continue
        ws = wb[nome]
        cabecalho = [c.value for c in ws[1]]
        if "Artista" not in cabecalho:
            continue
        col_artista = cabecalho.index("Artista") + 1
        if COLUNA_OUVIDOS in cabecalho:
            # A coluna já existe: troca os números (por exemplo, Apple Music por Last.fm)
            nova = cabecalho.index(COLUNA_OUVIDOS) + 1
        else:
            nova = len(cabecalho) + 1
            c = ws.cell(row=1, column=nova, value=COLUNA_OUVIDOS)
            c.font = NEGRITO
            c.alignment = Alignment(wrap_text=True, vertical="top")
            ws.column_dimensions[get_column_letter(nova)].width = 12
        for linha in range(2, ws.max_row + 1):
            artista = ws.cell(row=linha, column=col_artista).value
            n = tocadas.get(normalizar(str(artista or "")), 0)
            ws.cell(row=linha, column=nova, value=n or None)
            if n:
                preenchidos += 1
        if ws.max_row > 1 and nova > len(cabecalho):
            ws.auto_filter.ref = f"A1:{get_column_letter(nova)}{ws.max_row}"
    _salvar(wb, caminho)
    return preenchidos

