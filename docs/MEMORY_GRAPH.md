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
irmã de Carlos") e persistido, e na prática nada o alimentava. O mapa acima continua sem extrair fatos nem guardar nada.
Extrair relações cria **dados pessoais derivados**; por isso, na fase 15.9, isso virou uma função separada, em que
cada fato é revisado antes de ser guardado: veja [Grafo de conhecimento](#grafo-de-conhecimento-fase-159).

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

## Grafo de conhecimento (fase 15.9)

Em **Memória → Grafo de conhecimento**, **Sugerir fatos das notas** lê as suas notas locais e propõe fatos sobre
pessoas, lugares e organizações. Ao contrário do 2.0, **nada é guardado sem a sua confirmação, fato por fato**.

| Regra | Valor |
| --- | --- |
| De onde vem | Só das **notas** do projeto (até 200), nunca de conversas, e-mails ou páginas |
| Como | Frases fixas em português, sem modelo e sem rede: "X trabalha na Y", "X mora em Y", "X estuda na Y", "X faz parte da Y", "X é irmão/mãe/amiga/chefe… de Y", "(Eu) trabalho/moro/estudo em Y", "Minha irmã é a X" |
| Nomes | Palavras com inicial maiúscula (até 4, aceitando "da", "de", "do"); "Hoje", "Ontem" e afins no começo são descartados; "eu" vira **Você** |
| Relações | Lista fixa: trabalha em, mora em, estuda em, faz parte de e cerca de 30 laços (irmão de, mãe de, colega de, chefe de, cliente de…) |
| Sugestões | Até 50 por vez, cada uma com a **frase literal** de origem; sugerir não grava nada |
| Confirmar | Cada fato é uma proposta revisada com a frase de origem. A confirmação relê a nota: se ela mudou (SHA-256), se a frase sumiu ou se as frases fixas não dão mais o mesmo fato, nada é gravado |
| Guardado em | `knowledge-graph.json` no projeto, até 500 fatos, com o backup ZIP (como as notas) |
| Remover | Um clique, sem confirmação: só apaga um fato que você mesmo guardou |
| Arquivo inválido | Preservado como está; a tela mostra o erro e não regrava nada |

A tela lista os fatos guardados e deixa filtrar por pessoa, lugar ou organização. O grafo não entra sozinho na
conversa nem no contexto da IA.

As frases fixas **deixam passar** fatos escritos de outro jeito e podem **ler errado** uma frase ("Ana trabalha na
Acme e Pedro…" vira só Ana → Acme). Por isso cada sugestão mostra a frase de origem e espera a sua revisão.
