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

Esta entrega não executa agendamentos em segundo plano nem recupera todos os
períodos perdidos. Cada nova ocorrência continua exigindo confirmação explícita.
