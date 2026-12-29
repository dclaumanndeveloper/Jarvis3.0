# Arquitetura e fronteiras para desenvolvimento

```text
React/TypeScript
    │ comandos Tauri nomeados (sem token no JS)
    ▼
Rust: anexa-se ao core em segundo plano se ele já estiver vivo; senão inicia o sidecar. Proxy autenticado
    │ HTTP loopback + handshake temporário
    ▼
LocalApiServer → CoreRuntime → capacidades e persistência por projeto
                    │
                    └ proposta → aprovação única → executor → recibo → auditoria
```

## Onde alterar

`server.py` compõe os serviços e publica capacidades. `local_api.py` valida e
roteia as operações do desktop. `runtime.py`, `approvals.py`, `turns.py` e
`receipts.py` definem a autorização e o registro dos efeitos. Não contorne essa
fronteira para "facilitar" uma integração.

Serviços de domínio cuidam de notas, tarefas, reuniões, saúde, memória e MCP.
Arquivos/SQLite pertencem ao workspace do projeto; preferências gerais como
Ollama/voz têm escopo próprio documentado. Persistência deve usar limites,
validação e recuperação. Mudanças de formato precisam considerar `backups.py`.

API serial e workers têm responsabilidades distintas: tarefas longas usam
threads limitadas e filas de recibos drenadas pelo loop da API; workers não
devem escrever no runtime diretamente. Interrupção pode deixar efeito externo
incerto, e nunca autoriza repetir automaticamente.

Frontend usa comandos em `core.ts` ou `invoke` de comandos explicitamente
permitidos no Rust. Não acrescente proxy HTTP genérico, execução de shell livre
ou acesso arbitrário ao filesystem. Dados vindos de modelos/MCP não são código
confiável e continuam sujeitos a revisão e validação de argumentos.

## Critérios para nova capacidade

1. Contrato de entrada, limites, opt-in e estado inicial independente do hardware.
2. Prévia fiel, proposta/confirmar, executor e estados de recibo honestos.
3. Isolamento por projeto, jobs/cancelamento e retomada sem duplicar efeitos.
4. Persistência, auditoria sem segredos e backup/restauração compatíveis.
5. UI localizável, documentação e inventário de paridade atualizados.
6. Evidências separadas de análise estática, testes e execução real.

Não há paridade integral com Jarvis 2.0. O desenvolvimento agentic-first desta
infraestrutura organiza o trabalho dos agentes sobre o código; não transforma
o aplicativo em executor autônomo nem libera suas integrações opcionais.
