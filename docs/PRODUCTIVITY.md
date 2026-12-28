# Produtividade local

Abra **Produtividade** pela paleta "Ir para…" (Ctrl+K). Os dados ficam no projeto selecionado,
em `productivity.json`, incluído no backup ZIP. A entrega inicial não teve testes;
a [fase de regressão](REGRESSION_VALIDATION.md) agora cobre transições e persistência
com relógio controlado. Não equivale à validação da interface aberta.

## Foco

Escolha um nome e 1 a 240 minutos. Iniciar, pausar, retomar e encerrar exigem
proposta e confirmação com recibo. O prazo absoluto é persistido: fechar o
aplicativo não reinicia a sessão nem pausa o tempo. Ao reabrir após o prazo,
ela aparece concluída. Uma sessão pausada conserva o tempo restante.
Há uma sessão por projeto; o temporizador depende do relógio do computador.
Não bloqueia outros aplicativos, não mede atividade e não abre o microfone.
Não há alarme sonoro nem notificação automática ao concluir nesta versão.

## Caixa de entrada

Registre pendências com título de até 200 caracteres e descrição de até 2.000.
O limite é de 500 pendências manuais. Alertas das tarefas também aparecem,
com **Abrir tarefa**. Resolva, reabra ou adie por uma hora após revisar e
confirmar. A API aceita adiamentos entre 15 minutos e sete dias. Decisões
sobre até 1.000 itens são preservadas, inclusive após reiniciar.

Resolver um alerta não conclui a tarefa. Alterar seu prazo produz novo alerta;
concluir, cancelar ou excluir a tarefa retira seu alerta da caixa atual.
Também recebe alertas de comparação de páginas, exclusivamente após autorização
de uma [programação limitada](PAGE_MONITORING.md). Eles são persistidos no arquivo
de programações e exibidos aqui; resolver/adiar usa as mesmas decisões locais.
Não conclui tarefa nem atualiza referência. Excluir alertas fica em Pesquisa →
Monitorar páginas, com revisão e confirmação. Não recebe calendários ou Telegram (eles aparecem só no resumo, abaixo).
O resumo pode ser **enviado** a um chat seu pelo [Telegram](TELEGRAM.md), sob demanda
e com confirmação a cada mensagem. Uma autorização limitada (por padrão só nesta sessão; de 1 a 7 dias se for
mantida após reiniciar) pode
encaminhar pendências novas da caixa; sem ela, nada é encaminhado.

## Resumo do dia

O briefing determinístico usa tarefas, objetivo e próximo passo do caderno,
mais até dez pendências visíveis. Atualiza enquanto a tela está aberta, ou
pelo botão Atualizar. **Ouvir resumo** envia até 2.000 caracteres ao Piper local
somente após o clique. Não há IA, envio externo, execução ou fala automática.
O envio agendado ao [Telegram](TELEGRAM.md#resumo-do-dia-agendado) é opcional, uma vez por autorização limitada. Clima, cotações e recorrência diária sem renovação do Jarvis 2.0 permanecem pendentes.

### Fontes externas no resumo e no foco (fase 15.2)

O botão **Incluir fontes externas** acrescenta ao resumo, **somente leitura e sem rede**:

- **Calendários externos:** os eventos de hoje (no fuso do computador) da **última consulta que você já
  confirmou** em [Calendários externos](EXTERNAL_CALENDARS.md), de cada conta carregada. Essa consulta vale
  5 minutos na memória; depois disso o resumo pede uma nova. Se a consulta não cobre o dia inteiro, ou veio
  parcial, o resumo avisa. No máximo 20 eventos por conta.
- **Telegram:** quantas mensagens você já leu em Produtividade → Telegram nos últimos 30 minutos e as 5 mais
  recentes, com até 140 caracteres cada. É texto de terceiros: aparece como dado, nunca como instrução.
- **Foco:** com uma sessão em andamento, o painel avisa quais eventos com horário caem dentro dela. É só um
  aviso; nada é remarcado, recusado ou pausado.

`GET /v1/productivity/external?zone=<IANA>` (proxy `productivity_hub` com ação `external`) não chama o
provedor nem o bot e não grava nada. Para dados novos, consulte de novo no painel da fonte e atualize aqui.
