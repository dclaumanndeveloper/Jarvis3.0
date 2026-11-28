# Modo Desenvolvedor (fases 9a–9f): cópia Git isolada, edição, testes, commit, publicação, PR rascunho e retomada

Em **Desenvolvedor**, o Jarvis prepara uma cópia de trabalho (`git worktree`) de um
repositório seu em uma **branch nova** `jarvis/dev-<id>`. É o primeiro degrau do modo
Desenvolvedor do 2.0; (nada além do que está listado abaixo) ainda
**não** existem e estão em [paridade](CAPABILITY_PARITY.md).

## Fluxo

1. Informe a raiz do repositório (caminho absoluto). **Revisar** não cria nada: mostra
   repositório, commit-base (HEAD), branch atual, nova branch, pasta da cópia e quantas
   alterações não commitadas **não** serão copiadas. A revisão vale 5 minutos, há no
   máximo 2 pendentes e descartá-la ou trocar de projeto a invalida.
2. **Preparar confirmação** gera uma aprovação de uso único; **Confirmar** executa uma
   única operação: `git worktree add -b jarvis/dev-<id> <pasta> <commit-base>`.
3. O executor revalida repositório, HEAD, branch e pasta, confere o resultado e grava o
   registro da sessão. Recibo `confirmed` só com HEAD e branch verificados; divergência
   antes da execução é `failed`; interrupção é `uncertain` e **nunca** é repetida.

## Editar arquivos da cópia com IA (9b / Fase 4)

Cada sessão tem **Editar com IA**. São duas confirmações de uso único, e **nada vai ao
disco antes da segunda**:

1. **Enviar ao modelo.** Informe de 1 a 5 arquivos de texto ou código UTF-8 permitidos
   (extensões comuns como `.py`, `.pyi`, `.ts`, `.tsx`, `.mts`, `.cts`, `.js`, `.mjs`,
   `.cjs`, `.jsx`, `.json`, `.jsonc`, `.yaml`, `.yml`, `.toml`, `.ini`, `.cfg`, `.conf`,
   `.md`, `.rst`, `.txt`, `.html`, `.css`, `.scss`, `.less`, `.svg`, `.xml`, `.rs`, `.go`,
   `.java`, `.kt`, `.c`, `.h`, `.cpp`, `.hpp`, `.cs`, `.rb`, `.php`, `.swift`, `.sh`,
   `.ps1`, `.bat`, `.sql`, `.graphql`, `.proto`, `.tf`, `.hcl`, `.nix`, `.lua`, `.r`,
   `.csv`, além de nomes como `Dockerfile`, `Makefile`, `Justfile`, `Procfile`,
   `.gitignore`, `.editorconfig`, `LICENSE`, `README`, `CHANGELOG`, até 20 KB cada e 50 KB
   no total, em caminhos relativos à cópia) e uma instrução de até 1.000 caracteres. A
   revisão mostra o conteúdo exato por arquivo, tamanhos, hashes, modelo/destino e
   instrução. Ao confirmar, o texto exato dos arquivos vai **somente ao modelo escolhido**,
   em um subprocesso com prazo de 95 s. O Jarvis relê os arquivos, o perfil e o vínculo do
   projeto: se algo mudou desde a revisão, nada é enviado.

   **Modelo.** Por padrão é o Ollama local de Sistema → IA local. A lista **Modelo** também
   oferece os perfis do projeto ativo (Sistema → Provedores de IA):
   - **llama.cpp local** (`127.0.0.1` ou `[::1]`): a revisão mostra o servidor e o perfil, e
     o Jarvis fixa a identidade que o servidor informa em `/v1/models` (conferida antes e
     depois).
   - **Perfis em nuvem (OpenAI e NVIDIA NIM)** (escolha sempre explícita, nunca padrão
     automático): a revisão destaca um alerta de que o texto sai do computador, mostra o
     endereço HTTPS fixo do provedor, o modelo, o texto **exato de cada arquivo** que será
     enviado, o aviso de possível cobrança e confirma que a chave de API fica **somente no
     cofre do sistema do projeto ativo** (nunca exibida na tela nem gravada em histórico,
     logs, prévia ou recibo). A chave só é lida dentro do subprocesso isolado; nunca há
     proxy, redirecionamento, ferramentas, streaming, fallback para IA local ou repetição
     automática. Falha ou timeout após o envio gera recibo `uncertain`.
2. **Aplicar o diff.** A proposta fica só em memória (até 3, 15 min) e é validada: só
   arquivos enviados, uma entrada por arquivo, até 20 KB, sem `\0`, ao menos uma
   mudança e diff total até 60 KB (senão é recusada para ser revisável). CRLF é
   preservado. A revisão mostra o diff completo; ao confirmar, cada arquivo só é
   substituído se ainda tiver o hash revisado, via arquivo temporário e troca atômica, e
   a escrita é conferida por hash. Qualquer divergência antes de escrever é `failed`
   sem efeito; falha no meio é `uncertain`, lista o que foi escrito e nunca é repetida.

Recusados: caminho absoluto, `..`, `.git`, `.ssh`, `.aws`, `.kube`, caracteres de controle,
nomes ou extensões de segredo (`.env*`, `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `*.pem`,
`*.key`, `*.pfx`, `*.p12`, `*.kdbx`, `*.jks`, `credentials*`, `.npmrc`, `.netrc`,
`.pypirc`), links simbólicos em qualquer componente, binários, não UTF-8, extensões fora da
lista e duplicatas. Conteúdo de arquivos e saída do modelo são dados não confiáveis: o modelo
não executa nada e só produz texto que você aprova linha a linha. Nada é commitado,
testado ou enviado. Trocar de branch dentro da cópia bloqueia as operações.

## Rodar testes na cópia (9c)

**Rodar testes** em uma sessão executa `python -m pytest -q -p no:cacheprovider [alvo]` na
cópia, com **confirmação própria**. **Isto executa código do repositório** (testes,
`conftest.py`, plugins, e o que você ou a IA editou) e **não há isolamento de rede nem de
disco**: esse código pode usar a rede e ler seus arquivos. A revisão diz isso e mostra o
interpretador, o alvo e o limite.

- **Interpretador:** caminho absoluto de um `python` existente (vazio usa o do Jarvis); nome
  `python*`, fora da pasta das cópias. O `pytest` e as dependências do projeto precisam
  estar nele; senão o resultado é erro de uso, com a saída visível.
- **Alvo opcional:** arquivo ou pasta relativa à cópia, sem `..`, links, `.git`, `-` inicial,
  `::` ou caracteres de shell.
- **Execução:** sem shell, `stdin` vazio, diretório da cópia, ambiente mínimo (sem
  credenciais, tokens, `HOME` nem variáveis do Jarvis), limite de 120 s com encerramento da
  **árvore de processos**, saída lida até 256 KB (guarda os últimos 64 KB, marcando truncada).
- **O que foi aprovado é o que roda:** a revisão fixa uma impressão digital do HEAD, do diff
  e dos arquivos novos da cópia; se algo mudou antes de confirmar, nada é executado.
- **Recibos:** testes que passam (0) ou falham (1) são `confirmed` com a saída; outros
  códigos (uso, interrupção, nenhum teste) são `failed` com a saída; estourar o prazo é
  `uncertain`, pois o código pode ter causado efeitos fora da cópia, e **nunca** é repetido.
- As últimas 5 execuções ficam só em memória e somem ao reiniciar ou restaurar um backup.

## Commit local na cópia (9d)

**Fazer commit** cria **um** commit local na branch da cópia, com confirmação própria. A
revisão mostra a mensagem, o autor, a base, a lista de arquivos e o **diff completo** de
tudo o que será commitado; nada é enviado a lugar nenhum (sem push, sem rede).

- **O que entra:** todas as alterações de texto da cópia, as já em stage, as não rastreadas
  e as remoções (até 50 arquivos, 1 MB cada, diff total até 60 KB). Arquivos ignorados pelo
  `.gitignore` ficam de fora. Se nada mudou, não há o que commitar.
- **Recusado:** nomes de segredo (`.env*`, `id_rsa*`, `*.pem`, `*.key`, `credentials*`,
  `.npmrc`, `.netrc`…), binários, não UTF-8, links simbólicos, repositórios aninhados, nomes
  com caracteres de controle e mudanças de tipo. A mensagem tem de 1 a 2.000 caracteres,
  primeira linha até 100, sem caracteres de controle; é gravada **literalmente**.
- **Autor fixo:** `Jarvis (modo Desenvolvedor) <jarvis-dev@localhost.invalid>`. A
  configuração de identidade do Git do usuário não é lida (o ambiente do Git é mínimo); o
  usuário pode reescrever o autor depois, ao publicar.
- **Execução:** sem shell, `--no-verify` e `--no-gpg-sign`, hooks do repositório desligados.
  Antes de commitar, relê a cópia: se algum arquivo, o HEAD, a branch ou o conjunto de
  alterações mudou desde a revisão, **nada é commitado**. Confere o que foi para o stage e,
  depois, o pai, a mensagem e a árvore limpa.
- **Recibos:** `confirmed` só com tudo conferido (guarda o hash do commit). Recusa do Git
  antes de existir commit é `failed` e o stage é desfeito (`git reset`); interrupção ou
  verificação final divergente é `uncertain` e **nunca** é repetida.
- O histórico dos commits do app fica só em memória (últimos 10); o Git é a fonte de verdade.

## Publicar a branch no GitHub (9e-1)

**Publicar no GitHub** envia a branch da cópia (`jarvis/dev-<id>`) para o `origin` do
repositório original. **É a única etapa que envia código para fora do computador**, com
confirmação própria.
- **Pré-requisitos:** a cópia sem alterações pendentes e com pelo menos um commit novo
  (até 50), o remoto `origin` apontando para `https://github.com/<dono>/<repo>` e o **GitHub
  CLI (`gh`) instalado e com `gh auth login` feito**. SSH, outros hosts, portas, credenciais
  na URL, redirecionamentos e remotos locais são recusados.
- **Credenciais:** o Jarvis não guarda token nem lê o do `gh`. O Git roda com o `gh auth
  git-credential` como único auxiliar de credenciais, só neste comando, com um ambiente que
  leva apenas as pastas de configuração do `gh` (nunca `GH_TOKEN`/`GITHUB_TOKEN`). Sem login
  no `gh`, o envio falha sem efeito.
- **Revisão:** destino, branch nova, commit final, a lista dos commits e o resumo das
  alterações. Diz que depois de publicado só dá para desfazer apagando a branch no GitHub.
- **Execução:** relê a cópia (HEAD, árvore limpa, `origin`, lista de commits); se algo mudou,
  nada é enviado. Antes de enviar, confere no GitHub que a branch **ainda não existe**
  (nunca sobrescreve) e envia só `refs/heads/<branch>` com refspec explícita, **sem force**,
  sem hooks e restrito a HTTPS.
- **Recibos:** `confirmed` só se o GitHub passar a mostrar a branch exatamente no commit
  enviado; falha com a branch ausente é `failed`; qualquer resultado que não dê para
  verificar é `uncertain` e **nunca** é repetido.

## PR rascunho (9e-2)

**Abrir PR rascunho** cria um pull request **rascunho** da branch já publicada, com
confirmação própria. Também envia conteúdo para o GitHub (título e descrição, visíveis a quem
acessa o repositório).

- **Campos:** branch de destino (nome Git válido, sem `..`, sem `-` inicial, ex.: `main`),
  título de 1 a 120 caracteres em uma linha e descrição opcional de até 4.000 caracteres.
  O texto vai ao `gh` por entrada padrão (`--body-file -`), nunca por shell.
- **Revisão:** repositório, `branch → destino`, commit final, título, descrição e commits.
- **Execução:** relê a cópia (HEAD e `origin`), confere que a branch **está publicada no
  GitHub exatamente neste commit** e que **não existe PR** dessa branch (listando pelo `gh`);
  senão nada é criado. Cria com `gh pr create --draft`, sempre rascunho: o Jarvis **nunca** o
  marca como pronto, nunca faz merge e nunca usa `--web`.
- **Recibos:** `confirmed` só depois de `gh pr view` mostrar rascunho, aberto, na branch, no
  commit e no destino esperados (guarda o link). Recusa do `gh` sem PR é `failed`; qualquer
  dúvida (prazo, URL de outro repositório, verificação divergente) é `uncertain` com o link
  quando existir, e **nunca** é repetida.

## Retomar uma sessão e reconciliar (9f)

Uma sessão é só o registro `sessions/<id>.json` mais a cópia e a branch no Git, então ela
**sobrevive ao fechamento do app**: ao reabrir, a lista de sessões volta e as ações (editar,
testar, commitar, publicar, abrir PR) funcionam a partir do que está no disco. Tudo o que fica
só em memória — revisões pendentes, propostas da IA, últimas execuções de teste e o histórico
de commits da tela — **some** ao reiniciar; o Git é a fonte de verdade.

**Conferir estado** e **Conferir no GitHub** mostram uma foto **somente leitura**, sem
confirmação, e **nunca escrevem nem repetem nada**:

- **Local:** commit atual, commits à frente da base e alterações não commitadas.
- **No GitHub** (só quando você clica nesse botão): se a branch existe no remoto e se está no
  mesmo commit da cópia, e os PRs dessa branch (número, estado, se é rascunho, link).
  Para cada PR **aberto** (até 3) mostra também os **checks**: resumo (todos passaram, há
  falhas ou em andamento), a contagem e cada check com estado e link do `github.com`. Falha
  tem prioridade; conclusão desconhecida conta como pendente, nunca como sucesso; até 50
  checks. Se não for possível ler, aparece um aviso e **nunca** um verde presumido.
  Usa o mesmo `origin` HTTPS validado e o login do `gh`; erros (sem `gh`, sem login, sem
  rede, remoto inválido) aparecem como aviso, sem derrubar a tela.

É a forma de resolver um recibo `uncertain` de publicação ou de PR: confira o estado real
antes de qualquer nova ação. O recibo da publicação e do PR fica no registro de auditoria do
core (com o link do PR); não há persistência nova nem mudança no backup.

## Projetos

O modo Desenvolvedor pertence ao **perfil de dados**, não a um projeto: as sessões
(`developer_worktrees/sessions`) e as cópias aparecem em qualquer projeto do perfil. O que é
temporário — revisões, aprovações pendentes, propostas da IA, resultados de teste e o histórico
de commits da tela — é **descartado ao trocar de projeto** e ao restaurar um backup, como nas
demais capacidades.

## Remover uma cópia

**Remover cópia** apaga a pasta da cópia e o registro da sessão, com confirmação própria. É a
única ação do modo Desenvolvedor que **apaga arquivos** no computador.

- **Nunca descarta trabalho não commitado:** se houver alteração pendente ou arquivo novo, a
  revisão é recusada (faça o commit ou apague a pasta manualmente).
- **Revisão:** a pasta que será apagada, a branch, os commits que existem só nesta cópia e a
  lista dos **arquivos ignorados pelo Git** dentro dela, que também são apagados e não vão
  para a lixeira (por exemplo `__pycache__` e `.pytest_cache`).
- **Branch:** só é apagada se já estiver **mesclada** no repositório original (`git branch -d`);
  com commits ainda não mesclados ela é mantida e os commits seguem no repositório. A branch
  remota e o repositório original não são alterados.
- **Execução:** relê a cópia (HEAD, árvore limpa, lista de ignorados); se algo mudou, nada é
  removido. Usa `git worktree remove` **sem `--force`** a partir do repositório original, nunca
  segue um link simbólico no lugar da pasta e recusa cópia travada ou com o repositório
  original fora do lugar (nesse caso, apague a pasta manualmente).
- **Recibos:** `confirmed` só com a pasta e o registro removidos e a cópia fora de
  `git worktree list`; recusa do Git sem apagar nada é `failed`; qualquer estado parcial é
  `uncertain`, sem repetição automática.

## Limites e segurança

- Git fixo, sem shell, argumentos em lista, ambiente mínimo (sem credenciais, sem
  configuração global/sistema, sem prompts) e `core.hooksPath` vazio: hooks do repositório
  não rodam. Filtros e configurações **do próprio repositório** ainda podem executar
  código durante o checkout; use só repositórios em que você confia. Filtros LFS ficam
  desligados na criação.
- A cópia fica em `developer_worktrees/<id>` na pasta de dados do perfil, fora do repositório;
  repositório não pode ficar dentro da pasta das cópias. Não entram no backup do Jarvis.
- Registros em `developer_worktrees/sessions/<id>.json`: até 32 KB, chaves estritas,
  máximo 100 sessões; registros inválidos são contados e ignorados, sem reparo ou exclusão.
- O repositório original só ganha o registro do worktree e a branch; arquivos, índice e
  branch atual não mudam. Nada vai à rede.
- A remoção de cópias é feita pelo app (seção **Remover uma cópia**).

## API local

`GET /v1/developer`, `POST /v1/developer/preview|proposals|discard`; a confirmação usa o
fluxo genérico de aprovações. A interface acessa tudo por um comando Tauri tipado, sem ver
token ou URL.

## Não validado

Testes usam repositórios Git temporários e adaptadores HTTP/cofre sintéticos; provedores cloud
reais (OpenAI e NVIDIA NIM), cofre nativo do sistema com chaves reais, repositório real do
GitHub, repositórios grandes, caminhos longos/UNC e a interface Tauri nativa ainda não foram
validados ponta a ponta.
