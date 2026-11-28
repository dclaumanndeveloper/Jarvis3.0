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

## 17.3 Detector heurístico de injeção de prompt

- **Módulo:** `packages/core/src/jarvis_core/prompt_injection.py` (`inspect_untrusted_text`) e
  endpoint `POST /v1/security/scan-injection`.
- **Cobertura:** detecção determinística por peso em pt-BR e inglês para substituição de
  instruções, falsificação de delimitadores de papel, exfiltração de chaves/segredos, tentativas de
  aprovação/execução automática sem confirmação, diretivas ocultas em comentários HTML, ofuscação
  por caracteres invisíveis e payloads Base64 decodificáveis.
- **Invariante e fluxos:** sempre marca a saída com `untrusted_content: true`, nunca decide nem
  altera a tabela de autonomia. Integrado em `pdf_reader.read_pdf` (com banner de alerta no
  painel Desktop), `WebResearchService.preview_synthesis` e `AIProviders.prepare` (`compose`).

## 17.4 Guarda SSRF centralizada

- **Módulo:** `packages/core/src/jarvis_core/ssrf_guard.py`, conectado a `web_fetch.py`,
  `gguf_download.py`, `browser_forms.py` e `browser_worker.py`.
- **Restrições:** exige `https://` na porta padrão (443), recusa credenciais na URL, fragmentos,
  hosts internos (`localhost`, `.local`, `.internal`, `metadata.google.internal` etc.) e literais IP
  ou formatos numéricos ambíguos (`2130706433`, `0x7f000001`, `0177.0.0.1`, `127.1`).
- **DNS e redirecionamentos:** valida todas as respostas DNS contra IPv4/IPv6 privados, CGNAT
  (`100.64.0.0/10`), link-local/metadata de nuvem e túneis (`ipv4_mapped`, 6to4, Teredo, NAT64, ULA),
  fixa o IP validado preservando SNI para mitigar DNS rebinding e valida cada salto de redirect
  (até 5 saltos em downloads/formulários; redirects continuam bloqueados na pesquisa web).

## 17.5 Limite de taxa por capacidade

- **Módulo:** `packages/core/src/jarvis_core/rate_limits.py` (`CapabilityRateLimits`), persistido em
  `data_dir/rate-limits.json` (no perfil, fora do backup de projeto) com janelas deslizantes de
  60 s (`1..60`, padrão `10`) e 3.600 s (`1..200`, padrão `30`) e overrides por `capacidade.ação`.
- **Aplicação:** integrado em `Autonomy.decide` (sem ampliar `_TABLE`: se o teto de taxa foi
  atingido, retorna decisão `"confirm"` com `reason="rate_limited"`) e em
  `CoreRuntime.confirm_and_execute` (consome o slot antes de despachar; em excesso, recusa a
  execução e persiste recibo `FAILED` com `rate_limited: true`).
- **Interface e rotas:** `GET /v1/rate-limits`, `POST /v1/rate-limits/settings`, ações Tauri em
  `autonomy` e seção recolhível em **Sistema → Autonomia**.

## 17.6 Feedback explícito por resposta (👍 / 👎)

- **Módulo:** `packages/core/src/jarvis_core/response_feedback.py`, rotas `GET /v1/feedback` e
  `POST /v1/feedback`, comando Tauri `response_feedback` e botões `👍 Útil` / `👎 Não útil` com
  `aria-pressed` e motivo opcional (até 280 caracteres) nas mensagens do assistente em **Conversa**.
- **Persistência e isolamento:** gravado em `response-feedback.json` na pasta do projeto ativo
  (limite de 500 registros, escrita atômica, incluído em `LocalBackupService`), validando que o
  `message_id` pertence a uma resposta `assistant` desse projeto e mascarando segredos/PII no
  motivo via `secret_scanner.mask_secrets(..., include_pii=True)`.
- **Invariante:** avaliações nunca são injetadas em prompts, contexto de memória ou histórico de
  turnos.
