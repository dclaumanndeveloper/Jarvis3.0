# Caderno e retomada de projetos

Selecione o projeto no topo. Em **Visão geral → Caderno do projeto**, registre
objetivo, descrição, onde parou e próximo passo. Use Revisar informações e
confirme. Os campos aceitam até 4.000 caracteres cada.

Decisões são registros adicionais com data, preservados ao alterar os demais
campos. Escreva uma nova decisão, revise e confirme. O limite atual é de 500
decisões por projeto. O resumo mostra tarefas concluídas e pendências ativas.

Em **Tarefas → Etapas e progresso**, escolha uma tarefa, informe o responsável
e confirme a atribuição. Um campo vazio remove o responsável. O nome é apenas
um registro local: não envia mensagens nem concede permissões a outra pessoa.

O caderno fica em `project-notebook.json` dentro do workspace ativo. Tarefas
guardam seu responsável no próprio arquivo. Ambos acompanham o backup ZIP;
projetos antigos abrem com campos vazios. Alterações confirmadas ficam na
auditoria. Os campos do caderno não são incluídos automaticamente no contexto
da IA; esta entrega não adiciona envio do caderno à IA.
