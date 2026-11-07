# Manutenção do índice de memória

Atualização: [regressões dedicadas](REGRESSION_VALIDATION.md) cobrem rollback
congelado e recuperação de erro sem alterar originais. A falta de testes descrita
na entrega original abaixo foi suprida para esses contratos, não para toda a UI.

Em **Memória → Manutenção do índice**, consulte contagem por fonte, exclusões,
retenção e disponibilidade do snapshot anterior. O diagnóstico não envia dados
à IA e não reconstrói o índice por si só.

**Revisar reindexação → Confirmar manutenção** copia o SQLite atual para
`memory-snapshots/previous.sqlite3`, libera eventual congelamento e reconstrói o
índice de notas, tarefas, caderno e até 100 mensagens recentes. Retenção e
exclusões atuais são preservadas. Mantém os limites existentes de 1.000 entradas
e trechos de 1.000 caracteres: não é um índice semântico ou arquivo completo.

**Revisar restauração do índice anterior → Confirmar manutenção** preserva o
índice atual em `pre-rollback.sqlite3`, restaura o anterior e o congela. As
consultas deixam de sincronizar com originais enquanto estiver congelado.
Reindexar libera esse modo. Isso evita que uma consulta desfaça o rollback.

Restaurar índice não restaura nem exclui notas, tarefas ou histórico originais.
Restaura retenção e exclusões do snapshot: pode reapresentar trechos antigos,
inclusive de originais removidos depois da cópia. A UI exige confirmação com
esse aviso. Contextos já confirmados continuam sendo os textos autorizados
anteriormente; a manutenção não autoriza nova inclusão de contexto na IA.

Snapshots ficam no projeto e integram seu ZIP de backup. Reindexar substitui
o snapshot anterior; não há histórico ilimitado. Apenas o arquivo anterior é
restaurável pelo painel. Sem testes nesta entrega por solicitação do usuário;
verificações limitadas a compilação do front-end, sintaxe Python e revisão do diff.
