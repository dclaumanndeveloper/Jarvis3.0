# Lacunas em relação ao OpenJarvis

Levantamento, somente leitura, das funções do [OpenJarvis](https://github.com/open-jarvis/OpenJarvis)
(Stanford Hazy Research / Scaling Intelligence Lab, Apache 2.0) que o Jarvis 3.0 ainda não tem.
Este documento começou como levantamento. Vários itens já têm recorte no 3.0
(conectores, briefing, canais, memória de documentos). O texto abaixo conserva o
levantamento original e **não** afirma validação com contas ou hardware reais.
Cada item novo ainda precisa passar pelo [roteiro de capacidade nova](NEW_CAPABILITY.md).

## Base da comparação

- **OpenJarvis:** branch padrão no commit `9c03f6c` (28/11/2026). Lidos o README, `docs/user-guide`,
  `docs/architecture` e a árvore `src/openjarvis` (módulos, docstrings, registros de motores, canais,
  conectores, ferramentas e agentes). Projetos homônimos menores no GitHub são forks ou outros
  projetos; o pacote `openjarvis` do PyPI aponta para este repositório.
- **Jarvis 3.0:** `main` no commit `3471468` (Fase 16.5), lido contra
  [CAPABILITY_PARITY.md](CAPABILITY_PARITY.md), `packages/core/src/jarvis_core` e os documentos de `docs/`.
- **Método:** busca textual e leitura dos módulos. Uma função conta como "parecida no 3.0" quando há
  código e documento correspondentes, mesmo que em recorte menor. A busca é triagem: não prova
  equivalência nem que o código do OpenJarvis funciona como documentado.

## Diferença de filosofia que pesa em quase todos os itens

O OpenJarvis é um framework de agentes autônomos: ferramentas escolhidas e executadas pelo modelo,
agentes agendados e contínuos, e `jarvis ask` aprova chamadas de ferramenta automaticamente.
O Jarvis 3.0 tem como invariante (veja [AGENTS.md](../AGENTS.md)) que nada é executado sem proposta,
confirmação de uso único, recibo e auditoria. Por isso, para vários itens abaixo, o esforço estimado
já considera uma **versão revisada** (proposta e confirmação por efeito), e não a cópia do
comportamento autônomo. Itens que só fazem sentido sem revisão estão marcados como tal.

Legenda de esforço: **P** pequeno (dias, um módulo e um painel), **M** médio (uma fase, novo
armazenamento ou integração externa), **G** grande (várias fases ou mudança de arquitetura).

## As 5 lacunas mais valiosas

1. **Memória de documentos com busca híbrida e pesquisa profunda com citações.** Indexar pastas e
   arquivos (PDF, Markdown, código, Office) em trechos, buscar por BM25 e embeddings fundidos (RRF) e
   responder perguntas em vários saltos citando o trecho. O 3.0 só indexa notas, tarefas, conversas e
   projetos. **M/G.**
2. **Conectores de dados pessoais somente leitura.** Há motor incremental, conectores e
   sincronização ao vivo opt-in de Gmail, Drive e Notion com cofre; contas reais não validadas.
3. **Conversar com o Jarvis por WhatsApp** (e depois Discord/Slack). O Telegram tem envio
   revisado, leitura revisada e canal de conversa pareado opt-in; bot real não validado.
4. **Briefing matinal agendado com áudio.** O briefing agrega fontes já sincronizadas e pode
   ser agendado; o áudio depende do Piper local. Contas reais não validadas.
5. **Ciclo de aprendizado a partir de traces até o ajuste fino LoRA/QLoRA** de um modelo local, que é o
   caminho para o modelo em português do Brasil. O 3.0 só tem propostas revisadas de estilo e padrões
   de uso. **G.**

## Lista completa por área

As áreas estão em ordem de prioridade; dentro de cada uma, as linhas também.

### 1. Memória e conhecimento

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Ingestão de pastas e arquivos | `jarvis memory index <pasta>`: lê arquivos de texto, código e PDF, divide em trechos (512 tokens, sobreposição 64) e pula binários e segredos | Parcial: [document_index.py](../packages/core/src/jarvis_core/document_index.py) indexa pastas locais (texto, código, PDF e Office OOXML) em trechos 512/64 com FTS5, reindexação incremental SHA-256 e remoção sob revisão | M |
| Busca híbrida BM25 + densa (RRF) | Backends SQLite FTS5, BM25, FAISS, ColBERTv2 e fusão por Reciprocal Rank Fusion com pesos | Parcial: [hybrid_search.py](../packages/core/src/jarvis_core/hybrid_search.py) combina SQLite FTS5 `bm25()` e embeddings locais (`Ollama`/`llama.cpp`) por RRF em `/v1/documents/search`, recusando nuvem | P/M |
| Pesquisa profunda com citações | Agente `deep_research`: busca em vários saltos nos documentos indexados e na web e devolve relatório citado | Parcial: [deep_research.py](../packages/core/src/jarvis_core/deep_research.py) faz 1–3 saltos locais + fontes já lidas em `WebResearch` sob revisão prévia com citações literais verificadas vs opinião explícita | M |
| Injeção automática de contexto | Busca os trechos mais relevantes e coloca no prompt a cada turno, com limite de tokens | Parcial por desenho: [context_suggestions.py](../packages/core/src/jarvis_core/context_suggestions.py) ranqueia memória e `DocumentIndex` com teto de tokens em `POST /v1/memory/suggestions`, exigindo aprovação via `/v1/context-proposals` | P |
| Extração automática de fatos | LLM extrai fatos duráveis de cada turno para a memória | Parcial: [fact_extraction.py](../packages/core/src/jarvis_core/fact_extraction.py) extrai candidatos com citação literal de falas do usuário e persiste aceitos/rejeitados sob revisão e confirmação | M |
| Perfil persistente do usuário | Ferramenta que lê e edita `USER.md` | Parcial: [Identidade](IDENTITY.md) editável + [user_profile.py](../packages/core/src/jarvis_core/user_profile.py) em `user-profile.json` com `combined_preface`, bloqueio de segredos e painel em **Sistema** | P |
| Consulta SQL e "grep semântico" | SQL somente leitura sobre a base de conhecimento e varredura de trechos por LLM | Parcial: [knowledge_query.py](../packages/core/src/jarvis_core/knowledge_query.py) oferece SQL `SELECT` somente leitura (`?mode=ro` + `set_authorizer`, `<= 100` linhas) e varredura local limitada de trechos (`<= 20`, sem nuvem) em `/v1/knowledge/sql` e `/v1/knowledge/scan` | P |
| Compressão de sessão | Resume conversas longas para caber no contexto | Parcial por desenho: [session_summary.py](../packages/core/src/jarvis_core/session_summary.py) estima tokens, resume mensagens antigas sob demanda em `POST /v1/conversation/summary` mascarando segredos e preservando `keep_recent` e todo o histórico no SQLite | P |

### 2. Fontes de dados pessoais (conectores)

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Gmail / IMAP | Indexa e-mails (OAuth ou senha de app) para busca e resumo | Parcial: [gmail_connector.py](../packages/core/src/jarvis_core/gmail_connector.py) valida `gmail.readonly` e IMAPS 993 anti-SSRF, faz parsing MIME com detecção de injection e sincroniza/resume em `/v1/connectors/gmail/summary` | M |
| Outlook / Microsoft 365 e-mail | Indexa e-mails do Outlook | Parcial: [outlook_mail_connector.py](../packages/core/src/jarvis_core/outlook_mail_connector.py) exige `Mail.Read`, restringe Graph URL via SSRF, usa cursor delta e resume em `/v1/connectors/outlook/summary` | M |
| Google Drive | Indexa documentos do Drive | Parcial: [gdrive_connector.py](../packages/core/src/jarvis_core/gdrive_connector.py) exige `drive.readonly`, URLs `googleapis.com/drive/v3/` e allowlist explícita de pastas/arquivos, pulando nomes secretos e `> 20 MiB`, em `/v1/connectors/gdrive/files` | M |
| Google Contatos e Google Tasks | Lê contatos e tarefas; um único OAuth cobre Gmail, Agenda, Tasks, Contatos e Drive | Parcial: [google_contacts_tasks.py](../packages/core/src/jarvis_core/google_contacts_tasks.py) valida `contacts.readonly`/`tasks.readonly`, sincroniza via `ConnectorSyncEngine` e exibe tarefas externas lado a lado (`auto_merged: false`) em `/v1/connectors/google/{contacts,tasks}` + painel em **Memória** | P/M |
| Motor de sincronização incremental | Retoma sincronizações com checkpoint, deduplica e anexa arquivos | Parcial: [connector_sync.py](../packages/core/src/jarvis_core/connector_sync.py) persiste checkpoints atômicos por página, deduplicação por hash, anexos limitados, FTS5 (`connectors.sqlite3`) e remoção revisada em `/v1/connectors` | M |
| Notion, Obsidian, Apple Notes | Indexa páginas e cofres de notas | Parcial: [obsidian_connector.py](../packages/core/src/jarvis_core/obsidian_connector.py) (`/v1/connectors/obsidian/sync`), [notion_connector.py](../packages/core/src/jarvis_core/notion_connector.py) (`/v1/connectors/notion/pages`) e [apple_notes_connector.py](../packages/core/src/jarvis_core/apple_notes_connector.py) (`/v1/connectors/apple-notes/import`) | P cada |
| WhatsApp, iMessage, Slack (leitura) | Indexa conversas para busca | Não | M |
| Granola, Dropbox, notificações do GitHub | Notas de reunião, arquivos e notificações | Parcial: [work_connectors.py](../packages/core/src/jarvis_core/work_connectors.py) sincroniza Granola, Dropbox com prefixo autorizado e GitHub Notifications somente leitura em `/v1/connectors/work/items` | P cada |
| Clima, notícias RSS, Hacker News | Dados para o briefing; feeds configuráveis | Parcial: [feeds_connector.py](../packages/core/src/jarvis_core/feeds_connector.py) normaliza clima, RSS/Atom (sem DTD) e Hacker News com guarda SSRF e digest somente leitura em `GET /v1/connectors/feeds/digest` | P |
| Spotify / Apple Music | Histórico e "tocando agora" | Parcial: [music_connectors.py](../packages/core/src/jarvis_core/music_connectors.py) lê histórico e "tocando agora" somente leitura em `POST /v1/connectors/music/snapshot` + controle de mídia do Windows | P |
| Oura, Strava | Sono, prontidão e treinos | Parcial: [health_connectors.py](../packages/core/src/jarvis_core/health_connectors.py) lê sono/prontidão Oura e atividades Strava lado a lado com [Apple Saúde](APPLE_HEALTH.md)/[treinos](WORKOUTS.md) (`auto_merged: false`) em `/v1/connectors/health/overview` | P cada |

### 3. Canais de mensagem (falar com o Jarvis de fora do computador)

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| WhatsApp | Canal via Baileys ou API oficial; o usuário conversa com o agente | Parcial: [whatsapp_channel.py](../packages/core/src/jarvis_core/whatsapp_channel.py) (`/v1/channels/whatsapp*`) suporta tanto API oficial (`graph.facebook.com` + guarda SSRF) quanto ponte Baileys em loopback, com bloqueio de não-donos e gating por autonomia | M/G |
| Discord, Slack, Signal, Matrix, Teams | Canais de conversa com o agente (há cerca de 30 canais no total, incluindo SMS, e-mail, IRC, Mastodon, Zulip, LINE, Feishu) | Parcial (Discord, Slack, Signal, Matrix, Teams): módulos dedicados sobre [messaging_channel.py](../packages/core/src/jarvis_core/messaging_channel.py) (`/v1/channels/{discord,slack,signal,matrix,teams}*`) com bloqueio de não-donos, guarda SSRF/loopback e autonomia (outros ~25 canais seguem fora) | M cada |
| Webchat e webhook | Conversa pelo navegador e entrada por HTTP | Parcial: [webchat_webhook.py](../packages/core/src/jarvis_core/webchat_webhook.py) (`/v1/webchat*` e `/v1/webhook/inbound`) restritos a IP de loopback com token em tempo constante, limite de 32 KiB e filtros de segredo/injection | P/M |
| Sessões entre canais | A mesma conversa continua de um canal para outro | Parcial: [channel_sessions.py](../packages/core/src/jarvis_core/channel_sessions.py) (`/v1/channels/sessions*`) compartilha conversa entre desktop, Telegram, webchat e webhook com isolamento estrito por `profile_id` e backup ZIP | M |
| Telegram como canal de conversa | Bot responde às mensagens | Parcial: [telegram.py](../packages/core/src/jarvis_core/telegram.py) faz envios/leitura revisados e [telegram_channel.py](../packages/core/src/jarvis_core/telegram_channel.py) (`/v1/channels/telegram*`) responde ao dono com bloqueio de não-donos e gating por autonomia | P/M |

Requisito comum: um processo sempre ativo (veja a área 8) e confirmação dos efeitos pedidos por
mensagem, já que o canal é entrada não confiável.

### 4. Agentes e automação

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Briefing matinal com áudio | Agente agendado (cron) que junta e-mail, agenda, saúde e notícias, gera texto e MP3 com TTS e tem rotas de histórico | Parcial: [morning_briefing.py](../packages/core/src/jarvis_core/morning_briefing.py) (`/v1/briefing/morning*`) agrega qualquer subconjunto de e-mail, agenda, saúde, clima e notícias, gera áudio local via Piper (WAV), agenda cron em `scheduler.py` e persiste histórico | M |
| Agendador genérico | Tarefas `once`, `interval` ou `cron` que mandam um prompt a um agente, com pausa, retomada e log | Parcial: [scheduler.py](../packages/core/src/jarvis_core/scheduler.py) persiste tarefas `once`, `interval` e `cron` em `scheduler.json` (`/v1/scheduler*`) com pausa, retomada, log e bloqueio por [autonomia](AUTONOMY.md) convertendo ações não liberadas em propostas | M |
| Orquestrador com escolha de ferramentas | Agente que escolhe e chama ferramentas sozinho em vários turnos | Parcial: [tool_orchestrator.py](../packages/core/src/jarvis_core/tool_orchestrator.py) (`/v1/agents/orchestrator*`) propõe chamadas multi-turno de catálogo fechado exigindo prévia mascarada e confirmação de uso único por turno | M (versão revisada) |
| ReAct e CodeAct | Laço pensamento-ação-observação; agente que escreve e roda Python | Parcial: [react_codeact.py](../packages/core/src/jarvis_core/react_codeact.py) (`/v1/agents/react/step`, `/v1/agents/codeact/*`) implementa laço `pensamento-ação-observação` revisado e execução Python exclusiva no Windows Sandbox descartável (sem fallback no host) | M |
| Agente proativo e monitor contínuo | Roda de madrugada ou continuamente e age com base no comportamento aprendido | Parcial: [scheduled_operators.py](../packages/core/src/jarvis_core/scheduled_operators.py) agenda via `scheduler.py` em modo exclusivamente proposta (`auto_executed: false`) sem ações autônomas | M |
| Operadores autônomos | Manifestos TOML prontos: resumo de notícias, monitor do sistema, curador de conhecimento, pesquisador | Parcial: [scheduled_operators.py](../packages/core/src/jarvis_core/scheduled_operators.py) (`/v1/agents/operators*`) traz os 4 operadores e parser TOML (`tomllib`) exigindo `proposal_only = true` | M |
| Modelos de agentes | Perfis prontos: triagem de caixa de entrada, preparação de reunião, revisor de código, checador de fatos, analista de dados | Parcial: [agent_templates.py](../packages/core/src/jarvis_core/agent_templates.py) + [reviewed_agents.py](../packages/core/src/jarvis_core/reviewed_agents.py) expõem os 5 perfis em `/v1/agents/templates*` com plano visível, sanitização e confirmação individual por etapa | P cada |
| Workflows em grafo | Motor de DAG que encadeia agentes e ferramentas | Parcial: [dag_workflows.py](../packages/core/src/jarvis_core/dag_workflows.py) (`/v1/workflows/dag*`) valida nós/arestas, rejeita ciclos, exige confirmação de uso único do grafo e persiste `dag-workflows.json` no backup | M |
| Agentes híbridos local + nuvem | Minions, Conductor, Advisors: modelo local faz o grosso e a nuvem só ajuda | Parcial: [hybrid_agents.py](../packages/core/src/jarvis_core/hybrid_agents.py) (`/v1/agents/hybrid/*`) mascara segredos/PII, exibe o texto exato enviado para confirmação de uso único e inspeciona retorno da nuvem | M |
| Delegar a agentes de código | Ponte para Claude Agent SDK, OpenCode e OpenHands | Parcial: [code_agent_bridge.py](../packages/core/src/jarvis_core/code_agent_bridge.py) (`/v1/agents/code-bridge*`) valida cópia `.git` isolada, mascara prompts e exige confirmação prévia sem `shell=True` ou retry em timeout | M |
| Protocolo A2A | Expõe agentes em `/.well-known/agent.json` para outros agentes | Parcial: [a2a_protocol.py](../packages/core/src/jarvis_core/a2a_protocol.py) expõe `/.well-known/agent.json` e `/v1/a2a/tasks` restritos a loopback com token Bearer e status `input-required` (sem execução automática) | M |

### 5. Aprendizado e ajuste fino

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Armazenamento e análise de traces | Grava cada execução (prompt, ferramentas, custo, latência, feedback) para análise | Parcial: histórico de execução e recibos, sem o conteúdo dos turnos | M |
| LoRA/QLoRA a partir de traces | Gera pares SFT dos traces e treina adaptadores do modelo local; também SFT e GRPO | Não | G |
| Roteador aprendido | Aprende com os traces qual modelo usar por tipo de pergunta | Parcial: roteamento determinístico somente leitura | M |
| Otimização de prompts e agentes | DSPy, GEPA e ACE otimizam prompts; evolução das configurações de agente | Parcial: propostas revisadas de estilo | M |
| Descoberta de skills | Minera sequências de ferramentas repetidas e propõe skills | Parcial: [padrões do histórico](USAGE_INSIGHTS.md) só contam | M |
| Feedback explícito | Rota e comando para avaliar respostas | Parcial: [response_feedback.py](../packages/core/src/jarvis_core/response_feedback.py) persiste 👍/👎 fora dos turnos em `/v1/feedback` com botões na **Conversa** e inclusão no backup | P |

### 6. Skills

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Catálogo de skills | Skills no padrão agentskills.io viram ferramentas que o agente descobre e usa | Parcial: [skills_catalog.py](../packages/core/src/jarvis_core/skills_catalog.py) (`/v1/skills/catalog*`) converte `SKILL.md` em rascunhos revisados para `plugins.parse_manifest` com `skills-catalog.json` no backup | M |
| Importação de skills | Instala do Hermes Agent, do OpenClaw ou de qualquer repositório GitHub | Parcial: [skills_catalog.py](../packages/core/src/jarvis_core/skills_catalog.py) (`/v1/skills/import/*`) importa com revisão obrigatória do código inteiro, guarda SSRF, análise estática e confirmação única | M |
| Assinatura de manifestos | Ed25519 para skills e agentes | Parcial: [skills_catalog.py](../packages/core/src/jarvis_core/skills_catalog.py) (`/v1/skills/manifest/verify`) reutiliza `ed25519.verify` (RFC 8032) sobre JSON canônico de skills e agentes | P |
| Benchmark de skills | Mede o ganho de cada skill | Parcial: [skills_catalog.py](../packages/core/src/jarvis_core/skills_catalog.py) (`/v1/skills/benchmarks`) compara linha de base vs com skill (`delta_pass_rate`, `delta_score`, `delta_latency_ms`) por projeto | P |

### 7. Ferramentas

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Extração de texto de PDF | Lê PDFs com pdfplumber | Parcial: [leitor passivo local](SECURITY_AND_READING_FOUNDATIONS.md#171-leitor-passivo-de-pdf) apenas com biblioteca padrão (`20 MiB`, até 200 páginas, sem scripts e com recusa de PDF criptografado) | P |
| Navegador automatizado | Playwright com árvore de acessibilidade | Parcial: [a11y_browser.py](../packages/core/src/jarvis_core/a11y_browser.py) (`/v1/browser/a11y/*`) constrói árvore a11y (`e1`..`eN`), aplica guarda SSRF, recusa campos sensíveis e exige confirmação por ação (sem Playwright Chromium) | M |
| Requisição HTTP e consulta a banco | `http_request`, SQL em SQLite e PostgreSQL | Parcial: [http_sql_tools.py](../packages/core/src/jarvis_core/http_sql_tools.py) (`/v1/tools/http/*` com SSRF + confirmação para mutações e `/v1/tools/sql/query` readonly SQLite/PostgreSQL) | P |
| Git, arquivos e patches | Ler, escrever, aplicar diffs e operar Git | Parcial: [git_patch_tool.py](../packages/core/src/jarvis_core/git_patch_tool.py) (`/v1/tools/workspace/*`) faz inspeção confinada e exige diff unificado revisado + trava SHA-256 antes de gravar | P |
| Interpretador de código | Python em subprocesso ou em Docker | Parcial: [media_code_tools.py](../packages/core/src/jarvis_core/media_code_tools.py) (`/v1/tools/code/*`) valida AST e executa apenas via `CodeActSandbox` (Windows Sandbox sem rede) | M |
| Geração de imagem | DALL-E | Parcial: [media_code_tools.py](../packages/core/src/jarvis_core/media_code_tools.py) (`/v1/tools/image/*`) suporta provedor `local` (loopback) ou `cloud` (HTTPS SSRF-guarded) com prévia e confirmação | P |
| Transcrição e fala como ferramentas | Whisper da OpenAI e TTS sob demanda do agente | Parcial: [media_code_tools.py](../packages/core/src/jarvis_core/media_code_tools.py) (`/v1/tools/voice/*`) expõe STT/TTS locais aos agentes via opt-in por projeto e confirmação na síntese | P |
| Clima, câmbio e macroeconomia | APIs de clima e FXMacroData | Parcial: [weather_fx_tools.py](../packages/core/src/jarvis_core/weather_fx_tools.py) (`GET /v1/tools/weather` Open-Meteo e `GET /v1/tools/fx` Frankfurter) somente leitura com cache TTL e SSRF bloqueado | P |

### 8. Infraestrutura, acesso e interface

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Serviço sempre ativo | Daemon/gateway em segundo plano (serviço do sistema) que mantém canais e agendas | Parcial: [always_on_service.py](../packages/core/src/jarvis_core/always_on_service.py) (`/v1/service/always-on*`) controla ativação/desativação por confirmação de uso único, sobrevive a reinício e desliga serviço + autonomia no botão Parar tudo | G |
| API compatível com OpenAI | `/v1/chat/completions`, streaming, agentes, aprovações e conectores por HTTP | Não: o core é loopback com token efêmero, só para o app | M |
| Servidor MCP | Expõe as ferramentas do Jarvis para outros clientes MCP | Não: o 3.0 é só cliente MCP | M |
| Acesso remoto | Túnel Cloudflare e deploy em Docker/nuvem | Não | M |
| Mais motores de IA | vLLM, SGLang, MLX, LM Studio, Exo, LiteLLM (Anthropic, Gemini e outros), Apple Foundation Models, gemma.cpp | Parcial: Ollama, llama.cpp, vLLM, SGLang e LM Studio em loopback, OpenAI e NIM; LiteLLM e demais motores continuam pendentes | P cada |
| Baixar e servir modelo em um comando | `jarvis host` escolhe backend e serve o modelo | Parcial: [instalador de GGUF](GGUF_MODELS.md) e [llama-server](LLAMA_SERVER.md) | P |
| CLI e SDK Python | Linha de comando completa e SDK para scripts | Não | M |
| Cofre de credenciais | `jarvis vault` criptografado | Parecido: cofre do sistema operacional | Sem lacuna |

### 9. Segurança

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Scanner de segredos e dados pessoais | Detecta e mascara chaves, senhas, cartões e e-mails na entrada e na saída do modelo | Parcial: [secret_scanner.py](../packages/core/src/jarvis_core/secret_scanner.py) conectado à entrada/saída de IA e rota `/v1/security/scan-secrets`; falta cobertura global para plugins/logs externos | P |
| Scanner de injeção de prompt | Procura padrões maliciosos em conteúdo lido | Parcial: [prompt_injection.py](../packages/core/src/jarvis_core/prompt_injection.py) aplicado em PDFs, síntese web, composição Etapa 2 e `/v1/security/scan-injection` sem conceder autorização | P |
| Rastreio de contaminação (taint) e guarda de saída | Marca dados sensíveis e bloqueia que saiam do dispositivo | Parcial: revisão do que vai para a nuvem | M |
| Proteção SSRF | Bloqueia IPs privados e metadados de nuvem | Parcial: [ssrf_guard.py](../packages/core/src/jarvis_core/ssrf_guard.py) centraliza HTTPS público, bloqueio de IPs privados/CGNAT/metadata/túneis, pinning DNS e validação de redirects em web/GGUF/navegador | P |
| Sandbox WASM e Docker | Isolamento leve para ferramentas | Parcial: Windows Sandbox para plugins | M |
| Limite de taxa e políticas por capacidade | Limites por ferramenta e identidade | Parcial: [rate_limits.py](../packages/core/src/jarvis_core/rate_limits.py) aplica janela deslizante por minuto/hora por capacidade no `CoreRuntime`, na autonomia e no painel Desktop (identidade multiusuário remota continua fora de escopo) | P |

### 10. Telemetria, custo e avaliação

| Função | O que faz no OpenJarvis | Parecido no 3.0 | Esforço |
| --- | --- | --- | --- |
| Medição de energia e FLOPs | NVIDIA, AMD, Apple e RAPL por consulta | Não | M |
| Custo e economia frente à nuvem | Calcula quanto o uso local economizou | Não | P |
| Latência por token e vazão | ITL, TTFT e throughput por motor | Parcial: [observabilidade](OBSERVABILITY.md) com latência por etapa do turno | P |
| Suíte de avaliações e benchmarks | Avalia agentes e modelos em datasets e publica leaderboard | Parcial: [validação de regressão](REGRESSION_VALIDATION.md) sintética e feedback explícito 👍/👎 por resposta (`response_feedback.py`) fora dos turnos | M |

### Fora de escopo

- **Mineração Pearl** (`jarvis mine`, `jarvis pearl`): mineração de criptomoeda por inferência em GPUs
  H100/H200. Sem relação com o assistente pessoal.
- **Leaderboard e pesquisa de eficiência** (Intelligence Per Watt): objetivo acadêmico do projeto.
- **Aprovação automática de ferramentas** (`jarvis ask`): contraria o invariante de confirmação do 3.0.

## Onde o 3.0 já vai além

Para não ler esta lista como atraso geral: o 3.0 tem funções que não encontrei no OpenJarvis lido, como
recibos e desfazer por ação, reuniões com atas e locutores, visão com câmera e gestos, painel
geoespacial, palavra de ativação treinável, controle de mídia e janelas do Windows, calendários com
edição revisada, perfis multiusuário e backup com prévia.
