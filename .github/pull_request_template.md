## Objetivo e escopo

<!-- Descreva o resultado e o que deliberadamente não mudou. -->

## Evidências de verificação

- [ ] Versões/lockfiles compatíveis (`scripts/dev.py doctor`).
- [ ] Check estático: informe comando, escopo e resultado.
- [ ] Testes: informe se executados, não executados ou falharam (não confundir build com teste).
- [ ] CI do PR (Linux: 3 jobs, `Plan verification matrix` e `Agentic gate`) verde antes do merge; o Windows roda na main depois do merge.
- [ ] Comentários de revisão resolvidos; sem exigir aprovação externa adicional.
- [ ] Limitações de modelo real, hardware e interface explicitadas.

## Segurança, dados e documentação

- [ ] Sem credenciais, token de handshake, dados reais ou artefatos no diff.
- [ ] Capacidades opcionais e aprovações/recibos preservados.
- [ ] Persistência alterada: compatibilidade, backup e recuperação revisados.
- [ ] README, contrato de paridade e documentação da função atualizados.

## Riscos e reversão

<!-- Inclua migrações, efeitos externos e como reverter sem perder dados. -->

## Encerramento após merge

<!-- O agente deve conferir a CI de main no SHA mergeado e apagar somente a
branch criada nesta entrega, local/remota. Não marque como concluído antes disso.
O resumo e os artefatos evidence-<scope>-<os> do run são a evidência canônica;
checkboxes não substituem checks atuais. -->
