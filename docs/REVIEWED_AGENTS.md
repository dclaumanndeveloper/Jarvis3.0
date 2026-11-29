# Agentes revisados (Fase 7)

Este documento descreve os equivalentes do Jarvis 3.0 para os recursos autônomos
do Jarvis 2.0, convertidos integralmente para **propostas revisáveis**, tetos
explicitados e **confirmação individual de uso único** (nenhuma etapa roda, envia
ou altera configurações sozinha).

## 1. Agentes revisados de vários passos (7a)

Em **Tarefas → Agentes revisados de vários passos**:

- **Plano completo visível antes de começar:** o plano declara título, objetivo,
  modo (`research_multihop`, `project_workflow`, `code_review` ou os 5 perfis
  prontos da Fase 21.3: `inbox_triage`, `meeting_prep`, `code_reviewer`,
  `fact_checker` e `data_analyst`), teto de etapas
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

## 2. Monitor operacional de logs e política proativa revisada (7b)

Em **Início → Monitor operacional de logs e sugestões proativas (sob consulta)**:

- **Leitura estritamente sob demanda e sem texto pessoal:** equivalente seguro
  do `HealthMonitorService` e do `ActionPolicyService`, sem loops em segundo
  plano e sem acesso ao texto de notas, conversas ou reuniões. Lê apenas
  contadores, severidades, horários e estado das capacidades locais (`runtime`
  nas últimas 24 h / 7 dias, `tasks`, `productivity`, `agenda`, `plans`,
  `agents`, `plugins` e amostra opcional de `system_info`).
- **Candidatos apenas como propostas:** gera sugestões práticas
  (`inbox_operational_digest`, `start_focus_25`, `task_review_uncertain` e
  `agent_daily_triage`) com prioridade e motivo explícito. Nenhuma sugestão é
  executada ao consultar o monitor; aplicar um candidato exige **Revisar
  sugestão** → confirmação explícita de uso único (com teto de 3 revisões
  pendentes, TTL de 5 minutos, invalidação ao trocar de projeto/restaurar backup
  e transição para `uncertain` sem repetição em exceções pós-despacho).
- **Conversa (somente leitura):** `monitor de logs`, `saúde dos logs` e
  `sugestões proativas` devolvem o resumo dos contadores e candidatos elegíveis
  sem executar alterações.

## 3. Aprendizado proposto e seleção revisada de plugins (7c)

Em **Sistema → Aprendizado proposto e seleção revisada de plugins**:

- **Preferências propostas (`propose_preference`):** propõe ajustes de estilo no
  `IdentityStore` (nome, tom, limites), com revisão de uso único e bloqueio se o
  arquivo `identity.json` mudar depois da prévia (`base_sha`). Nunca altera
  permissões.
- **Rascunhos de lacunas em `plugin_drafts/` (`propose_plugin_draft`):** gera
  apenas arquivos-esqueleto de plugins em `plugin_drafts/` via `plugin_draft` /
  `PluginCatalog`, nunca na pasta `plugins/`, sem carregar nem aprovar código.
- **Seleção determinística (`suggest_plugins`) e por IA (`draft_plugin_call`):**
  exigem que o plugin esteja **aprovado e íntegro por hash** em `plugins/`.
  Plugins novos, alterados (`changed`) ou em rascunho ficam de fora.
  A sugestão por IA trata a resposta JSON do modelo como **dado não confiável**,
  valida comando e tipos exatos via `command_spec` e `validate_arguments`, e
  grava apenas um rascunho em memória (`auto_executed: False`). Perfis cloud
  exibem aviso externo e texto exato enviado; erro pós-envio vira `uncertain`
  sem repetição. Executar exige nova revisão e clique separado
  (`execute_plugin_call`) conferindo novamente o hash SHA-256 e as permissões.

## 4. Perfis prontos de agentes (Fase 21.3)

O módulo [agent_templates.py](../packages/core/src/jarvis_core/agent_templates.py)
oferece cinco perfis prontos compatíveis com `ReviewedAgents.prepare("create_session", ...)`
e expostos em `GET /v1/agents/templates` e `POST /v1/agents/templates/plan`:

- `inbox_triage` (Triagem de caixa de entrada)
- `meeting_prep` (Preparação de reunião)
- `code_reviewer` (Revisor de código)
- `fact_checker` (Checador de fatos)
- `data_analyst` (Analista de dados)

Cada perfil mascara segredos (`mask_secrets`), sinaliza injeção de prompt em contexto
externo (`inspect_untrusted_text`), gera plano visível (`requires_confirmation: true`)
e mantém cada criação de sessão e cada etapa dependentes de confirmação individual.
