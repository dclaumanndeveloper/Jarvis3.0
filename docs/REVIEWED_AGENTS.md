# Agentes revisados (Fase 7)

Este documento descreve os equivalentes do Jarvis 3.0 para os recursos autônomos
do Jarvis 2.0, convertidos integralmente para **propostas revisáveis**, tetos
explicitados e **confirmação individual de uso único** (nenhuma etapa roda, envia
ou altera configurações sozinha).

## 1. Agentes revisados de vários passos (7a)

Em **Tarefas → Agentes revisados de vários passos**:

- **Plano completo visível antes de começar:** o plano declara título, objetivo,
  modo (`research_multihop`, `project_workflow` ou `code_review`), teto de etapas
  (1 a 6), teto de tempo (5 a 60 minutos) e a lista ordenada de etapas permitidas.
- **Confirmação individual por etapa:** criar a sessão apenas persiste as etapas
  como pendentes (`reviewed-agents.json`, incluído no backup ZIP por projeto).
  Executar cada passo exige nova revisão, confirmação de uso único e respeita o
  orçamento de etapas e tempo.
- **Persistência durável antes de executar:** antes de chamar qualquer executor
  (`notes`, `tasks`, `projects`, `plugins` aprovado por hash ou `subquestion_analysis`),
  o passo é gravado em disco como `running`. Queda ou interrupção convertem o
  estado em `uncertain` na inicialização/restauração (`recover()`), bloqueiam
  repetição automática e exigem reconhecimento explícito antes de prosseguir.
- **Rascunho opcional por IA:** a saída do modelo é validada contra a lista
  fechada de tipos de etapa (sem `plugin_call`) como **dado não confiável** e
  permanece apenas em memória até revisão. Perfis em nuvem exibem alerta externo e
  o texto exato enviado; erro pós-envio vira `uncertain` sem retry.
- **Cancelamento e consulta:** **Cancelar sessão** bloqueia imediatamente novas
  etapas; na Conversa, `status dos agentes` exibe contagens e latência média por
  etapa em modo somente leitura.
