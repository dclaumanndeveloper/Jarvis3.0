# Desenvolvimento agentic-first

Este contrato serve para humanos e agentes. Não depende de memória de conversa
ou de um plugin específico. Leia [AGENTS.md](../AGENTS.md) e
[arquitetura](ARCHITECTURE.md) antes de alterar uma capacidade.

## Versões e instalação inicial

`devtools/toolchain.json` registra as versões exatas usadas no desenvolvimento:
Python **3.14.7**, Node **24.22.1**, npm **11.9.0**, Rust **1.90.0** e uv
**0.12.19**. `.python-version`, `.node-version`, `rust-toolchain.toml` e engines
do npm permitem descoberta pelas ferramentas; o doctor rejeita divergências.
O runtime continua suportando a linha Python 3.14; fixar o patch é política do
ambiente de desenvolvimento/CI, não migração de dados.

Instale [uv](https://docs.astral.sh/uv/getting-started/installation/) na versão
registrada, Node pela [distribuição oficial](https://nodejs.org/en/download) e
[rustup](https://rustup.rs/). Depois de instalar Node, ajuste o npm:

```sh
npm install --global npm@11.9.0 --ignore-scripts --no-audit --no-fund
```

Pré-requisitos nativos do Tauri não são instalados pelo script:

- **Windows:** Visual Studio Build Tools 2022, workload C++ para desktop,
  Windows SDK e WebView2. Use Rust MSVC (`x86_64-pc-windows-msvc`), não GNU.
- **Ubuntu 24.04:** `build-essential pkg-config libwebkit2gtk-4.1-dev libxdo-dev
  libssl-dev libayatana-appindicator3-dev librsvg2-dev`. Instale-os pelo gerenciador
  autorizado do ambiente. Nunca rode npm/uv/cargo com sudo.
- **macOS:** pré-requisitos do [Tauri 2](https://v2.tauri.app/start/prerequisites/).
  Não é plataforma coberta pela matriz de CI desta entrega.

Na raiz do checkout, usando qualquer Python **3.11+** para o bootstrap:

```sh
python scripts/dev.py setup
python scripts/dev.py doctor
```

No Windows também pode usar `py -3.14 scripts/dev.py setup`. O setup instala o
Python fixado via uv, cria/sincroniza `.venv`, instala os extras opcionais de
saúde/MCP/calendários/Telegram/provedores IA/VAD/treinador Wake e ferramentas de desenvolvimento, faz `npm ci --ignore-scripts` e
busca crates com `cargo fetch --locked`. Não instala modelos, não inicia o app,
não ativa integrações nem abre microfone. Requer rede para os registries.

Se já existir `.venv` incompatível ou quebrada, o setup interrompe sem removê-la.
Preserve-a com outro nome e repita; não apague um ambiente usado por outro
trabalho. `uv sync` sincroniza exatamente as dependências do projeto, podendo
remover pacotes extras na venv correta; `npm ci` recria `node_modules`.

Para ambientes parciais, use `--scope core`, `--scope frontend` ou `--scope rust`.
Um sucesso de escopo não valida o restante. `doctor` verifica versões e contratos,
mas não prova disponibilidade de GTK, SDK, hardware, modelos ou comportamento.
Se o diretório de usuário for somente leitura em cloud, configure caches e
instalações em uma pasta temporária gravável, sem versionar caminhos da sessão.

## Comando único de verificação

```sh
python scripts/dev.py check
```

Modo estático padrão, **sem executar testes**:

- contratos de versões, existência dos três locks, manifesto npm coerente;
- diff check, lock Python atualizado, compileall, Ruff de **correção** (regras `F`, pyflakes, e
  `B`, bugbear) em todo o core e seus testes, lint completo dos scripts de infraestrutura e **lint
  completo de todo arquivo Python novo** desde `origin/main` (commitado, preparado ou ainda não
  rastreado);
- TypeScript e bundle Vite;
- `cargo check --locked --all-targets` (compila alvos, não executa testes).

O legado ainda não tem todo o estilo Ruff/rustfmt normalizado (por exemplo `E501` e ordem de
imports); não apresentamos esse gate como lint completo do produto. A dívida de estilo está
isolada em arquivos antigos e **não cresce**: arquivo novo precisa passar no lint completo. O gate
também não verifica tipos. Em checkout raso (sem `origin/main`), a etapa de arquivos novos é pulada
com um aviso; o CI usa `fetch-depth: 0` para que ela rode.

### Hook de pre-push (opcional)

Para não publicar um commit que o gate recusaria, instale o hook versionado:

```sh
python scripts/dev.py hooks
```

Isso só define `core.hooksPath` como `scripts/hooks` neste clone. O `pre-push` roda
`dev.py check --scope core` (estático, sem testes). Não use `--no-verify` para contorná-lo.

### Teste de contrato do repositório

`packages/core/tests/test_repository_contracts.py` roda junto da suíte do core e falha se um documento
em `docs/` não estiver no índice do README, se um link relativo de Markdown estiver quebrado ou se o
hook de pre-push não estiver versionado como executável. Ele evita que a documentação que guia os
agentes se desencontre do código.

Quando autorizado, habilite explicitamente as suítes existentes:

```sh
python scripts/dev.py check --tests
```

Isso acrescenta unittest do core, testes Node e Playwright/Chromium do frontend
e, no escopo Rust, `cargo test --locked --all-targets`. O navegador usa IPC
simulado e dados fictícios: inicialização, confirmação, descarte e resposta
incerta. Não valida o binário Tauri, modelos, contas ou hardware reais.
Instale o navegador uma vez dentro de `apps/desktop`:
`npx --no-install playwright install chromium`. Em Linux, bibliotecas do sistema
podem exigir instalação pelo administrador (`playwright install-deps chromium`).

Os e2e rodam com `reducedMotion: 'reduce'` (`apps/desktop/playwright.config.mjs`).
A orb neural usa WebGL2, que o Chromium sem GPU da CI renderiza por software;
com ela a suíte no Windows passou de 2,4 para 10 min e testes de 15 a 20 s
estouraram o limite de 30 s. Com movimento reduzido a tela usa a esfera 2D
parada, que é o caminho de acessibilidade já existente. A orb WebGL não é
exercitada pelos e2e; `tests/orbWindow.test.mjs` cobre só o contrato do estado.
Não use `--tests` se o
usuário proibiu sua execução. O script não altera essa preferência silenciosamente.
Relatórios por comando/escopo em `.artifacts/` listam os subprocessos e seus
resultados; não são dados pessoais nem devem ser commitados. Erros retornam
código diferente de zero. Interrupção/timeout não contam como aprovação.

## Dependências reproduzíveis

Versione `uv.lock`, `apps/desktop/package-lock.json` e
`apps/desktop/src-tauri/Cargo.lock`. Setup/CI falham em vez de resolver versões
novas silenciosamente. Artefatos nativos e pacotes do sistema dependem da imagem
de runner; isso não é garantia de build bit a bit idêntico.

Para atualização deliberada: altere manifesto/versões, regenere o lock pela
ferramenta correspondente, revise o diff e execute os escopos afetados. Nunca
edite hashes manualmente ou atualize tudo para corrigir uma falha não relacionada.

```sh
uv lock
# dentro de apps/desktop, com Node/npm fixados:
npm install --package-lock-only --ignore-scripts
# dentro de apps/desktop/src-tauri:
cargo generate-lockfile
```

Sem instalação/execução automática de serviços externos. Build backend Python é
fixado no pyproject; locks não fixam sistema operacional, SDK ou toolchain MSVC.
Referência: [uv locked vs frozen](https://docs.astral.sh/uv/concepts/projects/sync/).

O [fluxo de atualização e segurança](DEPENDENCY_SECURITY.md) configura Dependabot
semanal para uv, npm, Cargo e GitHub Actions. PRs são revisados e precisam passar
pelo gate, sem aprovação/merge automáticos. Consulte também [SECURITY.md](../SECURITY.md).

## CI e gates de merge

`.github/workflows/ci.yml` executa core, frontend e Rust. Um job `plan` define a matriz:
**em PRs, só Ubuntu 24.04** (3 jobs); **em pushes na main e execução manual, Ubuntu 24.04 e
Windows 2025** (6 jobs). Falhas exclusivas do Windows, como as de caminhos curtos 8.3, só
aparecem na main, depois do merge: confira a CI de main no SHA mergeado e valide no Windows
(`scripts/windows_validation.py`) quando a mudança tocar caminhos, processos ou a GUI. Testes
existentes são habilitados explicitamente na CI. Jobs têm timeout e permissão somente leitura;
não usam dados pessoais, secrets de provedores nem `pull_request_target`.
Actions estão fixadas por SHA. O job final **Agentic gate** só passa se o `plan` e todos os
jobs planejados (3 no PR, 6 na main) passarem; falhas, cancelamentos e jobs pulados não são sucesso.
Cada job publica o relatório JSON e, para frontend, relatório e diagnósticos de
navegador em artefatos `evidence-<scope>-<os>`, retidos por sete dias. O resumo
do run e esses artefatos são a evidência automática; checkboxes de PR podem
ficar antigos e não substituem o estado do SHA atual.

**Atenção: workflow não equivale a proteção do branch.** Um administrador precisa
ativar em Settings → Rules → Rulesets, para `main`:

1. exigir pull request e conversas resolvidas;
2. exigir status check **Agentic gate**, com branch atualizado antes do merge;
3. bloquear force push e exclusão de main;
4. não conceder bypass automático aos agentes.

Mantenha **Required approvals = 0**, conforme autorização do proprietário para
merge pelos agentes; habilite **Require conversation resolution before merging**
no ruleset. Em Settings → General → Pull Requests, habilite **Automatically
delete head branches**. A integração usada nesta entrega recebeu HTTP 403 ao
tentar aplicar essas duas opções: elas continuam pendentes de um administrador.
O workflow versionado não concede essa permissão nem comprova que foram ativadas.

Use uma branch nova por entrega. Antes do merge confira todos os jobs no SHA
atual e resolva os comentários. Depois do merge confira também a execução de
main no SHA mergeado; só então declare concluído. Apague a branch criada na
entrega, local e remotamente, verificando eventual exclusão automática. Preserve
branches de outros trabalhos. `CLAUDE.md` referencia `AGENTS.md`, sem duplicar
instruções; builds e testes diretos via npm também rejeitam versões divergentes.
Com `gh` autenticado, execute `python scripts/merge_readiness.py NUMERO_DO_PR`:
ele recusa CI incompleta, PR desatualizado e comentários não resolvidos, sem
exigir aprovação de outro usuário. O comando é somente leitura e falha fechado
se não conseguir verificar todos os resultados. Use o SHA retornado em
`gh pr merge NUMERO_DO_PR --squash --match-head-commit SHA`. Ainda é necessário
ativar a regra de resolução no servidor para aplicá-la a outros clientes.

A matriz passou no PR #69. Após ativação pelo proprietário em 7 de novembro de
2026, a API confirmou o ruleset `check` **Active**, aplicado à branch padrão,
com PR, `Agentic gate` atualizado, bloqueio de exclusão/force push e sem bypass.
Consultas de secret scanning e alertas Dependabot retornaram HTTP 403; esses
estados não foram confirmados. Veja [detalhes e checklist](DEPENDENCY_SECURITY.md).
Não alteramos configurações administrativas desconhecidas nem ativamos licenças.

A [fase de regressão](REGRESSION_VALIDATION.md) acrescenta casos dedicados aos
serviços recentes e à API. Ela não substitui a validação de GUI/modelos reais.

O agente não deve fazer merge com gate falhando ou pendente, mesmo que o GitHub
ainda permita. A autorização para merge não é autorização para contornar CI.
O template de PR exige escopo, evidências, riscos, documentação e reversão.

## Usar o aplicativo

Após setup, dentro de `apps/desktop`: `npm run tauri dev`. O Rust encontra a
`.venv` da raiz e inicia o core automaticamente. Configurações de Ollama/voz são
feitas pelo painel; não declare variáveis em cada sessão. Sidecar empacotado,
assinatura e instaladores de distribuição continuam fora deste setup de checkout.

O PNG exigido pelo Tauri no Linux está versionado junto ao ICO. Para regenerá-lo
sem redesenhar ou reencodar a imagem, use `python scripts/extract_icon.py`: ele
extrai o payload PNG já embutido no ICO e recusa sobrescrever um PNG diferente.
