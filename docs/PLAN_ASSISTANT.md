# Rascunho de plano por IA local

Atualização: [regressões dedicadas](REGRESSION_VALIDATION.md) agora cobrem prévia,
vínculos, schema e cancelamento com modelo falso. Limites de execução real
continuam válidos; a descrição da entrega original abaixo é histórica.

Em **Tarefas → Planos de execução MCP**, abra **Sugerir rascunho com IA — nunca executar automaticamente**.
Aceita Ollama habilitado, perfis locais (`ollama` e `llama_cpp`) ou perfis
**cloud revisados** (`openai` e `nvidia`), além de catálogo MCP descoberto e
validador JSON Schema disponível. Não inicia servidores nem chama ferramentas para
gerar sugestões.

**Sugerir ferramentas pelo objetivo** ordena deterministicamente até oito
ferramentas do catálogo já descoberto sem chamar modelos nem marcar caixas
sozinho. Antes de usar um perfil em nuvem na geração do rascunho, a prévia e a
proposta exibem alerta de saída do computador, URL fixa, objetivo completo e
schemas selecionados; falhas pós-envio produzem recibo `uncertain` sem fallback
para Ollama local.

## Prévia, autorização e saída

Informe objetivo de até 2.000 caracteres e selecione de uma a oito ferramentas.
**Ver exatamente o que será enviado** monta uma prévia do objetivo e dos
schemas/descrições selecionados. Catálogo completo selecionado deve caber em
6.000 caracteres: se exceder, selecione menos ferramentas. Nada é truncado
silenciosamente. Histórico, notas, saúde, memória, arquivos e respostas de
outras ferramentas não são incluídos automaticamente.

**Revisar geração → Confirmar envio local e geração** autoriza somente o
conteúdo daquela prévia ao modelo/endpoint Ollama mostrado. Mudança de modelo,
configuração ou vínculo de ferramentas exige nova revisão. A aprovação guarda
ID/hash da prévia, não o objetivo ou argumentos. Prévia efêmera expira em cinco
minutos e há limite de dez revisões. Descartar/restaurar backup as invalida.

A geração ocorre em thread, com até 180 segundos por requisição ao Ollama.
O transporte aceita somente loopback, recusa redirecionamentos, não encaminha
contexto a proxies HTTP ambientes e limita respostas a 1 MiB. Não há fallback
para cloud. A validação dos argumentos usa processos separados de até cinco
segundos por etapa; esse tempo pode somar ao da inferência.

O JSON sugerido é aceito apenas com título, até dez etapas e perguntas opcionais.
Servidor/ferramenta deve pertencer à seleção original, os vínculos precisam
continuar iguais e cada objeto de argumentos deve passar no schema. Schema
válido não comprova que valores, fatos, caminhos ou intenção estejam corretos:
revise tudo. Descrições e resultados são dados não confiáveis, não autorização.
Se houver perguntas pendentes, complemente o objetivo e gere outra vez.

## Usar não salva nem executa

Confira o objetivo/modelo usados na saída — editar o objetivo no formulário
não muda um resultado anterior. **Usar no editor** substitui o rascunho manual
atual, sem salvar ou executar. Confira os argumentos no editor; remova e adicione
etapas se precisar corrigi-las. Salvar exige confirmação separada e cada etapa
do plano salvo continua exigindo a aprovação/revisão descrita em
[Planos de execução](EXECUTION_PLANS.md).

Prévia, objetivo e saída ficam apenas em RAM até descarte ou fechamento do core.
Não entram na memória/conversa da IA, no arquivo de planos ou no backup por
serem gerados. Ao salvar o plano deliberadamente, seus argumentos passam a
integrar `plans.json`/backup sem criptografia, conforme o aviso do editor.

Descartar limpa resultado e aprovações locais. Não interrompe imediatamente
uma inferência já enviada ao Ollama: ela pode continuar até responder/expirar,
mas sua saída será descartada e não executará ferramentas. Sair do painel não
é cancelamento; volte para acompanhar/descartar. Não há repetição automática.

## Limites e verificação

Isto não é agente autônomo, busca na web, leitor de arquivos ou verificador de
efeitos externos. Não há tool calling direto pelo LLM nem aprendizagem de
autorizações. Nenhum dado pessoal real ou servidor MCP foi usado nesta entrega.
Por pedido do usuário, não foram adicionados/executados testes. Somente build
TypeScript/Vite, sintaxe Python e diff; Rust, Windows e inferência real não
foram verificados neste ambiente.
