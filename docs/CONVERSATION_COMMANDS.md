# Comandos locais na conversa

Em **Conversa**, texto digitado ou revisado após transcrição pode consultar
notas, tarefas e agenda sem Ollama. Uma gramática determinística reconhece
pedidos diretos; não executa ferramentas a partir de respostas de modelos,
memória, documentos ou mensagens antigas. Conversa livre continua no responder
existente. Não há roteamento geral por IA nem paridade integral com o 2.0.

## Exemplos e revisão

| Pedido | Resultado |
| --- | --- |
| `minhas tarefas`, `tarefas abertas`, `tarefas concluídas` | Consulta local |
| `minhas notas`, `minha agenda` | Consulta local |
| `buscar notas sobre reunião`, `buscar tarefas sobre relatório` | Busca textual |
| `abrir nota ID` | Conteúdo da nota selecionada |
| `anote minha ideia` | Proposta para criar uma nota |
| `crie uma tarefa para estudar Rust amanhã` | Proposta com título e prazo |
| `conclua tarefa ID`, `exclua tarefa ID`, `exclua nota ID` | Proposta sobre um alvo específico |
| `lembre-me de beber água em 20 minutos`, `criar lembrete água daqui a quinze minutos`, `lembrete reunião amanhã às nove e meia` | Proposta de lembrete local (aceita números e horários falados comuns) |
| `defina o volume para 40`, `silencie o som`, `pausar música`, `tocar música nome` | Proposta de [volume e mídia](MEDIA_CONTROL.md), somente Windows |
| `qual o volume`, `sessões de mídia` | Consulta local, somente Windows |
| `abrir pasta downloads`, `abrir site github`, `tirar print`, `bloquear tela`, `fechar aplicativo chrome`, `esvaziar a lixeira`, `desligar o computador`, `hibernar o computador`, `suspender o computador` | Proposta de [abrir, capturar, bloquear, fechar, esvaziar a lixeira ou desligar](DESKTOP_OPEN.md#fechar-aplicativos), somente Windows |
| `listar plugins`, `comandos do plugin nome`, `executar plugin nome comando chave=valor`, `executar plugin nome comando cmd com chave valor` | Consulta somente leitura dos plugins, ou proposta [revisada](PLUGINS.md#na-conversa) para executar um comando de plugin aprovado |
| `uso de cpu`, `uso de memória`, `espaço em disco`, `informações do sistema` | Consulta local somente leitura ([diagnóstico](SYSTEM_UTILITIES.md)) |
| `status dos agentes`, `agentes ativos`, `listar agentes`, `meus agentes` | Consulta local somente leitura das sessões e telemetria ([Agentes revisados](REVIEWED_AGENTS.md)) |
| `monitor de logs`, `saúde dos logs`, `sugestões proativas` | Consulta local somente leitura de contadores operacionais e candidatos ([Agentes revisados](REVIEWED_AGENTS.md#2-monitor-operacional-de-logs-e-política-proativa-revisada-7b)) |
| `criar timer 5 minutos`, `temporizador de 2 horas` | Proposta de lembrete da agenda `Temporizador de N unidade` ([temporizador](SYSTEM_UTILITIES.md)) |
| `desfazer`, `desfazer a última ação` | Proposta para reverter a última ação confirmada reversível ([Desfazer](#desfazer)) |
| `o que posso desfazer`, `lista de desfazer` | Lista somente leitura do que ainda dá para desfazer, da mais recente para a mais antiga ([Desfazer](#desfazer)) |
| `crie a rotina manhã: minhas tarefas; minha agenda`, `gravar rotina noite` … `parar gravação` | Proposta para salvar uma [rotina de comandos](ROUTINES_AND_HISTORY.md#1-rotinas-de-comandos-planos-com-vários-comandos) |
| `rodar rotina manhã`, depois `aprovar plano da rotina` ou `próximo passo` | Mostra o plano; a aprovação única segue os passos de nível 1; `próximo passo` continua um por vez ([rotinas](ROUTINES_AND_HISTORY.md#1-rotinas-de-comandos-planos-com-vários-comandos)) |
| `quando chegar lembrete com "água" sugira minhas tarefas`, `minhas regras` | Proposta de [regra que só sugere](ROUTINES_AND_HISTORY.md#2-regras-por-evento-só-sugerem) na caixa de entrada, ou lista |
| `histórico de execução`, `o que foi executado` | Consulta somente leitura do [histórico único](ROUTINES_AND_HISTORY.md#3-histórico-único-de-execução) |
| `observabilidade`, `latência do turno`, `estado dos disjuntores`, `registro do jarvis` | Consulta somente leitura da [observabilidade](OBSERVABILITY.md) (só durações e contagens) |
| `índice de integração`, `estado operacional`, `reflexões`, `como você está` | [Indicadores de cognição](SELF_REPORT.md#indicadores-de-cognição-como-heurística-de-uso-fase-11) dos últimos 30 dias, com as fórmulas (heurística de uso, somente leitura) |
| `ajuda comandos` | Formatos disponíveis |

Tarefas aceitam nome exato único ou ID/prefixo único de pelo menos seis
caracteres; nomes ambíguos pedem esclarecimento. Abrir/excluir notas exige ID.
Listas mostram até dez itens e informam quando existem mais. Comandos de agenda
reutilizam os formatos de [agenda local](LOCAL_AGENDA.md), incluindo criar,
cancelar, adiar, reagendar e retomar compromisso.

Com a [autonomia por nível](AUTONOMY.md) ligada (padrão), o que a política libera
roda ao enviar a mensagem: notas e tarefas novas, agenda, lembretes, timers,
rotinas e o desfazer de uma dessas ações (nível 1), e controle do computador ou
plugins se você ligou o grupo (nível 2). A resposta diz "Fazendo sozinho", o
resultado vem logo abaixo e `desfazer` volta. O resto, e tudo enquanto a autonomia
estiver parada ou no teto por hora, segue o cartão descrito a seguir.

Fora da autonomia, escritas não acontecem ao enviar a mensagem. Um cartão mostra a operação e os
dados completos; **Confirmar somente este comando** autoriza uma única ação.
**Descartar comando** invalida a aprovação. `sim` e `confirmo` nunca autorizam
ações. Para alterar o pedido, descarte e envie uma nova mensagem. Consultas e
prévias permanecem no histórico mesmo após descarte; isso não equivale a criar
uma nota ou tarefa. Consulte a política de histórico/backup antes de enviar
conteúdo sensível.

## Planos agendados

`agende todo dia às 08:00 minhas tarefas`, `agende toda segunda às 09:00: abrir pasta downloads`
ou `programe para dias úteis às 18:00 anote revisar o dia` criam um **lembrete
recorrente da agenda** que cita um comando local. É uma decisão deliberada de
contrato, diferente do Jarvis 2.0: **nada é executado no horário**. A agenda entrega
o lembrete na caixa de entrada e o comando só roda quando você o enviar na
Conversa, com a revisão e a confirmação de uso único de sempre.

- Recorrências: `todo dia`, `dias úteis`, `toda segunda` a `todo domingo`, sempre
  com `às HH:MM` no fuso informado.
- O plano contém um único comando local reconhecido, de até 150 caracteres.
  Agendamento, compromisso, timer, lembrete, desfazer, ajuda e confirmações
  ("sim") são recusados; recorrência dentro do comando também.
- Criar o plano é uma proposta da agenda (revisão e confirmação); `desfazer` o
  cancela como qualquer lembrete criado. Perda, pausa e entrega incerta seguem as
  regras da [agenda local](LOCAL_AGENDA.md), sem repetição retroativa.
- Sem persistência nova: o plano é um item comum da agenda e entra no backup dela.

## Desfazer

`desfazer`, `desfaz isso` ou `desfazer a última ação` prepara uma **nova proposta
revisada**, com o mesmo recibo e auditoria dos demais comandos. Com a autonomia
ligada, desfazer uma ação local (nota, tarefa, agenda, rotina) roda sozinho no
nível 1; os demais casos, ou com a autonomia parada, mostram o cartão de
confirmação de uso único. `sim` não confirma.

| Última ação confirmada | A proposta de desfazer |
| --- | --- |
| Criar nota | Excluir essa nota, se o conteúdo não mudou |
| Criar tarefa | Excluir essa tarefa, se ela não mudou desde a criação |
| Concluir tarefa | Reabrir essa tarefa (volta a aberta, com título, prazo, responsável e etapas como estavam), se ela não mudou desde a conclusão |
| Criar lembrete ou compromisso | Cancelar esse compromisso, se ainda estiver ativo |
| Excluir nota | Recriar a nota com o mesmo texto (**novo identificador e nova data de criação**) |
| Excluir tarefa **simples** (aberta, ativa e sem etapas) | Recriar a tarefa com o mesmo título, prazo e responsável (**novo identificador e nova data de criação**) |
| Definir, aumentar ou diminuir o volume | Restaurar o volume visto ao preparar o comando |
| Silenciar ou reativar o som | Voltar ao estado visto ao preparar o comando |

Regras:

- Valem as **últimas cinco** ações confirmadas reversíveis, **nesta sessão**, cada uma por até **15 minutos** a
  partir da sua própria confirmação. `desfazer` propõe sempre a **mais recente**, um passo revisado por vez; ao
  confirmar, a anterior passa a ser a próxima. A lista fica só na memória: reiniciar, trocar de projeto ou restaurar
  um backup a apaga inteira. Não há "refazer": desfazer não é, ele mesmo, desfazível.
- `o que posso desfazer` (ou `lista de desfazer`) mostra essa lista sem criar revisão nem alterar nada, com os
  minutos que restam a cada item. Não pode ser agendada em plano.
- Uma ação mais nova vai para o topo e empurra a anterior para baixo (a sexta mais antiga cai da lista). Se a
  última não for reversível
  (teclas de mídia, abrir, captura de tela, bloqueio, Telegram, excluir uma
  tarefa que não é simples, ou um resultado `uncertain`), **a lista inteira é apagada**: o Jarvis
  nunca pula uma ação irreversível para desfazer uma anterior, nem a oferece depois.
  Um desfazer com resultado `uncertain` ou que falhou também apaga a lista, em vez
  de adivinhar. Um comando que falha sem efeito não conta e preserva todas as entradas.
- Se você confirmar um cartão de desfazer **mais antigo** depois de uma ação nova, só essa entrada sai da lista e
  a ação nova continua no topo; o alvo é conferido de novo na confirmação, como sempre.
- **Excluir** é desfeito **recriando**, não restaurando: o texto da nota (ou o título, o prazo e o responsável da
  tarefa), visto na revisão da exclusão, fica **só na memória** pelos mesmos 15 minutos e é usado para uma proposta
  de criação revisada, como a de `anote` ou `crie uma tarefa`. O item volta com **novo identificador e nova data de
  criação**, e qualquer referência ao identificador antigo (por exemplo um lembrete ou um link) continua apontando
  para o item apagado. Tarefas **concluídas, pausadas, canceladas ou com etapas** não podem ser recriadas fielmente:
  excluí-las apaga a lista do desfazer, como qualquer ação irreversível.
- Nota e tarefa só são excluídas (ou a tarefa reaberta) se estiverem **exatamente como foram criadas ou concluídas**;
  se mudaram ou já sumiram, o pedido é recusado e nada é alterado. O alvo é
  conferido de novo na confirmação.
- O volume restaurado é o visto ao **preparar** o comando original; se ele mudou
  por outro meio entre a revisão e a confirmação, o valor antigo é o que volta.
- Descartar o cartão de desfazer não apaga a entrada: dá para pedir de novo
  dentro dos 15 minutos.
- Ações confirmadas nos painéis **Notas e Tarefas** (criar, concluir, excluir nota ou tarefa simples) entram na
  mesma lista; qualquer outra alteração de nota ou tarefa pelo painel a apaga. Desde a fase 15 também entram ações
  dos painéis **Agenda, Rotinas, Memória e Reuniões**; ações do Telegram e de outros painéis não entram
  ([detalhes](ROUTINES_AND_HISTORY.md#4-desfazer-das-ações-dos-painéis)).
- Salvar uma rotina de comandos ou criar uma regra de sugestão pode ser desfeito (exclusão revisada).

## Datas e limites

O fuso IANA fica visível/editável na conversa. Datas relativas de tarefas usam
esse fuso, não o relógio civil do servidor: hoje, amanhã, depois de amanhã ou
em 1–366 dias. Datas explícitas aceitam `AAAA-MM-DD` ou `DD/MM/AAAA`, sem horário.
Use aspas no título quando palavras como `amanhã` forem literais. Agenda mantém
seu contrato de horários/fusos e a prévia exibe o item e a data resolvida.
Pedidos incompletos, datas inválidas e múltiplas tarefas não são adivinhados.
Notas guardam o restante do texto literalmente, nunca como subcomandos.

A entrada é limitada a 10.000 caracteres. Há no máximo dez revisões nativas
pendentes por projeto, com validade de cinco minutos. O contexto de memória
confirmado não é usado nem consumido por comandos nativos; continua disponível
para a próxima conversa comum. Não há escuta contínua, envio automático da voz,
shell ou ferramentas externas. Várias ações só se compõem como uma
[rotina de comandos](ROUTINES_AND_HISTORY.md), preparada um passo revisado por vez.
Volume, mídia e abertura de pastas, sites e aplicativos têm limites e recibos
próprios, descritos nos guias de cada função.

## Fronteiras e persistência

O core sela os parâmetros em RAM e registra a proposta no runtime. O proxy Rust
retém o token de aprovação; JavaScript recebe somente dados de apresentação e
IDs. A confirmação exige projeto, token e revisão válidos; o executor revalida
capacidade e alvo. Alterar uma tarefa/nota após preparar sua ação invalida o alvo.
O executor existente produz recibo e auditoria. Falha após possível efeito pode
ser `uncertain`; não há repetição automática nem nova confirmação pela UI.

Troca de projeto, restauração e reinício invalidam revisões; carregar o histórico
não as recria. A expiração/descarte revoga a aprovação e registra o cancelamento.
Uma falha ao atualizar histórico não altera um recibo já confirmado.
Não há dependência, tabela ou formato de backup novo: histórico, propostas e
recibos usam o armazenamento atual; nonces/tokens não são restaurados do ZIP.

## Evidências

Testes sintéticos de domínio/API cobrem reconhecimento, consultas, datas/fusos,
ambiguidades, integridade de alvos, uso único, descarte/expiração, isolamento,
restauração, contexto, falhas e recibos incertos. A interface foi exercitada em
Chromium com IPC falso, inclusive clique duplo, resposta atrasada após troca de
projeto e tela estreita. Isso não valida GUI nativa, microfone, Whisper ou Ollama
reais. Compilação Rust depende da matriz Linux/Windows da CI.
