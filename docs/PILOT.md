# Pilot (mouse e tela)

Fase opcional, só Windows, desligada por padrão, uma sessão por vez.

## Como usar

1. Em **Sistema → Modo agente**, ligue o modo agente e o Pilot.
2. Descreva o objetivo, proponha a sessão e escolha a janela alvo. A janela do
   próprio Jarvis não aparece na lista e é recusada.
3. **Aprovar e executar o objetivo** libera o primeiro movimento. Em seguida o
   modelo do modo agente lê a árvore de acessibilidade da janela escolhida e
   executa o objetivo passo a passo, até 8 passos.
4. Clique ou tecla de risco (enviar, apagar, fechar e semelhantes) para e espera
   **Confirmar ação de risco do Pilot**. O campo `confirmed` enviado pelo modelo
   ou pelo chamador é ignorado.
5. **Parar Pilot** encerra na hora.

Cada ação gera recibo (`dispatched` até haver observação). Nome de elemento
vazio não escolhe o primeiro nó da árvore.

## Parar

- Esc duas vezes, amostrado em intervalo curto enquanto a sessão está aprovada
- movimento do mouse de cerca de 40 px feito pelo dono (o próprio Pilot atualiza
  a origem depois de mover o cursor)
- botão Parar / Parar Pilot
- 5 minutos ociosos

## Recusas

Campo de senha e pagamento. A janela de aprovação e configuração do Jarvis.

Fora do Windows o Pilot informa que está indisponível. No Windows a árvore vem
de MSAA/`oleacc` e as ações usam `SendInput`, sem pacote extra. Não foi
validada neste ambiente Linux.
