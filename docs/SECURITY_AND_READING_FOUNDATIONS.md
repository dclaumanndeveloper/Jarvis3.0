# Fundações de leitura e segurança (Fase 17)

Este documento descreve as proteções e leitores básicos adicionados na Fase 17 do
[inventário de gaps OpenJarvis](OPENJARVIS_GAP.md), preservando
todos os invariantes do [AGENTS.md](../AGENTS.md) e dos [níveis de autonomia](AUTONOMY.md).

## 17.1 Leitor passivo de PDF

- **Módulo:** `packages/core/src/jarvis_core/pdf_reader.py`, rota `POST /v1/pdf/read`
  (autenticada pelo token do core em loopback), comando Tauri `pdf_reader` e painel em
  **Memória → Leitor passivo de PDF**.
- **Limites rígidos:** caminho absoluto `.pdf` regular (links simbólicos recusados),
  teto de 20 MiB no arquivo, 8 MiB por stream descomprimido (32 MiB totais, com proteção
  contra zip bombs em `FlateDecode`), 1 a 200 páginas (padrão 50) e até 300 mil caracteres
  extraídos.
- **Segurança:** parser estritamente passivo com biblioteca padrão; recusa PDFs
  criptografados (`/Encrypt` ou `/Crypt`), detecta ciclos na árvore `/Pages` e lista sem
  executar ações embutidas (`/JavaScript`, `/JS`, `/OpenAction`, `/AA`, `/Launch`,
  `/EmbeddedFiles`). Toda saída retorna marcada como `untrusted_content: true`.

## 17.2 Scanner determinístico de segredos e PII

- **Módulo:** `packages/core/src/jarvis_core/secret_scanner.py` (`scan_secrets`, `mask_secrets`)
  e endpoint somente leitura `POST /v1/security/scan-secrets`.
- **Cobertura:** chaves de API/provedores (`sk-...`, `sk-ant-...`, `ghp_...`, `github_pat_...`,
  `xox...`, `AIza...`, `AKIA...`), JWTs, blocos `PRIVATE KEY`, tokens `Bearer`, credenciais em URL,
  atribuições de senha (`password=`/`senha:`) e PII opcional (`include_pii=True`: CPF validado por
  módulo 11, cartões validados por Luhn e e-mails).
- **Invariante e fluxos:** `findings` registra apenas tipo, categoria, intervalo e rótulo de
  substituição — o valor bruto nunca entra nos achados. Integrado no pré-envio e retorno de
  `ai_worker.infer`, `meeting_worker.execute_request` (preservando JSON válido quando
  `json_mode=True`), `LocalAIResponder.reply_with_context` e `AIProviders.prepare`.
