# Modo Desenvolvedor (fases 9a–9c): cópia Git isolada, edição revisada e testes

Em **Desenvolvedor**, o Jarvis prepara uma cópia de trabalho (`git worktree`) de um
repositório seu em uma **branch nova** `jarvis/dev-<id>`. É o primeiro degrau do modo
Desenvolvedor do 2.0; as próximas etapas (commit, push e PR) ainda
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

## Editar arquivos da cópia com a IA local (9b)

Cada sessão tem **Editar com IA local**. São duas confirmações de uso único, e **nada
vai ao disco antes da segunda**:

1. **Enviar ao modelo.** Informe de 1 a 5 arquivos (`.py`, `.md`, `.toml`, `.txt`, UTF-8,
   até 20 KB cada e 50 KB no total, caminhos relativos à cópia) e uma instrução de até
   1.000 caracteres. A revisão mostra arquivos, tamanhos, hashes, modelo e instrução. Ao
   confirmar, o texto exato dos arquivos vai **somente ao Ollama local em loopback**
   (modelo de texto local, sem nuvem), em um subprocesso com prazo de 95 s. O Jarvis relê
   os arquivos e o modelo: se algo mudou desde a revisão, nada é enviado.
2. **Aplicar o diff.** A proposta fica só em memória (até 3, 15 min) e é validada: só
   arquivos enviados, uma entrada por arquivo, até 20 KB, sem `\0`, ao menos uma
   mudança e diff total até 60 KB (senão é recusada para ser revisável). CRLF é
   preservado. A revisão mostra o diff completo; ao confirmar, cada arquivo só é
   substituído se ainda tiver o hash revisado, via arquivo temporário e troca atômica, e
   a escrita é conferida por hash. Qualquer divergência antes de escrever é `failed`
   sem efeito; falha no meio é `uncertain`, lista o que foi escrito e nunca é repetida.

Recusados: caminho absoluto, `..`, `.git`, nomes `.env*`, links simbólicos em qualquer
componente, binários, não UTF-8, extensões fora da lista e duplicatas. Conteúdo de
arquivos e saída do modelo são dados não confiáveis: o modelo não executa nada e só
produz texto que você aprova linha a linha. Nada é commitado, testado ou enviado.
Trocar de branch dentro da cópia bloqueia as operações.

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
- Limpeza (`git worktree remove`) não existe nesta fase: apague a cópia e rode
  `git worktree prune` e `git branch -D` você mesmo.

## API local

`GET /v1/developer`, `POST /v1/developer/preview|proposals|discard`; a confirmação usa o
fluxo genérico de aprovações. A interface acessa tudo por um comando Tauri tipado, sem ver
token ou URL.

## Não validado

Testes usam repositórios Git temporários reais em Linux; Windows, repositórios grandes,
caminhos longos/UNC e a interface Tauri só têm validação sintética e de CI.
