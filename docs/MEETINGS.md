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

A captura ao vivo pode usar o microfone, o áudio do sistema (o que toca no
computador, como a outra ponta de uma chamada) ou os dois juntos; veja
[Áudio do sistema](#áudio-do-sistema-fase-158). Opcionalmente, você pode ativar **Rotular locutores localmente**
para segmentar pausas e prefixar trechos como `[Locutor 1]`, `[Locutor 2]`… (2 a 6
rótulos acústicos aproximados, **nunca identificação biométrica**; vetores da
sessão ficam apenas em RAM durante os trechos e o áudio nunca é persistido).
Em reuniões salvas com esses marcadores, **Rótulos locais de locutores** permite
definir apelidos de exibição via proposta revisada e confirmação (`relabel`),
preservados no arquivo da reunião e no backup ZIP.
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

## Captura pelo microfone

Em Reuniões → Capturar pelo microfone, clique em Iniciar gravação e conceda a
permissão do sistema. A tela indica MICROFONE ATIVO e duração. Parar gravação
desliga os tracks e preserva também as amostras finais; sair da tela ou trocar
de projeto interrompe a captura. Fechar abruptamente o aplicativo pode perder
até os últimos 30 segundos ainda não enviados pelo processador de áudio.

Os trechos PCM de 30 segundos ficam temporariamente no IndexedDB da interface,
separados por projeto. Não são enviados à IA. Clique em Transcrever / retomar
captura para usar o Whisper.cpp configurado. O contador mostra progresso por
trecho e permite cancelar após o trecho atual. Falhas preservam os trechos para
nova tentativa; não se inicia outra captura até recuperar ou descartar a anterior.

Após transcrever cada trecho, seu áudio é apagado e o texto é preservado no
checkpoint. Apagar captura temporária remove áudio e textos desse checkpoint,
mas mantém a transcrição já preenchida no formulário para revisão. Só Salvar
confirmado grava uma reunião no projeto; ata e extração de sugestões exigem
autorizações separadas para chamar o Ollama. Capturas temporárias não integram o backup do projeto e dependem da
persistência do armazenamento da interface. Limpar dados do aplicativo remove
essas capturas. Falta de espaço pode interromper a preservação do áudio.

## Sugestões revisáveis da reunião

Na reunião salva, abra **Ações revisáveis → Revisar extração de sugestões com IA local**.
Confirme o envio da transcrição ao Ollama local. A extração percorre todos os trechos
de até 6.000 caracteres e não cria tarefas ou decisões. A ata e a transcrição são preservadas.
Cada sugestão traz uma citação literal, mas ainda pode conter erros de interpretação.
Responsáveis e datas não explícitos devem permanecer vazios (“não informado”).

Revise cada texto, responsável e prazo e escolha **Revisar criação da tarefa** ou
**Revisar registro da decisão**, depois **Confirmar**. Dúvidas permanecem apenas
para consulta. Não há seleção nem execução automática em lote. Datas relativas
devem ser preenchidas manualmente durante a revisão.

Os identificadores e o estado das sugestões ficam no arquivo da reunião, por projeto,
incluídos nos backups. Extrair novamente reutiliza as sugestões existentes.
Confirmar novamente uma sugestão já aplicada não a duplica, mesmo se a tarefa tiver
sido excluída. O registro manual de trechos é independente e não possui essa deduplicação.
Se o processo cair durante uma confirmação, o item fica bloqueado: confira tarefas,
decisões e auditoria antes de fazer qualquer registro manual. Não há repetição automática
de efeitos cujo resultado seja incerto.

Teste: salve uma transcrição com tarefa, responsável, data ISO, decisão e dúvida;
extraia sugestões, revise e confirme uma de cada vez. Confira Tarefas e o caderno
do projeto. Reinicie e verifique que os itens continuam registrados e desabilitados.

## Perfis de IA locais e nuvem revisada em reuniões

Em **Reuniões do projeto**, ao selecionar uma reunião salva, é possível escolher em
**Modelo para ata e sugestões** entre:

- **Ollama local** configurado em Sistema → IA local (padrão; nunca troca para nuvem automaticamente);
- **Perfis locais do projeto** (`ollama` e servidor `llama.cpp` em loopback cadastrados em Sistema → Provedores de IA);
- **Perfis em nuvem do projeto** (**OpenAI** e **NVIDIA NIM**), somente quando escolhidos explicitamente.

Antes de confirmar `draft` ou `suggest` com um perfil cloud:

- o aplicativo exibe um alerta de envio para fora do computador, a URL HTTPS fixa do provedor,
  a contagem de caracteres e trechos e a transcrição completa a ser enviada;
- a chave de API do projeto só é lida do cofre do sistema dentro do subprocesso isolado `meeting_worker`,
  nunca no frontend nem na lista de perfis;
- transcrição ou perfil alterados entre a preparação e a confirmação invalidam a proposta;
- interrupção, limite de tamanho ou resposta sem citação verificável após envio ao provedor
  geram recibo `uncertain` e preservam a transcrição, a ata anterior e `.draft-progress`
  (que vincula a assinatura também ao perfil escolhido), **sem fallback para Ollama local nem repetição automática**.

Teste offline adicional: validar rascunho/sugestões com `llama_cpp`, retomada e invalidação de
`.draft-progress` ao trocar de perfil, recusa sem `ai_workspace` e classificação `failed` vs
`uncertain` em `test_meeting_profiles.py` (provedores e cofre reais ainda não validados).

## Acompanhar encaminhamentos

Ao selecionar uma reunião salva, **Acompanhamento dos encaminhamentos** mostra as
tarefas criadas pelas sugestões confirmadas: estado atual (aberta, concluída,
pausada ou cancelada), responsável, prazo e progresso das etapas. A leitura é
atualizada a cada cinco segundos enquanto a tela está aberta e pelo botão
**Atualizar acompanhamento**. Falhas de leitura são exibidas, sem apresentar
o último estado conhecido como se fosse atual.

**Abrir tarefa** leva diretamente à tarefa selecionada em **Etapas e progresso**.
Ali, **Reunião de origem** volta à reunião correspondente. Alterações de tarefa
continuam exigindo as aprovações existentes; acompanhar não modifica dados nem chama IA.

O vínculo utiliza os identificadores já persistidos nas sugestões da reunião,
inclusive nas criadas na fase anterior. Renomear a tarefa não perde o vínculo.
Excluir uma tarefa a deixa indisponível no acompanhamento e não a recria.
Confirmações interrompidas continuam sinalizadas como incertas, mesmo se a tarefa
existir. Tarefas registradas manualmente por cópia de texto não recebem vínculo
automático. Os vínculos continuam no backup da reunião, isolados por projeto.

Teste: confirme uma tarefa sugerida, abra-a pelo acompanhamento, revise seu
responsável e pause-a. Volte pelo botão da reunião de origem e confira o estado.
Retome/conclua a tarefa, teste exclusão e reinicie o aplicativo. Confira também
que trocar de projeto não mantém a seleção da reunião ou tarefa anterior.

## Áudio do sistema (fase 15.8)

Em Reuniões → Capturar pelo microfone, o campo **Fonte do áudio** oferece:

- **Microfone**, como antes;
- **Áudio do sistema**, o que toca no computador (a outra ponta de uma chamada,
  um vídeo);
- **Microfone e áudio do sistema**, somados numa única faixa mono de 16 kHz.

Para o áudio do sistema o aplicativo pede o compartilhamento de tela do próprio
WebView. No Windows, o WebView2 tira esse som do loopback WASAPI do dispositivo
de saída, sem driver nem programa extra. O seletor é o consentimento do sistema
operacional: escolha a **tela inteira** e marque **compartilhar o áudio do
sistema**. A faixa de vídeo é parada no instante em que chega e nunca é lida nem
gravada; só o som entra nos mesmos trechos de 30 segundos do microfone, com os
mesmos checkpoints, transcrição pelo Whisper.cpp e revisão antes de salvar.

Se nenhum áudio for compartilhado, nada é gravado e tudo é liberado, com a
explicação de como marcar a opção. Se você recusar o compartilhamento depois de
o microfone já ter sido aberto, o microfone também é liberado. Encerrar o
compartilhamento pela barra do sistema para a gravação e preserva o que já foi
capturado. O indicador fixo mostra qual fonte está ativa.

Gravar outras pessoas exige que elas saibam: a tela lembra de avisar a reunião.
O som do sistema inclui também notificações e qualquer outro aplicativo que
tocar durante a gravação. Em macOS e Linux o WebView pode não oferecer áudio do
sistema; nesse caso o aplicativo diz que a plataforma não oferece e nada é
gravado. Ainda não foi validado no Windows real (Fase 15).
