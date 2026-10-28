# Reuniões locais

Selecione o projeto e abra **Reuniões**. Informe um título e importe um WAV
PCM de 16 bits, mono ou estéreo, de até 250 MB (8 a 96 kHz).
Whisper.cpp usa os arquivos configurados em Sistema → Voz local.
O áudio não é arquivado; revise a transcrição, limitada a 120.000 caracteres,
e use Revisar salvamento → Confirmar. Também é possível digitar a transcrição.
Importar áudio não salva texto nem chama a IA.

Escolha uma reunião salva e use **Revisar geração de ata com IA local**.
A confirmação autoriza enviar somente a transcrição salva ao Ollama configurado
em Sistema. O resultado é um rascunho, sem executar ações. Gerar novamente
substitui o rascunho anterior, após nova confirmação. IA desativada ou falha de
inferência não deve ser confundida com uma ata concluída: confira o recibo.

Leia o rascunho, copie um trecho para **Decisão ou encaminhamento revisado** e
edite antes de usar Revisar decisão no projeto ou Revisar tarefa. Cada publicação
exige sua própria confirmação. Tarefas aceitam até 500 caracteres; decisões,
até 4.000. Esses registros podem ser acompanhados nos painéis existentes.

Reuniões ficam em `meetings` no workspace e acompanham o backup ZIP do projeto.
Salvamento e geração aprovados produzem recibos na auditoria. Título, transcrição
e rascunho permanecem após reiniciar e são isolados por projeto.

Esta entrega não captura reuniões ao vivo nem identifica locutores.
Não há envio cloud nem inclusão automática das
transcrições na memória ou no contexto da conversa. Configure Whisper/Piper e
Ollama separadamente antes de testar a inferência real.

## Áudio longo, cancelamento e retomada

O áudio é dividido em trechos de 60 segundos, sem descartar amostras. O painel
mostra quantos trechos foram concluídos. Cancelar após o trecho atual preserva
o resultado em andamento e impede o início dos próximos trechos. O processo
Whisper do trecho atual precisa terminar; ele não é interrompido à força.

Os textos concluídos ficam no armazenamento local da interface, identificados
por projeto e SHA-256 do áudio. Selecione o mesmo WAV para retomar após fechar,
cancelar ou falhar. O áudio original precisa continuar disponível. Esses
checkpoints de transcrição não fazem parte do backup do projeto e podem ser
removidos ao limpar os dados da interface; só a reunião salva integra o backup.
Alterações manuais não substituem os checkpoints brutos: revise após retomar.

Atas de textos acima de 6.000 caracteres são geradas por resumos de todos os
trechos e consolidação hierárquica. A transcrição integral permanece salva;
resumos podem perder detalhes e a ata precisa de revisão. Resumos intermediários
são preservados em `meetings/*.draft-progress`, permitindo retomar a primeira
etapa após falha, sem repetir os trechos já resumidos. Mudança de transcrição
ou configuração da IA invalida essa retomada. Cada trecho pode aguardar até
180 segundos pelo Ollama; a geração total pode levar vários minutos.
