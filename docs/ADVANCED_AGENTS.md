# Agentes avançados revisados (Fase 23)

Todos os recursos avançados desta fase seguem o contrato do Jarvis 3.0: nenhum
agente escolhe nem dispara efeitos em autonomia irrestrita; toda chamada, código,
operador, fluxo DAG, envio para nuvem, delegação de código ou requisição A2A
passa por prévia visível, mascaramento de segredos e confirmação explícita.

## 23.1 Orquestrador com escolha de ferramentas

O módulo [tool_orchestrator.py](../packages/core/src/jarvis_core/tool_orchestrator.py)
expõe sessões multi-turno limitadas a 10 turnos e catálogo fechado (`DEFAULT_TOOLS`):

- `POST /v1/agents/orchestrator/propose`: exibe ferramenta, argumentos mascarados,
  justificativa e alertas de `prompt_injection`, emitindo token de uso único.
- `POST /v1/agents/orchestrator/confirm`: consome o token, executa o executor
  registrado e grava o turno em `tool-orchestrator.json` (incluído no backup ZIP).
- `GET /v1/agents/orchestrator`: lista catálogo, sessões e limites.

## 23.2 ReAct e CodeAct no Windows Sandbox

O módulo [react_codeact.py](../packages/core/src/jarvis_core/react_codeact.py)
implementa:

- `ReactLoop` (`POST /v1/agents/react/step`): laço `pensamento → proposta → confirmação → observação` limitado a 8 iterações.
- `CodeActSandbox` (`POST /v1/agents/codeact/preview` e `/confirm`): gera `.wsb` sem rede e sem clipboard e executa Python somente via Windows Sandbox descartável (nunca diretamente no host).

## 23.3 Propostas agendadas e operadores TOML

O módulo [scheduled_operators.py](../packages/core/src/jarvis_core/scheduled_operators.py)
oferece os 4 operadores (`news_digest`, `system_monitor`, `knowledge_curator`,
`researcher`) e o parser TOML fechado (`tomllib`):

- `GET /v1/agents/operators`, `POST /v1/agents/operators/run` e
  `POST /v1/agents/operators/parse-toml`.
- Recusa qualquer manifesto TOML com `proposal_only = false`; toda execução
  produz apenas proposta revisável (`auto_executed: false`).

## 23.4 Workflows em grafo (DAG revisado)

O módulo [dag_workflows.py](../packages/core/src/jarvis_core/dag_workflows.py)
(`/v1/workflows/dag*`) valida o grafo inteiro (até 20 nós), bloqueia ciclos por
ordenação topológica de Kahn, exige revisão de uso único antes da execução,
interrompe na primeira falha sem repetição silenciosa e inclui `dag-workflows.json`
no backup ZIP.

## 23.5 Agentes híbridos local + nuvem

O módulo [hybrid_agents.py](../packages/core/src/jarvis_core/hybrid_agents.py)
(`/v1/agents/hybrid/preview` e `/confirm`) mascara segredos/PII via `mask_secrets`,
avisa termos sensíveis antes do envio, exibe o `sent_text` exato para confirmação de
uso único e inspeciona a resposta cloud com `inspect_untrusted_text`.

## 23.6 Delegação a agentes de código em cópia Git isolada

O módulo [code_agent_bridge.py](../packages/core/src/jarvis_core/code_agent_bridge.py)
(`/v1/agents/code-bridge*`) prepara execuções para `claude_agent_sdk`, `opencode`
e `openhands` exclusivamente numa cópia `.git` separada do repositório principal,
sem `shell=True`, com timeout convertido em estado `uncertain` sem repetição automática.

## 23.7 Protocolo A2A em loopback com token

O módulo [a2a_protocol.py](../packages/core/src/jarvis_core/a2a_protocol.py) expõe
`GET /.well-known/agent.json` e `POST /v1/a2a/tasks` estritamente em loopback e
com token Bearer: retorna `auto_execute: false`, lista os 5 perfis revisados como
habilidades e devolve sempre planos em `status: "input-required"` aguardando
confirmação humana.
