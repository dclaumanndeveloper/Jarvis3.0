# Dependências e proteções do repositório

## Atualizações automáticas, merge revisado

`.github/dependabot.yml` configura quatro ecossistemas:

| Ecossistema | Manifesto/lock | Consulta semanal (São Paulo) |
| --- | --- | --- |
| uv | `/pyproject.toml` e `/uv.lock` | Segunda, 09:00 |
| npm | `/apps/desktop/package.json` e lock | Segunda, 09:15 |
| Cargo | `/apps/desktop/src-tauri/Cargo.toml` e lock | Segunda, 09:30 |
| GitHub Actions | `/.github/workflows/` | Segunda, 09:45 |

São horários de consulta, não garantia de abertura de PR naquele minuto. O
arquivo precisa estar na branch padrão para começar a valer. Python usa o
ecossistema **uv**, não pip, para manter `uv.lock`.

Cada ecossistema permite até dois PRs de versão abertos. Atualizações minor/patch
são agrupadas por ecossistema; majors ficam separadas para revisão explícita.
Esse agrupamento aplica-se somente a **version-updates**: não muda os horários,
limites próprios ou a ativação de security updates. Não há ignore de majors que
impeça deliberadamente receber uma correção de segurança.

Não há auto-approve, auto-merge ou bypass para Dependabot. Cada PR passa pelo
mesmo `Agentic gate`, compilação Linux/Windows e revisão de manifestos/locks.
Se um pacote novo exigir toolchain mais recente, não reduza o gate: atualize as
versões de desenvolvimento de forma coordenada em PR próprio ou no PR revisado.

Python/Node/npm/Rust/uv fixados em `devtools/toolchain.json`, arquivos de versão,
engines e inputs de workflow **não são todos atualizados pelo Dependabot**.
Atualizações desses runtimes exigem revisão coordenada. Renovar o SHA de uma
Action também não atualiza automaticamente a versão de ferramenta nos inputs.

## Credenciais na CI

O workflow existente usa `contents: read`, Actions por SHA e checkout sem
persistência de credenciais. PRs do bot não precisam receber secrets de provedores
nem acesso de escrita para executar build/testes. Não acrescente
`pull_request_target` executando código do PR, secrets privados do usuário ou
merge automático para contornar as restrições de PRs Dependabot.

Dependabot não baixa modelos do Jarvis, não ativa integrações e não modifica
dados de projetos. A consulta dos registries e instalação de dependências na CI
são operações distintas da execução de serviços/modelos reais.

## Verificação administrativa em 7 de novembro de 2026

- Repositório privado. A API lista o ruleset **check**, ID **26762915**, com
  `enforcement: active`, alvo branch padrão e lista de bypass vazia, após ativação
  pelo proprietário. A consulta de regras efetivas da `main` confirmou PR,
  `Agentic gate` atualizado, bloqueio de exclusão e force push.
- Consultas de alertas Dependabot e secret scanning retornaram **HTTP 403** à
  integração. Metadados `security_and_analysis` vieram ausentes/null. Isso não
  prova que as proteções estão desligadas, nem permite afirmar que estão ligadas.
- Durante o push, o próprio GitHub informou **um alerta moderado** na branch
  padrão: [Dependabot #1](https://github.com/dclaumanndeveloper/Jarvis3.0/security/dependabot/1).
  A leitura desse alerta também retornou 403. O proprietário precisa conferir
  pacote, versão e correção no painel; esta entrega não declara esse alerta
  resolvido nem autoriza ignorá-lo. A evidência de alerta não comprova push
  protection ou secret scanning nativos ativos.
- Não foram alteradas configurações administrativas desconhecidas, permissões,
  visibilidade do repositório ou assinaturas pagas.

Estado observado nesta data, não monitoramento contínuo. Para conferir manualmente:

1. **Settings → Rules → Rulesets → check**: manter Active, `main` como alvo e
   `Agentic gate` obrigatório, sem bypass para agentes/bot.
2. **Settings → Security / Advanced Security** (nome pode variar): conferir
   dependency graph, Dependabot alerts e Dependabot security updates. Version
   updates do YAML são separados desses recursos.
3. Conferir secret scanning e push protection. Em repositório privado, a
   disponibilidade pode depender do plano/licença Secret Protection; se houver
   cobrança, a decisão é do proprietário, não uma instalação automática.
4. Após habilitar, confirmar o estado no painel. Um check GitGuardian, se houver,
   não comprova que a proteção nativa de push do GitHub esteja habilitada.

Não crie nem faça push de credenciais reais para testar proteção. Não publique
logs de alertas para demonstrar acesso. Em incidente, siga [SECURITY.md](../SECURITY.md).

## Triagem independente nesta fase

O proprietário identificou o alerta #1 como **Unsoundness in Iterator and
DoubleEndedIterator impls for glib::VariantStrIter**. A consulta OSV dos locks
Python e Rust (490 versões de pacotes públicos) confirmou `glib` **0.18.5**
afetado por **GHSA-wrw7-89jp-8q8g / RUSTSEC-2024-0429**, severidade moderada.
A correção publicada começa em **0.20.0**. A API crates.io lista 0.18.5 como
última versão 0.18; GTK 0.18.2 exige glib `^0.18`, e Wry 0.57.1/Tauri 2.12.5
exigem GTK `^0.18` nos alvos Unix relevantes. Não é atualização compatível de
lockfile: forçar glib 0.20 não atualiza os consumidores GTK junto.

O alerta **continua sem correção nesta entrega**. Não foi dispensado, colocado
em allowlist nem escondido por override/fork de versão. Requer decisão separada
de migração coordenada GTK/Tauri ou backport revisado, com testes nativos. O
código próprio não referencia `VariantStrIter`, mas isso não comprova ausência
de uso transitivo/explorabilidade. A dependência GTK é específica dos alvos Unix;
o lockfile também contém pacotes não compilados no Windows. Não se declarou
segurança do runtime de nenhuma plataforma por essa observação.

OSV também apontou avisos **informativos de manutenção**, distintos de novas
vulnerabilidades demonstradas: `proc-macro-error` (RUSTSEC-2024-0370), `zvariant`
(RUSTSEC-2026-0370), `zbus_names` (RUSTSEC-2026-0371) e `zvariant_derive`
(RUSTSEC-2026-0372). Registrar acompanhamento da cadeia upstream; não inventar
versão corrigida onde o aviso apenas diz unmaintained.

`npm audit --package-lock-only --ignore-scripts` retornou zero vulnerabilidades
para o lockfile npm nesta consulta. Isso não resolve o alerta Rust nem substitui
alertas GitHub ou auditoria contínua. Apenas nomes/versões de dependências
públicas foram consultados; nenhum código, credencial ou dado pessoal foi enviado.

Os quatro jobs iniciais Dependabot continuavam `queued`, em runner de label
`dependabot`, com `runner_id: 0` e sem runner atribuído. A API de permissões de
Actions retornou 403; a página pública GitHub Status informava operacional,
o que não prova saúde dessas execuções. **Causa ainda não comprovada**: o
proprietário deve conferir permissões de Actions/Dependabot e os logs dessas
execuções no painel ou suporte GitHub. Não adicionar runner auto-hospedado,
desabilitar proteção ou repetir jobs indefinidamente para contornar a fila.

Referência do alerta: [RUSTSEC-2024-0429](https://rustsec.org/advisories/RUSTSEC-2024-0429.html).
Consulta: [OSV API](https://google.github.io/osv.dev/post-v1-querybatch/).

## Referências

- [Opções do Dependabot](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference)
- [uv com Dependabot](https://docs.astral.sh/uv/guides/integration/dependabot/)
- [Secret scanning](https://docs.github.com/en/code-security/secret-scanning/introduction/about-secret-scanning)
