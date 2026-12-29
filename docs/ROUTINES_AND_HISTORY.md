# Rotinas de comandos, regras por evento, histórico de execução e desfazer nos painéis (Fase 8)

Esta entrega cobre a Fase 8 do [roteiro de paridade](PARITY_ROADMAP.md): rotinas gravadas e por evento,
planos com vários comandos, um histórico único de execução e o desfazer das ações dos painéis. Tudo segue
os invariantes do [AGENTS.md](../AGENTS.md): **nada executa sozinho**, cada efeito continua passando por
proposta, confirmação de uso único, executor, recibo e auditoria.

**Divergência deliberada do 2.0:** lá, rotinas e regras rodavam comandos sem supervisão. Aqui, uma rotina
é uma lista que você roda **um passo revisado por vez**, e uma regra só **sugere** na caixa de entrada.

## 1. Rotinas de comandos (planos com vários comandos)

Uma rotina de comandos é uma lista nomeada de **2 a 8** comandos locais da [Conversa](CONVERSATION_COMMANDS.md),
salva no projeto aberto. Não confunda com as **Rotinas** do painel Tarefas, que geram tarefas recorrentes.

| Pedido na Conversa | Resultado |
| --- | --- |
| `crie a rotina manhã: minhas tarefas; minha agenda; defina o volume para 30` | Proposta para salvar a lista (separada por `;` ou quebra de linha) |
| `gravar rotina noite` … `parar gravação` | Grava os comandos que você enviar e, ao parar, prepara a proposta para salvar |
| `cancelar gravação` | Descarta a gravação, nada é salvo |
| `rodar rotina manhã` | Mostra o plano inteiro; **nada é executado** |
| `aprovar plano da rotina` | Autoriza o plano visível uma vez; passos de nível 1 seguem em sequência |
| `próximo passo` | Prepara **só** o próximo passo, como se você o tivesse digitado |
| `parar rotina` | Interrompe; nenhum outro passo é preparado |
| `minhas rotinas de comandos` | Lista somente leitura |
| `exclua a rotina manhã` | Proposta para excluir, se a rotina não mudou desde a revisão |

Regras:

- **Salvar e excluir são propostas** com revisão e confirmação de uso único; o cartão mostra o nome e todos os
  passos. Salvar não executa nenhum passo.
- **Cada passo é um comando comum.** Sem aprovar o plano, `próximo passo` reaproveita a mesma gramática:
  consultas respondem na hora; escritas viram o cartão de sempre. Com `aprovar plano da rotina`, os passos
  de nível 1 seguem em sequência; nível 2 ou 3 para e pede confirmação no aplicativo. Falha ou recibo
  incerto interrompe. Descartar o cartão não roda o passo. Se um passo não puder ser preparado, o Jarvis
  diz por quê. Não há repetição automática de efeito incerto.
- **O que pode ser passo:** qualquer comando local reconhecido de até 150 caracteres, exceto agendamentos
  (`agende …`), desfazer e a lista de desfazer, ajuda, confirmações por texto (`sim`, `confirmo`), negações,
  regras, outra rotina e comandos de gravação ou execução de rotina. Os passos são conferidos ao salvar e de novo
  ao rodar.
- **Gravação:** depois de `gravar rotina NOME`, cada comando reconhecido que você enviar é tratado normalmente
  **e** anotado como passo (o Jarvis avisa "Gravado como passo N"). Pedidos não reconhecidos, esclarecimentos e
  comandos que não podem ser passo não entram. Até 8 passos; a gravação expira em 15 minutos.
- **Agendar uma rotina:** um [plano agendado](CONVERSATION_COMMANDS.md#planos-agendados) pode citar
  `rodar rotina NOME`. No horário só chega o lembrete; você envia o comando e roda os passos um a um.
- Gravação e rotina em andamento ficam **só na memória**: reiniciar, restaurar backup ou descartar tudo as apaga
  (a rotina em andamento expira em 30 minutos sem uso).

## 2. Regras por evento (só sugerem)

| Pedido na Conversa | Resultado |
| --- | --- |
| `quando chegar lembrete com "água" sugira minhas tarefas` | Proposta de regra |
| `quando aparecer alerta de página sugira minhas notas` | Proposta de regra |
| `quando houver prazo de tarefa sugira minhas tarefas` | Proposta de regra |
| `quando chegar mensagem do Telegram com "reunião" sugira minhas tarefas` | Proposta de regra (fase 16.2) |
| `quando houver mudança no calendário sugira minhas notas` | Proposta de regra (fase 16.2) |
| `minhas regras` | Lista somente leitura, com o começo do ID |
| `exclua regra ID` | Proposta para excluir (ID de pelo menos 6 caracteres) |

- Eventos: **lembrete** entregue pela agenda, **alerta de página** dos monitores e **prazo de tarefa** (os
  avisos de prazo que já aparecem na caixa). A palavra entre aspas é opcional (até 60 caracteres) e é procurada no
  título e no texto do item.
- Quando um item visível da caixa de entrada combina com uma regra, aparece ao lado um item
  **"Sugestão: comando"** que diz o que enviar na Conversa. **A regra nunca executa, prepara ou agenda nada**:
  para agir, você envia o comando e o revisa como sempre.
- A sugestão é calculada **ao ler a caixa de entrada**, sem laço em segundo plano, e pode ser resolvida ou adiada
  como qualquer item. Ela some quando o item de origem é resolvido. No máximo 50 sugestões por leitura.
- O comando da regra segue as mesmas restrições de um passo de rotina.

### Gatilhos externos (fase 16.2)

Duas fontes de fora também alimentam regras, **só com o que você já leu ou sincronizou**:

- **Mensagem do Telegram:** as mensagens recebidas que você leu por uma leitura revisada (ficam só na memória).
- **Mudança no calendário:** os eventos que a última sincronização **incremental** do calendário principal trouxe
  como novos, alterados ou removidos (fica só na memória, enquanto a conta está carregada).

Essas mensagens e eventos **não entram na caixa de entrada** e nunca são lidos de novo sozinhos: a regra só acrescenta
a sugestão de texto, como as outras. O texto delas é dado não confiável; a palavra-chave é procurada nele, e o comando
sugerido é sempre o que você escreveu na regra, com a revisão e a confirmação de sempre.

## 3. Histórico único de execução

Em **Visão geral → Histórico de execução e desfazer** (ou `histórico de execução` na Conversa, últimos 7 dias, 10
itens) há uma lista única do que o Jarvis executou no projeto, da mais recente para a mais antiga:

- **Origem:** Conversa (comandos confirmados no cartão), Painel (ações confirmadas nos painéis) ou Automático
  (efeitos que o programa registra sozinho a partir de algo que você já autorizou, como lembretes entregues,
  ocorrências de rotinas de tarefas e serviços em segundo plano já aprovados).
- **Ação e resultado:** o nome da ação (para comandos da Conversa, a ação interna revisada), o estado do recibo
  (`confirmada`, `não concluída`, `incerta`, `iniciada`) e a mensagem do recibo, limitada a 200 caracteres.
- **Filtros:** período (1 a 90 dias), resultado, origem e, opcionalmente, propostas descartadas, expiradas ou que
  falharam antes de executar (escondidas por padrão).
- **Privacidade:** o texto que você digitou ou o conteúdo de notas e tarefas **não** aparece; só a ação, o estado,
  o horário e a mensagem escrita pelo executor. Para efeitos automáticos aparece o resumo escrito pelo programa
  (até 120 caracteres), que pode citar o título de um lembrete ou rotina.
- **Somente leitura e sob consulta:** lido do `runtime.sqlite3` do projeto quando você pede, sem guardar nada novo
  nem repetir nada. Um item **incerto** fica destacado: confira antes de pedir de novo.
- API local: `GET /v1/history?days=&zone=&state=&origin=&include_skipped=&limit=` (até 200 itens; 422 para
  filtros inválidos). Proxy Tauri `execution_history`.

## 4. Desfazer das ações dos painéis

As ações confirmadas nos painéis **Notas** e **Tarefas** agora entram na mesma lista do
[desfazer](CONVERSATION_COMMANDS.md#desfazer) da Conversa (últimas 5, 15 minutos cada, só nesta sessão):

| Ação no painel | `desfazer` propõe |
| --- | --- |
| Criar nota | Excluir a nota, se não mudou |
| Excluir nota | Recriar com o mesmo texto (novo identificador) |
| Criar tarefa | Excluir a tarefa, se não mudou |
| Concluir tarefa | Reabrir, se não mudou |
| Excluir tarefa simples (aberta, ativa, sem etapas) | Recriar com o mesmo título, prazo e responsável (novo identificador) |

- **Desfazer continua sendo uma proposta revisada**, preparada por `desfazer` na Conversa e confirmada no cartão.
  O painel de histórico mostra a lista somente leitura (`GET /v1/undo`, proxy `undo_entries`), sem identificadores
  nem conteúdo, e marca o que veio do painel.
- Qualquer outra alteração confirmada de nota ou tarefa pelo painel (editar título ou prazo, etapas, responsável,
  pausar, cancelar, excluir uma tarefa com etapas ou concluída) **apaga a lista**, como uma ação irreversível na
  Conversa: o Jarvis nunca oferece desfazer algo anterior a uma mudança que ele não sabe reverter.
- O texto da nota ou a tarefa excluída fica **só na memória** pelos 15 minutos, lido logo antes da exclusão.
- Ações de outros painéis (Telegram, Sistema e os demais não listados abaixo) continuam fora da lista e não a alteram.

### Agenda, Rotinas, Memória e Reuniões (fase 15)

| Ação no painel | `desfazer` propõe |
| --- | --- |
| Agenda: criar compromisso | Cancelar o compromisso |
| Agenda: cancelar | Reativar com a data e a mensagem anteriores (reagendamento revisado) |
| Agenda: reagendar, adiar ou ir para a próxima | Voltar para a data anterior; se estava cancelado, cancelar de novo |
| Rotinas: criar rotina | Excluir a rotina, se não mudou |
| Rotinas: excluir rotina | Recriar com o mesmo nome e frequência (novo identificador; o agendamento não volta) |
| Memória: excluir item do índice | Devolver o item ao índice (volta na próxima atualização) |
| Reuniões: salvar transcrição | Excluir a reunião, se não mudou (sem ata, sugestões ou rótulos novos) |
| Reuniões: renomear locutores | Voltar aos rótulos anteriores, se a reunião não mudou |

- Tudo continua sendo **proposta revisada** na Conversa. O compromisso, a rotina ou a reunião precisam estar
  **exatamente como ficaram** depois da ação; se mudaram, o pedido é recusado e nada é alterado.
- Na agenda, a data anterior precisa ainda estar no futuro: um compromisso cancelado cuja data já passou não é
  reativado (o pedido é recusado com a explicação).
- Qualquer outra alteração confirmada nesses três painéis (excluir compromisso, agendar rotina, gerar ata ou
  sugestões, registrar item de reunião) **apaga a lista**, pelo mesmo motivo das notas e tarefas.
- A rotina excluída e os rótulos anteriores ficam só na memória pelos 15 minutos; nada novo é gravado.
- Salvar uma rotina de comandos ou criar uma regra também pode ser desfeito (exclusão revisada, se não mudou).

## Persistência, backup e compatibilidade

- **Novo arquivo:** `command-routines.json` no diretório do projeto, versão 1:
  `{"version": 1, "routines": [{id, name, steps, created_at}], "rules": [{id, event, keyword, command, created_at}]}`.
  Até 20 rotinas, 20 regras e 256 KB. Escrita atômica (arquivo temporário, `fsync`, troca) com releitura: se a
  releitura não confirmar a gravação, o recibo é `uncertain`, sem nova tentativa.
- Formato desconhecido, versão diferente, link simbólico ou item inválido: leitura recusada (*fail-closed*). As
  listas respondem com esclarecimento e a caixa de entrada continua funcionando, só sem sugestões.
- **Backup ZIP:** o arquivo entra no backup e na restauração do projeto. Gravação, rotina em andamento e a lista
  do desfazer nunca entram no backup.
- Histórico e desfazer dos painéis **não criam persistência nova**: o histórico lê o journal existente e o
  desfazer fica na RAM.

## O que não existe

- Execução de uma rotina inteira com um clique, passos em paralelo, condições ou laços.
- Regras que executam, preparam cartões ou disparam em segundo plano; eventos de Telegram, calendários externos ou
  arquivos.
- Desfazer de ações de outros painéis (Telegram, Sistema, Saúde, Visão), de exclusões de compromissos, de
  agendamentos de rotina, de atas e sugestões de reunião, e "refazer".
- Retomada automática de um passo incerto: ele aparece no histórico para você conferir.
- Validação na GUI nativa, no Windows e no CI (Fase 14): veja as evidências no PR.
