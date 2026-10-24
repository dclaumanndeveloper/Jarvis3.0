# Contrato de paridade com Jarvis 2.0

Este documento é o registro de migração. O Jarvis 3.0 não considera uma
capacidade removida por estar ausente do primeiro release: ela permanece
**planejada** até ter substituta testada ou uma decisão de produto aprovada.

| Capacidade do 2.0 | Fonte no 2.0 | Estado no 3.0 | Regra de migração |
| --- | --- | --- | --- |
| Conversa, contexto e turnos | `jarvis/application`, `jarvis/core` | em andamento | conversa determinística, histórico SQLite, UI local e utilitários aritméticos restritos; IA e ações seguem desativadas |
| Comandos e confirmação | `jarvis/commands`, `execution_service.py` | em andamento | fluxo capability → proposta → token → recibo ligado a notas locais, incluindo exclusão confirmada; demais adaptadores reais ainda pendentes |
| Planos, tarefas e rotinas | `jarvis/application/task_*.py` | em andamento | tarefas locais têm prazo, agenda por data, filtros, edição e exclusão confirmadas; rotinas seguem planejadas |
| IA cloud/local/Ollama | `jarvis/ai` | em andamento | Ollama local é opt-in, limitado a loopback, sem ferramentas e com fallback determinístico; IA cloud permanece planejada |
| Memória e RAG | `jarvis/services/memory` | em andamento | índice SQLite local e versionado consulta notas, tarefas e conversas sob demanda; contexto para IA exige seleção, prévia, confirmação e uso único; não há RAG nem embeddings |
| Voz, wake word e TTS | `jarvis/services/voice` | planejada | worker separado do processo principal |
| Visão, câmera e tela | `jarvis/services/vision` | planejada | decodificação e modelos em worker limitado |
| HUD desktop e painéis | `jarvis/hud` | em andamento | Tauri inicia o core local e expõe health/turnos; painéis e recursos do 2.0 ainda pendentes |
| Telegram, calendário, pesquisa e MCP | `jarvis/services/integrations` | planejada | cada integração requer capability e autorização |
| Plugins e skills | `jarvis/services/plugins`, `services/agents` | planejada | fonte, hash e permissão explícitos |
| Saúde, produtividade, projetos e agenda | `jarvis/services/health`, `productivity` | planejada | preservar dados e fluxos antes de ativar UI |
| Backup, restauração e observabilidade | `jarvis/services/storage`, `observability` | em andamento | journal SQLite detecta corrupção e preserva o arquivo; backup/restauração ainda pendentes |

## Critério para marcar uma capacidade como migrada

1. Existe contrato de entrada/saída versionado.
2. Há teste de sucesso, indisponibilidade e cancelamento/falha relevante.
3. Dados existentes possuem caminho de migração ou leitura compatível.
4. A capability pode falhar sem impedir o núcleo de iniciar.
