# Chamadas MCP revisadas

Atualização: [regressões dedicadas](REGRESSION_VALIDATION.md) cobrem validação
isolada de argumentos e os serviços de planos. Transporte/ferramenta MCP reais
continuam fora desta verificação; o relato inicial sem testes abaixo é histórico.

Em **Sistema → MCP local**, salve/habilite um servidor e faça a descoberta
confirmada de ferramentas. O catálogo não autoriza execução.

## Validador opcional

**Revisar instalação do validador → Confirmar** autoriza baixar `jsonschema`
4.25.1 e dependências do PyPI no Python do aplicativo. Não envia argumentos
ou dados do projeto. Instalação tem prazo de 180 segundos e pode ser interrompida;
se interrompida, o ambiente pode ter sido parcialmente alterado. O extra `mcp`
do pacote Python declara a dependência para instalação administrada externamente.

Cada validação roda em processo Python isolado (`-I`) com cinco segundos de prazo,
32 KB para argumentos e 300 KB para schema mais argumentos. Referências externas
são recusadas; o validador recebe `referencing.Registry()` sem recuperação remota.
Schema sem `$schema` usa Draft 2020-12. Draft desconhecido é recusado. `format`
continua anotação padrão da biblioteca, não uma validação clínica/de negócio.
Falhas/timeout impedem a chamada. Isso não é sandbox do servidor MCP.

## Revisar uma chamada

Selecione servidor e ferramenta, confira schema e informe argumentos exatos
como objeto JSON. **Validar e revisar esta chamada → Confirmar** autoriza uma
única chamada. Não use tokens/senhas nos argumentos; prefira as variáveis de
ambiente explicitamente permitidas ao servidor.

A revisão expira em cinco minutos, admite até 20 pendências e é descartada
ao reiniciar, salvar configuração, restaurar backup ou descartar propostas.
Argumentos ficam somente em RAM. O registro de aprovação contém ID, hash dos
argumentos e vínculo de configuração/executável/schema, não seus valores.

Na confirmação, o core verifica novamente esses vínculos e os argumentos.
Na sessão recém-iniciada, lista ferramentas outra vez e exige o mesmo schema
antes de enviar `tools/call`. Alteração exige nova descoberta/revisão; não há
repetição automática. Iniciar o processo em si pode ter efeitos, mesmo antes
de chamar uma ferramenta, pois não há sandbox.

## Resultado e incerteza

O recibo inicial é de despacho. A última resposta fica em RAM no painel;
não é persistida em arquivos de projeto, backup, auditoria ou contexto de IA.
Somente o estado/recebimento são registrados na auditoria. A resposta é dado
não confiável: recursos/links nela não são abertos automaticamente.

Receber resposta não comprova que um arquivo foi alterado, mensagem enviada ou
ação externa concluída corretamente. O recibo de resposta continua de despacho,
sem `state_verified`. Erro, timeout, cancelamento ou encerramento incerto exigem
conferir efeitos antes de tentar de novo. Não há rollback genérico de MCP.

Limites do processo/transporte e permissões seguem [MCP local](LOCAL_MCP.md).
Por solicitação do usuário, esta integração não teve testes adicionados ou
executados. Somente compilação TypeScript/Vite, sintaxe Python e revisão de diff.
Não executou ferramenta/servidor MCP real, Rust ou WebView Windows neste ambiente.

## Referências de implementação

- [jsonschema 4.25.1 — registro de referências e implicações de segurança](https://python-jsonschema.readthedocs.io/en/v4.25.1/referencing/)
- [jsonschema 4.25.1 — seleção de validator por draft](https://python-jsonschema.readthedocs.io/en/v4.25.1/creating/)
