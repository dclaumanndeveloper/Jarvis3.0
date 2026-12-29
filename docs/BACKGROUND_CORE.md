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
plano faz long polling do bot e responde ao dono pareado. A sincronização
periódica de conectores só corre se o dono a ligou. Com autonomia de nível 1 ligada, estas ações agendadas rodam
sem confirmação por execução:

- briefing matinal (`morning_briefing` / `generate`);
- criação de nota ou tarefa quando a tarefa agendada traz o texto;
- lembretes da agenda, que o próprio loop da agenda já entrega.

Nível 3, origem externa, autonomia parada ou teto atingido viram proposta.
Falha depois do início vira `uncertain` e não é repetida.

**Agendar briefing às 7h** em Sistema cria a tarefa cron. O batimento do serviço
é atualizado no máximo a cada 30 s.
