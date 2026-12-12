# Garimpo de CDs

Uma vez por semana, lê todos os CDs da **Locomotiva Discos** (usados e novos) e do **Sebo Mosaico**, guarda os preços e monta uma planilha para decidir qual CD comprar no mês.

## O que sai

Cada rodada gera `saidas/cds-AAAA-MM-DD.xlsx` com estas abas:

- **Compra do mês:** os CDs da sua wishlist que estão à venda, do mais barato para o mais caro em relação ao preço de referência. Embaixo, os achados baratos de artistas que você já curte (da wishlist ou da coleção) e que você ainda não tem.
- **Wishlist:** cada CD da wishlist, com a melhor oferta ou "Não está à venda".
- **Esgotados da Locomotiva:** a loja lista primeiro os CDs em estoque e depois os esgotados, cada grupo do mais novo para o mais antigo. O scraper percebe onde começam os esgotados (o número do produto dá um salto para cima) e marca todos dali em diante. Eles continuam no histórico, para servir de referência de preço, mas não entram na compra do mês. Como os preços deles quase não mudam, os esgotados são lidos uma vez por mês (`esgotados_da_locomotiva_a_cada_dias` no config.json); nas outras semanas a leitura para no primeiro esgotado e usa os preços da última leitura completa. Para ler tudo antes disso: `.venv/bin/python -m garimpo rodar --completa`. Na aba Mudanças, um esgotado só aparece quando estava à venda na rodada anterior.

Para ler só uma loja: `.venv/bin/python -m garimpo rodar --so sebo` (ou `--so locomotiva`). A planilha sai como `cds-AAAA-MM-DD-so-sebo.xlsx`, sem apagar a da rodada completa, e a próxima rodada completa compara cada loja com a última vez em que ela foi lida.

A planilha sai sempre completa: o que a rodada não leu (a outra loja, ou os esgotados da Locomotiva fora da rodada do mês) entra com o último preço guardado no histórico. A coluna **Vezes que você ouviu o artista** vem dos seus scrobbles no Last.fm (veja "Last.fm" abaixo). Sem o Last.fm, ela soma os plays do Apple Music (Play Count) e do Spotify (30 s ou mais). Para montar a planilha de novo sem ler as lojas (com a última leitura guardada de cada loja): `.venv/bin/python -m garimpo planilha` (com `--so sebo`, o arquivo sai com o mesmo nome da rodada só do Sebo). Para pôr essa coluna numa planilha que já saiu, sem rodar de novo: `.venv/bin/python -m garimpo ouvidos saidas/cds-AAAA-MM-DD.xlsx` (ela vai no fim das abas das lojas; se a coluna já existe, os números são trocados). A coluna **Preço lido em**, nas abas das lojas, mostra de quando é cada preço, e a aba Compra do mês avisa no topo. O estoque desses CDs não é conferido de novo. Como segurança, ainda abre a página de até 30 CDs da Locomotiva que iriam para a compra do mês (`max_paginas_de_produto` no config.json).
- **Mudanças:** o que chegou, baixou, subiu, esgotou ou saiu das lojas desde a rodada anterior. O que é da wishlist vem primeiro.
- **Locomotiva - Usados**, **Locomotiva - Novos** e **Sebo Mosaico:** tudo o que cada loja tem, com filtro em cada coluna.

## Como ele decide se está barato

1. **Mesmo CD em outro anúncio.** Compara com o mesmo disco nas duas lojas agora e com os anúncios dele que já saíram das lojas. Compara usado com usado, novo com novo, e duplo ou box só com duplo ou box. Prefere comparar importado com importado.
   - **Barato:** 15% ou mais abaixo da referência.
   - **Caro:** mais de 15% acima.
   - **Na média:** o resto.
2. **Sem outro anúncio do mesmo CD**, compara com os CDs parecidos da mesma loja (por exemplo, usados importados do Sebo Mosaico): **Barato para a loja** fica entre os 25% mais baratos, **Caro para a loja** entre os 25% mais caros.
3. Se o preço baixou desde a rodada anterior, a coluna "Por quê" avisa.

O histórico fica em `dados/historico.sqlite`, então a comparação melhora a cada semana. Cada CD entra no histórico assim que é lido: se a rodada parar no meio, o que foi lido fica guardado. Cada anúncio entra uma vez por rodada, e rodar duas vezes no mesmo dia conta só o último preço do dia. Os limites ficam no `config.json`.

## Como usar no Mac

1. **Clone o repositório** e entre na pasta:
   ```bash
   git clone https://github.com/filipepacheco/garimpo-cds.git ~/garimpo-cds
   cd ~/garimpo-cds
   ```
2. **Crie o ambiente** (uma vez só; precisa do Python 3.10 ou mais novo):
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. **Confira se ele lê as lojas.** Lê só a primeira página de cada lista e mostra três CDs de cada:
   ```bash
   .venv/bin/python -m garimpo teste
   ```
   Se alguma lista aparecer com 0 CDs, ele guarda a página em `debug/`. Me mande esse arquivo que eu ajusto a leitura.
4. **Rode de verdade.** As duas lojas são lidas ao mesmo tempo, e na Locomotiva os usados e os novos também. Cada lista recebe no máximo uma página a cada 2 segundos (a Locomotiva, até duas páginas por vez) (`intervalo_entre_paginas_segundos` no config.json). Enquanto lê, os CDs vão entrando em `saidas/cds-AAAA-MM-DD-lendo.csv`, com as colunas separadas por ";" (abra de novo no Excel ou no Numbers para ver os novos). A planilha .xlsx completa, com as avaliações, só sai no fim, quando dá para comparar os preços. No fim o scraper também mostra quanto tempo cada loja e a conferência de estoque levaram:
   ```bash
   .venv/bin/python -m garimpo rodar
   ```
5. **Agende toda semana** (domingo às 10h; se o Mac estiver dormindo, roda quando acordar):
   ```bash
   bash agendar.sh
   ```
   Para tirar: `bash agendar.sh remover`.

## Sua wishlist e sua coleção

- `wishlist.csv`: colunas `artista`, `album`, `estado` (`usado`, `novo` ou `qualquer`), `preco_planilha_antiga`, `notas`. Já vem com as 120 da sua planilha antiga. 18 delas vieram sem artista (a planilha antiga tinha `#VALUE!`); preencha o artista para elas serem achadas com segurança. `S/T` e `2` só são achados com o artista.
- `colecao.csv`: colunas `artista`, `album`, `preco_pago`. Já vem com os 30 CDs da aba Lipe. Serve para os achados não sugerirem o que você já tem.

Dá para editar os dois no Numbers ou no Excel, desde que salve como CSV. O scraper aceita CSV separado por vírgula ou por ponto e vírgula, em UTF-8 ou no formato antigo do Excel. Um preço que não é número (como `#VALUE!`) fica vazio, e a rodada avisa a linha.

## Ajustes no `config.json`

- `orcamento_mensal`: com um valor, a "Compra do mês" marca o que cabe no orçamento, na ordem da lista.
- `frete_estimado`: some um frete por loja ao preço, para comparar o total.
- `limites`: os 15% e os 25% de cima.
- `max_paginas_por_lista`: o máximo de páginas que ele lê em cada lista. Se uma lista chegar nesse limite, ele avisa.
- `max_achados`: quantos achados baratos de artistas que você curte vão para a compra do mês.
- `discogs`: desligado. Para ligar, gere um token pessoal nas configurações de desenvolvedor da sua conta do Discogs, deixe `"ativo": true` e rode com `DISCOGS_TOKEN=seu_token .venv/bin/python -m garimpo rodar`. Aí a "Compra do mês" mostra o menor preço do Discogs em reais. Esse preço não inclui frete de fora nem imposto de importação, e não fica guardado.

## Artistas que você mais ouve (Apple Music e Spotify)

O scraper soma os artistas da sua música aos da wishlist e da coleção. Os achados baratos desses artistas aparecem na compra do mês, com os que você mais ouve primeiro e uma coluna "Vezes que você ouviu". Coloque as exportações na pasta `musica/`, que não vai para o GitHub:

- **Apple Music:** no app Música do Mac, Arquivo > Biblioteca > Exportar Biblioteca, e salve o `.xml` em `~/garimpo-cds/musica/`. Repita de vez em quando para atualizar.
- **Spotify:** na página de privacidade da sua conta no site do Spotify, peça para baixar seus dados. O Spotify manda um zip por email em alguns dias. Descompacte dentro de `~/garimpo-cds/musica/`.

### Last.fm

O Last.fm guarda tudo o que você ouviu desde que ligou o scrobble, em qualquer app, então é a fonte da coluna "Vezes que você ouviu o artista". O usuário fica em `lastfm.usuario` no config.json (`x_lipe_x`).

O scraper lê as páginas públicas da sua biblioteca (`last.fm/user/x_lipe_x/library/artists`), uma a cada 2 segundos, sem cookie e sem login, e só se o robots.txt do Last.fm deixar. Em 12/12/2026 o Last.fm respondeu a essa leitura com uma verificação anti-robô, então o caminho que funciona é a API oficial: crie uma chave grátis em https://www.last.fm/api/account/create e salve em `musica/lastfm_api_key.txt` (ou na variável `LASTFM_API_KEY`). Com a chave, ele usa a API.

Se você salvar uma lista sua em `musica/lastfm-artistas.tsv` (colunas posição, artista e plays, separadas por tab), ela tem prioridade: o scraper não chama o Last.fm. Os artistas fora da lista ficam sem número.

Os números ficam guardados em `musica/lastfm-artistas.json` e são lidos de novo a cada 7 dias (`lastfm.atualizar_a_cada_dias`). Sem chave ou sem internet, o scraper usa o último arquivo guardado, ou o Apple Music.

Os pontos que escolhem os artistas e álbuns da compra do mês continuam vindo do Apple Music e do Spotify.

A compra do mês também ganha a lista "Álbuns que você mais ouve e ainda não tem em CD": os 300 álbuns mais ouvidos da biblioteca (singles, EPs e coletâneas de vários artistas ficam de fora), com a melhor oferta de cada um nas lojas. Os da sua coleção não aparecem.

Entram os artistas com pelo menos 10 pontos, até 300 (`minimo_de_vezes` e `max_artistas` em `musica` no config.json). Entram os álbuns com pelo menos 15 pontos, até 300 (`minimo_por_album` e `max_albuns`). A planilha mostra os 40 primeiros desses álbuns (`max_albuns_na_planilha`). No Apple Music, cada música na biblioteca vale 1 ponto e cada vez que tocou vale mais 1. No Spotify, cada vez que tocou por 30 segundos ou mais vale 1, e um álbum ou artista salvo vale 3.

## Atualizar

```bash
git pull
.venv/bin/pip install -r requirements.txt
```

O `.gitignore` deixa de fora o que fica em `dados/` (histórico e `estado.json`), as planilhas, os logs e a pasta `musica/`, então o `git pull` não mexe neles.

## Testes

```bash
.venv/bin/python -m unittest discover -s tests -t .
```

Os testes usam páginas de exemplo em `tests/fixtures/`, sem internet. O GitHub Actions roda os mesmos testes em cada pull request.
