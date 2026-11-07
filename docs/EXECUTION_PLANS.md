# Planos de execução MCP revisáveis

Atualização: [regressões dedicadas](REGRESSION_VALIDATION.md) agora cobrem revisão,
reserva, recuperação incerta e cancelamento, sem ferramentas MCP reais.

Em **Tarefas → Planos de execução MCP — revisar e acompanhar etapas**, expanda
o painel. O componente só consulta planos enquanto estiver aberto.

## Criar sem iniciar ferramentas

Primeiro configure, habilite e descubra o servidor em **Sistema → MCP local**;
instale o validador opcional de argumentos. No criador de plano, informe título,
selecione servidor/ferramenta e escreva argumentos JSON. **Validar e adicionar
ao rascunho** valida os argumentos em processo isolado, sem iniciar servidor.
Adicione de uma a vinte etapas, na ordem desejada, e use **Revisar salvamento
do plano → Confirmar**. Criar ou retomar um plano nunca inicia suas etapas.

O plano fixa configuração, executável e schema disponíveis naquele momento.
O backend confere formato/limites/vínculos ao salvar e valida argumentos
novamente antes de executar. Mudança de executável/configuração/schema bloqueia
a etapa: faça nova descoberta e crie um novo plano revisado, sem alterar
silenciosamente o contrato antigo. Ordem e argumentos não são editáveis depois
de salvar nesta versão. Não copie etapas já executadas para tentar corrigir
argumentos de uma etapa futura; cancele o plano e revise somente o que falta.

Limites: 50 planos por projeto, 20 etapas por plano, 48 KB de etapas em cada
rascunho de criação, 32 KB de argumentos por etapa e arquivo de até 2 MiB.
Nenhum histórico é descartado automaticamente. Rascunhos de criação são
efêmeros (cinco minutos, até dez em revisão); descartar propostas os invalida.

## Executar uma etapa por vez

Selecione o plano salvo e confira os argumentos da primeira etapa pendente.
**Validar e revisar a próxima etapa → Confirmar** autoriza uma única chamada
MCP, com os controles de [chamadas MCP](MCP_CALLS.md). A intenção é gravada no
plano antes de iniciar até mesmo o processo do servidor. Aprovações antigas
falham se a revisão do plano mudou, inclusive após pausa/retomada.

Após receber resposta, a etapa fica **Resposta recebida; revisão necessária**.
Erro/timeout/cancelamento pode deixá-la **Efeito incerto**. A resposta disponível
na sessão é exibida como dado não confiável, não como confirmação de efeito.
Confira o arquivo, serviço ou destino externo e escreva uma nota obrigatória.
**Revisar registro da conferência humana → Confirmar** registra essa revisão e
libera apenas a preparação da próxima etapa, nunca sua execução automática.

Registrar revisão humana de uma etapa incerta é uma decisão do usuário após
conferir efeitos, não uma verificação feita pelo aplicativo. Não use esse botão
para presumir que uma ação falhou e repeti-la. Não há repetição da mesma etapa
nem rollback genérico. Quando todas foram revisadas, o plano aparece com todas
as etapas revisadas; isso não certifica automaticamente os efeitos externos.

## Pausa, cancelamento e interrupção

Pausar bloqueia a preparação/execução de novas etapas, mas não desfaz a chamada
corrente. Retomar exige confirmação e não inicia uma etapa. Cancelar registra
estado terminal e solicita interrupção da chamada daquele plano, se ainda for
a chamada corrente. Ações concluídas ou parcialmente realizadas não são desfeitas.

Cada resultado atualiza a revisão do plano. Se ele mudar entre preparação e
confirmação, atualize o painel e prepare nova proposta; não há reenvio automático.
Sair do painel não cancela uma chamada já autorizada. Após reiniciar ou restaurar
backup, etapas que estavam em andamento viram incertas e precisam de conferência
humana. Arquivo inválido ou falha de recuperação degrada apenas os planos,
preservando outros recursos e os originais para correção.

## Persistência e privacidade

`plans.json` fica no projeto e integra seu backup **sem criptografia**, com
argumentos, vínculos, estados e notas. Diferentemente de uma chamada individual
avulsa, os argumentos de um plano são deliberadamente persistidos para retomada.
Não coloque credenciais ou dados que não deseja guardar. Notas de revisão também
podem constar dos registros locais de aprovação. A criação usa um ID/hash de
rascunho no registro de aprovação, sem duplicar seus argumentos nesse registro.

Respostas MCP continuam somente em RAM, não no arquivo do plano/backup/IA.
Após reiniciar ou outra chamada substituir a última resposta, confira o destino
externo para revisar uma etapa cujo resultado não esteja mais disponível.
Restauração de backup invalida revisões efêmeras de chamadas e rascunhos.

## Limites da paridade e verificação

Planos são lineares e exclusivamente MCP. Podem ser compostos manualmente ou
usar [rascunho da IA local](PLAN_ASSISTANT.md), sempre revisado antes de salvar.
Não há criação/execução autônoma por LLM, gatilhos, execução em lote, sequências
de shell, desvios condicionais, edição de planos salvos ou verificadores
específicos de efeitos externos.

Sem testes adicionados/executados conforme pedido do usuário. Checagens limitadas
a build TypeScript/Vite, sintaxe Python e revisão de diff. Não executou ferramenta
MCP real nem validou Rust/WebView Windows neste ambiente.
