# Produtividade local

Abra **Produtividade** na barra lateral. Os dados ficam no projeto selecionado,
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
Monitorar páginas, com revisão e confirmação. Não recebe calendários ou Telegram.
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
