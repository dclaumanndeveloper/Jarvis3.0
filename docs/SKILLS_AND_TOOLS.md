# Skills e ferramentas revisadas (Fase 24)

Capacidades da Fase 24 no núcleo Python (`packages/core/src/jarvis_core/`), sem novas
dependências externas, preservando isolamento por projeto, proteção SSRF, mascaramento de
segredos, detecção de injeção de prompt (`untrusted_content: true`) e confirmação de uso único.

## Componentes e rotas

- **24.1–24.4 Catálogo `agentskills.io`, importação revisada, Ed25519 e benchmark** — [`skills_catalog.py`](../packages/core/src/jarvis_core/skills_catalog.py)
  - `GET /v1/skills/catalog`, `POST /v1/skills/catalog/register`: parsing seguro de frontmatter
    `SKILL.md` (`agentskills.io`) e conversão em rascunho de plugin validado via
    [`plugins.parse_manifest`](../packages/core/src/jarvis_core/plugins.py), sem `exec`/`import`.
    Persistência por projeto em `skills-catalog.json` (incluída no backup ZIP).
  - `POST /v1/skills/import/prepare` e `/v1/skills/import/confirm`: importação do GitHub
    (host allowlist + guarda SSRF), Hermes Agent ou OpenClaw com revisão obrigatória do código
    inteiro, análise estática, SHA-256 por arquivo/pacote e token de uso único invalidado ao trocar
    de projeto.
  - `POST /v1/skills/manifest/verify`: assinatura Ed25519 (RFC 8032, somente verificação) sobre JSON
    canônico para skills e agentes, reutilizando [`ed25519.verify`](../packages/core/src/jarvis_core/ed25519.py).
  - `GET /v1/skills/benchmarks` e `POST /v1/skills/benchmarks`: registra comparações linha de base
    vs com skill (`delta_pass_rate`, `delta_score`, `delta_latency_ms`, `verdict`).

- **24.5 HTTP (SSRF bloqueado) e SQL (SQLite + PostgreSQL)** — [`http_sql_tools.py`](../packages/core/src/jarvis_core/http_sql_tools.py)
  - `POST /v1/tools/http/request`: `GET`/`HEAD` público validado por [`ssrf_guard`](../packages/core/src/jarvis_core/ssrf_guard.py)
    e pinning DNS, limite de 64 KiB e mascaramento de segredos.
  - `POST /v1/tools/http/prepare` e `/v1/tools/http/confirm`: métodos mutantes exigem prévia e
    confirmação de uso único com `ExecutionReceipt`.
  - `POST /v1/tools/sql/query`: SQLite delega para [`knowledge_query.run_readonly_sql`](../packages/core/src/jarvis_core/knowledge_query.py);
    PostgreSQL valida instrução única `SELECT`/`WITH`, mascara senha do DSN e usa modo somente
    leitura (`default_transaction_read_only=on`).

- **24.6 Git, arquivos e patches por diff** — [`git_patch_tool.py`](../packages/core/src/jarvis_core/git_patch_tool.py)
  - `POST /v1/tools/workspace/inspect`: `git_status`, `git_diff`, `git_log` e `read_file`
    confinados ao diretório raiz (rejeita `..`, symlinks e `.git`).
  - `POST /v1/tools/workspace/patch/prepare` e `/confirm`: gera diff unificado revisável com trava
    otimista por `before_sha256` e gravação atômica somente após confirmação única.

- **24.7–24.9 Interpretador Python, imagem e voz** — [`media_code_tools.py`](../packages/core/src/jarvis_core/media_code_tools.py)
  - `POST /v1/tools/code/prepare` e `/confirm`: validação sintática via `ast.parse` e execução
    exclusiva no [`CodeActSandbox`](../packages/core/src/jarvis_core/react_codeact.py) (Windows Sandbox
    sem rede).
  - `POST /v1/tools/image/prepare` e `/confirm`: provedor `local` (loopback) ou `cloud` (HTTPS
    SSRF-guarded), limite de 4 MiB e confirmação única.
  - `GET /v1/tools/voice/status`, `POST /v1/tools/voice/opt-in`, `/transcribe`, `/speak/prepare` e
    `/speak/confirm`: opt-in explícito por projeto para STT local (Whisper) e TTS local (Piper)
    com confirmação antes da síntese.

- **24.10 Clima e câmbio** — [`weather_fx_tools.py`](../packages/core/src/jarvis_core/weather_fx_tools.py)
  - `GET /v1/tools/weather` e `GET /v1/tools/fx`: APIs públicas Open-Meteo e Frankfurter
    somente leitura, URL validada via `ssrf_guard` e cache TTL em memória.

- **24.11 Navegador com árvore de acessibilidade** — [`a11y_browser.py`](../packages/core/src/jarvis_core/a11y_browser.py)
  - `POST /v1/browser/a11y/snapshot`, `/action/prepare` e `/action/confirm`: parser de árvore a11y
    limitada (`MAX_NODES = 300`) com referências (`e1`, `e2`...), proteção SSRF, recusa de campos
    sensíveis (`browser_forms.FORBIDDEN`) e alerta de termos (`browser_forms.CONSENT`).

## Limitações declaradas

- Testes locais executam completamente offline com mocks/injetores; APIs externas reais
  (GitHub, Open-Meteo, Frankfurter, PostgreSQL ativo, Whisper/Piper reais, Windows Sandbox real
  e Playwright Chromium dedicado) não são executados automaticamente na suíte de unidade.
