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
