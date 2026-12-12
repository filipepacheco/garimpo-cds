"""Linha de comando.

    python -m garimpo rodar      lê as duas lojas, guarda os preços e gera a planilha
    python -m garimpo teste      lê só a primeira página de cada lista, para conferir
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import queue
import sys
import threading
import time
from datetime import date
from typing import Callable, Dict, List, Optional, Tuple, Union

from . import musica, avaliacao, lojas, planilha, lastfm
from .historico import Historico

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _caminho(*partes: str) -> str:
    return os.path.join(RAIZ, *partes)


def ler_config(caminho: Optional[str] = None) -> dict:
    with open(caminho or _caminho("config.json"), encoding="utf-8") as f:
        return json.load(f)


def coletar(buscar: Callable[[str], bytes], max_paginas: int,
            ao_ler: Optional[Callable[[lojas.Anuncio], None]] = None,
            parar_nos_esgotados: bool = False,
            so: Optional[str] = None) -> List[lojas.Anuncio]:
    """Lê as duas lojas ao mesmo tempo, cada uma no seu ritmo.
    Cada CD lido passa por ao_ler na hora (nesta thread), para ser guardado."""
    def canal(nome):
        # Com o Navegador, usados e novos da Locomotiva têm cada um sua fila
        return buscar.canal(nome) if hasattr(buscar, "canal") else buscar

    lojas_a_ler = [
        ("Locomotiva usados",
         lambda: lojas.listar_locomotiva(canal("usados"), max_paginas, ["usados"], chave="Locomotiva usados",
                                         parar_nos_esgotados=parar_nos_esgotados)),
        ("Locomotiva novos",
         lambda: lojas.listar_locomotiva(canal("novos"), max_paginas, ["novos"], chave="Locomotiva novos",
                                         parar_nos_esgotados=parar_nos_esgotados)),
        ("Sebo Mosaico", lambda: lojas.listar_sebo(buscar, max_paginas)),
    ]
    if so:   # "sebo" ou "locomotiva": lê só essa loja
        lojas_a_ler = [(n, g) for n, g in lojas_a_ler if so in n.lower()]
    fila: "queue.Queue" = queue.Queue(maxsize=2000)
    FIM, INTERROMPIDO = object(), object()

    def ler(nome, gerador):
        inicio = time.monotonic()
        try:
            for a in gerador():
                fila.put((nome, a))
        except KeyboardInterrupt:
            fila.put((nome, INTERROMPIDO))
        except PermissionError as erro:
            fila.put((nome, f"o robots.txt da loja não deixa ler {erro}. Pulei a loja."))
        except Exception as erro:  # uma loja fora do ar não derruba a outra
            fila.put((nome, f"parei por causa de um erro ({erro}). Usei o que já tinha lido."))
        fila.put((nome, (FIM, time.monotonic() - inicio)))

    for nome, gerador in lojas_a_ler:
        lojas.progresso(f"{nome}: abrindo a primeira página...", chave=nome)
        threading.Thread(target=ler, args=(nome, gerador), daemon=True).start()

    anuncios: List[lojas.Anuncio] = []
    vistos = set()   # o mesmo produto pode aparecer em duas listas da loja
    por_loja = {nome: 0 for nome, _ in lojas_a_ler}
    faltam = len(lojas_a_ler)
    interrompido = False
    while faltam:
        try:
            nome, item = fila.get(timeout=0.5)   # o timeout deixa o Ctrl+C funcionar
        except queue.Empty:
            continue
        if isinstance(item, tuple) and item and item[0] is FIM:
            faltam -= 1
            lojas.progresso(f"  {nome}: {por_loja[nome]} CDs em {_duracao(item[1])}",
                            fim=True, chave=nome)
        elif item is INTERROMPIDO:
            interrompido = True
        elif isinstance(item, str):
            print(f"\n  {nome}: {item}")
        elif (item.loja, item.id) not in vistos:
            vistos.add((item.loja, item.id))
            anuncios.append(item)
            por_loja[nome] += 1
            if ao_ler:
                ao_ler(item)
    if interrompido:
        raise KeyboardInterrupt
    return anuncios


def _duracao(segundos: float) -> str:
    minutos, seg = divmod(int(round(segundos)), 60)
    return f"{minutos} min {seg:02d} s" if minutos else f"{seg} s"


def _mudancas(atuais: List[lojas.Anuncio], anteriores: dict, desejos,
              sem_esgotados_da_locomotiva: bool = False) -> List[dict]:
    if not anteriores:
        return []
    na_wishlist = {(a.loja, a.id) for d in desejos for a in d.achados}
    mudancas = []
    vistos = set()
    for a in atuais:
        k = (a.loja, a.id)
        vistos.add(k)
        antes = anteriores.get(k)
        if not a.disponivel:
            # Um esgotado só interessa se estava à venda na rodada anterior. Sem isso a
            # rodada do mês, que lê os esgotados da Locomotiva, mostraria milhares como "Chegou".
            if antes is not None and antes["disponivel"]:
                mudancas.append({"tipo": "Esgotou", "loja": a.loja, "titulo": a.titulo,
                                 "antes": antes["preco"], "url": a.url,
                                 "wishlist": k in na_wishlist})
            continue
        if antes is None:
            mudancas.append({"tipo": "Chegou", "loja": a.loja, "titulo": a.titulo,
                             "agora": a.preco, "url": a.url, "wishlist": k in na_wishlist})
        elif abs(antes["preco"] - a.preco) >= 0.01:
            tipo = "Baixou" if a.preco < antes["preco"] else "Subiu"
            mudancas.append({"tipo": tipo, "loja": a.loja, "titulo": a.titulo,
                             "antes": antes["preco"], "agora": a.preco, "url": a.url,
                             "wishlist": k in na_wishlist})
    for k, antes in anteriores.items():
        if k not in vistos:
            tipo = "Saiu da loja"
            if sem_esgotados_da_locomotiva and k[0] == "locomotiva":
                if not antes["disponivel"]:
                    continue        # esgotado que esta rodada não leu (fica para a do mês)
                tipo = "Esgotou"    # foi para o fim da lista, que esta rodada não leu
            mudancas.append({"tipo": tipo, "loja": k[0], "titulo": antes["titulo"],
                             "antes": antes["preco"], "url": antes["url"]})
    ordem = {"Baixou": 0, "Chegou": 1, "Subiu": 2, "Esgotou": 3, "Saiu da loja": 4}
    mudancas.sort(key=lambda m: (not m.get("wishlist"), ordem[m["tipo"]], m["titulo"]))
    return mudancas


def _ler_esgotados_hoje(pasta_dados: str, hoje: str, a_cada_dias: int, completa: bool) -> bool:
    """Os esgotados da Locomotiva (no fim de cada lista) são lidos uma vez por mês:
    os preços deles quase não mudam e servem só de referência."""
    if completa:
        return True
    try:
        with open(os.path.join(pasta_dados, "estado.json"), encoding="utf-8") as f:
            ultima = json.load(f).get("esgotados_da_locomotiva")
    except (OSError, ValueError):
        ultima = None
    try:
        return (date.fromisoformat(hoje) - date.fromisoformat(str(ultima))).days >= a_cada_dias
    except ValueError:      # estado.json sem data ou com data inválida: lê tudo
        return True


def _estado(pasta_dados: str) -> dict:
    try:
        with open(os.path.join(pasta_dados, "estado.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _data_br(iso: str) -> str:
    return "/".join(reversed(iso.split("-")))


def _guardar_estado(pasta_dados: str, chave: str, valor) -> None:
    caminho = os.path.join(pasta_dados, "estado.json")
    estado = _estado(pasta_dados)
    estado[chave] = valor
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(estado, f, indent=2)


def _ler_lojas(hist, rodada, buscar, config, hoje, pasta_dados, pasta_saidas, sufixo,
               ler_esgotados, so) -> List[lojas.Anuncio]:
    """Lê as lojas, guardando cada CD no histórico assim que é lido."""
    lidos = {"n": 0}
    # Uma lista simples que cresce durante a rodada: dá para abrir no Excel ou no
    # Numbers enquanto lê. A planilha .xlsx completa só sai no fim.
    caminho_parcial = os.path.join(pasta_saidas, f"cds-{hoje}{sufixo}-lendo.csv")
    parcial = open(caminho_parcial, "w", newline="", encoding="utf-8-sig")
    # ";" porque o preço usa vírgula: é o separador que o Excel em português espera
    escritor = csv.writer(parcial, delimiter=";")
    escritor.writerow(["Loja", "Lista", "Artista", "Álbum", "Estado", "Preço", "Em estoque",
                       "Título na loja", "Link"])
    print(f"Os CDs lidos vão aparecendo em {caminho_parcial}")

    def guardar(a: lojas.Anuncio) -> None:
        # Cada CD vai para o histórico assim que é lido (gravado em disco a cada 100)
        hist.gravar(rodada, a, hoje)
        escritor.writerow([avaliacao.NOMES_LOJAS.get(a.loja, a.loja), a.lista, a.info.artista,
                           a.info.album, a.info.estado, f"{a.preco:.2f}".replace(".", ","),
                           "Sim" if a.disponivel else "Não", a.titulo, a.url])
        lidos["n"] += 1
        if lidos["n"] % 100 == 0:
            hist.salvar()
            parcial.flush()

    try:
        anuncios = coletar(buscar, int(config.get("max_paginas_por_lista", 400)), guardar,
                           parar_nos_esgotados=not ler_esgotados, so=so)
    except KeyboardInterrupt:
        hist.salvar()
        n = hist.db.execute("SELECT count(*) FROM precos WHERE rodada = ?",
                            (rodada,)).fetchone()[0]
        print(f"\nParei. Os {n} CDs lidos até aqui ficaram guardados no histórico. "
              "A planilha só sai numa rodada completa.")
        raise SystemExit(1)
    finally:
        parcial.close()
    hist.salvar()
    if not anuncios:
        raise SystemExit("Não achei nenhum CD. Rode `python -m garimpo teste` para ver o que houve.")
    hist.fechar_rodada(rodada, len(anuncios))
    if ler_esgotados:
        _guardar_estado(pasta_dados, "esgotados_da_locomotiva", hoje)
        _guardar_estado(pasta_dados, "esgotados_da_locomotiva_rodada", rodada)
    return anuncios


def rodar(config: dict, buscar: Optional[Callable[[str], bytes]] = None,
          hoje: Optional[str] = None, pasta_dados: Optional[str] = None,
          pasta_saidas: Optional[str] = None, completa: bool = False,
          so: Optional[str] = None, reconstruir: bool = False) -> str:
    """Lê as lojas e monta a planilha. Com reconstruir, não lê nada: monta a planilha
    só com o que já está no histórico (a última leitura de cada loja)."""
    hoje = hoje or date.today().isoformat()
    pasta_dados = pasta_dados or _caminho("dados")
    pasta_saidas = pasta_saidas or _caminho("saidas")
    os.makedirs(pasta_dados, exist_ok=True)
    os.makedirs(pasta_saidas, exist_ok=True)
    buscar = buscar or lojas.Navegador(config.get("intervalo_entre_paginas_segundos", 2.0))

    comeco = time.monotonic()
    codigos = {"locomotiva": ["locomotiva"], "sebo": ["sebo_mosaico"]}
    lojas_da_rodada = codigos[so] if so else ["locomotiva", "sebo_mosaico"]
    sufixo = f"-so-{so}" if so else ""
    ler_esgotados = not reconstruir and "locomotiva" in lojas_da_rodada and _ler_esgotados_hoje(pasta_dados, hoje,
                                        int(config.get("esgotados_da_locomotiva_a_cada_dias", 28)),
                                        completa)
    if ler_esgotados:
        print("Rodada do mês: lê também os esgotados da Locomotiva, para referência de preço.")
    if reconstruir:
        print("Montando a planilha com o histórico, sem ler as lojas...")
    elif so:
        print(f"Lendo só {avaliacao.NOMES_LOJAS.get(lojas_da_rodada[0], so)}...")
    else:
        print("Lendo as duas lojas ao mesmo tempo (cada uma recebe uma página a cada poucos segundos)...")
    hist = Historico(os.path.join(pasta_dados, "historico.sqlite"))
    try:
        if reconstruir:
            # Uma rodada depois de todas, que não é gravada: tudo vem do histórico
            rodada = (hist.db.execute("SELECT max(id) FROM rodadas").fetchone()[0] or 0) + 1
            anuncios = []
            lojas_da_rodada = []
        else:
            rodada = hist.abrir_rodada(lojas_da_rodada)
            anuncios = _ler_lojas(hist, rodada, buscar, config, hoje, pasta_dados, pasta_saidas,
                                  sufixo, ler_esgotados, so)

        # O que esta rodada não leu (a outra loja, ou os esgotados da Locomotiva fora da
        # rodada do mês) entra com o último preço guardado, para a planilha sair completa.
        vistos = {(a.loja, a.id) for a in anuncios}
        antigos_da_planilha: List[lojas.Anuncio] = []
        for loja in ("locomotiva", "sebo_mosaico"):
            leu = loja in lojas_da_rodada
            if leu and (loja != "locomotiva" or ler_esgotados):
                continue
            desde = _estado(pasta_dados).get("esgotados_da_locomotiva_rodada") \
                if loja == "locomotiva" else None
            antigos_da_planilha += hist.nao_lidos(rodada, loja, desde, vistos, leu)
        if antigos_da_planilha:
            datas = sorted({a.lido_em for a in antigos_da_planilha})
            print(f"  Mais {len(antigos_da_planilha)} CDs não lidos agora entram na planilha "
                  f"com o último preço guardado ({_data_br(datas[0])}"
                  + (f" a {_data_br(datas[-1])}" if len(datas) > 1 else "") + ").")
        if reconstruir and not antigos_da_planilha:
            raise SystemExit("O histórico está vazio: rode `python -m garimpo rodar` primeiro.")
        anterior = hist.precos_anteriores(rodada, lojas_da_rodada) if lojas_da_rodada else {}
        resumo = hist.resumo_por_anuncio()
        antigos = hist.anuncios_antigos_por_chave(rodada)
    finally:
        hist.fechar()
    lidos_agora = anuncios
    if antigos_da_planilha:
        trazidos = {(a.loja, a.id) for a in antigos_da_planilha}
        antigos = {k: [r for r in rs if (r["loja"], r["id"]) not in trazidos]
                   for k, rs in antigos.items()}
        anuncios = anuncios + antigos_da_planilha

    avaliacoes = avaliacao.avaliar(anuncios, resumo, antigos, config.get("limites", {}))

    desejos = avaliacao.ler_wishlist(_caminho("wishlist.csv")) if os.path.exists(
        _caminho("wishlist.csv")) else []
    colecao = avaliacao.ler_colecao(_caminho("colecao.csv")) if os.path.exists(
        _caminho("colecao.csv")) else []
    avaliacao.marcar_ja_tem(desejos, colecao)
    avaliacao.casar_wishlist(desejos, anuncios)
    curtidos = avaliacao.artistas_que_voce_curte(desejos, colecao)

    # Artistas que você mais ouve no Apple Music e no Spotify (pasta musica/)
    cfg_musica = config.get("musica", {})
    pasta_musica = _caminho(cfg_musica.get("pasta", "musica"))
    ouvidos, nomes_ouvidos, avisos = musica.artistas_ouvidos(pasta_musica)
    for aviso in avisos:
        print(f"  Música: {aviso}")
    if ouvidos:
        mais_ouvidos = musica.principais(ouvidos, nomes_ouvidos,
                                         int(cfg_musica.get("minimo_de_vezes", 10)),
                                         int(cfg_musica.get("max_artistas", 300)))
        print(f"  Música: {len(ouvidos)} artistas nas suas exportações, "
              f"{len(mais_ouvidos)} entram como artistas que você curte.")
        curtidos = sorted(set(curtidos) | set(mais_ouvidos))
    albuns = musica.albuns_ouvidos(pasta_musica, int(cfg_musica.get("minimo_por_album", 15)),
                                   int(cfg_musica.get("max_albuns", 300)))

    def achar_albuns():
        fora = {(a.loja, a.id) for d in desejos for a in d.achados}
        return avaliacao.casar_albuns(albuns, anuncios, colecao, fora)
    albuns_achados = achar_albuns()
    if albuns:
        print(f"  Música: {len(albuns_achados)} dos {len(albuns)} álbuns que você mais ouve "
              "estão à venda.")

    # Confere na página do produto os CDs da Locomotiva que podem ir para a compra do mês
    # Só os lidos agora: os que vieram de uma rodada anterior ficam como estavam
    candidatos = [a for a in _candidatos_a_conferir(anuncios, avaliacoes, desejos, colecao, curtidos)
                  if a.lido_em is None]
    ja = {(a.loja, a.id) for a in candidatos}
    for _, _, _, achados in albuns_achados:
        for a in achados:
            if a.loja == "locomotiva" and a.lido_em is None and (a.loja, a.id) not in ja:
                ja.add((a.loja, a.id))
                candidatos.append(a)
    limite = int(config.get("max_paginas_de_produto", 30))
    if candidatos:
        total = min(len(candidatos), limite)
        print(f"Conferindo o estoque de {total} CD{'s' if total != 1 else ''} da Locomotiva "
              "na página de cada um...")
        hist = Historico(os.path.join(pasta_dados, "historico.sqlite"))
        inicio_estoque = time.monotonic()
        esgotaram_na_conferencia = 0
        try:
            for n, a in enumerate(candidatos[:limite], 1):
                lojas.progresso(f"Estoque: {n} de {total}")
                try:
                    if lojas.esgotado_na_pagina(buscar, a.url):
                        if a.disponivel:
                            esgotaram_na_conferencia += 1
                        a.disponivel = False
                        hist.marcar_esgotado(rodada, a.loja, a.id)
                except Exception as erro:
                    print(f"  Não consegui conferir {a.url} ({erro})")
            lojas.progresso(f"Estoque: {esgotaram_na_conferencia} de {total} "
                            f"estavam esgotados ({_duracao(time.monotonic() - inicio_estoque)})",
                            fim=True)
        finally:
            hist.fechar()
        avaliacoes = avaliacao.avaliar(anuncios, resumo, antigos, config.get("limites", {}))
        avaliacao.casar_wishlist(desejos, anuncios)
        albuns_achados = achar_albuns()
    mudancas = _mudancas(lidos_agora, anterior, desejos, sem_esgotados_da_locomotiva=not ler_esgotados)

    discogs_precos: Dict[int, Tuple[Optional[float], Optional[str]]] = {}
    cfg_discogs = config.get("discogs", {})
    if cfg_discogs.get("ativo"):
        token = os.environ.get(cfg_discogs.get("token_env", "DISCOGS_TOKEN"), "")
        if not token:
            print("  Discogs: ativo no config.json, mas sem token. Pulei.")
        else:
            from .discogs import Discogs
            dg = Discogs(token)
            for i, d in enumerate(desejos):
                if d.achados and d.artista:
                    try:
                        discogs_precos[i] = dg.menor_preco(d.artista, d.album)
                    except Exception as erro:
                        print(f"  Discogs: parei ({erro}).")
                        break

    saida = os.path.join(pasta_saidas, f"cds-{hoje}{sufixo}.xlsx")
    planilha.montar(saida, hoje, anuncios, avaliacoes, desejos, colecao, curtidos,
                    mudancas, config, discogs_precos, ouvidos, albuns_achados,
                    _vezes_que_ouviu(config, pasta_musica))

    disponiveis = sum(1 for d in desejos if d.achados)
    baratos = sum(1 for d in desejos if any(
        avaliacoes[(a.loja, a.id)].rotulo.startswith("Barato") for a in d.achados))
    print(f"\n{len(lidos_agora)} CDs lidos, {len(anuncios)} na planilha. Da wishlist: {disponiveis} à venda, {baratos} barato(s).")
    print(f"Planilha: {saida}")
    print(f"Rodada completa em {_duracao(time.monotonic() - comeco)}.")
    return saida


def _candidatos_a_conferir(anuncios, avaliacoes, desejos, colecao, curtidos):
    """CDs da Locomotiva que a planilha mostraria na compra do mês."""
    vistos, lista = set(), []
    curte = avaliacao.filtro_de_artistas(curtidos)
    for d in desejos:
        for a in d.achados:
            if a.loja == "locomotiva" and (a.loja, a.id) not in vistos:
                vistos.add((a.loja, a.id))
                lista.append(a)
    for a in anuncios:
        if a.loja != "locomotiva" or not a.disponivel or (a.loja, a.id) in vistos:
            continue
        if not avaliacoes[(a.loja, a.id)].rotulo.startswith("Barato"):
            continue
        if avaliacao.na_colecao(colecao, a):
            continue
        if curte(a.info.artista):
            vistos.add((a.loja, a.id))
            lista.append(a)
    return lista


def teste(buscar: Optional[Callable[[str], Union[bytes, str]]] = None,
          pasta_debug: Optional[str] = None, intervalo: float = 2.0) -> int:
    """Lê a primeira página de cada lista e mostra três CDs de cada uma."""
    buscar = buscar or lojas.Navegador(intervalo)
    pasta_debug = pasta_debug or _caminho("debug")
    problemas = 0
    ultima: Dict[str, Union[bytes, str]] = {}

    def lendo(url: str) -> Union[bytes, str]:
        # Guarda a última página lida, para salvar sem pedir de novo à loja
        ultima["corpo"] = buscar(url)
        return ultima["corpo"]
    paginas = [
        ("Locomotiva, usados",
         lambda: lojas.listar_locomotiva(lendo, 1, ["usados"], avisar_no_limite=False)),
        ("Locomotiva, novos",
         lambda: lojas.listar_locomotiva(lendo, 1, ["novos"], avisar_no_limite=False)),
        ("Sebo Mosaico", lambda: lojas.listar_sebo(lendo, 1, avisar_no_limite=False)),
    ]
    for nome, ler in paginas:
        print(f"{nome}: abrindo a primeira página...", flush=True)
        ultima.clear()
        try:
            itens = list(ler())
        except Exception as erro:
            print(f"{nome}: erro ao ler ({erro})")
            problemas += 1
            continue
        esgotados = sum(1 for a in itens if not a.disponivel)
        lojas.progresso(f"{nome}: {len(itens)} CDs na primeira página, {esgotados} esgotados",
                        fim=True)
        for a in itens[:3]:
            print(f"   {a.preco:>8.2f}  {a.info.artista} | {a.info.album} | {a.info.estado}")
        if itens:
            continue
        problemas += 1
        # Guarda a página para conferir a leitura (só quando não achou nenhum CD)
        os.makedirs(pasta_debug, exist_ok=True)
        arquivo = os.path.join(pasta_debug, nome.replace(", ", "-").replace(" ", "-") + ".html")
        if "corpo" not in ultima:
            print(f"   A loja não respondeu; não tenho página para guardar em {arquivo}.")
            continue
        try:
            corpo = ultima["corpo"]
            with open(arquivo, "wb") as f:
                f.write(corpo if isinstance(corpo, bytes) else corpo.encode("utf-8"))
            print(f"   Guardei a página em {arquivo}. Me mande esse arquivo.")
        except Exception as erro:
            print(f"   Não consegui guardar a página em {arquivo} ({erro}).")
    return problemas



def _vezes_que_ouviu(config: dict, pasta_musica: str) -> Dict[str, int]:
    """Plays por artista: Last.fm quando configurado, senão Apple Music e Spotify."""
    usuario = (config.get("lastfm") or {}).get("usuario", "").strip()
    if usuario:
        vezes = lastfm.vezes_por_artista(
            pasta_musica, usuario,
            a_cada_dias=int(config["lastfm"].get("atualizar_a_cada_dias", 7)))
        if vezes:
            print(f"  Vezes que você ouviu: Last.fm ({usuario}).")
            return vezes
        print("  Vezes que você ouviu: sem dados do Last.fm, usei o Apple Music.")
    return musica.vezes_tocadas(pasta_musica)

def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m garimpo", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("comando", choices=["rodar", "teste", "ouvidos", "planilha"])
    p.add_argument("planilha", nargs="?",
                   help="com o comando ouvidos: a planilha .xlsx que ganha a coluna")
    p.add_argument("--config", help="outro config.json")
    p.add_argument("--completa", action="store_true",
                   help="lê também os esgotados da Locomotiva, mesmo antes de fazer um mês")
    p.add_argument("--so", choices=["sebo", "locomotiva"],
                   help="lê só uma das lojas (a planilha sai com -so-sebo ou -so-locomotiva no nome)")
    args = p.parse_args(argv)
    if args.comando == "teste":
        # O teste funciona sem config.json: usa o intervalo padrão
        config = ler_config(args.config) if args.config or os.path.exists(_caminho("config.json")) else {}
        return 1 if teste(intervalo=float(config.get("intervalo_entre_paginas_segundos", 2.0))) else 0
    config = ler_config(args.config)
    if args.comando == "ouvidos":
        if not args.planilha:
            p.error("diga qual planilha: python -m garimpo ouvidos saidas/cds-AAAA-MM-DD.xlsx")
        pasta_musica = _caminho(config.get("musica", {}).get("pasta", "musica"))
        tocadas = _vezes_que_ouviu(config, pasta_musica)
        if not tocadas:
            print(f"Não achei plays: configure o Last.fm (veja o README) ou ponha o "
                  f"Library.xml do Apple Music em {pasta_musica}.")
            return 1
        try:
            n = planilha.acrescentar_ouvidos(args.planilha, tocadas)
        except (ValueError, FileNotFoundError) as erro:
            print(f"Não consegui abrir a planilha: {erro}")
            return 1
        print(f"Pronto: {n} CDs ganharam a coluna Vezes que você ouviu o artista em {args.planilha}")
        return 0
    rodar(config, completa=args.completa, so=args.so, reconstruir=args.comando == "planilha")
    return 0


if __name__ == "__main__":
    sys.exit(main())
