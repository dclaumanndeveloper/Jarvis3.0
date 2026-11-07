# Política de segurança

## Escopo e versões

Jarvis 3.0 está em desenvolvimento (pacotes 0.1.0). Correções são incorporadas
na branch `main`; não há promessa de suporte a versões antigas, releases estáveis
certificadas ou prazo de resposta. O código Jarvis 2.0 tem ciclo separado.

## Relatar uma vulnerabilidade

Não abra issues ou PRs públicos com tokens, dados pessoais ou detalhes que
permitam explorar uma falha. Se o repositório disponibilizar **Security →
Report a vulnerability**, use o relato privado. Caso contrário, combine um
canal privado com o mantenedor antes de compartilhar informações sensíveis;
esta política não cria um canal privado ou habilita esse recurso no GitHub.

Inclua versão/commit, plataforma, passos mínimos de reprodução, impacto e logs
sanitizados. Use dados fictícios; não envie bancos, backups, gravações, arquivos
de handshake ou credenciais reais. Não explore sistemas de terceiros, não
destrua dados e não baixe/execute conteúdo suspeito para provar uma ocorrência.

Se uma credencial vazou, revogue/rotacione no provedor primeiro. Apagar um arquivo
ou commit não invalida a credencial nem remove cópias do histórico e dos backups.

## Desenvolvimento e cadeia de dependências

- Integrações começam opt-in; modelo, documento e conteúdo MCP não autorizam ações.
- Dependabot propõe atualizações por PR, sem aprovação ou merge automático.
- Revise alterações de manifestos/locks e aguarde a CI Linux/Windows e
  `Agentic gate`; não use bypass para atualizar dependências.
- Segredos ficam fora do Git, do bundle Vite, da auditoria e dos artefatos de CI.
- Configuração de Dependabot não ativa secret scanning, push protection ou
  alertas de vulnerabilidade por si só. Consulte as verificações e pendências em
  [segurança das dependências](docs/DEPENDENCY_SECURITY.md).
