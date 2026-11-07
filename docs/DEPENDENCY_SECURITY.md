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
  `enforcement: disabled`, alvo branch padrão e lista de bypass vazia.
- As regras já cadastradas exigem PR, `Agentic gate` atualizado, proíbem exclusão
  e force push, mas **não são impostas enquanto Disabled**. A consulta de regras
  efetivas da `main` retornou lista vazia. Ative como **Active** no GitHub e confira
  novamente; não confunda regras cadastradas com proteção efetiva.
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

1. **Settings → Rules → Rulesets → check**: selecionar Active, confirmar `main`
   como alvo e manter `Agentic gate` obrigatório, sem bypass para agentes/bot.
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

## Referências

- [Opções do Dependabot](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference)
- [uv com Dependabot](https://docs.astral.sh/uv/guides/integration/dependabot/)
- [Secret scanning](https://docs.github.com/en/code-security/secret-scanning/introduction/about-secret-scanning)
