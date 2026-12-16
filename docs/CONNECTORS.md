# Conectores pessoais somente leitura (Fases 19–20)

Este documento descreve o motor incremental de sincronização e os conectores pessoais somente
leitura do Jarvis 3.0, seguindo todos os invariantes do [AGENTS.md](../AGENTS.md).

## Princípios obrigatórios

- **Somente leitura por padrão:** escopos OAuth e endpoints aceitos permitem exclusivamente leitura;
  pedidos de escrita/envio são recusados na validação.
- **Sem credenciais em disco, JSON ou backup:** `connectors.sqlite3` armazena apenas metadados de
  conectores, checkpoints de cursor e cópias sanitizadas dos itens sincronizados; tokens e senhas
  ficam restritos ao cofre do sistema operacional.
- **Dados não confiáveis:** todo item sincronizado recebe `untrusted_content: true`, passa por
  mascaramento de segredos via `secret_scanner.py` e é analisado por `prompt_injection.py`, nunca
  disparando ações sozinho.

## 19.1 Motor de sincronização incremental (`connectors`)

- **Módulo e banco:** `packages/core/src/jarvis_core/connector_sync.py` (`ConnectorSyncEngine`),
  banco SQLite FTS5 `connectors.sqlite3` no workspace (incluído em `LocalBackupService`), rota
  revisada `/v1/connectors` (`api_reviewed.REVIEWED`) e busca `POST /v1/connectors/search`.
- **Checkpoints, deduplicação e remoção:** grava o cursor de checkpoint ao fim de cada página em
  transação atômica; retoma sem duplicar por `(connector_id, external_id)` + `content_hash`, limita
  anexos (<= 5 por item, <= 2 MiB, pulando `.env`/`.pem`/`.key`/executáveis) e, ao remover um
  conector, apaga todos os itens, anexos e entradas FTS5 associados.

## 19.2 Gmail / IMAP somente leitura (`gmail_connector`)

- **Módulo e rota:** `packages/core/src/jarvis_core/gmail_connector.py` (`validate_gmail_scopes`,
  `validate_imap_host`, `parse_mime_email`, `sync_gmail_pages`, `sync_imap_pages`,
  `summarize_inbox`) e rota somente leitura `POST /v1/connectors/gmail/summary`.
- **Segurança:** aceita exclusivamente `gmail.readonly` (recusa `gmail.send`/`gmail.modify`) e
  exige IMAPS porta `993` validada pela guarda SSRF (`ssrf_guard`). E-mails MIME passam por
  `secret_scanner` e `prompt_injection` antes de gravar no `ConnectorSyncEngine`.

### Rascunho no Gmail (`gmail_draft`) — núcleo, ainda sem conexão

- **Estado:** parcial. Existe o executor (`packages/core/src/jarvis_core/gmail_draft.py`, capacidade
  `gmail_draft`, nível 3: sempre confirma), mas **nada o liga ainda**: não há rota, tela, Rust nem
  conta conectada. Sem conexão, confirmar devolve `failed` com `execution_skipped` e nada sai do computador.
- **O que faz:** uma escrita revisada de uso único que cria **um rascunho** na pasta Rascunhos
  (`drafts.create`) e relê o rascunho (`drafts.get`) para só então declarar `confirmed`. Queda, tempo
  esgotado ou resposta que não confere vira `uncertain`, sem nova tentativa; recusa 4xx vira `failed`.
- **O que não faz:** não envia. Não existe chamada de envio; a única URL aceita é a de rascunhos (POST só na
  URL exata, GET só com id validado) e os testes cobrem `drafts/send` e `messages/send`. O usuário revisa e
  envia pelo próprio Gmail.
- **Limites:** 1 a 5 destinatários com endereço simples, assunto de uma linha (até 200), texto até 20.000
  caracteres, sem caracteres de controle (barra injeção de cabeçalho). Segredos detectados pelo
  `secret_scanner` recusam o rascunho (só o tipo é dito, nunca o valor). Até 3 revisões pendentes, 5 min.
- **Permissão que falta (decisão do usuário):** o Google só cria rascunho com `gmail.compose`, escopo que
  **também permite enviar**. Hoje `validate_gmail_scopes` recusa esse escopo e o leitor continua
  `gmail.readonly`; nenhuma conexão com `gmail.compose` existe. Pedir esse consentimento é uma decisão
  separada do usuário e exige o fluxo OAuth próprio (cofre, revisão do que sai, revogação).
- **Persistência:** nenhuma; as revisões ficam só em RAM.

## 19.3 E-mail do Outlook / Microsoft 365 somente leitura (`outlook_mail_connector`)

- **Módulo e rota:** `packages/core/src/jarvis_core/outlook_mail_connector.py`
  (`validate_outlook_scopes`, `validate_graph_url`, `normalize_graph_message`,
  `sync_outlook_delta`, `summarize_outlook_inbox`) e `POST /v1/connectors/outlook/summary`.
- **Segurança:** aceita apenas escopo `Mail.Read` (recusa `Mail.Send`/`Mail.ReadWrite`), restringe
  chamadas a `https://graph.microsoft.com/v1.0/...` via `ssrf_guard` e usa cursores
  `@odata.nextLink`/`@odata.deltaLink` no `ConnectorSyncEngine`.

## 19.4 Google Drive somente leitura (`gdrive_connector`)

- **Módulo e rota:** `packages/core/src/jarvis_core/gdrive_connector.py`
  (`validate_gdrive_scopes`, `validate_gdrive_url`, `sync_gdrive_authorized`,
  `list_synced_drive_files`) e `POST /v1/connectors/gdrive/files`.
- **Segurança:** exige `drive.readonly` / `drive.metadata.readonly`, restringe endpoints a
  `https://www.googleapis.com/drive/v3/...`, exige lista explícita de pastas ou arquivos
  autorizados (`allowed_folder_ids` / `allowed_file_ids`) e pula nomes secretos e arquivos `> 20 MiB`.

## 19.5 Google Contatos e Google Tasks somente leitura (`google_contacts_tasks`)

- **Módulo, rotas, Tauri e UI:** `packages/core/src/jarvis_core/google_contacts_tasks.py`, rotas
  `GET /v1/connectors/google/contacts` e `GET /v1/connectors/google/tasks`, comando Tauri
  `connectors` (`connectors.rs`) e painel **Memória → Conectores pessoais** (`ConnectorsPanel.tsx`).
- **Segurança e separação:** aceita apenas `contacts.readonly` e `tasks.readonly`, restringe URLs
  a `people.googleapis.com` e `tasks.googleapis.com` e retorna tarefas externas lado a lado em
  `list_tasks_side_by_side` (`auto_merged: false`) sem mesclar em `LocalTaskExecutor`.

## 20.1 Obsidian local (`obsidian_connector`)

- **Módulo e rota:** `packages/core/src/jarvis_core/obsidian_connector.py` (`sync_obsidian_vault`) e
  `POST /v1/connectors/obsidian/sync`.
- **Segurança e recursos:** lê apenas `.md` em pasta absoluta (sem symlinks), pula `.obsidian/`,
  `.git/`, nomes secretos e arquivos `> 5 MiB`, extrai frontmatter + `[[wikilinks]]`, mascara
  segredos e grava no `ConnectorSyncEngine` com deduplicação incremental por hash.

## 20.2 Notion somente leitura (`notion_connector`)

- **Módulo e rota:** `packages/core/src/jarvis_core/notion_connector.py`
  (`validate_notion_url`, `sync_notion_authorized`, `list_synced_notion_pages`) e
  `POST /v1/connectors/notion/pages`.
- **Segurança:** restringe chamadas a `https://api.notion.com/v1/...` via `ssrf_guard`, exige lista
  explícita de `allowed_page_ids` ou `allowed_database_ids`, mascara segredos e sinaliza injeções.

## 20.3 Apple Notes via exportação local (`apple_notes_connector`)

- **Módulo e rota:** `packages/core/src/jarvis_core/apple_notes_connector.py`
  (`sync_apple_notes_export`) e `POST /v1/connectors/apple-notes/import`.
- **Segurança:** aceita pasta ou pacote `.zip`/`.json`/`.html`/`.txt`/`.md` local (compatível com
  Windows), bloqueia symlinks, path traversal `..` em ZIP, arquivos secretos e teto descomprimido
  de 16 MiB.

## 20.4 Granola, Dropbox e notificações do GitHub (`work_connectors`)

- **Módulo e rota:** `packages/core/src/jarvis_core/work_connectors.py`
  (`sync_granola_notes`, `sync_dropbox_authorized`, `sync_github_notifications`, `list_work_items`)
  e `POST /v1/connectors/work/items`.
- **Segurança:** Dropbox exige `allowed_prefixes` explícito, nomes não secretos e `<= 20 MiB`;
  notificações do GitHub aceitam apenas `notifications`/`read:user` e URLs em `api.github.com/`.

## 20.5 Clima, RSS/Atom e Hacker News (`feeds_connector`)

- **Módulo e rota:** `packages/core/src/jarvis_core/feeds_connector.py` (`parse_rss_or_atom`,
  `normalize_weather_snapshot`, `normalize_hn_items`, `sync_feeds`, `briefing_feed_digest`) e
  `GET /v1/connectors/feeds/digest`.
- **Segurança:** valida URLs via `ssrf_guard`, bloqueia DTD/ENTITY em XML RSS/Atom, remove tags
  HTML/scripts e marca todos os itens com `untrusted_content: true` e alertas de injection.

## 20.6 Spotify e Apple Music somente leitura (`music_connectors`)

- **Módulo e rota:** `packages/core/src/jarvis_core/music_connectors.py`
  (`validate_spotify_scopes`, `validate_music_url`, `sync_music_history`, `music_snapshot`) e
  `POST /v1/connectors/music/snapshot`.
- **Segurança:** aceita apenas escopos de leitura (`user-read-recently-played`,
  `user-read-currently-playing`, `user-read-playback-state`) e URLs oficiais
  `api.spotify.com/v1/` ou `api.music.apple.com/v1/` sem controle de reprodução.

## 20.7 Oura e Strava somente leitura (`health_connectors`)

- **Módulo e rota:** `packages/core/src/jarvis_core/health_connectors.py`
  (`sync_oura_metrics`, `sync_strava_activities`, `combined_health_overview`) e
  `GET /v1/connectors/health/overview`.
- **Segurança e separação:** aceita apenas escopos de leitura do Oura (`daily`/`sleep`/
  `readiness`/`workout`) e do Strava (`read`/`activity:read`), restringe URLs a
  `api.ouraring.com/v2/` e `www.strava.com/api/v3/` e lista métricas externas lado a lado com
  os treinos locais (`auto_merged: false`) sem gravar nos arquivos locais de saúde.
