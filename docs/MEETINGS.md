# Reuniões locais

Selecione o projeto e abra **Reuniões**. Informe um título e importe um WAV
de até 25 MB. Whisper.cpp usa os arquivos configurados em Sistema → Voz local.
O áudio não é arquivado; revise a transcrição, limitada a 6.000 caracteres,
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

Esta primeira entrega não captura reuniões ao vivo, identifica locutores nem
processa áudio longo em lotes. Não há envio cloud nem inclusão automática das
transcrições na memória ou no contexto da conversa. Configure Whisper/Piper e
Ollama separadamente antes de testar a inferência real.
