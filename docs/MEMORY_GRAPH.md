# Mapa de relações da memória

Em **Memória → Mapa de relações**, o botão **Montar mapa** mostra quais itens da sua memória (notas, tarefas,
trechos de conversa e o caderno do projeto) falam das mesmas coisas. Cobre a parte de **grafo** da linha
"Memória" do [inventário de paridade](CAPABILITY_PARITY.md), com uma diferença deliberada em relação ao 2.0 (abaixo).

## O que é

- **Ligações por palavras em comum**, não por significado. Dois itens se ligam quando compartilham palavras
  **distintivas** (raras no resto da memória) e cada ligação mostra **quais palavras** a originaram.
- **Calculado na hora, sob consulta**: o mapa só é montado quando você clica, a partir do índice de memória que já
  existe (o mesmo da aba Memória, **sem os itens que você excluiu**). Não chama modelo, não usa rede, **não grava
  nada** e não altera nada. Sem atualização automática.
- O resultado leva só **título**, origem, número de ligações e grupo de cada item; **o texto dos itens não sai**
  do índice para o mapa.

## Como as ligações são decididas

| Regra | Valor |
| --- | --- |
| Itens considerados | Até **100** (o limite da lista de memória) |
| Palavras | Sem acento e sem diferenciar maiúsculas, de 4 a 24 letras, sem números sozinhos e sem palavras comuns (português e inglês) |
| Palavra comum demais | Com 10 itens ou mais, uma palavra em mais de 40% deles é ignorada; com 3 a 9, uma palavra presente em **todos** é ignorada |
| Quando liga | Pelo menos **duas** palavras em comum, ou **uma** que apareça em exatamente dois itens (por exemplo um nome próprio) e tenha 5 letras ou mais |
| Peso | Soma do peso de cada palavra (mais rara pesa mais); palavras no título contam 1,5 vez |
| Limites | No máximo **4 ligações por item** e **300** no total; as de maior peso vencem |
| Ordem | Determinística: os mesmos itens sempre dão o mesmo mapa |
| Custo | Orçamento de 200.000 pares, para nunca travar |

Grupos são os conjuntos de itens ligados entre si; itens sem nenhuma ligação aparecem à parte.

## Honestidade sobre o resultado

Sobreposição de palavras **pode ligar itens sem relação** (a mesma palavra com outro sentido) e **deixar de ligar
itens relacionados** (que usam palavras diferentes, ou que só aparecem no texto cortado do índice). É um auxílio para
explorar, não um fato sobre o conteúdo. Por isso a tela repete esse aviso.

## Diferença em relação ao 2.0

O 2.0 guardava um grafo de conhecimento com relações extraídas de frases por padrões ("trabalho na Google", "Ana é
irmã de Carlos") e persistido, e na prática nada o alimentava. O 3.0 **não** extrai fatos nem guarda um grafo: só mostra
a sobreposição de palavras dos itens que você já tem. Extrair relações de pessoas e lugares criaria **dados pessoais
derivados** que você não escreveu, e exigiria persistência, revisão e backup próprios; fica como decisão à parte.

## Interface

O mapa é um desenho em SVG (grupos coesos, cor por origem, tamanho pelo número de ligações; um clique no item destaca
os vizinhos). **O SVG não é o único caminho:** abaixo dele há uma **lista de itens e ligações** navegável por teclado e
leitor de tela, e, ao selecionar um item, a lista das palavras em comum com cada vizinho. Os títulos são exibidos como
texto, nunca como HTML. O desenho é calculado no aplicativo, de forma determinística (sem aleatoriedade).

## Rota

`GET /v1/memory/graph` (somente leitura, exige o token): `{nodes, edges, groups, stats, limits, note}`. Sem índice de
memória, responde `503 memory_unavailable`.

## Evidências

`test_memory_graph.py`: palavras (acento, filtros, forma original), ligação com as palavras que a explicam, limite de
palavra única, palavra comum, determinismo, limites com memória grande, orçamento de pares, entradas vazias ou estranhas,
**nenhum trecho de texto na resposta**, a rota com notas reais (sem escrever arquivo novo, exclusão some do mapa, 401 e
503). `memoryGraphLayout.test.mjs`: layout determinístico, dentro da caixa, sem sobreposição, vizinhos mais próximos,
entradas seguras e 100 nós em poucos milissegundos. `memory-graph.spec.mjs`: nada é calculado até o clique, e a lista
acessível e os títulos como texto. A captura de um grafo de 34 itens foi conferida visualmente.

**Não validado:** memória real e grande, a qualidade das ligações em português real (sinônimos, flexões e gírias não
são tratados), GUI nativa, leitor de tela real, CI e Windows.
