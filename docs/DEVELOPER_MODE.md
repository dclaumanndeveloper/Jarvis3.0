# Modo Desenvolvedor (fase 9a): cópia Git isolada

Em **Desenvolvedor**, o Jarvis prepara uma cópia de trabalho (`git worktree`) de um
repositório seu em uma **branch nova** `jarvis/dev-<id>`. É o primeiro degrau do modo
Desenvolvedor do 2.0; as próximas etapas (arquivos, testes, commit, push e PR) ainda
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
