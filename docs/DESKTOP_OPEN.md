# Abrir, capturar a tela e bloquear por comando revisado

Em **Conversa**, texto digitado ou revisado após transcrição pode pedir para
abrir uma pasta conhecida, o último download, um site ou um aplicativo de uma
lista fechada, capturar a tela ou bloquear o computador, **somente no Windows**. É mais um recorte do controle do
computador do Jarvis 2.0, ao lado de [volume e mídia](MEDIA_CONTROL.md).

## Pedidos aceitos

| Pedido | Resultado |
| --- | --- |
| `abrir pasta downloads`, `abrir pasta de documentos` | Proposta de abrir a pasta no Explorador |
| `abrir último download` | Proposta com o nome do arquivo mais recente de tipo permitido |
| `abrir site github`, `abrir site exemplo.com/guia` | Proposta com o endereço HTTPS exato |
| `abrir aplicativo calculadora` | Proposta de abrir um aplicativo da lista |
| `abrir youtube`, `abra o chrome`, `abrir downloads` | O mesmo, quando o nome é exatamente um item listado |
| `tirar print`, `captura de tela`, `capturar a tela` | Proposta de salvar a tela inteira como PNG |
| `bloquear tela`, `bloqueie o computador` | Proposta de bloquear a tela do Windows |
| `fechar aplicativo chrome`, `feche o app bloco de notas` | Proposta de pedir o fechamento das janelas do aplicativo |
| `esvaziar a lixeira`, `limpar lixeira` | Proposta de apagar em definitivo o conteúdo da Lixeira, com a contagem atual |
| `desligar o computador`, `reiniciar o pc` | Proposta de desligar ou reiniciar o Windows com prazo de 60 segundos |
| `cancelar desligamento` | Proposta de abortar um desligamento ou reinício pendente |
| `defina o brilho para 40`, `ajuste o brilho da tela em 80%` | Proposta de mudar o brilho do painel interno (0–100) |
| `copie para a área de transferência: texto` | Proposta de copiar exatamente o texto digitado (até 500 caracteres) |
| `limpar a área de transferência` | Proposta de apagar o que estiver copiado |
| `hibernar o computador`, `suspender o notebook` | Proposta de hibernar ou suspender o Windows em cerca de 3 segundos, sem aviso e sem como cancelar |

- **Pastas:** documentos, downloads, imagens, músicas, vídeos e área de trabalho
  do perfil do usuário, respeitando o redirecionamento do Windows (OneDrive).
- **Aplicativos:** calculadora, bloco de notas, explorador de arquivos
  (`arquivos`), câmera, configurações, chrome e edge. Não há prompt de comando,
  PowerShell nem aplicativo fora da lista.
- **Sites:** os nomes conhecidos do 2.0 (google, youtube, github, gmail,
  wikipedia e outros) ou um endereço. Domínio sem esquema vira `https://`.
- **Último download:** o arquivo de modificação mais recente diretamente na
  pasta Downloads, entre documentos, imagens, áudio, vídeo e compactados.
  Executáveis, scripts, atalhos e instaladores nunca são escolhidos.

A gramática é determinística e ancorada no início da mensagem, como os demais
[comandos locais](CONVERSATION_COMMANDS.md). `abrir <nome>` sem `pasta`, `site`
ou `aplicativo` só é comando quando o nome inteiro está em uma das listas;
"abrir a porta" ou um caminho como `abrir C:\...` seguem para a conversa comum.
Respostas de modelos, memória e documentos não geram ações.

## Brilho e área de transferência

- **Brilho:** valor inteiro de 0 a 100, aplicado ao painel **interno** (notebook ou tela integrada) pelo WMI do
  Windows (`WmiMonitorBrightnessMethods`). Monitores externos normalmente não expõem isso e o Windows recusa;
  nesse caso o recibo é `failed` e nada muda. O nível final não é lido de volta (`dispatched`, não `confirmed`).
- **Copiar:** só o texto que **você digitou** no pedido, de 1 a 500 caracteres (limite do pedido ao worker).
  O texto segue pela entrada padrão do PowerShell fixo, nunca dentro da linha de comando, e o recibo não o repete.
- **Limpar:** esvazia a área de transferência; não há como desfazer pelo Jarvis.
- **Ler a área de transferência não existe, de propósito:** o conteúdo pode ser senha ou código e iria para o
  histórico, a auditoria ou um provedor de IA. Se isso for desejado, precisa de decisão própria (por exemplo,
  mostrar só no cartão, sem gravar).
- As três ações são de **nível 3** na [política de autonomia](AUTONOMY.md): sempre pedem confirmação de uso único.
  O desfazer não se aplica a elas. Brilho e área de transferência não foram validados em hardware real.

## Captura de tela e bloqueio

A captura copia **todos os monitores** em um único PNG e o grava na pasta
**Imagens** do usuário como `captura_AAAA-MM-DD_HH-MM-SS.png`. Nenhum arquivo
existente é substituído; se o nome já existir, recebe um sufixo. A imagem inclui
tudo o que estiver visível, inclusive a janela do Jarvis com o cartão. Ela fica
só no computador: não entra no projeto, no backup, na memória nem é enviada a
modelos. Não há escolha de monitor, janela, região, pasta ou formato, e o 2.0
salvava na área de trabalho.

O bloqueio pede ao Windows para bloquear a estação. Programas continuam abertos
e nada é encerrado; a volta exige a senha ou o PIN do usuário.

Pedidos com complemento, como "tirar print e enviar por e-mail" ou "bloquear o
contato", não são comandos locais e seguem para a conversa comum.

## Fechar aplicativos

`fechar aplicativo` aceita só **bloco de notas, chrome e edge**. O worker acha as
janelas visíveis desse executável e envia a cada uma o pedido normal de
fechamento (`WM_CLOSE`); **nunca encerra o processo à força**. O aplicativo pode
perguntar se você quer salvar, e trabalho não salvo pode ser perdido se você
descartá-lo ali. No navegador, o pedido vale para todas as janelas e abas.

- **Aplicativos da Microsoft Store (fase 15.6):** `fechar aplicativo calculadora`,
  `câmera`, `configurações` ou `fotos`. As janelas deles pertencem ao
  `ApplicationFrameHost.exe`; o worker só pede para fechar a moldura que hospeda
  o processo do próprio app (`CalculatorApp.exe`, `WindowsCamera.exe`,
  `SystemSettings.exe`, `Microsoft.Photos.exe`), também com `WM_CLOSE`, nunca à força.
  As molduras de outros apps da Store não são tocadas. O recibo segue as regras abaixo.
- **Fora da lista, de propósito:** o Explorador, que também hospeda a área de
  trabalho e a barra de tarefas.
- **Recibo:** `confirmed` só quando nenhuma janela restou depois de até 3 segundos;
  janelas ainda abertas (por exemplo, aguardando salvar) dão `dispatched` com a
  contagem; nenhuma janela aberta dá `failed` sem efeito; resultado ilegível ou
  interrupção dão `uncertain`, sem nova tentativa. Fechar não pode ser desfeito.

## Abrir pelo menu Iniciar (fase 15.6)

`abrir no menu iniciar NOME` (ou `abra NOME pelo menu iniciar`) procura um item com
esse **nome exato** no menu Iniciar. A leitura usa `Get-StartApps` do PowerShell do
System32, com um comando fixo e nada do seu texto na linha de comando; é só leitura.

- Com um único item de nome exato, o cartão mostra o nome e o identificador (AppID) que
  será aberto. Com vários ou nenhum, a Conversa lista até cinco parecidos e não prepara nada.
- **Nunca oferecidos:** prompt de comando, PowerShell, Terminal, editor do registro,
  consoles de administração (`mmc`, `.msc`), instaladores e desinstaladores, hosts de
  script (`wscript`, `cscript`, `mshta`, `rundll32`) e o Painel de Controle.
- Ao confirmar, o worker lê o menu de novo e só abre se o mesmo item continuar lá, por
  `shell:AppsFolder\AppID`, como um clique no menu. Recibo `dispatched`: a janela não é
  verificada.

## Abrir site em outro navegador (fase 15.6)

`abrir site github no firefox` abre o endereço HTTPS em **chrome, edge, firefox, brave ou
opera**, em vez do navegador padrão. O executável vem dessa lista fixa e o Windows o
encontra pelo registro (App Paths); o endereço já validado é o único argumento e é
recusado se tiver espaços, aspas ou caracteres de comando. Se o navegador não estiver
instalado, o Windows recusa e nada abre.

## Esvaziar a lixeira

`esvaziar a lixeira` lê a Lixeira do Windows (somente leitura) e mostra na revisão
**quantos itens e quantos bytes** serão apagados em definitivo. Isso **não pode
ser desfeito**. Na confirmação, o worker lê a lixeira de novo e só esvazia se a
contagem for exatamente a revisada; se algo entrou ou saiu nesse intervalo, nada é
apagado e o pedido deve ser refeito. O Windows não pergunta de novo (sem
confirmação, progresso nem som), porque a revisão do Jarvis é a confirmação.

- **Recibo:** `confirmed` só quando a lixeira lida depois está vazia; se restarem
  itens, `dispatched` com a contagem; resultado ilegível ou interrupção,
  `uncertain`, sem nova tentativa. Lixeira já vazia ou ilegível só responde, sem
  proposta.
- **Escopo:** a Lixeira do usuário atual em todas as unidades; nada de arquivos
  fora dela e nenhum caminho vindo do pedido.

## Desligar e reiniciar

`desligar o computador` e `reiniciar o computador` (também `pc`, `notebook`,
`laptop`) preparam uma proposta que, ao ser confirmada, agenda a operação no
Windows com **prazo de 60 segundos**: o Windows mostra o próprio aviso e, no fim
do prazo, encerra todos os programas. Trabalho não salvo pode ser perdido. O 2.0
usava 10 segundos e não tinha como interromper.

- **Cancelar:** `cancelar desligamento` (ou `cancelar reinício`) é uma proposta
  comum: revise e confirme antes do prazo. O Windows informa se havia algo
  pendente; sem pendência, nada muda e o recibo é uma falha sem efeito.
- **Sem forçar, sem parâmetros:** o worker roda só o `shutdown.exe` fixo de
  System32, sem shell, com `/s` ou `/r` e `/t 60`, ou `/a` para cancelar. Nada do
  pedido vira argumento; não há `/f`.
- **Recibo:** `dispatched` para desligar e reiniciar (o Jarvis não observa o
  resultado), `confirmed` para cancelar (o código de saída do Windows confirma o
  aborto), `failed` sem efeito se o Windows recusar (por exemplo, já há um
  agendado), `uncertain` em interrupção, sem nova tentativa.
- **Sem reaproveitar autorização:** cada pedido é uma confirmação de uso único.
  Um plano agendado pode citar o comando, mas só como lembrete.

## Hibernar e suspender

`hibernar o computador` e `suspender o computador` (também `pc`, `notebook`, `laptop`; verbos
no imperativo também valem) preparam uma proposta que, ao ser confirmada, hiberna ou
suspende o Windows cerca de **3 segundos depois**. Diferente de desligar, **não há aviso do
Windows nem como cancelar**: a revisão avisa para salvar o trabalho antes.

- **Hibernar** salva o estado em disco e desliga; ao ligar, tudo volta como estava. Só
  funciona se a hibernação estiver ativada no Windows (`powercfg /hibernate on`); se não
  estiver, nada acontece e o Jarvis não percebe.
- **Suspender** coloca o computador para dormir; o estado fica na memória e se perde se
  faltar energia antes de acordar. Usa a API `SetSuspendState(False, False, False)` do Windows
  (não o `rundll32`, que hiberna quando a hibernação está ativa).
- **Por que 3 segundos:** o worker inicia um auxiliar destacado, com código e argumentos fixos
  (sem shell, nada do pedido), que espera 3 s e então executa a ação. Assim o core registra o
  recibo e a auditoria antes de o computador parar. O auxiliar tenta sair do *job object* do
  worker; se o Windows proibir, é iniciado sem isso (e pode terminar junto com o worker, caso
  em que nada acontece).
- **Recibo:** sempre `dispatched` (o Jarvis não observa o resultado); `failed` sem efeito se o
  auxiliar não puder ser iniciado; `uncertain` em interrupção, sem nova tentativa.
- **Sem reaproveitar autorização** e sem parâmetros: cada pedido é uma confirmação de uso
  único. Um plano agendado pode citar o comando, mas só como lembrete.
- **Não validado:** nenhum hibernar ou suspender real foi feito; o comportamento do auxiliar
  destacado dentro do app empacotado e a hibernação desativada só podem ser conferidos no
  computador alvo.

## Confirmação e recibos

Nada é aberto ao enviar a mensagem. O cartão mostra o caminho da pasta, o nome
do arquivo, o endereço ou o aplicativo, e **Confirmar somente este comando**
autoriza uma única abertura, com as regras de validade, descarte, projeto e uso
único dos comandos locais.

- Aberturas e bloqueio são sempre `dispatched`: o Windows aceitou o pedido, mas
  o Jarvis não observa se a janela abriu, o que ela mostra ou se a tela bloqueou.
- A captura é `confirmed` somente depois que o novo arquivo é encontrado na
  pasta Imagens com o tamanho gravado. Se o worker responder mas o arquivo não
  estiver como esperado, o recibo é `uncertain`.
- Alvo ausente, alterado ou recusado pelo Windows antes de abrir é `failed`.
- Interrupção depois de iniciado é `uncertain`. Sem nova tentativa automática.

O último download é fixado pelo nome visto na revisão. Na confirmação o arquivo
precisa continuar em Downloads, ser um arquivo comum e ter extensão permitida;
um download mais novo feito nesse intervalo não é aberto no lugar dele.

## Fronteiras

Cada operação roda em um processo filho do próprio Python do core
(`jarvis_core.desktop_worker`), com prazo de dez segundos (trinta para a
captura) e sem shell. Captura e bloqueio não aceitam parâmetro algum; a captura
usa a cópia de tela do Windows (GDI) e grava o PNG com a biblioteca padrão. O pedido
carrega apenas a chave da pasta, o nome do arquivo, a chave do aplicativo ou o
endereço; o worker revalida e resolve o alvo de novo e usa somente a abertura
padrão do Windows (`os.startfile`), sem linha de comando, argumentos ou verbo.

Endereços aceitam apenas `https://`, domínio público com ponto, sem usuário,
senha, porta diferente de 443, IP, `localhost` ou outros esquemas (`http`,
`file`, `ms-settings`, `javascript`). O site é aberto pelo navegador padrão; o
core não faz requisição de rede nem lê a página.

Preparar a revisão lê a lista de nomes e datas da pasta Downloads (até 20.000
entradas) e o registro de pastas do usuário; o conteúdo dos arquivos nunca é
lido. Nome de arquivo e endereço aparecem no cartão e na conversa, mas não na
evidência do recibo. Não há dependência, persistência, formato de backup, rota
de API ou comando Tauri novos. Nada roda ao iniciar. Em Linux e macOS a
capability `desktop` fica desativada e os pedidos respondem que o recurso está
indisponível.

## Limitações

- Fechar só os aplicativos listados; menu Iniciar só por nome exato, sem digitação
  simulada; sem abrir arquivos ou pastas por caminho livre, como no 2.0.
- Sem lista de aplicativos ou sites configurável pelo usuário.
- `chrome` e `edge` dependem de estarem instalados e registrados no Windows.
- Sem hibernar/suspender com prazo ou cancelamento (limitação do Windows para essas ações).

## Evidências

Testes sintéticos (`packages/core/tests/test_desktop.py`) usam um worker falso
e uma pasta de perfil temporária, e cobrem reconhecimento ancorado, resolução
de pastas com e sem redirecionamento, escolha e fixação do último download,
recusa de executáveis, caminhos, esquemas e hosts não permitidos, uso único,
descarte, capability desativada, plataforma não suportada, revalidação do
worker, a codificação do PNG, a gravação sem substituir arquivos, os recibos de
captura e bloqueio e o fluxo pela API local. O processo filho só é exercitado
com pedidos recusados, para não abrir janelas nem bloquear a CI. A cópia real
da tela roda apenas no Windows da CI, para uma pasta temporária, e o teste
aceita que a sessão sem área de trabalho recuse a cópia. **Nenhuma abertura,
captura ou bloqueio foi validado em um computador real**; valide no computador
alvo antes de confiar.
