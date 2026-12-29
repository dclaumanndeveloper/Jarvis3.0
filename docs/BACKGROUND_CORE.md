# Core em segundo plano e agendador

O core Python pode rodar sem a janela do desktop. O processo em segundo plano
não abre interface, modelo nem microfone.

## Como ligar

1. Abra **Sistema → Core em segundo plano**.
2. **Revisar ligar com o Windows** e confirme. No Windows isso grava
   `always-on-launch.cmd` e registra a tarefa `Jarvis3AlwaysOn` no logon, depois
   tenta iniciá-la. Fora do Windows o estado é gravado, mas a tarefa do sistema
   não é criada.
3. **Parar serviço e autonomia** desliga o serviço e a autonomia na hora.
4. Ao abrir o desktop, o Rust lê `core-attach.json` na pasta do perfil e, se
   `/v1/health` responder, anexa-se ao core existente em vez de iniciar outro.
   Fechar a janela não mata um core ao qual só se anexou.

O arquivo de anexação guarda URL e token com modo 0600. O JavaScript não os vê.

## Agendador

O loop da API chama o agendador genérico a cada ciclo (intervalo de 2 s, sem
polling apertado). Com a escuta do Telegram ligada, o mesmo core em segundo
plano faz long polling do bot e responde ao dono pareado. Comandos com data
usam o fuso gravado no canal (padrão: fuso do computador). O offset do
Telegram só avança depois que o lote foi tratado; falha de resposta ou de
tratamento fica visível no painel. O briefing gerado pelo agendador é o
mesmo texto enviado ao chat pareado, se houver pareamento. A sincronização
periódica de Gmail/Drive/Notion e, à parte, de Outlook, feeds, Oura e Strava
só corre se o dono a ligou, um conector por ciclo. Instantâneos de
calendário e a autorização de leitura em segundo plano sobrevivem ao
reinício enquanto o prazo valer. Programações de páginas retomam as
leituras restantes após reinício; restaurar backup não as rearma. O
lançador do Windows reinicia o core após queda, salvo se o dono apertou
Parar (arquivo `always-on-stop.flag`). O reinício espera 5, 10, 20, 40 e 60
segundos e para depois de 8 quedas, gravando `always-on-restart-stopped.flag`. Com autonomia de nível 1 ligada, estas ações agendadas rodam
sem confirmação por execução:

- briefing matinal (`morning_briefing` / `generate`);
- criação de nota ou tarefa quando a tarefa agendada traz o texto;
- lembretes da agenda, que o próprio loop da agenda já entrega.

Nível 3, origem externa, autonomia parada ou teto atingido viram proposta.
Falha depois do início vira `uncertain` e não é repetida.

**Agendar briefing às 7h** em Sistema cria a tarefa cron. Rotina de nível 1
pede nome, hora e fuso; o agendamento guarda a impressão da rotina e deixa de
valer se os passos mudarem. O batimento do serviço é atualizado no máximo a
cada 30 s.
