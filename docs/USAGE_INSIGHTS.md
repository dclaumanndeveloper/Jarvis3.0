# Padrões do seu histórico (Fase 12a)

Na **Visão geral**, **Padrões do seu histórico** conta o que você confirmou neste projeto e aponta
hábitos, sequências e onde algo deu problema. Esta é a forma do 3.0 para "aprender com o uso":
**contagem simples, sob consulta, que só informa**.

## O que é e o que nunca é

- **Só quando você pede.** Nada roda ao abrir o app, em segundo plano ou por agenda. Cada clique em
  **Calcular padrões** lê os registros e descarta o resultado ao sair da tela.
- **Só rótulos, estados e horários.** A fonte são os registros de aprovação e os recibos que o
  runtime já guarda: nome da ação (por exemplo `notes:create`), se foi confirmada, o resultado
  (`confirmed`, `dispatched`, `failed`, `uncertain`) e a hora. **Nunca** o texto de notas, tarefas,
  conversas ou arquivos.
- **Sem modelo, sem nuvem, sem persistência nova.** É aritmética local; não há arquivo novo, nada
  entra no backup e nada é enviado a lugar nenhum.
- **Não autoriza nem executa.** O resultado é texto para uma pessoa ler. Nada muda configuração,
  agenda ou cria rotina; uma sugestão só vira ação se **você** pedir e passar pela revisão e confirmação
  de uso único de sempre. Também não alimenta nenhum modelo: os padrões não são enviados à IA.

## O que ele procura

Janela de 7 a 90 dias (padrão 30), com o fuso do seu computador. Um padrão só aparece depois de
**três repetições**.

| Tipo | Regra |
| --- | --- |
| Hábitos | Mesma ação em pelo menos 3 dias diferentes, perto da mesma hora (±1 h) e em metade dos dias de uso; ou no mesmo dia da semana em 3 ou mais semanas |
| Sequências | A seguida de B, diferentes, com até 10 minutos de diferença, 3 vezes ou mais |
| Onde deu problema | Uma ação com 3 ou mais usos em que 40% ou mais foram falha ou resultado incerto |
| Revisões que você não confirma | Uma ação com 3 ou mais propostas expiradas ou descartadas, ao menos metade do total |

A tabela mostra as 8 ações mais confirmadas, com os resultados. No máximo 5 achados por tipo.

## Limites honestos

- Ações vindas da **conversa** aparecem como "um comando da conversa" (`commands:apply`): o registro
  não diz se era nota, tarefa ou volume. Os painéis (Notas, Tarefas, Agenda, Telegram...) têm nome próprio.
- O histórico é o do **projeto aberto** e vai até 5.000 registros da janela; não há aprendizado entre projetos.
- Só enxerga o que foi aprovado ou descartado; não vê o que você fez fora do Jarvis.

## API

`GET /v1/insights?days=30&zone=America/Sao_Paulo` (token do core, somente leitura). Dias fora de 7 a 90
ou fuso inválido retornam 422. Na interface, o acesso passa por um comando tipado do desktop; o
JavaScript não recebe a URL nem o token do core. Veja também [agentes revisados](REVIEWED_AGENTS.md)
para o monitor operacional de logs sob consulta e sugestões proativas revisadas.
