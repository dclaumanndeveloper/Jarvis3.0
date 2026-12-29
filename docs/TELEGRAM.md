# Telegram: conexão e envio revisado

Em **Produtividade → Telegram — envio revisado do resumo local**, conecte um bot
seu e envie, sob demanda, uma mensagem de teste ou o resumo local do dia para um
chat. É o primeiro recorte do canal Telegram do Jarvis 2.0: só saída, uma
mensagem por confirmação. O recurso é opcional e nada acontece ao abrir o
aplicativo ou o painel.

## Preparar o bot

1. No Telegram, abra o **BotFather**, crie um bot e copie o token.
2. Envie qualquer mensagem ao seu bot; sem isso o Telegram recusa o envio.
3. Descubra o **ID numérico** do seu chat (o próprio Telegram não o mostra; há
   bots de utilidade que informam). Nomes como `@canal` não são aceitos.
4. Em **Conectar ou substituir o bot**, informe token e ID e revise a conexão.

Ao confirmar, o Jarvis consulta o Telegram uma vez para validar o token e só
então o guarda. Nenhuma mensagem é enviada na conexão. Use **Revisar mensagem
de teste** para conferir o chat.

## Ações

| Ação | O que acontece após confirmar |
| --- | --- |
| Conectar bot | Valida o token no Telegram e guarda token e chat no cofre do sistema |
| Consultar conexão no cofre | Somente leitura local; informa se há conexão guardada |
| Mensagem de teste | Envia um texto fixo ao chat configurado |
| Resumo local | Envia o texto do briefing de [Produtividade](PRODUCTIVITY.md) mostrado na prévia |
| Esquecer conexão | Remove token e chat do cofre deste projeto |

O fluxo é **revisar → preparar confirmação → confirmar somente esta operação**.
A prévia mostra o texto integral que sairá do computador e os quatro últimos
dígitos do chat. O texto é fixado na revisão: se o resumo local mudar antes da
confirmação, vai o texto revisado. A revisão vale cinco minutos, tem uso único e
há no máximo cinco pendentes por projeto. Resumo vazio ou acima de 4096
caracteres não é enviado nem cortado.

## Envio automático de pendências novas

Depois de conectar o bot, uma única autorização revisada permite que o Jarvis
envie **sozinho**, a cada pendência nova da caixa de entrada, o título e o texto
dela ao seu chat. É uma exceção deliberada à regra de uma confirmação por
mensagem, pedida pelo proprietário do projeto e limitada assim:

- **Origens à escolha:** lembretes da agenda e itens manuais; alertas de
  [monitoramento de páginas](PAGE_MONITORING.md); prazos de tarefas. Nada além
  da caixa de entrada é lido.
- **Só o que é novo:** pendências que já existem no momento da autorização
  entram numa linha de base e nunca são enviadas, mesmo se adiadas e reabertas
  depois. Cada pendência é reservada antes do envio e sai no máximo uma vez.
- **Limites:** de 1 a 24 horas (escolha no painel), no máximo **24 mensagens** e
  **30 segundos** entre elas. A caixa é lida a cada 15 segundos, só com o
  Jarvis aberto e o projeto ativo.
- **Por padrão, só nesta sessão:** a autorização vive na memória. Nada é gravado
  no projeto nem no backup; reiniciar o Jarvis, conectar ou esquecer o bot, ou
  restaurar um backup a encerra. Sair do painel não a encerra. Para sobreviver a
  um reinício, veja [Autorização persistente](#autorização-persistente).
- **Parar a qualquer momento:** **Parar envio automático** revoga na hora, sem
  confirmação. Uma mensagem já em envio termina e tem seu recibo.
- **Falha encerra tudo:** recusa do Telegram, cofre indisponível, leitura
  inválida da caixa por três vezes ou resultado incerto encerram a autorização.
  Não há nova tentativa nem reenvio.
- **Auditoria:** cada envio gera um recibo (`confirmed` com o identificador da
  mensagem) e o encerramento gera outro com a contagem. Nenhum guarda o texto.

### Resumo do dia agendado

A mesma autorização pode incluir **um resumo do dia**, enviado uma única vez no
horário `HH:MM` escolhido, no fuso do computador (o painel informa o fuso e ele é
mostrado na revisão). O texto é o briefing determinístico de
[Produtividade](PRODUCTIVITY.md), sem IA nem leitura de outras fontes.

- **Dentro do período:** o próximo horário (estritamente depois de agora) precisa
  cair antes do fim da autorização; caso contrário ela é recusada e o painel pede
  mais duração. Para receber todo dia, use a [autorização persistente](#autorização-persistente)
  (o resumo passa a ser diário).
- **Atraso máximo de 30 minutos:** se o Jarvis estava fechado ou suspenso e o
  horário já passou há mais tempo, o resumo é marcado como **perdido** e **não é
  enviado**; um recibo `failed` com `execution_skipped` registra isso.
- **Mesmos limites:** conta nas 24 mensagens e respeita os 30 s de intervalo; tem
  prioridade sobre pendências no mesmo instante. Texto acima de 4.096 caracteres
  é cortado numa linha inteira, com aviso de que foi abreviado.
- **Sem repetição:** recusa, resultado incerto ou resumo ilegível por três
  leituras encerram a autorização. Autorização só com resumo termina como
  **concluída** depois de enviado ou perdido.
- **Auditoria:** recibo `auto_briefing` com o identificador da mensagem; o texto
  do resumo não é guardado.

### Autorização persistente

Opção "Manter após reiniciar o Jarvis", de **1 a 7 dias**, escolhida na própria
revisão (`persist_days`, vinculado ao hash da prévia). Muda só o que está aqui;
origens, linha de base, 30 s entre mensagens, falha encerra tudo e auditoria
valem como acima.

- **Arquivo:** `telegram-auto.json` na pasta do projeto, **fora do backup**.
  Guarda origens, prazo, contadores, o estado do resumo e os identificadores das
  pendências já vistas ou enviadas (até 2.000 de cada); **nunca** o texto. Escrita
  atômica; caixa com mais de 2.000 itens recusa a autorização persistente.
- **Limites:** até 7 dias e **24 mensagens por dia autorizado** (no máximo 168).
- **Retomada:** ao abrir o Jarvis, o arquivo é lido sem rede. Dentro do prazo, a
  autorização é retomada (recibo `auto_resume` na auditoria e "retomada após
  reinício" no painel); depois do prazo, é descartada com recibo e nada é
  enviado. Pendências criadas com o Jarvis fechado contam como novas.
- **Sem repetição:** a reserva de cada envio é gravada em disco **antes** da
  chamada de rede, com um marcador de envio em andamento. Se o Jarvis fechar
  nesse intervalo, a retomada encerra a autorização como **incerta** (recibo
  `uncertain`); a mensagem não é reenviada. Se a gravação falhar, nada é enviado.
- **Arquivo inválido ou adulterado:** versão, campos, tipos, limites, prazo (no
  máximo 7 dias à frente) e fuso são conferidos; qualquer falha descarta o
  arquivo com recibo `failed` e nada é enviado.
- **Resumo diário:** o resumo do dia se repete todos os dias no horário, dentro
  do prazo. Dias em que o Jarvis esteve fechado além de 30 minutos são
  **perdidos** (com recibo), sem reenvio acumulado. A concessão conclui depois
  do último resumo que cabe no prazo.
- **Revogação:** parar, esgotar o prazo ou o limite, falha de envio, trocar de
  projeto, trocar ou esquecer a conexão e restaurar um backup apagam o arquivo.
  Fechar o Jarvis o mantém. O token continua só no cofre; esquecer a conexão no
  cofre encerra a autorização.

Para autorizar é preciso que a conexão tenha sido confirmada na sessão (conectar
o bot ou **Consultar conexão no cofre**). Enquanto uma mensagem automática está
sendo enviada, ações manuais do Telegram esperam alguns segundos.

## Recibos

- **Enviado:** `confirmed` quando o Telegram responde com o identificador da
  mensagem. Isso comprova a aceitação pelo Telegram, não a leitura.
- **Conectar/esquecer:** `confirmed` depois que o worker relê o cofre.
- **Recusa definitiva** (token ou chat inválido, bot sem conversa iniciada, sem
  conexão guardada, cofre indisponível, sem resolução de rede): `failed`, e
  nada foi enviado ou guardado.
- **Prazo, queda ou resposta inválida depois de iniciado:** `uncertain`. A
  mensagem pode ter chegado; confira o chat. Não há nova tentativa automática.

## Segredos e fronteiras

- O token fica **somente no cofre do sistema** (Credenciais do Windows, Keychain
  do macOS ou Secret Service), separado por projeto. Nunca em arquivo, backup
  ZIP, histórico, auditoria, memória ou resposta da API. Sem cofre disponível a
  conexão é recusada; não há alternativa em texto claro. Requer o extra
  `telegram` (`keyring`), instalado pelo setup de desenvolvimento.
- Entre a revisão e a confirmação o token fica selado na memória do core; a
  prévia e a proposta mostram apenas os quatro últimos caracteres. Depois, só o
  processo filho (`jarvis_core.telegram_worker`) o lê do cofre.
- Cada operação é um processo filho com prazo de 15 segundos e uma única
  requisição HTTPS para `api.telegram.org`, sem redirecionamentos. Apenas
  `getMe` (na conexão) e `sendMessage` existem; o Jarvis não lê mensagens, não
  recebe comandos pelo Telegram e não usa webhooks.
- O texto enviado passa a existir nos servidores do Telegram e no chat. O
  resumo local pode conter títulos de tarefas e pendências.
- A confirmação aguarda o resultado dentro da requisição (até 15 segundos) e
  não pode ser cancelada depois de iniciada.
- Nada é gravado no projeto: o estado "conectado" vale para a sessão e volta a
  "não consultada" ao reiniciar, até uma consulta, conexão ou envio. Restaurar
  um backup não traz a conexão; revisões pendentes são descartadas.

## Diagnóstico do canal

"Revisar diagnóstico do canal" cria uma revisão de uso único. Ao confirmar, o
worker consulta o Telegram com `getMe`, `getChat`, `getChatMember` e
`getWebhookInfo`: nenhuma mensagem é enviada, nada é gravado e o Telegram vê o
seu IP e o horário. O resultado é sanitizado no worker e revalidado pelo
serviço (campos fechados, tipos e limites; resposta fora do formato falha sem
efeito):

- usuário do bot, tipo do chat (conversa privada, grupo, supergrupo, canal ou
  outro), se o chat é alcançável, o papel do bot nele e se ele pode escrever
  (em canal, só administrador com permissão de publicar);
- se há webhook e quantas atualizações aguardam.

O título do chat, nomes de pessoas e o texto de mensagens nunca são lidos nem
devolvidos. O diagnóstico fica só em memória, é mostrado com orientações em
português (por exemplo, adicionar o bot ao grupo) e some ao reiniciar ou trocar
de projeto. Chat inexistente para o bot é um resultado, não uma falha; token
recusado, rede ou tempo esgotado falham sem efeito (a leitura não é incerta).

## Leitura de mensagens recebidas

"Revisar leitura de mensagens recebidas" cria uma revisão de uso único. Ao
confirmar, o worker pede ao Telegram (`getUpdates`, sem espera, até **10**
mensagens por leitura) as atualizações pendentes do bot:

- **Só o chat configurado:** mensagens de outros chats, de bots, sem texto
  (fotos, arquivos, edições) ou vazias depois da limpeza são **contadas e
  descartadas**; seu conteúdo não é mantido. Em grupo, qualquer membro do grupo
  configurado é aceito; trate o texto como se qualquer pessoa pudesse tê-lo escrito.
- **Mínimo de dados:** só identificador, data e texto (até 1.000 caracteres,
  sem caracteres de controle nem de inversão de direção). Nomes de remetentes e
  títulos de chat nunca são lidos nem devolvidos.
- **Dado não confiável:** o texto é mostrado em citação, rotulado como tal, e
  **nunca é executado, interpretado como instrução nem respondido**. Nada o
  encaminha a modelo, rotina ou ferramenta.
- **Memória e prazo:** fica só na memória (até 50 mensagens, 30 minutos cada).
  "Esquecer mensagens lidas" apaga na hora, sem confirmação; trocar de projeto,
  esquecer ou trocar a conexão e fechar o Jarvis também apagam. Recibo e
  auditoria trazem só contagens (`received`, `ignored`), nunca o texto.
- **Entrega do Telegram:** o `offset` fica só na memória e é enviado na leitura
  seguinte, o que faz o Telegram deixar de entregar o que já foi lido. Depois
  de um reinício, o que ainda não foi confirmado (até 24 h no Telegram) pode ser
  lido de novo. Webhook ativo no bot recusa a leitura (o diagnóstico mostra).
- **Falhas:** recusa, rede ou resposta fora do formato falham sem efeito
  (a leitura nunca é incerta); o lote de resposta é limitado a 256 KB.

### Comandos a partir das mensagens lidas

Cada mensagem lida tem o botão **Copiar para a conversa (sem enviar)**. Ele só
coloca o texto no campo da Conversa e abre essa tela; **nada é enviado** até
você ler, editar se quiser e apertar "Enviar mensagem". Dali em diante vale o
fluxo normal dos [comandos locais](CONVERSATION_COMMANDS.md): consultas não
alteram dados e qualquer escrita aparece num cartão de confirmação de uso único
no app, com recibo e auditoria, mesmo com a [autonomia](AUTONOMY.md) ligada: o
rascunho copiado vai marcado como texto de fora e sempre cai no nível 3. Isso
mantém a regra de que texto externo nunca autoriza nada: o Telegram só *dita*,
quem decide é você, no app.

- Não há caminho novo no núcleo: a mensagem não chega à fila de comandos, a
  modelos, a rotinas nem a ferramentas sem esse gesto seu.
- O Jarvis **nunca responde ao Telegram sozinho** (nem o resultado do comando);
  envios continuam só pelos fluxos revisados acima.
- Texto que não for um comando reconhecido segue como qualquer mensagem digitada
  (por exemplo, para a IA local, se você a usar) e só depois do seu envio.

## Envio de arquivo

"Revisar envio do arquivo" aceita **um caminho completo por confirmação**: nada é
procurado, listado nem enviado em lote.

- **Revisão:** mostra caminho, nome, tamanho e **SHA-256** do conteúdo, e avisa que
  o conteúdo sai do computador e fica no chat, de onde o Jarvis não o apaga.
- **Conteúdo conferido:** na confirmação o worker lê o arquivo de novo, calcula o
  hash dos mesmos bytes que envia e **recusa** se diferir do revisado (arquivo
  trocado, removido ou que passou a ser proibido). Nada é enviado nesse caso.
- **Limites:** arquivo comum (sem links nem `..` no caminho), de 1 byte a **5 MB**,
  de tipo `txt md csv pdf png jpg jpeg gif webp docx xlsx pptx odt ods zip`. Nada da
  **pasta de dados do Jarvis** (bancos, auditoria, configuração) e nenhum nome ou
  pasta que lembre segredo (`.env`, chaves, senha, token, credenciais…).
- **Envio:** um `sendDocument` multipart ao host fixo, só com o arquivo e o ID do
  chat; nome do arquivo sem aspas nem quebras de linha. Prazo de 60 s; resposta
  perdida ou fora do formato é `uncertain` e **nunca** reenviada.
- **Auditoria:** recibo `confirmed` com identificador da mensagem, tamanho e os
  12 primeiros caracteres do hash; **nunca** caminho, nome ou conteúdo.

## Grupos e envio em lote (fase 15.7)

Em **Grupos e envio em lote**:

- **Acrescentar grupo:** informe um nome seu (1 a 60 caracteres) e o ID numérico negativo do grupo
  (por exemplo `-1001234567890`). É uma revisão confirmada que só grava a lista local
  `telegram-groups.json` (até 20 grupos, sem token nem texto); **nada é enviado** e o título do grupo
  no Telegram nunca é lido. O bot precisa ter sido adicionado ao grupo para conseguir enviar.
- **Enviar a um grupo pelo nome:** cada mensagem tem a sua revisão, que abre com **"ATENÇÃO — VAI PARA
  UM GRUPO"** e o nome do grupo; todos os membros veem o texto e daqui não dá para apagar. O ID completo
  fica no core; a interface vê só os 4 últimos dígitos. O worker relê a lista e recusa qualquer chat
  que não esteja nela.
- **Lote:** até 5 mensagens (uma por linha) para o chat configurado ou para um grupo da lista. O lote
  cria **uma revisão por mensagem**, mostradas e confirmadas **uma a uma** ("mensagem 2 de 3"); uma
  mensagem inválida cancela o lote inteiro antes de qualquer envio, e descartar descarta todas.
  Não há envio de várias mensagens com uma confirmação.
- **Remover da lista** não pede confirmação (é tirar um destino) e descarta revisões abertas para ele.
- **Persistência:** `telegram-groups.json` fica no projeto, **fora do backup**, como `telegram-auto.json`:
  só faz sentido junto do bot guardado no cofre deste computador. Arquivo inválido é preservado e
  bloqueia só os envios a grupos.

## Limitações

- O envio automático cobre só pendências novas da caixa de entrada e só com o
  Jarvis aberto: a autorização persistente é retomada ao reabrir, mas nada é
  enviado com o aplicativo fechado. O resumo do dia vale uma vez numa
  autorização comum e diariamente numa persistente, no fuso do computador, e não
  inclui clima, cotações nem outras fontes externas.
- Alertas de conexão ou erro do próprio Jarvis não são encaminhados.
- Um bot e um chat configurado por projeto, mais até 20 grupos da lista local; sem formatação.
  Mensagens digitadas só pelo lote, uma revisão por mensagem. Anexos só como um arquivo por vez,
  e só ao chat configurado.
- O diagnóstico do canal e a leitura de mensagens são só leitura (ver acima); fora
  deles, a recusa informa as causas prováveis, mas o Jarvis não repassa a
  resposta bruta do Telegram. Copiar uma mensagem lida para a Conversa continua
  pedindo o cartão. O canal de conversa pareado, abaixo, é outro caminho.

## Canal de conversa pareado

Em **Produtividade → Telegram — conversa com o dono**:

1. Conecte o bot no painel de envio revisado.
2. **Gerar código de pareamento** mostra um código de 6 dígitos, válido por 10 minutos.
3. Envie o código ao bot numa conversa **privada**.
4. A escuta por long polling liga junto com o pareamento e também roda se o core
   estiver em segundo plano. **Desligar escuta** e **Desparear** param na hora.

Só a conta pareada, no chat privado, vira pedido. Grupo, canal, outra pessoa e
mensagem encaminhada são ignorados. O Jarvis responde no mesmo chat. Ações de
nível 1 podem rodar sozinhas, com teto, recibo, auditoria e botão Parar. O fuso
dos comandos com data é o gravado no painel (padrão: fuso do computador).
Pendências que pedem confirmação aparecem no mesmo painel. Falhas de resposta
ficam visíveis. Nota de voz é transcrita no aparelho com o motor e o modelo
já configurados em Sistema → Voz; OGG/Opus do Telegram é aceito e convertido
para WAV antes do motor. Sem essa configuração a nota não é transcrita. Nível 2
e 3 pedem confirmação no aplicativo. Bot, cofre e rede reais não foram validados
nesta entrega.
- Esquecer a conexão não revoga o token; faça isso no BotFather se necessário.

## Evidências

Testes sintéticos (`packages/core/tests/test_telegram.py`) usam cofre, HTTP e
worker falsos e cobrem validação e mascaramento do token, armazenamento só no
cofre, isolamento por projeto, texto fixado na revisão, uso único, expiração,
descarte, limites, classificação de recusa/incerteza, host e métodos fixos, e o
fluxo pela API sem token em respostas, histórico ou auditoria. O envio
automático (`packages/core/tests/test_telegram_auto.py`) é testado com relógio,
caixa e remetente falsos: validação de duração e origens, linha de base, envio
único por pendência, filtro por origem e visibilidade, espaçamento e limite de
24 mensagens, expiração, parada, recusa e resultado incerto sem nova tentativa,
parada durante um envio, encerramento por troca de conexão ou restauração, e um
caso com o `ProductivityHub` real e outro pela API local com o agendador do
core, conferindo que texto e token não chegam à auditoria. O painel passou por
checagem de tipos e build. **Nenhuma conexão ou envio real foi feito**: bot,
cofre do sistema, rede e interface nativa não foram validados.

## Desfazer um envio (fase 16.3)

Em Telegram → **Enviadas nesta sessão** aparecem as mensagens que o bot mandou daqui (teste, resumo, texto, arquivo
ou grupo), só na memória e até 20. **Revisar exclusão** prepara uma revisão própria, que começa com
**ATENÇÃO — APAGA PARA TODOS**, e só ao confirmar o bot apaga aquela mensagem no chat configurado ou no grupo da
lista (o worker confere o grupo de novo).

- O Telegram só deixa o bot apagar as próprias mensagens por 48 horas; depois disso o botão fica desabilitado.
- Quem já leu pode ter visto, e uma notificação já entregue não volta.
- Os envios automáticos de pendências não entram na lista. Desconectar o bot, trocar de projeto ou restaurar um backup
  esquece a lista.
- Uma tentativa, sem repetição; resposta perdida é incerta.

## Autonomia

Com o grupo Telegram ligado em Sistema → Autonomia (desligado por padrão), enviar texto ao chat ou a um grupo pelo
painel sai sem o segundo clique, dentro do teto por hora e com registro. Arquivo, apagar enviada, resumo, envio
automático e conexão continuam pedindo confirmação. Veja [Autonomia por nível](AUTONOMY.md).
