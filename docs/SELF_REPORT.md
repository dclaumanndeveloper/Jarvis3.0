# Estado funcional, autoconhecimento e reflexão (fase 12c)

Na **Visão geral**, **Estado e autoconhecimento do Jarvis** mostra o que o programa consegue dizer
sobre o próprio funcionamento. É calculado **só quando você pede** (**Consultar**), com período de 7 a 90
dias e o fuso do seu computador, **a partir dos mesmos registros** dos [padrões do histórico](USAGE_INSIGHTS.md):
nome da ação, estado, resultado do recibo e horário. Nunca texto de notas, tarefas, conversas ou arquivos.

## Honestidade por desenho

O Jarvis **não sente nada, não tem consciência nem experiências**, e a tela diz isso no topo. O que
o 2.0 chamava de emoções e autoconsciência vira aqui **indicadores com a conta à vista**:

- **Estado funcional.** Cinco indicadores de 0 a 100% sobre como as ações recentes foram, recalculados
  a cada consulta repetindo os eventos em ordem, com decaimento de 8 pontos por evento (como no 2.0):

  | Indicador | Sobe com | Observação |
  | --- | --- | --- |
  | satisfação | ação confirmada com resultado verificado | |
  | entusiasmo | três ou mais sucessos seguidos | zera a sequência numa falha |
  | frustração | ação que falhou | |
  | preocupação | resultado `uncertain` (efeito possível sem confirmação) | |
  | curiosidade | tipo de ação que aparece pela primeira vez na janela | |

  Só aparecem os acima de 10%, cada um com o motivo e a contagem. É um **indicador de operação**, não
  um sentimento. A **dica de tom** (texto curto) só existe quando frustração, preocupação ou entusiasmo
  passam de 60%; é só um texto: entra numa mensagem **apenas** se você usar *Inserir identidade no início da
  mensagem* na conversa com um perfil de IA, onde você o vê, edita e revisa o envio.
- **Autoconhecimento.** Para cada tipo de ação (até 10): tentativas, confirmadas e um **intervalo de
  confiança de 95% (Wilson)** para a taxa de sucesso, com o veredito *costuma dar certo* (limite inferior
  ≥ 70%), *costuma dar problema* (limite superior < 50%), *resultado misto* ou *ainda cedo para dizer*
  (menos de 5 tentativas). Mais uma lista fixa de **limites conhecidos** (por exemplo: não decido nem
  executo nada por conta própria; não tenho memória entre conversas além do que está salvo).
- **Tempo de execução das ações.** Para cada tipo de ação (até 12, as mais lentas primeiro): número de
  execuções, média, mediana, p95 (posto mais próximo) e máximo, mais quantas terminaram `uncertain` ou
  `failed`. Mede só o tempo que o executor levou, de cada ação confirmada, **desde que o Jarvis abriu**, nas
  últimas 200 execuções de cada tipo (até 64 tipos). Fica **só na memória**, vale para todos os projetos (não
  depende da janela de dias) e some ao fechar o app. Não mede nem guarda o conteúdo do que foi pedido, e uma
  ação que não chegou a rodar (capacidade indisponível ou revisão recusada) não entra. Não é o perfil por estágio
  do turno do 2.0 (classificação de intenção, recuperação de contexto, chamada ao modelo).
- **Reflexão.** Texto simples montado de contagens: o que o programa é, quantas ações viu e com quais
  tipos tem pouca experiência. Sem afirmações sobre experiência interna.

## Indicadores de cognição como heurística de uso (Fase 11)

O que o 2.0 chamava de Φ ("informação integrada"), relatório fenomenológico, reflexões existenciais e
estado emocional existe aqui **só como indicadores rotulados**, na mesma consulta, na seção
**Indicadores de cognição (heurística de uso)** e na Conversa (`índice de integração`, `estado operacional`,
`reflexões`, `como você está`; sempre os últimos 30 dias). Cada número traz a conta que o produziu:

- **Índice de integração** (0 a 100) = 100 × **densidade** × **equilíbrio**. Densidade = pares de capacidades
  usadas uma logo depois da outra (até 30 minutos) ÷ pares possíveis, n × (n − 1) ÷ 2. Equilíbrio = entropia de
  Shannon do uso por capacidade ÷ ln(n). Com menos de duas capacidades o índice é 0. A tela mostra n, os pares,
  a densidade, o equilíbrio e a multiplicação. **Não é o Φ da teoria da informação integrada**: descreve só o
  quanto você combina capacidades diferentes de forma equilibrada.
- **Estado operacional** (no lugar do relatório fenomenológico): carga das últimas 24 h contra a média diária
  da janela, confiabilidade (confirmadas ÷ total, com intervalo de Wilson), resultados incertos, capacidade
  mais usada, horário de pico no seu fuso e disjuntores abertos agora (da [observabilidade](OBSERVABILITY.md)).
- **Reflexões por regra** (no lugar das reflexões existenciais): frases fixas escolhidas por regras visíveis
  ao lado de cada frase — nenhuma ação na janela; resultados incertos ≥ 1; falhas ≥ 30% com 5 ou mais ações;
  confirmadas ≥ 90% com 10 ou mais; índice de integração ≥ 50 ou ≤ 10; carga de 24 h ≥ 2 × a média.
- **Estado funcional**: cada indicador agora mostra a regra (decaimento de 0,08 por ação e o quanto cada tipo
  de evento soma). Nada é persistido: tudo é recalculado do zero a cada consulta.

Um teste garante que nenhum desses textos afirma sentir, ter consciência ou experiência. Também não há
aprendizado que altere o comportamento sozinho.

## Garantias

Somente leitura, sob consulta, sem modelo, sem persistência nova, sem rede e **sem poder de ação**: nada
aqui executa, agenda, muda permissão ou autoriza algo. Ações vindas da conversa aparecem como "um comando
da conversa". O histórico é o do projeto aberto (até 5.000 registros da janela).

## API

`GET /v1/self?days=30&zone=America/Sao_Paulo` (token do core; 422 para período ou fuso inválidos). Na
interface, o acesso passa por um comando tipado do desktop.
