# Memória de documentos e conhecimento (Fase 18)

Este documento descreve a indexação local de pastas, busca híbrida, pesquisa profunda com citações,
sugestões de contexto, extração revisada de fatos, perfil editável do usuário, SQL somente leitura
e resumo de sessões longas, preservando todos os invariantes do [AGENTS.md](../AGENTS.md).

## 18.1 Ingestão de pastas e arquivos (`documents`)

- **Módulo:** `packages/core/src/jarvis_core/document_index.py`, banco local `documents.sqlite3`
  (incluído em `LocalBackupService`), rota revisada `/v1/documents` (`api_reviewed.REVIEWED`),
  comando Tauri `documents` e painel recolhível em **Memória → Memória de documentos**.
- **Formatos e limites:** texto, Markdown, código, `.pdf` (via `pdf_reader.py`) e OOXML
  (`.docx`, `.pptx`, `.xlsx` com biblioteca padrão e teto descomprimido de 16 MiB). Limites:
  até 20 pastas, 500 arquivos por pasta, 20 MiB por arquivo e até 400 trechos por arquivo.
- **Chunking e segurança:** trechos de ~512 tokens com sobreposição de 64 tokens; symlinks,
  `.git`/`node_modules`/`.venv`/`.jarvis-vault`, binários e nomes de arquivos secretos
  (`.env*`, `*.pem`, `*.key`, `*secret*`, `*credential*`) são ignorados automaticamente.
  Segredos encontrados no texto são mascarados e cada trecho é analisado por `prompt_injection.py`
  e marcado como `untrusted_content: true`.
- **Reindexação incremental e remoção:** compara SHA-256 por arquivo (pula inalterados, reindexa
  modificados, remove ausentes). Remover uma pasta apaga apenas registros e trechos do índice
  (`doc_folders`, `doc_files`, `doc_chunks` e `doc_chunks_fts`), sem tocar os arquivos originais.

## 18.2 Busca híbrida BM25 + embeddings locais (RRF)

- **Módulo e rota:** `packages/core/src/jarvis_core/hybrid_search.py` (`HybridSearch`, `rrf_fuse`,
  `bm25_search_documents`) e rota somente leitura `POST /v1/documents/search`.
- **Funcionamento:** combina escore léxico BM25 no SQLite FTS5 com similaridade por cosseno sobre
  embeddings locais (`SemanticMemory` com Ollama ou `llama.cpp`), fundidos por Reciprocal Rank
  Fusion com pesos configuráveis.
- **Privacidade e degradação:** recusa explicitamente perfis cloud; quando embeddings locais estão
  desativados, degrada para BM25 puro informando `degraded_reason`. Todo trecho retornado mantém
  `untrusted_content: true`.

## 18.3 Pesquisa profunda com citações verificáveis (`deep_research`)

- **Módulo e rota:** `packages/core/src/jarvis_core/deep_research.py` (`DeepResearch`), capacidade
  revisada `/v1/deep_research` registrada em `api_reviewed.REVIEWED` e exposta via
  `/preview` → `/proposals` → `/v1/note-proposals/{id}/confirm`.
- **Funcionamento e limites:** executa de 1 a 3 saltos limitados (`max_hops` fixado em `1..3`)
  sobre o `DocumentIndex` local e apenas um instantâneo somente-leitura de fontes já lidas em
  `WebResearch`, sem disparar fetch automático externo.
- **Citações e revisão:** cada afirmação do relatório sai classificada como `"cited"` (apenas com
  `quote` literal verificada no texto da fonte e `citation_id`) ou `"opinion"` rotulada sem lastro
  literal. A prévia aplica `secret_scanner` (`include_pii=True`) e `prompt_injection` em todos os
  trechos antes da confirmação.

## 18.4 Sugestão revisada de contexto com teto de tokens

- **Módulo e rotas:** `packages/core/src/jarvis_core/context_suggestions.py` (`suggest_context`),
  rota somente leitura `POST /v1/memory/suggestions` e extensão de `/v1/context-proposals` para
  aceitar `document_chunk_ids` além de `entry_ids` (mantendo limite de 8 itens no total).
- **Teto de tokens e segurança:** limita a lista pelo teto configurável de tokens (`max_tokens`,
  faixa 64–4096, padrão 1024), marca todos os itens com `untrusted_content: true` e expõe sinais
  de `prompt_injection`. Turnos em `/v1/turns` sem `context_id` confirmado nunca injetam contexto
  automaticamente.

## 18.5 Extração revisada de fatos das conversas (`fact_extraction`)

- **Módulo e armazenamento:** `packages/core/src/jarvis_core/fact_extraction.py` (`FactExtractor`),
  arquivo `fact-extraction.json` no workspace do projeto (incluído em `LocalBackupService`), rota
  revisada `/v1/fact_extraction` e consultas somente leitura `GET /v1/facts` e
  `POST /v1/facts/candidates`.
- **Regras e proteção:** analisa apenas mensagens do usuário (`role == "user"`), exige citação
  literal presente na fala original, descarta candidatos com segredos/PII via `secret_scanner` e
  mantém hashes rejeitados (`<= 1000`) para nunca repropor o mesmo fato após rejeição. Limite de
  500 fatos aceitos; aceitar, rejeitar e remover exigem revisão e confirmação.

## 18.6 Perfil editável do usuário ligado à Identidade (`user_profile`)

- **Módulo, Tauri e UI:** `packages/core/src/jarvis_core/user_profile.py` (`UserProfile`),
  arquivo `user-profile.json` em `LocalBackupService`, rota revisada `/v1/user_profile` e leitura
  em `GET /v1/user-profile`, comando Tauri `user_profile` (`user_profile.rs`) e painel em
  **Sistema → Perfil do usuário** (`UserProfilePanel.tsx`).
- **Ligação com a Identidade e segurança:** `combined_preface` combina o texto da `IdentityStore`
  com as preferências do usuário (`<= 2200` caracteres). Qualquer campo com segredo ou PII
  detectado por `secret_scanner` é recusado; salvar ou restaurar padrão exige revisão de uso único.

## 18.7 SQL somente leitura e varredura semântica local (`knowledge_query`)

- **Módulo e rotas:** `packages/core/src/jarvis_core/knowledge_query.py` com as rotas
  `POST /v1/knowledge/sql` (`run_readonly_sql`) e `POST /v1/knowledge/scan`
  (`semantic_scan_chunks`).
- **Travas de SQL somente leitura:** abre `documents.sqlite3` ou `memory.sqlite3` com URI
  `?mode=ro`, ativa `PRAGMA query_only = ON`, instala `set_authorizer` permitindo exclusivamente
  `SELECT`/`READ`/`FUNCTION`, proíbe múltiplas instruções (`;`), limita o retorno a `<= 100`
  linhas e impõe teto de passos via `set_progress_handler`.
- **Varredura local de trechos:** limitada a `<= 20` trechos, recusa perfis cloud e devolve
  cada trecho com `untrusted_content: true` e alertas de `prompt_injection`.

## 18.8 Resumo de sessão longa preservando histórico (`session_summary`)

- **Módulo, Tauri e UI:** `packages/core/src/jarvis_core/session_summary.py`
  (`summarize_session`), rota `POST /v1/conversation/summary`, comando Tauri `session_summary`
  (`response_feedback.rs`) e bloco recolhível **Resumo de sessão longa — preserva histórico**
  acionado sob demanda na **Conversa**.
- **Preservação do histórico e segurança:** estima os tokens da sessão e, acima de
  `token_threshold` com mensagens além de `keep_recent`, resume apenas as anteriores mascarando
  segredos/PII via `secret_scanner` enquanto mantém `keep_recent` verbatim. O histórico
  completo no `messages` SQLite nunca é apagado nem editado (`history_preserved: true`).
