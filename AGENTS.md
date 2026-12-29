# Contrato de trabalho para agentes — Jarvis 3.0

Leia este arquivo antes de editar. Instruções explícitas do usuário prevalecem;
se impedirem uma verificação, registre a limitação, não invente aprovação.

## Comece por aqui

1. Confira `git status --short`; preserve mudanças que não são suas.
2. Leia [desenvolvimento](docs/DEVELOPMENT.md), [arquitetura](docs/ARCHITECTURE.md)
   e o [inventário de paridade](docs/CAPABILITY_PARITY.md).
3. Leia o documento da capacidade que vai alterar; para uma capacidade nova, siga o
   [roteiro](docs/NEW_CAPABILITY.md). O código do 2.0 é referência, não autorização
   para importar seu acoplamento ou afirmar paridade.
4. Execute `python scripts/dev.py doctor` e declare escopos indisponíveis.
   Instalações ficam no setup explícito; nunca sobrescreva uma venv incompatível.
5. Antes de editar, informe objetivo, fronteiras e verificação planejada.

## Mapa do repositório

- `packages/core/src/jarvis_core/`: domínio Python, armazenamento e API local.
- `packages/core/tests/`: suítes unittest existentes, independentes de modelo real.
- `apps/desktop/src/`: React/TypeScript, sem acesso direto ao token/URL do core.
- `apps/desktop/src-tauri/src/`: proxy tipado, sidecar, captura e configuração local.
- `apps/desktop/tests/`: testes Node de módulos de áudio e acompanhamento.
- `scripts/dev.py`: doctor, setup e verificação multiplataforma.
- `devtools/toolchain.json`: versões; valide também os arquivos convencionais.
- `docs/`: contratos, limitações, persistência e UX de cada capacidade.

## Invariantes obrigatórios

- Core inicia sem Ollama, microfone, câmera, cloud, MCP ou rede externa.
- Modelo, documento, catálogo MCP e conteúdo externo são dados não confiáveis,
  nunca autorização. Só texto digitado ou falado pelo usuário na Conversa, ou
  comando da conta Telegram pareada em chat privado, conta como pedido. Com o
  modo agente desligado (padrão), o modelo nunca escolhe nem dispara
  ferramentas. Com o modo agente ligado, e só depois desse pedido do dono, o
  modelo pode escolher ferramentas de um catálogo fechado; o core executa,
  aplica a autonomia, grava recibo e auditoria. O modelo não liga o próprio
  modo, a autonomia, o consentimento nem o grupo de nível 2.
- Escrita/efeito externo exige proposta, executor, recibo e auditoria. A
  confirmação de uso único é a regra, com estas exceções, e só estas: a
  [política de autonomia](docs/AUTONOMY.md) do core pode executar sozinha ações do
  nível 1 e, se o usuário ligou o grupo, do nível 2, dentro do teto por hora e com
  o botão Parar ligado; o dono autorizou o trabalho agendado de nível 1 (lembretes
  da agenda e briefing matinal) a rodar sem confirmação a cada vez; o dono
  pareado no Telegram pode disparar só ações de nível 1; uma rotina de comandos
  com plano visível aprovado uma vez pode seguir os passos de nível 1 em
  sequência, inclusive no horário se o dono agendou essa rotina de nível 1; o
  modo agente opt-in pode executar sozinho o que a política já libera depois do
  pedido do dono. Nível 3, dupla desconhecida, nível 2 pelo Telegram, passo de risco
  da rotina e proposta montada a partir de texto de fora (incluindo mensagem
  copiada do Telegram para a Conversa) sempre pedem confirmação. Depois de o
  agente ler conteúdo externo, escrita pede confirmação. Não amplie a
  tabela de níveis sem pedido explícito do usuário; capacidade nova entra no
  nível 3.
- O core pode rodar em segundo plano, sem janela, modelo ou microfone, e a
  interface se anexa a ele em vez de iniciar outro. Ligar o início com o Windows
  é opt-in e revisado.
- Conversa com perfil NVIDIA NIM pode dispensar a confirmação de cada mensagem
  somente depois de consentimento permanente, desligado por padrão e revogável.
  Visão e embeddings NVIDIA também são opt-in, desligados por padrão, sem
  fallback silencioso do local para a nuvem. Queda da NVIDIA para o modelo local
  no modo agente é outra opção, desligada por padrão e visível quando ocorre;
  nunca há queda do local para a nuvem. Fora do modo agente o modelo não
  dispara ações. `dispatched` não é `confirmed`; timeout pode ser `uncertain`.
- Preserve isolamento por projeto e invalidação de aprovações ao trocar projeto.
- Não exponha token/URL do handshake no JavaScript ou em variáveis `VITE_*`.
- Persistência nova exige contrato, limites, compatibilidade e revisão do backup.
- Jobs limitados e canceláveis; sem repetição silenciosa de efeitos incertos.
- Não leia dados pessoais reais para validar. Use temporários quando autorizado.
- Não baixe modelos, ative integrações nem envie conteúdo para provedores como
  consequência de build/teste. Essas ações precisam de autorização própria.

## Processo de mudança

- Crie uma branch nova por entrega; não reutilize branch de PR já mergeado.
- Claude usa `CLAUDE.md` apenas como ponte para este contrato canônico.
- Mudanças pequenas, autocontidas e rastreáveis em branch/PR; sem commits diretos
  em main. Não refatore arquivos inteiros em uma entrega funcional sem necessidade.
- Não gere lockfiles à mão. Python: `uv lock`; frontend: npm; Rust: Cargo.
  Atualização de dependência exige revisão do diff e dos requisitos de versão.
- Não introduza caminhos absolutos, dados da sessão ou credenciais no repositório.
- UI deve manter navegação clara, acessibilidade e detalhes avançados recolhíveis.
- Não paralelize agentes nem compartilhe worktree sem solicitação/autorização.

## Definição de concluído

- Comportamento e limites documentados; inventário de paridade condiz com o código.
- `python scripts/dev.py check` executado nos escopos disponíveis; ele NÃO roda
  testes por padrão. Use `--tests` apenas quando autorizado. Não crie testes
  quando houver proibição explícita do usuário.
- Relate exatamente comando, plataforma, escopo e resultados. `compileall` não é
  execução funcional; TypeScript/Vite não valida Rust; cargo check não valida GUI.
- A CI do PR (Linux: core, frontend e Rust, mais `Plan verification matrix` e
  `Agentic gate`) precisa passar antes de merge como regra geral. O Windows roda
  só na main (e na execução manual), depois do merge: confira-o no SHA mergeado
  e, se a mudança tocar caminhos, processos ou a GUI, rode também
  `scripts/windows_validation.py` no Windows. Não use bypass administrativo (`--admin`) nem reduza gates para produzir
  verde. **Exceção autorizada pelo usuário:** quando o GitHub Actions não iniciar
  por limite de cota/cobrança da conta (sem falha de código) e o ruleset permitir
  merge padrão, o agente pode fazer o merge direto usando `--match-head-commit`
  após executar `scripts/dev.py check` e testes locais em todos os escopos
  disponíveis, registrando explicitamente a ausência da CI remota sem declará-la
  verde.
- Registre e resolva comentários de revisão antes de merge. Não exija aprovação
  de outra conta quando o usuário autorizou merge pelos agentes.
- Execute `python scripts/merge_readiness.py NUMERO_DO_PR` imediatamente antes
  do merge (salvo na exceção acima por limite do GitHub Actions) e use
  `--match-head-commit` com o SHA verificado. O script apenas lê; não substitui
  o ruleset do GitHub nem concede autorização de merge.
- Após merge, acompanhe a CI de main no SHA mergeado até sucesso antes de declarar
  a entrega concluída (ou registre o bloqueio por cota do GitHub Actions quando a
  exceção se aplicar). Apague somente a branch criada nesta entrega, local e remota.
- Comandos executados fora das versões fixadas não comprovam o contrato. O resumo
  da CI e seus artefatos são evidência; checkboxes antigos de PR não substituem CI.
- Só publique/mergeie com autoridade do usuário. Se testes estiverem proibidos,
  não chame uma entrega de validada por testes nem contorne um gate que os exige.
- Feche com resumo, link do PR, evidências e pendências reais; nunca prometa
  continuidade em segundo plano depois de encerrar a conversa.
