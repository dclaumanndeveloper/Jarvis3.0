# Volume e mídia por comando revisado

Em **Conversa**, texto digitado ou revisado após transcrição pode consultar e
alterar o volume do sistema, controlar sessões de mídia, enviar teclas de mídia
e abrir uma busca de música, **somente no Windows**. Cobre os comandos de
volume e mídia do Jarvis 2.0; os demais itens do controle do computador
continuam no [inventário de paridade](CAPABILITY_PARITY.md) como não migrados.

## Pedidos aceitos

| Pedido | Resultado |
| --- | --- |
| `qual o volume`, `volume atual` | Consulta local do volume e do estado do som |
| `defina o volume para 40`, `ajuste o volume em 40%` | Proposta com o nível exato |
| `aumente o volume`, `diminua o volume em 5` | Proposta com o nível já calculado |
| `silencie o som`, `ative o som` | Proposta de silenciar ou reativar |
| `sessões de mídia`, `o que está tocando` | Consulta local das sessões do Windows |
| `pausar música`, `retomar música` | Proposta de pausar/retomar uma sessão |
| `próxima faixa`, `faixa anterior` | Proposta de trocar de faixa em uma sessão |
| `pausar música em spotify` | A mesma proposta, na sessão cujo App ID contém o nome |
| `alternar reprodução` | Proposta da tecla reproduzir/pausar |
| `tocar música Hey Jude`, `tocar jazz no youtube` | Proposta de abrir a busca no navegador |

A gramática é determinística e ancorada no início da mensagem, como os demais
[comandos locais](CONVERSATION_COMMANDS.md). Respostas de modelos, memória,
documentos e mensagens antigas não geram ações. Um pedido por mensagem; pedido
incompleto, composto ou fora de 0–100 recebe apenas um esclarecimento.
`tocar` exige `música`/`vídeo` antes do título ou `no youtube` no fim; frases
como "tocar violão é difícil?" seguem para a conversa comum.

Aumentar/diminuir usa passo de 10 pontos, ou o passo informado (1–100). O nível
atual é lido ao preparar a revisão e o cartão mostra o valor atual e o nível
final. A confirmação aplica exatamente o nível revisado, mesmo que o volume
tenha mudado nesse intervalo. Se já estiver no limite, nada é preparado.

## Sessões de mídia

Players que se registram no Windows (Spotify, navegadores, aplicativo Mídia)
aparecem como sessões, identificadas pelo **App ID**. Ao preparar pausar,
retomar, próxima ou anterior, o Jarvis lista as sessões e fixa uma delas:

- se houver uma só, é ela;
- se houver várias, a que o Windows aponta como atual;
- com `em nome`, a única cujo App ID contém o nome informado.

Sem alvo único, o pedido recebe um esclarecimento com os App IDs ativos. O
cartão mostra App ID, título e estado vistos na revisão, e a confirmação age
somente nessa sessão: se ela tiver fechado, nada é enviado. Pausar o que já
está pausado (ou retomar o que já toca) não prepara ação.

Sem nenhuma sessão, ou se o Windows não as informar, pausar/retomar/trocar de
faixa viram a proposta da **tecla de mídia** correspondente, e o cartão avisa.
Pausar e retomar usam então a mesma tecla, que é uma alternância.

## Tocar

`tocar música <título>` abre, após confirmação, a página de busca do YouTube
para o texto revisado, no navegador padrão. O Jarvis não consulta o YouTube,
não escolhe nem inicia um vídeo, não escolhe navegador e não usa a biblioteca
de automação do 2.0. O texto (até 200 caracteres) é enviado ao YouTube pelo
seu navegador; o cartão mostra o texto exato antes disso.

## Confirmação e recibos

Nada é alterado ao enviar a mensagem. Preparar a revisão de volume ou de silenciar faz apenas uma
**leitura** do estado atual do dispositivo, para que o [desfazer](CONVERSATION_COMMANDS.md#desfazer) saiba
o que restaurar; se a leitura falhar, a revisão ainda é preparada, sem essa possibilidade. O cartão **Confirmar somente este comando**
autoriza uma única ação, com as mesmas regras de validade (cinco minutos),
descarte, projeto e uso único dos comandos locais. `sim` não confirma.

- **Volume e silenciar:** após aplicar, o estado é lido de volta. O recibo só é
  `confirmed` quando a leitura corresponde ao pedido (diferença de um ponto é
  aceita, pois dispositivos arredondam o passo). Leitura divergente é `uncertain`.
- **Sessões de mídia:** `confirmed` somente quando a ponte observa, na mesma
  sessão, o estado pedido (pausada/tocando) ou a troca de faixa com evidência
  de tempo. Comando aceito sem efeito observado é `dispatched`; recusado pelo
  player é `failed`.
- **Teclas de mídia e busca:** sempre `dispatched`. O Jarvis entrega a tecla ou
  o endereço ao Windows, mas não observa qual aplicativo recebeu nem o resultado.
- **Falhas:** sem dispositivo, sessão ou worker antes de qualquer alteração, o
  recibo é `failed`. Interrupção depois de iniciado o comando é `uncertain`.
  Não há nova tentativa automática em nenhum caso.

Títulos de mídia e o texto da busca aparecem no cartão e na conversa, mas não
entram na evidência do recibo.

## Fronteiras

Cada operação roda em um processo filho do próprio Python do core
(`jarvis_core.media_worker`), com prazo (5 s; 15 s para sessões), sem shell
livre e sem argumentos livres: o worker revalida o pedido e aceita apenas ler
o estado, definir nível 0–100, silenciar/ativar, três teclas fixas, listar
sessões, quatro comandos de sessão para um App ID e abrir a busca em um host
fixo. Uma falha nativa encerra só esse processo.

- **Volume:** API de áudio do Windows para o dispositivo de saída padrão
  (`IAudioEndpointVolume`).
- **Teclas:** `SendInput`.
- **Sessões:** o Windows PowerShell do sistema executa o script fixo
  `media_session.ps1`, portado do Jarvis 2.0, que acessa o controle de mídia do
  Windows 10/11. A ação vem de uma lista fechada e o App ID vai por JSON na
  entrada padrão; nenhum texto do usuário é interpretado como comando.
- **Busca:** o endereço é `https://www.youtube.com/results?search_query=` mais
  o texto codificado, entregue ao navegador padrão.

Listar sessões ou ler o volume acontece dentro da requisição da conversa e pode
levar alguns segundos enquanto o PowerShell inicia. Não há dependência nova,
download, persistência, formato de backup, rota de API ou comando Tauri novos,
e o core não faz requisições de rede. Nada roda ao iniciar. Em Linux e macOS a
capability `media` fica desativada e os pedidos respondem que o recurso está
indisponível, sem ação.

## Limitações

- Sem escolha de dispositivo de saída ou volume por aplicativo.
- Sem App ID preferido salvo em configurações: o alvo é resolvido a cada pedido.
- `tocar` só abre a busca; não inicia a reprodução nem escolhe navegador.
- Players que não se registram no Windows só respondem às teclas de mídia, que
  podem ser ignoradas ou capturadas por outro programa.
- A ação precisa de confirmação no cartão a cada vez; não há modo sem revisão.

## Evidências

Testes sintéticos (`packages/core/tests/test_media.py`) usam um worker falso e
cobrem reconhecimento ancorado, nível relativo e limites, seleção e fixação da
sessão, alvo por nome, sessão ausente/ambígua, recibos
`confirmed`/`dispatched`/`failed`/`uncertain`, uso único, descarte, capability
desativada, plataforma não suportada, revalidação do worker, validação da
saída da ponte de sessões e o fluxo pela API local. O protocolo do processo
filho é exercitado sem efeito no Linux e, no Windows da CI, apenas em leitura
(volume e listagem de sessões). **As chamadas reais de áudio, de sessões de
mídia e de teclas no Windows não foram validadas em hardware**; valide no
computador alvo antes de confiar.

## Abrir um vídeo escolhido (fase 16.5)

`tocar o vídeo <link do YouTube>` (também `reproduzir o vídeo …`) prepara a abertura de **um vídeo exato**: o
Jarvis tira do link só o identificador de 11 caracteres e, após a confirmação, o navegador padrão abre
`https://www.youtube.com/watch?v=<identificador>`. Nada mais do link é usado (tempo, lista, rastreio), e um texto com
dois vídeos diferentes é recusado.

- Valem links `youtube.com/watch?v=`, `m.youtube.com`, `youtube.com/shorts/` e `youtu.be/`, só em HTTPS.
- Para escolher entre resultados: faça uma [pesquisa web](WEB_RESEARCH.md); cada resultado que é vídeo do YouTube
  mostra o comando para colar na Conversa. O Jarvis não consulta o YouTube nem escolhe o vídeo por você.
- O worker confere de novo o identificador e o endereço é fixo. A reprodução não é verificada.
