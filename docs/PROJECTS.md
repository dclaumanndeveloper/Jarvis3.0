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
da IA.

## Contexto do projeto na conversa

Com Ollama habilitado, abra Memória e busque por `projeto` ou por palavras do
caderno. Objetivo, descrição, ponto de parada, próximo passo e cada decisão
aparecem como itens selecionáveis. Notas e tarefas podem ser selecionadas na
mesma busca; as tarefas incluem estado, responsável e etapas.

Selecione os itens, prepare o contexto, revise os trechos e confirme. O contexto
vale somente para a próxima mensagem enviada. A resposta da IA fica marcada
como **IA local · contexto confirmado utilizado**, inclusive no histórico.
Se a resposta usar o fallback determinístico, essa marca não aparece.

O índice mostra trechos de até 1.000 caracteres por item. O contexto aceita
até oito itens e 6.000 caracteres no total; a prévia mostra exatamente os trechos
selecionados. Exclusões do índice continuam respeitadas. Trocar de projeto
reinicia a sessão do core e invalida contextos antigos.
