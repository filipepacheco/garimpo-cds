import csv
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from openpyxl import load_workbook

from garimpo import __main__ as cli
from garimpo import avaliacao, lojas
from garimpo.titulo import ler_titulo_locomotiva, ler_titulo_sebo, normalizar

AQUI = os.path.dirname(os.path.abspath(__file__))


def fixture(nome):
    with open(os.path.join(AQUI, "fixtures", nome), "rb") as f:
        return f.read()


def musica_albuns(pasta):
    from garimpo import musica
    return musica.albuns_ouvidos(os.path.join(pasta, "musica"))


def buscador(paginas):
    """Finge a internet: devolve a página certa para cada endereço."""
    chamadas = []

    def buscar(url):
        chamadas.append(url)
        for trecho, html in paginas.items():
            if trecho in url:
                return html
        return b"<html><body>nada</body></html>"
    buscar.chamadas = chamadas
    return buscar


class TestTitulos(unittest.TestCase):
    def test_locomotiva(self):
        t = ler_titulo_locomotiva("CD DINOSAUR JR. - SWEEP IT INTO SPACE (NOVO/LACRADO/IMP)(DIGIPACK)")
        self.assertEqual((t.artista, t.album, t.estado, t.importado, t.digipack),
                         ("DINOSAUR JR.", "SWEEP IT INTO SPACE", "novo", True, True))
        t = ler_titulo_locomotiva("BOX 311 - ARCHIVE (4xCDs + LIVRO) (USADO/IMP)")
        self.assertTrue(t.box and t.duplo)
        self.assertEqual(t.estado, "usado")
        t = ler_titulo_locomotiva("CD BRUNO MARS + ANDERSON PAAK - AN EVENING WITH SILK SONIC (NOVO/LACR")
        self.assertEqual(t.estado, "novo")

    def test_sebo(self):
        t = ler_titulo_sebo("CD Duplo - Panic! At The Disco - Live In Chicag - Imp - Semi")
        self.assertEqual((t.artista, t.album, t.estado, t.importado, t.duplo),
                         ("Panic! At The Disco", "Live In Chicag", "usado", True, True))
        t = ler_titulo_sebo("Cd - Xou Da Xuxa - Seminovo")
        self.assertEqual((t.artista, t.album), ("", "Xou Da Xuxa"))

    def test_normalizar(self):
        self.assertEqual(normalizar("THE WHITE STRIPES"), "white stripes")
        self.assertEqual(normalizar("Motörhead"), "motorhead")
        self.assertEqual(normalizar("RAGE AGAINST THE MACHINE- S/T"), "rage against the machine")


class TestLojas(unittest.TestCase):
    def test_precos_sem_parcelas(self):
        self.assertEqual(lojas.ler_precos("R$120,00 12 x de R$12,34"), [120.0])
        self.assertEqual(lojas.ler_precos("R$ 42,00 R$ 22,00 ou 2x de R$ 11,00"), [42.0, 22.0])

    def test_locomotiva(self):
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": fixture("locomotiva_p1.html")})
        itens = list(lojas.listar_locomotiva(buscar, 5, ["usados"]))
        self.assertEqual([a.id for a in itens], ["ee11b2", "bb22c3", "aa33d4", "9944e5"])
        interpol = itens[1]
        self.assertEqual((interpol.preco, interpol.preco_antigo), (22.0, 42.0))
        self.assertEqual(interpol.url,
                         "https://www.locomotivadiscos.com.br/pd-bb22c3-cd-interpol-antics-usado.html")
        self.assertFalse(itens[2].disponivel)
        self.assertEqual(itens[3].info.estado, "usado")   # sem marca: vale a lista
        self.assertEqual(len(buscar.chamadas), 2)          # parou na página vazia

    def test_sebo(self):
        buscar = buscador({"cds/?sort_by": fixture("sebo_p1.html")})
        itens = list(lojas.listar_sebo(buscar, 5))
        self.assertEqual(len(itens), 4)
        self.assertEqual(itens[0].preco, 45.0)
        self.assertEqual(itens[0].info.artista, "Bloc Party")
        self.assertEqual(itens[0].info.importado, False)
        self.assertFalse(itens[2].disponivel)
        self.assertTrue(any("page/2" in u for u in buscar.chamadas))

    def test_sebo_cem_por_vez_em_json(self):
        import json as _json
        corpo = _json.dumps({"html": fixture("sebo_p1.html").decode("utf-8")}).encode()
        buscar = buscador({"cds/?results_only=true&limit=100": corpo})
        itens = list(lojas.listar_sebo(buscar, 5))
        self.assertEqual(len(itens), 4)
        self.assertEqual(len(buscar.chamadas), 2)  # sem cair nas páginas de 20

    def test_sebo_acentos_sem_troca(self):
        import json as _json
        import warnings
        html = fixture("sebo_p1.html").decode("utf-8").replace("Kid A", "Canção de João", 1)
        corpo = _json.dumps({"html": html}, ensure_ascii=False).encode("utf-8")
        buscar = buscador({"cds/?results_only=true&limit=100": corpo})
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            itens = list(lojas.listar_sebo(buscar, 5))
        self.assertTrue(any("Canção de João" in a.titulo for a in itens),
                        [a.titulo for a in itens])

    def test_sebo_passa_do_limite_de_10_mil(self):
        # A loja só mostra os primeiros N de uma lista; o resto vem lendo do mais antigo
        import json as _json
        from urllib.parse import parse_qs, urlsplit
        produtos = [f"cd-artista-{i}-album-{i}-nacional-seminovo" for i in range(14)]  # mais novo primeiro

        def pagina(itens):
            blocos = "".join(
                f'<div class="item-product"><a href="https://www.sebomosaico.com.br/produtos/{p}/">'
                f'<h6>CD - Artista {p.split("-")[2]} - Album - Nacional - Seminovo</h6>'
                f'<span>R$10,00</span></a></div>' for p in itens)
            return _json.dumps({"html": f"<section>{blocos}</section>"}).encode()

        def buscar(url):
            q = parse_qs(urlsplit(url).query)
            n = int(q["limit"][0])
            partes = urlsplit(url).path.strip("/").split("/")
            pag = int(partes[2]) if len(partes) > 2 else 1
            ordem = produtos if q["sort_by"][0] == "created-descending" else produtos[::-1]
            visiveis = ordem[:8]          # limite da loja neste teste
            return pagina(visiveis[(pag - 1) * n: pag * n])

        with mock.patch.object(lojas, "SEBO_LIMITE_DA_LISTA", 8), mock.patch("builtins.print"):
            with mock.patch("garimpo.lojas.sebo_url",
                            lambda p, por=100, ordem="created-descending":
                            f"https://www.sebomosaico.com.br/cds/page/{p}/?results_only=true"
                            f"&limit=2&sort_by={ordem}"):
                itens = list(lojas.listar_sebo(buscar, 50))
        self.assertEqual(sorted(a.id for a in itens), sorted(produtos))

    def test_pagina_real_da_locomotiva(self):
        html = fixture("locomotiva_real_usados.html")
        c = lojas.ler_cartoes(html, lojas.LOCOMOTIVA_BASE, lojas._ID_LOCOMOTIVA)
        self.assertEqual(len(c), 25)
        self.assertTrue(all(x["disponivel"] for x in c))  # selos de novo e promoção não contam
        # Um selo logo depois do comentário de esgotado marca só aquele CD
        marcado = html.replace(b"<!-- Marca\xc3\xa7\xc3\xa3o do produto esgotado -->",
                               b"<!-- Marca\xc3\xa7\xc3\xa3o do produto esgotado -->"
                               b'<div class="product-thumb-x thumb-stamp"><img src="/selo.png"></div>', 1)
        self.assertNotEqual(marcado, html)
        c = lojas.ler_cartoes(marcado, lojas.LOCOMOTIVA_BASE, lojas._ID_LOCOMOTIVA)
        self.assertEqual([x["disponivel"] for x in c].count(False), 1)
        self.assertFalse(c[0]["disponivel"])

    def test_esgotados_vem_no_fim_da_lista(self):
        # A loja lista os CDs em estoque e depois os esgotados, cada grupo do produto
        # mais novo para o mais antigo: o número do produto dá um salto para cima.
        pagina = fixture("locomotiva_real_usados.html")
        ids = []
        for i in re.findall(rb"pd-([0-9a-f]+)-", pagina):
            if i not in ids:
                ids.append(i)
        ultimos = ids[-5:]
        for n, antigo in enumerate(ultimos):
            pagina = pagina.replace(b"pd-" + antigo + b"-", b"pd-%06x-" % (0x99a000 - n))
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": pagina})
        with mock.patch("builtins.print"):
            itens = list(lojas.listar_locomotiva(buscar, 2, ["usados"]))
        self.assertEqual(len(itens), 25)
        self.assertEqual([a.disponivel for a in itens], [True] * 20 + [False] * 5)
        # Na rodada da semana a leitura para no primeiro esgotado
        with mock.patch("builtins.print"):
            semana = list(lojas.listar_locomotiva(buscar, 2, ["usados"], parar_nos_esgotados=True))
        self.assertEqual(len(semana), 20)
        self.assertTrue(all(a.disponivel for a in semana))

    def test_esgotados_uma_vez_por_mes(self):
        pasta = tempfile.mkdtemp()
        try:
            self.assertTrue(cli._ler_esgotados_hoje(pasta, "2026-12-12", 28, False))  # nunca leu
            cli._guardar_estado(pasta, "esgotados_da_locomotiva", "2026-12-12")
            self.assertFalse(cli._ler_esgotados_hoje(pasta, "2026-12-19", 28, False))
            self.assertTrue(cli._ler_esgotados_hoje(pasta, "2026-12-19", 28, True))   # --completa
            self.assertTrue(cli._ler_esgotados_hoje(pasta, "2027-01-09", 28, False))
        finally:
            shutil.rmtree(pasta)

    def test_esgotado_marcado_por_imagem(self):
        html = (b'<div><a href="/pd-abc123-cd-x.html"><img src="/img/faixa-esgotado.png"></a>'
                b'<a href="/pd-abc123-cd-x.html">CD X - Y (USADO)</a><span>R$ 10,00</span></div>')
        c = lojas.ler_cartoes(html, lojas.LOCOMOTIVA_BASE, lojas._ID_LOCOMOTIVA)
        self.assertFalse(c[0]["disponivel"])

    def test_duas_lojas_ao_mesmo_tempo_cada_uma_no_seu_ritmo(self):
        import threading
        import time

        class Resposta:
            status_code, ok, text, content = 200, True, "", b"ok"

            def raise_for_status(self):
                pass

        class Sessao:
            headers = {}
            pedidos = []

            def get(self, url, timeout=None):
                if not url.endswith("robots.txt"):
                    self.pedidos.append((url.split("/")[2], time.monotonic()))
                return Resposta()

        sessao = Sessao()
        nav = lojas.Navegador(0.2, sessao=sessao)
        inicio = time.monotonic()
        usados, novos = nav.canal("usados"), nav.canal("novos")
        threads = [threading.Thread(target=lambda h=h: [nav(f"https://{h}/p{i}") for i in range(3)])
                   for h in ("loja-a.test", "loja-b.test")]
        # Dois canais na mesma loja também andam juntos
        threads += [threading.Thread(target=lambda b=b: [b(f"https://loja-c.test/{id(b)}/{i}")
                                                         for i in range(3)])
                    for b in (usados, novos)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # Sozinhas levariam 0,4 s cada, uma depois da outra 0,8 s; juntas, perto de 0,4 s
        self.assertLess(time.monotonic() - inicio, 0.7)
        for host in ("loja-a.test", "loja-b.test"):
            tempos = [t for h, t in sessao.pedidos if h == host]
            self.assertEqual(len(tempos), 3)
            self.assertTrue(all(b - a >= 0.19 for a, b in zip(tempos, tempos[1:])), tempos)
        self.assertEqual(len([h for h, _ in sessao.pedidos if h == "loja-c.test"]), 6)

    def test_titulo_escapado_duas_vezes(self):
        html = (b'<div><a href="/produtos/cd-blackmores-night/"><h6>CD - Blackmore&amp;#39;s Night'
                b' - Shadow Of The Moon - Semi</h6></a><span>R$38,00</span></div>')
        c = lojas.ler_cartoes(html, lojas.SEBO_BASE, lojas._ID_SEBO)
        self.assertEqual(c[0]["titulo"], "CD - Blackmore's Night - Shadow Of The Moon - Semi")


class TestWishlist(unittest.TestCase):
    def anuncio(self, titulo, preco=10.0):
        return lojas.Anuncio("locomotiva", "usados", titulo, titulo, "", preco, None, True,
                             ler_titulo_locomotiva(titulo))

    def test_mesmo_cd(self):
        a = self.anuncio("CD RAGE AGAINST THE MACHINE - RAGE AGAINST THE MACHINE (USADO)")
        self.assertTrue(avaliacao.mesmo_cd("Rage Against The Machine", "S/T", a))
        b = self.anuncio("CD THE WHITE STRIPES - ELEPHANT (NOVO/LACRADO)")
        self.assertTrue(avaliacao.mesmo_cd("White Stripes", "Elephant", b))
        self.assertFalse(avaliacao.mesmo_cd("White Stripes", "De Stijl", b))
        c = self.anuncio("CD SONIC YOUTH - DAYDREAM NATION (NOVO/LACRADO/IMP)")
        self.assertTrue(avaliacao.mesmo_cd("", "Daydeam Nation", c))

    def test_artistas_parecidos_nao_sao_o_mesmo(self):
        m = avaliacao.mesmo_artista
        for curte, loja in [("The White Stripes", "WHITE"), ("Massive Attack", "ATTACK"),
                            ("Garbage", "THE GARBAGE AND THE FLOWERS"), ("Green Day", "Green Gay"),
                            ("Cigarettes After Sex", "THE CIGARETTES"), ("Timbaland", "TIMBALADA"),
                            ("Los Hermanos", "LOS HERMANOS NATURALES"), ("Death Cab For Cutie", "DEATH")]:
            self.assertFalse(m(curte, loja), (curte, loja))
        for curte, loja in [("Bruno Mars", "BRUNO MARS + ANDERSON PAAK"), ("The Beatles", "BEATLES"),
                            ("Marcos Valle", "Marcos Valle/ali Shaheed Muhammad & Adrian Younge"),
                            ("Elvis Costello", "ELVIS COSTELLO AND THE ATTRACTIONS"),
                            ("Jesus And Mary Chain", "The Jesus & Mary Chain")]:
            self.assertTrue(m(curte, loja), (curte, loja))

    def test_wishlist_que_voce_ja_tem(self):
        desejos = [avaliacao.Desejo("Sonic Youth", "Evol"), avaliacao.Desejo("Sonic Youth", "Sister")]
        avaliacao.marcar_ja_tem(desejos, [("Sonic Youth", "EVOL")])
        avaliacao.casar_wishlist(desejos, [self.anuncio("CD SONIC YOUTH - EVOL (USADO)"),
                                           self.anuncio("CD SONIC YOUTH - SISTER (USADO)")])
        self.assertTrue(desejos[0].ja_tem)
        self.assertEqual(desejos[0].achados, [])
        self.assertEqual(len(desejos[1].achados), 1)

    def test_arquivos_da_planilha_antiga(self):
        raiz = os.path.dirname(AQUI)
        desejos = avaliacao.ler_wishlist(os.path.join(raiz, "wishlist.csv"))
        colecao = avaliacao.ler_colecao(os.path.join(raiz, "colecao.csv"))
        self.assertEqual(len(desejos), 120)
        self.assertGreaterEqual(len(colecao), 30)   # cresce conforme você cadastra


class TestCsvDoExcel(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.pasta)

    def _wishlist(self, conteudo: bytes):
        caminho = os.path.join(self.pasta, "wishlist.csv")
        with open(caminho, "wb") as f:
            f.write(conteudo)
        return avaliacao.ler_wishlist(caminho)

    def test_csv_utf8_com_bom(self):
        desejos = self._wishlist("artista,album,estado,preco_planilha_antiga,notas\r\n"
                                 "Björk,Debut,usado,28,\r\n".encode("utf-8-sig"))
        self.assertEqual((desejos[0].artista, desejos[0].album, desejos[0].preco_planilha),
                         ("Björk", "Debut", 28.0))

    def test_csv_do_excel_em_portugues(self):
        desejos = self._wishlist("artista;album;estado;preco_planilha_antiga;notas\r\n"
                                 "Björk;Debut;usado;28,50;\r\n".encode("cp1252"))
        self.assertEqual((desejos[0].artista, desejos[0].album, desejos[0].preco_planilha),
                         ("Björk", "Debut", 28.5))

    def test_preco_invalido_nao_derruba_a_rodada(self):
        desejos = self._wishlist(b"artista,album,estado,preco_planilha_antiga,notas\n"
                                 b"Blur,Think Tank,qualquer,#VALUE!,\n")
        self.assertIsNone(desejos[0].preco_planilha)

    def test_preco_da_planilha(self):
        casos = {"28": 28.0, "28,50": 28.5, "28.5": 28.5, "R$ 1.234,56": 1234.56,
                 "1.234": 1234.0, "R$ 1.234": 1234.0, "1,234.56": 1234.56}
        for texto, valor in casos.items():
            self.assertEqual(avaliacao._preco_da_planilha(texto), valor, texto)
        self.assertIsNone(avaliacao._preco_da_planilha(""))
        self.assertIsNone(avaliacao._preco_da_planilha("#VALUE!"))

    def test_preco_invalido_avisa_a_linha(self):
        with mock.patch("builtins.print") as p:
            self._wishlist(b"artista,album,estado,preco_planilha_antiga,notas\n"
                           b"Blur,Think Tank,qualquer,#VALUE!,\n")
        self.assertIn("linha 2", " ".join(str(c) for c in p.call_args_list))

    def test_bytes_que_nao_existem_no_cp1252(self):
        # 0x81 não é UTF-8 nem cp1252: o arquivo ainda é lido
        desejos = self._wishlist(b"artista,album\nBj\x81rk,Debut\n")
        self.assertEqual(desejos[0].album, "Debut")

    def test_colecao_do_excel_em_portugues(self):
        caminho = os.path.join(self.pasta, "colecao.csv")
        with open(caminho, "wb") as f:
            f.write("artista;album;preco_pago\r\nBjörk;Debut;60,00\r\n".encode("utf-8-sig"))
        self.assertEqual(avaliacao.ler_colecao(caminho), [("Björk", "Debut")])


def _pagina_locomotiva(numero: int) -> bytes:
    # Um CD por página, com o número do produto caindo (sem salto de esgotados)
    pid = format(0xff00 - numero, "x")
    return (f'<html><body><div><a href="/pd-{pid}-cd-x.html">CD X - DISCO {numero} (USADO)</a>'
            f'<span>R$ 10,00</span></div></body></html>').encode()


def _pagina_sebo(numero: int) -> bytes:
    return (f'<html><body><div><a href="https://www.sebomosaico.com.br/produtos/cd-x-{numero}/">'
            f'CD - X - Disco {numero}</a><span>R$ 10,00</span></div></body></html>').encode()


class TestLimiteDePaginas(unittest.TestCase):
    def _avisos(self, gerar):
        with mock.patch.object(lojas, "progresso") as progresso:
            itens = list(gerar())
        avisos = [c.args[0] for c in progresso.call_args_list if "limite" in c.args[0]]
        return itens, avisos

    def test_locomotiva_avisa_no_limite(self):
        def buscar(url):
            return _pagina_locomotiva(int(re.search(r"pageNum=(\d+)", url).group(1)))
        itens, avisos = self._avisos(lambda: lojas.listar_locomotiva(buscar, 2, ["usados"]))
        self.assertEqual(len(itens), 2)
        self.assertEqual(len(avisos), 1)
        self.assertIn("2 páginas", avisos[0])
        _, avisos = self._avisos(lambda: lojas.listar_locomotiva(buscar, 2, ["usados"],
                                                                 avisar_no_limite=False))
        self.assertEqual(avisos, [])

    def test_sebo_avisa_no_limite(self):
        def buscar(url):
            m = re.search(r"page/(\d+)/", url)
            return _pagina_sebo(int(m.group(1)) if m else 1)
        itens, avisos = self._avisos(lambda: lojas.listar_sebo(buscar, 2))
        self.assertEqual(len(itens), 2)
        self.assertEqual(len(avisos), 1)

    def test_lista_que_acaba_antes_nao_avisa(self):
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": fixture("locomotiva_p1.html")})
        _, avisos = self._avisos(lambda: lojas.listar_locomotiva(buscar, 5, ["usados"]))
        self.assertEqual(avisos, [])


class TestDiscogs(unittest.TestCase):
    def test_para_depois_de_tres_respostas_429(self):
        from garimpo.discogs import Discogs

        class Sessao:
            headers: dict = {}
            pedidos = 0

            def get(self, *args, **kwargs):
                Sessao.pedidos += 1
                return mock.Mock(status_code=429)
        with mock.patch("garimpo.discogs.time.sleep") as dormir:
            with self.assertRaises(RuntimeError):
                Discogs("x", sessao=Sessao(), intervalo=0).menor_preco("Blur", "13")
        self.assertEqual(Sessao.pedidos, 3)
        # Espera o minuto só entre as tentativas, não depois da última
        self.assertEqual([c.args[0] for c in dormir.call_args_list if c.args[0] == 60], [60, 60])


class TestEstado(unittest.TestCase):
    def test_data_invalida_no_estado_le_tudo(self):
        pasta = tempfile.mkdtemp()
        try:
            cli._guardar_estado(pasta, "esgotados_da_locomotiva", "ontem")
            self.assertTrue(cli._ler_esgotados_hoje(pasta, "2026-12-12", 28, False))
        finally:
            shutil.rmtree(pasta)


class TestMudancas(unittest.TestCase):
    def _anuncio(self, id_, preco, disponivel):
        return lojas.Anuncio("locomotiva", "usados", id_, f"CD {id_}", f"u/{id_}", preco, None,
                             disponivel, ler_titulo_locomotiva(f"CD X - {id_} (USADO)"))

    def test_esgotados_da_rodada_do_mes_nao_chegam(self):
        anterior = {("locomotiva", "a"): {"preco": 30.0, "disponivel": 1, "titulo": "CD a",
                                          "url": "u/a"}}
        atuais = [self._anuncio("a", 30.0, False),   # estava à venda e esgotou
                  self._anuncio("b", 40.0, False)]   # esgotado que só a rodada do mês lê
        mud = cli._mudancas(atuais, anterior, [])
        self.assertEqual([(m["tipo"], m["titulo"]) for m in mud], [("Esgotou", "CD a")])


class TestRodada(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.wishlist = os.path.join(self.pasta, "wishlist.csv")
        with open(self.wishlist, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["artista", "album", "estado", "preco_planilha_antiga", "notas"])
            w.writerow(["Interpol", "Antics", "qualquer", "50", ""])
            w.writerow(["Pixies", "Doolittle", "qualquer", "60", ""])
            w.writerow(["Cocteau Twins", "Treasure", "qualquer", "68", ""])
        self.colecao = os.path.join(self.pasta, "colecao.csv")
        with open(self.colecao, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([["artista", "album"], ["Radiohead", "OK Computer"]])
        self.config = cli.ler_config()
        self.config.pop("lastfm", None)   # os testes não chamam o Last.fm de verdade

    def tearDown(self):
        shutil.rmtree(self.pasta)

    def caminho(self, *partes):
        nome = partes[-1]
        if nome == "wishlist.csv":
            return self.wishlist
        if nome == "colecao.csv":
            return self.colecao
        return os.path.join(self.pasta, *partes)

    def test_rodada_so_do_sebo(self):
        loco = fixture("locomotiva_p1.html")
        sebo = fixture("sebo_p1.html")
        tudo = buscador({"cds-usados-ct-434a0?pageNum=1&": loco, "cds/?sort_by": sebo})
        pedidas = []

        def so_sebo(url):
            pedidas.append(url)
            return tudo(url)
        with mock.patch.object(cli, "_caminho", self.caminho), mock.patch("builtins.print"):
            cli.rodar(self.config, tudo, "2026-12-13", self.pasta, self.pasta)
            saida = cli.rodar(self.config, so_sebo, "2026-12-14", self.pasta, self.pasta, so="sebo")
            # Na rodada completa seguinte, a Locomotiva é comparada com a de 13/12
            loco2 = loco.replace(b"R$ 30,00", b"R$ 25,00")
            saida3 = cli.rodar(self.config, buscador({"cds-usados-ct-434a0?pageNum=1&": loco2,
                                                      "cds/?sort_by": sebo}),
                               "2026-12-20", self.pasta, self.pasta)
        self.assertFalse([u for u in pedidas if "locomotiva" in u])
        self.assertTrue(saida.endswith("cds-2026-12-14-so-sebo.xlsx"))
        wb = load_workbook(saida)
        # A Locomotiva entra com os preços de 13/12, para a planilha sair completa
        self.assertIn("Locomotiva - Usados", wb.sheetnames)
        loco_aba = list(wb["Locomotiva - Usados"].iter_rows(values_only=True))
        self.assertEqual(loco_aba[0][-1], "Preço lido em")
        self.assertTrue(all(r[-1] == "13/12/2026" for r in loco_aba[1:]))
        sebo_aba = list(wb["Sebo Mosaico"].iter_rows(values_only=True))
        self.assertTrue(all(r[-1] == "14/12/2026" for r in sebo_aba[1:]))
        self.assertIn("Locomotiva de 13/12/2026", wb["Compra do mês"]["A3"].value)
        compra = [r[2] for r in wb["Compra do mês"].iter_rows(min_row=6, values_only=True) if r[2]]
        self.assertIn("Locomotiva", compra)
        tipos = [r[0] for r in wb["Mudanças"].iter_rows(min_row=2, values_only=True) if r[0]]
        self.assertNotIn("Saiu da loja", tipos)
        mud = [tuple(r[:5]) for r in load_workbook(saida3)["Mudanças"].iter_rows(min_row=2, values_only=True)]
        self.assertIn(("Baixou", "Locomotiva", "CD BLOC PARTY- SILENT ALARM (USADO)", 30.0, 25.0), mud)
        self.assertNotIn("Chegou", [m[0] for m in mud])

    def test_planilha_de_novo_sem_ler_as_lojas(self):
        loco = fixture("locomotiva_p1.html")
        sebo = fixture("sebo_p1.html")
        tudo = buscador({"cds-usados-ct-434a0?pageNum=1&": loco, "cds/?sort_by": sebo})
        with mock.patch.object(cli, "_caminho", self.caminho), mock.patch("builtins.print"):
            cli.rodar(self.config, tudo, "2026-12-13", self.pasta, self.pasta)
            cli.rodar(self.config, tudo, "2026-12-14", self.pasta, self.pasta, so="sebo")
            os.remove(os.path.join(self.pasta, "cds-2026-12-14-so-sebo.xlsx"))

            def nada(url):
                raise AssertionError(f"não devia ler {url}")
            saida = cli.rodar(self.config, nada, "2026-12-14", self.pasta, self.pasta,
                              so="sebo", reconstruir=True)
        self.assertTrue(saida.endswith("cds-2026-12-14-so-sebo.xlsx"))
        wb = load_workbook(saida)
        sebo_aba = list(wb["Sebo Mosaico"].iter_rows(values_only=True))
        loco_aba = list(wb["Locomotiva - Usados"].iter_rows(values_only=True))
        self.assertGreater(len(sebo_aba), 1)
        self.assertGreater(len(loco_aba), 1)
        self.assertTrue(all(r[-1] == "14/12/2026" for r in sebo_aba[1:]))
        self.assertTrue(all(r[-1] == "13/12/2026" for r in loco_aba[1:]))
        import sqlite3
        db = sqlite3.connect(os.path.join(self.pasta, "historico.sqlite"))
        self.assertEqual(db.execute("SELECT count(*) FROM rodadas").fetchone()[0], 2)
        db.close()

    def test_esgotados_nao_lidos_entram_na_planilha(self):
        pagina = fixture("locomotiva_real_usados.html")
        ids = []
        for i in re.findall(rb"pd-([0-9a-f]+)-", pagina):
            if i not in ids:
                ids.append(i)
        for n, antigo in enumerate(ids[-5:]):
            pagina = pagina.replace(b"pd-" + antigo + b"-", b"pd-%06x-" % (0x99a000 - n))
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": pagina,
                           "cds/?sort_by": fixture("sebo_p1.html")})
        with mock.patch.object(cli, "_caminho", self.caminho), mock.patch("builtins.print"), \
                mock.patch.object(lojas, "esgotado_na_pagina", lambda b, u: False):
            cli.rodar(self.config, buscar, "2026-12-13", self.pasta, self.pasta)   # lê tudo
            saida = cli.rodar(self.config, buscar, "2026-12-20", self.pasta, self.pasta)
        linhas = list(load_workbook(saida)["Locomotiva - Usados"].iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(linhas), 25)
        esgotados = [r for r in linhas if r[11] == "Esgotado"]
        self.assertEqual(len(esgotados), 5)
        self.assertTrue(all(r[-1] == "13/12/2026" for r in esgotados))

    def test_duas_rodadas(self):
        loco = fixture("locomotiva_p1.html")
        sebo = fixture("sebo_p1.html")
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": loco, "cds/?sort_by": sebo})
        with mock.patch.object(cli, "_caminho", self.caminho):
            cli.rodar(self.config, buscar, "2026-12-13", self.pasta, self.pasta)
            # Na semana seguinte o Bloc Party da Locomotiva baixou
            loco2 = loco.replace(b"R$ 30,00", b"R$ 25,00")
            buscar2 = buscador({"cds-usados-ct-434a0?pageNum=1&": loco2, "cds/?sort_by": sebo})
            saida = cli.rodar(self.config, buscar2, "2026-12-20", self.pasta, self.pasta)

        wb = load_workbook(saida)
        self.assertEqual(wb.sheetnames, ["Compra do mês", "Wishlist", "Mudanças",
                                         "Locomotiva - Usados", "Sebo Mosaico"])
        compra = wb["Compra do mês"]
        linhas = [[c.value for c in r] for r in compra.iter_rows(min_row=6, max_row=7)]
        # Interpol: R$ 22 na Locomotiva contra R$ 60 no Sebo, o primeiro é barato
        self.assertEqual(linhas[0][:3], ["Interpol", "Antics", "Locomotiva"])
        self.assertEqual(linhas[0][5], 22.0)
        self.assertEqual(linhas[0][8], "Barato")
        # Pixies esgotou na Locomotiva: a oferta é a do Sebo
        self.assertEqual(linhas[1][2], "Sebo Mosaico")
        self.assertEqual(compra.cell(row=6, column=16).hyperlink.target,
                         "https://www.locomotivadiscos.com.br/pd-bb22c3-cd-interpol-antics-usado.html")

        wish = {r[1]: r[2] for r in wb["Wishlist"].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(wish["Treasure"], "Não está à venda")

        mud = [r for r in wb["Mudanças"].iter_rows(min_row=2, values_only=True)]
        self.assertIn(("Baixou", "Locomotiva", "CD BLOC PARTY- SILENT ALARM (USADO)", 30.0, 25.0),
                      [tuple(m[:5]) for m in mud])

        achados = [r for r in compra.iter_rows(min_row=1, values_only=True)
                   if r[0] == "Radiohead"]
        self.assertEqual(achados, [])   # o Kid A está esgotado

    def test_mesmo_anuncio_aparece_uma_vez(self):
        with open(self.wishlist, "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(["", "Antics", "qualquer", "50", "repetido sem artista"])
        loco = fixture("locomotiva_p1.html")
        sebo = fixture("sebo_p1.html")
        with mock.patch.object(cli, "_caminho", self.caminho):
            saida = cli.rodar(self.config, buscador({"cds-usados-ct-434a0?pageNum=1&": loco,
                                                     "cds/?sort_by": sebo}),
                              "2026-12-13", self.pasta, self.pasta)
        compra = load_workbook(saida)["Compra do mês"]
        links = [compra.cell(row=r, column=16).hyperlink.target
                 for r in range(6, compra.max_row + 1) if compra.cell(row=r, column=16).hyperlink]
        self.assertEqual(len(links), len(set(links)), links)

    def test_confere_estoque_na_pagina_do_produto(self):
        import sqlite3
        loco = fixture("locomotiva_p1.html")
        sebo = fixture("sebo_p1.html")
        esgotado = (b"<html><body><h1>CD INTERPOL - ANTICS</h1><p>Produto esgotado. "
                    b"Clique aqui para ser avisado</p></body></html>")
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": loco, "cds/?sort_by": sebo,
                           "pd-bb22c3-cd-interpol-antics": esgotado})
        with mock.patch.object(cli, "_caminho", self.caminho), mock.patch("builtins.print") as p:
            saida = cli.rodar(self.config, buscar, "2026-12-13", self.pasta, self.pasta)
        # Conta só o que esgotou na conferência (o Interpol), não os candidatos todos
        self.assertTrue(any(re.match(r"Estoque: 1 de \d+ estavam esgotados", str(c.args[0]))
                            for c in p.call_args_list if c.args), p.call_args_list)
        compra = load_workbook(saida)["Compra do mês"]
        interpol = [r for r in compra.iter_rows(min_row=6, values_only=True) if r[0] == "Interpol"]
        self.assertTrue(interpol)
        self.assertNotIn("Locomotiva", [r[2] for r in interpol])  # sobrou o do Sebo
        self.assertTrue(any("pd-bb22c3" in u for u in buscar.chamadas))
        db = sqlite3.connect(os.path.join(self.pasta, "historico.sqlite"))
        self.assertEqual(db.execute("SELECT disponivel FROM precos WHERE id LIKE 'bb22c3%'"
                                    " OR id = 'bb22c3'").fetchone()[0], 0)

    def _exportacoes_de_musica(self):
        import json as _json
        import plistlib
        pasta = os.path.join(self.pasta, "musica")
        os.makedirs(os.path.join(pasta, "Spotify Account Data"))
        faixas = {str(i): {"Artist": "Bloc Party", "Album": "Silent Alarm", "Play Count": 3}
                  for i in range(4)}
        faixas["8"] = {"Artist": "Bloc Party", "Album": "Helicopter - Single", "Play Count": 50}
        faixas["9"] = {"Artist": "Podcast X", "Podcast": True, "Play Count": 99}
        faixas["10"] = {"Artist": "Nirvana", "Album Artist": "Various Artists",
                        "Compilation": True}
        with open(os.path.join(pasta, "Biblioteca.xml"), "wb") as f:
            plistlib.dump({"Tracks": faixas}, f)
        historico = [{"artistName": "Bloc Party", "msPlayed": 200000}] * 5 + \
                    [{"artistName": "Bloc Party", "msPlayed": 1000},
                     {"artistName": "Nirvana", "msPlayed": 200000}]
        with open(os.path.join(pasta, "Spotify Account Data", "StreamingHistory_music_0.json"),
                  "w", encoding="utf-8") as f:
            _json.dump(historico, f)
        with open(os.path.join(pasta, "Spotify Account Data", "YourLibrary.json"),
                  "w", encoding="utf-8") as f:
            _json.dump({"tracks": [{"artist": "Nirvana", "track": "Lithium"}],
                        "albums": [], "artists": []}, f)
        return pasta

    def test_le_apple_music_e_spotify(self):
        from garimpo import musica
        pontos, nomes, avisos = musica.artistas_ouvidos(self._exportacoes_de_musica())
        self.assertEqual(avisos, [])
        self.assertEqual(pontos["bloc party"], 4 * (1 + 3) + 51 + 5)  # biblioteca + plays de 30s ou mais
        self.assertEqual(pontos["nirvana"], 3)  # coletânea conta para o artista da faixa
        self.assertNotIn("various artists", pontos)
        self.assertNotIn(normalizar("Podcast X"), pontos)
        self.assertEqual(musica.principais(pontos, nomes, 10, 300), ["Bloc Party"])

    def test_favoritas_valem_mais(self):
        import plistlib
        from garimpo import musica
        caminho = os.path.join(self.pasta, "b.xml")
        with open(caminho, "wb") as f:
            plistlib.dump({"Tracks": {"1": {"Artist": "Sade", "Loved": True}}}, f)
        self.assertEqual(musica.ler_apple_music(caminho)["Sade"], 6)

    def test_artistas_ouvidos_entram_nos_achados(self):
        from garimpo import musica
        self._exportacoes_de_musica()
        loco = fixture("locomotiva_p1.html")
        sebo = fixture("sebo_p1.html")
        with mock.patch.object(cli, "_caminho", self.caminho):
            cli.rodar(self.config, buscador({"cds-usados-ct-434a0?pageNum=1&": loco,
                                             "cds/?sort_by": sebo}), "2026-12-13",
                      self.pasta, self.pasta)
            loco2 = loco.replace(b"R$ 30,00", b"R$ 15,00")  # Bloc Party baixou bem
            saida = cli.rodar(self.config, buscador({"cds-usados-ct-434a0?pageNum=1&": loco2,
                                                     "cds/?sort_by": sebo}), "2026-12-20",
                              self.pasta, self.pasta)
        linhas = list(load_workbook(saida)["Compra do mês"].iter_rows(values_only=True))
        bloc = [r for r in linhas if r[0] == "BLOC PARTY" or r[0] == "Bloc Party"]
        self.assertTrue(bloc, linhas)
        # Silent Alarm aparece entre os álbuns que você mais ouve (o single fica de fora)
        self.assertEqual(musica_albuns(self.pasta), [("Bloc Party", "Silent Alarm", 16)])
        cabecalho = [i for i, r in enumerate(linhas)
                     if r[0] == "Álbuns que você mais ouve e ainda não tem em CD"][0]
        album = [r for r in linhas[cabecalho:cabecalho + 6] if r[1] == "Silent Alarm"]
        self.assertTrue(album, linhas)
        self.assertEqual(album[0][9], 16)
        # Nas abas das lojas, quantas vezes o artista tocou: 4 x 3 + 50 no Apple Music
        # e 5 plays de 30 s ou mais no Spotify (biblioteca e favoritas não contam)
        aba = list(load_workbook(saida)["Locomotiva - Usados"].iter_rows(values_only=True))
        self.assertEqual(aba[0][3], "Vezes que você ouviu o artista")
        vezes = {r[1]: r[3] for r in aba[1:]}
        self.assertEqual(vezes["BLOC PARTY"] if "BLOC PARTY" in vezes else vezes["Bloc Party"], 67)
        self.assertEqual(musica.vezes_tocadas(os.path.join(self.pasta, "musica"))["nirvana"], 1)

        # Numa planilha antiga, sem a coluna, o comando ouvidos põe ela no fim
        from openpyxl import Workbook
        from garimpo import planilha as pl
        antiga = os.path.join(self.pasta, "antiga.xlsx")
        wb = Workbook()
        ws = wb.active
        ws.title = "Sebo Mosaico"
        ws.append(["Título", "Artista", "Álbum", "Link"])
        ws.append(["CD Bloc Party", "Bloc Party", "Silent Alarm", "Abrir"])
        ws.append(["CD Fulano", "Fulano", "Disco", "Abrir"])
        ws.cell(row=2, column=4).hyperlink = "https://exemplo/bloc"
        wb.save(antiga)
        self.assertEqual(pl.acrescentar_ouvidos(antiga, {"bloc party": 67}), 1)
        ws = load_workbook(antiga)["Sebo Mosaico"]
        self.assertEqual([c.value for c in ws[1]][-1], "Vezes que você ouviu o artista")
        self.assertEqual(ws.cell(row=2, column=5).value, 67)
        self.assertIsNone(ws.cell(row=3, column=5).value)
        self.assertEqual(ws.cell(row=2, column=4).hyperlink.target, "https://exemplo/bloc")
        # De novo, com outra fonte: troca os números na mesma coluna, sem criar outra
        self.assertEqual(pl.acrescentar_ouvidos(antiga, {"bloc party": 512, "fulano": 3}), 2)
        ws = load_workbook(antiga)["Sebo Mosaico"]
        self.assertEqual(ws.max_column, 5)
        self.assertEqual(ws.cell(row=2, column=5).value, 512)
        self.assertEqual(ws.cell(row=3, column=5).value, 3)


    def test_guarda_conforme_le(self):
        import sqlite3
        loco = fixture("locomotiva_p1.html")
        chamadas = {"n": 0}

        def buscar(url):
            chamadas["n"] += 1
            if "pageNum=1&" in url and "usados" in url:
                return loco
            raise KeyboardInterrupt   # você apertou Ctrl+C na página seguinte
        with mock.patch.object(cli, "_caminho", self.caminho), mock.patch("builtins.print"):
            with self.assertRaises(SystemExit):
                cli.rodar(self.config, buscar, "2026-12-13", self.pasta, self.pasta)
        db = sqlite3.connect(os.path.join(self.pasta, "historico.sqlite"))
        self.assertEqual(db.execute("SELECT count(*) FROM precos").fetchone()[0], 4)
        # A rodada interrompida não vale como rodada anterior
        self.assertIsNone(db.execute("SELECT fim FROM rodadas").fetchone()[0])
        self.assertEqual([f for f in os.listdir(self.pasta) if f.endswith(".xlsx")], [])

    def test_sem_duplicados(self):
        # O mesmo produto nas listas de usados e de novos entra uma vez só
        loco = fixture("locomotiva_p1.html")
        buscar = buscador({"pageNum=1&": loco})
        with mock.patch("builtins.print"):
            itens = cli.coletar(buscar, 5)
        ids = [(a.loja, a.id) for a in itens]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len([i for i in ids if i[0] == "locomotiva"]), 4)

    def test_mesmo_dia_conta_uma_vez(self):
        from garimpo.historico import Historico
        loco = fixture("locomotiva_p1.html")
        hist = Historico(os.path.join(self.pasta, "h.sqlite"))
        a = list(lojas.listar_locomotiva(buscador({"pageNum=1&": loco}), 5, ["usados"]))[0]
        for preco in (30.0, 30.0):
            r = hist.abrir_rodada(["locomotiva"])
            a.preco = preco
            hist.gravar(r, a, "2026-12-13")
            hist.salvar()
            hist.fechar_rodada(r, 1)
        self.assertEqual(hist.resumo_por_anuncio()[(a.loja, a.id)]["precos"], [30.0])
        hist.fechar()

    def test_csv_parcial_separado_por_ponto_e_virgula(self):
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": fixture("locomotiva_p1.html"),
                           "cds/?sort_by": fixture("sebo_p1.html")})
        with mock.patch.object(cli, "_caminho", self.caminho), mock.patch("builtins.print"):
            cli.rodar(self.config, buscar, "2026-12-13", self.pasta, self.pasta)
        with open(os.path.join(self.pasta, "cds-2026-12-13-lendo.csv"), encoding="utf-8-sig") as f:
            linhas = list(csv.reader(f, delimiter=";"))
        self.assertEqual(linhas[0][:2], ["Loja", "Lista"])
        self.assertTrue(any(r[5] == "22,00" for r in linhas[1:]), linhas)

    def test_max_albuns_na_planilha(self):
        self._exportacoes_de_musica()
        self.config["max_albuns_na_planilha"] = 0
        buscar = buscador({"cds-usados-ct-434a0?pageNum=1&": fixture("locomotiva_p1.html"),
                           "cds/?sort_by": fixture("sebo_p1.html")})
        with mock.patch.object(cli, "_caminho", self.caminho), mock.patch("builtins.print"):
            saida = cli.rodar(self.config, buscar, "2026-12-13", self.pasta, self.pasta)
        linhas = list(load_workbook(saida)["Compra do mês"].iter_rows(values_only=True))
        cabecalho = [i for i, r in enumerate(linhas)
                     if r[0] == "Álbuns que você mais ouve e ainda não tem em CD"][0]
        self.assertFalse([r for r in linhas[cabecalho:cabecalho + 6] if r[1] == "Silent Alarm"])

    def test_teste_nao_guarda_pagina_com_cds(self):
        buscar = buscador({"pageNum=1&": fixture("locomotiva_p1.html"),
                           "cds/?results_only": fixture("sebo_p1.html")})
        pasta_debug = os.path.join(self.pasta, "debug")
        with mock.patch("builtins.print"):
            problemas = cli.teste(buscar, pasta_debug)
        self.assertEqual(problemas, 0)
        self.assertFalse(os.path.exists(pasta_debug))
        # Cada lista pede só a primeira página, uma vez
        self.assertEqual(len(buscar.chamadas), 3, buscar.chamadas)

    def test_teste_guarda_html_quando_nao_acha(self):
        buscar = buscador({})
        with mock.patch("builtins.print"):
            problemas = cli.teste(buscar, os.path.join(self.pasta, "debug"))
        self.assertEqual(problemas, 3)
        # Guarda a página de cada lista que veio sem nenhum CD, sem pedir de novo à loja
        self.assertEqual(len(os.listdir(os.path.join(self.pasta, "debug"))), 3)
        self.assertEqual(len(buscar.chamadas), 4, buscar.chamadas)  # o Sebo tenta 100 e depois 20


class TestLastfm(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.pasta)

    def _api(self, pedidos):
        paginas = {
            1: {"topartists": {"artist": [{"name": "Franz Ferdinand", "playcount": "843"},
                                          {"name": "Beyoncé", "playcount": "120"}],
                               "@attr": {"page": "1", "totalPages": "2"}}},
            2: {"topartists": {"artist": {"name": "Nirvana", "playcount": "5"},
                               "@attr": {"page": "2", "totalPages": "2"}}},
        }

        def buscar(params):
            pedidos.append(params)
            return paginas[params["page"]]
        return buscar

    def test_le_todas_as_paginas_e_guarda(self):
        from garimpo import lastfm
        pedidos = []
        with mock.patch.dict(os.environ, {"LASTFM_API_KEY": "chave-de-teste"}), \
                mock.patch("builtins.print"), mock.patch("time.sleep"):
            vezes = lastfm.vezes_por_artista(self.pasta, "x_lipe_x", "2026-12-12",
                                             buscar=self._api(pedidos))
        self.assertEqual(vezes[normalizar("Franz Ferdinand")], 843)
        self.assertEqual(vezes[normalizar("Beyonce")], 120)
        self.assertEqual(vezes["nirvana"], 5)
        self.assertEqual([p["page"] for p in pedidos], [1, 2])
        self.assertEqual(pedidos[0]["user"], "x_lipe_x")
        self.assertEqual(pedidos[0]["period"], "overall")

        # Até 7 dias depois, usa o arquivo guardado sem chamar a API
        pedidos2 = []
        with mock.patch("builtins.print"):
            vezes2 = lastfm.vezes_por_artista(self.pasta, "x_lipe_x", "2026-12-18",
                                              buscar=self._api(pedidos2))
        self.assertEqual(pedidos2, [])
        self.assertEqual(vezes2, vezes)

    def test_sem_last_fm_usa_o_apple_music(self):
        from garimpo import lastfm
        pasta = os.path.join(self.pasta, "musica")
        os.makedirs(pasta)
        with mock.patch.dict(os.environ, {"LASTFM_API_KEY": ""}), mock.patch("builtins.print"), \
                mock.patch.object(lastfm, "scrobbles_pelas_paginas",
                                  side_effect=OSError("sem internet")), \
                mock.patch.object(cli.musica, "vezes_tocadas", return_value={"nirvana": 1}):
            vezes = cli._vezes_que_ouviu({"lastfm": {"usuario": "x_lipe_x"}}, pasta)
        self.assertEqual(vezes, {"nirvana": 1})

    def test_paginas_publicas_sem_chave(self):
        from garimpo import lastfm

        def pagina(linhas, ultima):
            corpo = "".join(
                f'<tr class="chartlist-row"><td class="chartlist-name"><a href="/music/x">{n}</a></td>'
                f'<td class="chartlist-bar"><span class="chartlist-count-bar">'
                f'<span class="chartlist-count-bar-value">{c}<span class="stat-name"> scrobbles</span>'
                f'</span></span></td></tr>' for n, c in linhas)
            paginas = "".join(f'<li class="pagination-page"><a href="?page={i}">{i}</a></li>'
                              for i in range(1, ultima + 1))
            return f'<table class="chartlist"><tbody>{corpo}</tbody></table>' \
                   f'<ul class="pagination-list">{paginas}</ul>'.encode()
        paginas = {1: pagina([("Franz Ferdinand", "1,843"), ("Beyoncé", "120")], 2),
                   2: pagina([("Nirvana", "5")], 2)}
        pedidos = []

        def buscar(url):
            pedidos.append(url)
            return paginas[int(url.rsplit("=", 1)[1])]
        with mock.patch.dict(os.environ, {"LASTFM_API_KEY": ""}), mock.patch("builtins.print"):
            vezes = lastfm.vezes_por_artista(self.pasta, "x_lipe_x", "2026-12-12",
                                             buscar_pagina=buscar)
        self.assertEqual(vezes[normalizar("Franz Ferdinand")], 1843)
        self.assertEqual(vezes["nirvana"], 5)
        self.assertEqual(pedidos, ["https://www.last.fm/user/x_lipe_x/library/artists?page=1",
                                   "https://www.last.fm/user/x_lipe_x/library/artists?page=2"])

        # Uma página sem artistas (o site mudou): guarda o HTML para conferir
        with self.assertRaises(RuntimeError):
            lastfm.scrobbles_pelas_paginas("x", lambda url: b"<html></html>", self.pasta)
        self.assertTrue(os.path.exists(os.path.join(self.pasta, "lastfm-pagina-1.html")))
        with self.assertRaisesRegex(RuntimeError, "anti-robô"):
            lastfm.scrobbles_pelas_paginas(
                "x", lambda url: b"<html><title>Client Challenge</title></html>", self.pasta)

    def test_lista_salva_tem_prioridade(self):
        from garimpo import lastfm
        with open(os.path.join(self.pasta, "lastfm-artistas.tsv"), "w", encoding="utf-8") as f:
            f.write("posicao\nartista\nplays\n1\tDavid Bowie\t4326\n"
                    "33\tTyler, The Creator\t1029\n133\tFranz Ferdinand\t342\n"
                    "228\tBeyoncé\t170\n")
        with mock.patch("builtins.print"):
            vezes = lastfm.vezes_por_artista(self.pasta, "x_lipe_x", "2026-12-12",
                                             buscar=lambda p: self.fail("não chama a API"),
                                             buscar_pagina=lambda u: self.fail("nem a página"))
        self.assertEqual(vezes[normalizar("Franz Ferdinand")], 342)
        self.assertEqual(vezes[normalizar("Tyler, The Creator")], 1029)
        self.assertEqual(vezes[normalizar("Beyonce")], 170)
        self.assertEqual(len(vezes), 4)

    def test_planilha_quebrada_da_aviso(self):
        import zipfile
        from garimpo import planilha as pl
        quebrada = os.path.join(self.pasta, "quebrada.xlsx")
        with zipfile.ZipFile(quebrada, "w") as z:
            z.writestr("outra-coisa.txt", "oi")
        with self.assertRaisesRegex(ValueError, "não é uma planilha"):
            pl.acrescentar_ouvidos(quebrada, {"nirvana": 1})

    def test_erro_da_api(self):
        from garimpo import lastfm
        with self.assertRaises(RuntimeError):
            lastfm.scrobbles_por_artista("x", "k", buscar=lambda p: {"error": 10,
                                                                   "message": "Invalid API key"})


if __name__ == "__main__":
    unittest.main()
