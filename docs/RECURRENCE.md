# Ocorrências de rotinas

Em Tarefas → Rotinas, use Gerar tarefa e confirme a proposta. Cada rotina
semanal gera no máximo uma tarefa por semana (segunda a domingo); uma mensal,
uma por mês. O prazo da ocorrência é o dia em que a proposta foi preparada.
Os alertas usam esse prazo salvo e reaparecem após reiniciar enquanto a tarefa
estiver aberta. Dispensar um alerta afeta somente a sessão atual.

O registro de ocorrências fica em `tasks/occurrences` no workspace do projeto
e acompanha o backup das tarefas. Excluir uma tarefa não autoriza recriar a
mesma ocorrência. Se a escrita for interrompida após reservar a ocorrência,
a repetição fica bloqueada para evitar duplicação; confira arquivos e auditoria.

## Agendamento autorizado

Em Tarefas → Agendamento de rotinas, selecione a rotina, informe a data inicial
e marque a autorização automática. Revise e confirme a proposta. Para pausar,
desmarque a autorização e confirme. Para retomar, escolha a nova data e autorize.

O core verifica as datas enquanto o aplicativo e aquele projeto estão abertos.
Após gerar a tarefa, avança sete dias ou um mês, preservando o dia original do
mês (dia 31 usa o último dia de meses menores). O backup inclui rotinas e agendas.

Datas anteriores ao dia atual ficam aguardando revisão na lista de próximas
datas. Não existe geração em lote dos períodos perdidos: o usuário revisa a data
e confirma a retomada. Falha de geração pausa a agenda para evitar repetição
incerta. O agendamento não executa comandos externos nem roda com o app fechado.

## Acompanhamento e recuperação

A lista de agendamentos mostra Pronta, Atrasada, Pausada ou Falhou, com o motivo
quando disponível. Tarefas, alertas, auditoria e agendas são atualizados a cada
cinco segundos. Cada tentativa automática registra um recibo na auditoria do
projeto, incluindo falhas.

Em uma agenda atrasada, use **Revisar recuperação desta ocorrência** e confirme
a proposta com o prazo original. Essa ação recupera uma ocorrência, respeitando
a reserva do período, sem autorizar geração em lote. Depois revise a nova data
de retomada no formulário de agendamento. As agendas e reservas acompanham o
backup do projeto; restaurar não remove a proteção contra duplicações.
