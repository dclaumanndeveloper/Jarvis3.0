# Abrir pastas, sites e aplicativos por comando revisado

Em **Conversa**, texto digitado ou revisado após transcrição pode pedir para
abrir uma pasta conhecida, o último download, um site ou um aplicativo de uma
lista fechada, **somente no Windows**. É mais um recorte do controle do
computador do Jarvis 2.0, ao lado de [volume e mídia](MEDIA_CONTROL.md).

## Pedidos aceitos

| Pedido | Resultado |
| --- | --- |
| `abrir pasta downloads`, `abrir pasta de documentos` | Proposta de abrir a pasta no Explorador |
| `abrir último download` | Proposta com o nome do arquivo mais recente de tipo permitido |
| `abrir site github`, `abrir site exemplo.com/guia` | Proposta com o endereço HTTPS exato |
| `abrir aplicativo calculadora` | Proposta de abrir um aplicativo da lista |
| `abrir youtube`, `abra o chrome`, `abrir downloads` | O mesmo, quando o nome é exatamente um item listado |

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

## Confirmação e recibos

Nada é aberto ao enviar a mensagem. O cartão mostra o caminho da pasta, o nome
do arquivo, o endereço ou o aplicativo, e **Confirmar somente este comando**
autoriza uma única abertura, com as regras de validade, descarte, projeto e uso
único dos comandos locais.

- O recibo é sempre `dispatched`: o Windows aceitou o pedido, mas o Jarvis não
  observa se a janela abriu nem o que ela mostra.
- Alvo ausente, alterado ou recusado pelo Windows antes de abrir é `failed`.
- Interrupção depois de iniciado é `uncertain`. Sem nova tentativa automática.

O último download é fixado pelo nome visto na revisão. Na confirmação o arquivo
precisa continuar em Downloads, ser um arquivo comum e ter extensão permitida;
um download mais novo feito nesse intervalo não é aberto no lugar dele.

## Fronteiras

Cada abertura roda em um processo filho do próprio Python do core
(`jarvis_core.desktop_worker`), com prazo de dez segundos e sem shell. O pedido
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

- Sem **fechar** aplicativos, sem busca no menu Iniciar por digitação simulada
  e sem abrir arquivos ou pastas por caminho livre, como no 2.0.
- Sem lista de aplicativos ou sites configurável pelo usuário.
- `chrome` e `edge` dependem de estarem instalados e registrados no Windows.
- Captura de tela, bloquear, desligar/reiniciar e lixeira continuam não migrados.

## Evidências

Testes sintéticos (`packages/core/tests/test_desktop.py`) usam um worker falso
e uma pasta de perfil temporária, e cobrem reconhecimento ancorado, resolução
de pastas com e sem redirecionamento, escolha e fixação do último download,
recusa de executáveis, caminhos, esquemas e hosts não permitidos, uso único,
descarte, capability desativada, plataforma não suportada, revalidação do
worker e o fluxo pela API local. O processo filho só é exercitado com pedidos
recusados, para não abrir janelas na CI. **Nenhuma abertura real no Windows foi
validada**; valide no computador alvo antes de confiar.
