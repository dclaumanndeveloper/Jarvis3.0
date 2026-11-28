# Utilitários e diagnóstico local

Em **Conversa**, o Jarvis responde consultas somente leitura sobre CPU, memória e
disco do computador e cria temporizadores como lembretes da agenda local. Cobre
parte da linha "Utilitários, diagnóstico e atualização" do
[inventário de paridade](CAPABILITY_PARITY.md); o restante continua não migrado.

## Pedidos aceitos

| Pedido | Resultado |
| --- | --- |
| `uso de cpu`, `uso da cpu`, `uso do processador` | Percentual de uso e núcleos lógicos |
| `uso de memória`, `uso da memória`, `memória ram` | Memória em uso, total e percentual |
| `espaço em disco`, `espaço livre em disco` | Percentual usado, espaço livre e total do volume do sistema |
| `informações do sistema`, `status do sistema` | Sistema operacional, arquitetura, núcleos, memória total e disco livre |
| `alertas do sistema`, `alertas de recursos`, `alertas de cpu e ram`, `verificar alertas` | Compara CPU, memória e disco com limites fixos (ver [Alertas de limiar](#alertas-de-limiar-sob-consulta)) |
| `criar timer 5 minutos`, `defina um temporizador para 30 segundos`, `temporizador de 2 horas` | Proposta de lembrete da agenda |

As consultas usam comparação exata (variantes sem acento incluídas), como as
demais [consultas locais](CONVERSATION_COMMANDS.md). Frases que apenas mencionam o
assunto ("explique o uso de cpu no Linux", "como liberar espaço em disco?")
seguem para a conversa comum. Nenhuma consulta cria revisão ou cartão.

## O que é medido e como

Nada é medido ao iniciar; cada pedido lê os contadores uma vez, no processo do core.

- **CPU:** duas amostras com cerca de 0,25 s de intervalo. Linux: linha `cpu` de
  `/proc/stat`. Windows: `GetSystemTimes` (kernel32) via `ctypes`, com tempo de
  kernel incluindo ocioso. Contadores que regridem ou saem da faixa 0–100 viram erro.
- **Memória:** Linux `MemTotal`/`MemAvailable` de `/proc/meminfo`; Windows
  `GlobalMemoryStatusEx`. Em uso = total menos disponível.
- **Disco:** `shutil.disk_usage` na raiz do volume do diretório do usuário. Nenhum
  arquivo é listado e o caminho não aparece na resposta.
- **Outras plataformas (macOS):** CPU e memória respondem que estão indisponíveis;
  disco e resumo funcionam (o resumo omite a memória).

Valores em GiB com uma casa decimal. Qualquer falha de leitura produz uma
mensagem curta em português, sem detalhes do sistema, e um esclarecimento na conversa.

## Alertas de limiar sob consulta

`alertas do sistema` lê CPU, memória e disco **uma vez**, no momento do pedido, e diz o que passou
do limite. Os limites são fixos: **CPU 85%**, **memória 85%** (os mesmos do 2.0) e **disco 90%**
(novo). Estar no limite já conta como alerta.

- **CPU:** se a primeira amostra (0,25 s) passar do limite, uma segunda amostra é lida logo em
  seguida e só ela decide: um pico de um instante não vira alerta, e o valor mostrado é o da
  amostra confirmadora. Isso ainda **não** é média histórica nem prova de sobrecarga sustentada.
- **Recurso sem leitor ou com leitura inválida** (por exemplo macOS sem CPU/memória) aparece como
  "Sem leitura" e **nunca** como alerta; os demais continuam respondendo. Se nenhum for legível,
  a resposta é uma mensagem curta de falha, sem detalhes do sistema.
- A resposta separa "alertas", "dentro do limite" e "sem leitura" e termina lembrando que é uma
  amostra única: **nada é monitorado em segundo plano**.

Fronteiras: sem monitoramento contínuo, sem notificação do sistema, sem limites configuráveis,
sem persistência e sem histórico (diferente do 2.0, que acompanhava e alertava sozinho). Alerta
automático exigiria um trabalho em segundo plano limitado e cancelável, decisão de produto à parte.

## Temporizador

`criar timer 5 minutos` (também `crie/inicie/coloque/defina`, `um`, `de/para/em`,
`temporizador`, `cronômetro`, e a forma curta `timer 5 minutos`; unidades
segundos, minutos e horas) é reescrito para
`criar compromisso Temporizador de 5 minutos em 5 minutos` e segue exatamente o
caminho de `lembre-me de ... em N minutos`: cartão de revisão, confirmação de uso
único e lembrete na caixa local da [agenda](LOCAL_AGENDA.md). Nada é criado antes
da confirmação. Limites da agenda: intervalo positivo de até 366 dias, projeto
aberto no core, atraso acima de 60 s vira compromisso perdido. Pedidos com
complemento ("timer de 5 minutos e toque uma música") não são comandos.

## Privacidade e fronteiras

O resumo não contém nome do computador, nome de usuário, caminhos, números de
série ou endereços de rede. Texto de modelos, memória e documentos não dispara
consultas nem temporizadores. Sem dependências novas, persistência nova ou executor.

## Limitações

- O temporizador é um lembrete da agenda. Desde a fase 16.4, um quadro fixo no canto da tela mostra a
  **contagem regressiva** de cada temporizador agendado (até 24 h), lendo a agenda local a cada 5 s, sem rede. Ao
  terminar, aparece o aviso "terminou" e, se **Tocar som ao terminar** estiver marcado (padrão), três bipes curtos
  gerados na hora, sem arquivo. O quadro não cria nem altera nada; cancelar o temporizador some com ele sem aviso.
  Sem fala nem notificação do sistema operacional. Fechar o aplicativo ou trocar de projeto interrompe a verificação.
- Sem ditado de texto, tempo de tela, calibração de microfone, atualização do
  aplicativo ou instalador de modelos do 2.0. Sem monitoramento contínuo nem alerta automático.
- A leitura de CPU é uma amostra curta, não média histórica.

## Evidências

`test_system_info.py` cobre cálculo de CPU com amostras falsas (delta zero,
regressão, fora da faixa), análise de `/proc/stat` e `/proc/meminfo` sintéticos,
memória/disco com leitores falsos, formatação, privacidade do resumo,
reconhecimento ancorado, capability desativada ou leitor com falha, temporizador
sobre uma agenda real em diretório temporário e uma consulta pela API local.
Um teste de fumaça lê os contadores reais da plataforma (Linux ou Windows) e é
pulado nas demais; os leitores do Windows não foram validados em um computador
real e só serão exercitados quando a CI Linux/Windows rodar.
