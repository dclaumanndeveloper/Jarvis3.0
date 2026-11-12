# Volume e mídia por comando revisado

Em **Conversa**, texto digitado ou revisado após transcrição pode consultar e
alterar o volume do sistema e enviar teclas de mídia, **somente no Windows**.
É o primeiro recorte do controle do computador do Jarvis 2.0; os demais itens
continuam no [inventário de paridade](CAPABILITY_PARITY.md) como não migrados.

## Pedidos aceitos

| Pedido | Resultado |
| --- | --- |
| `qual o volume`, `volume atual` | Consulta local do volume e do estado do som |
| `defina o volume para 40`, `ajuste o volume em 40%` | Proposta com o nível exato |
| `aumente o volume`, `diminua o volume em 5` | Proposta com o nível já calculado |
| `silencie o som`, `ative o som` | Proposta de silenciar ou reativar |
| `pausar música`, `retomar a reprodução` | Proposta de tecla reproduzir/pausar |
| `próxima faixa`, `faixa anterior` | Proposta de tecla de faixa |

A gramática é determinística e ancorada no início da mensagem, como os demais
[comandos locais](CONVERSATION_COMMANDS.md). Respostas de modelos, memória,
documentos e mensagens antigas não geram ações. Um pedido por mensagem; pedido
incompleto, composto ou fora de 0–100 recebe apenas um esclarecimento.

Aumentar/diminuir usa passo de 10 pontos, ou o passo informado (1–100). O nível
atual é lido ao preparar a revisão e o cartão mostra o valor atual e o nível
final. A confirmação aplica exatamente o nível revisado, mesmo que o volume
tenha mudado nesse intervalo. Se já estiver no limite, nada é preparado.

## Confirmação e recibos

Nada é alterado ao enviar a mensagem. O cartão **Confirmar somente este comando**
autoriza uma única ação, com as mesmas regras de validade (cinco minutos),
descarte, projeto e uso único dos comandos locais. `sim` não confirma.

- **Volume e silenciar:** após aplicar, o estado é lido de volta. O recibo só é
  `confirmed` quando a leitura corresponde ao pedido (diferença de um ponto é
  aceita, pois dispositivos arredondam o passo). Leitura divergente é `uncertain`.
- **Teclas de mídia:** o recibo é sempre `dispatched`. O Jarvis entrega a tecla
  ao Windows, mas não observa qual aplicativo a recebeu nem se a reprodução
  mudou. Reproduzir/pausar é uma alternância: o cartão não promete "pausar".
- **Falhas:** sem dispositivo de saída ou com o worker indisponível antes de
  qualquer alteração, o recibo é `failed`. Interrupção depois de iniciado o
  comando é `uncertain`. Não há nova tentativa automática em nenhum caso.

## Fronteiras

Cada operação roda em um processo filho do próprio Python do core
(`jarvis_core.media_worker`), com prazo de cinco segundos, sem shell e sem
argumentos livres: o worker revalida o pedido e aceita apenas ler o estado,
definir nível 0–100, silenciar/ativar e três teclas fixas. Uma falha nativa
encerra só esse processo; conversa, notas e tarefas continuam.

O volume usa a API de áudio do Windows para o **dispositivo de saída padrão**
(`IAudioEndpointVolume`); as teclas usam `SendInput`. Não há dependência nova,
download, rede, persistência, formato de backup, rota de API ou comando Tauri
novos. Nada roda ao iniciar o core. Em Linux e macOS a capability `media` fica
desativada e os pedidos respondem que o recurso está indisponível, sem ação.

## Limitações

- Sem escolha de dispositivo, volume por aplicativo ou sessões de mídia do
  Windows (título, aplicativo, pausar de fato) do Jarvis 2.0.
- Sem `tocar <música>`, abertura de navegador ou de aplicativos.
- Teclas de mídia dependem do aplicativo em uso e podem ser ignoradas; outro
  programa pode capturá-las.
- A ação precisa de confirmação no cartão a cada vez; não há modo sem revisão.

## Evidências

Testes sintéticos (`packages/core/tests/test_media.py`) usam um worker falso e
cobrem reconhecimento ancorado, nível relativo e limites, uso único, descarte,
recibos `confirmed`/`dispatched`/`failed`/`uncertain`, capability desativada,
plataforma não suportada, revalidação do worker e o fluxo pela API local. O
protocolo do processo filho é exercitado sem efeito no Linux e, no Windows da
CI, apenas com leitura. **As chamadas reais de áudio e de teclas no Windows não
foram validadas em hardware**; valide no computador alvo antes de confiar.
