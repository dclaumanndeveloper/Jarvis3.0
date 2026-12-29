# Pilot (mouse e tela)

Fase opcional, só Windows, desligada por padrão, uma sessão por vez.

O Jarvis lê a árvore de acessibilidade da janela em foco, propõe a sessão e só
move o mouse depois de o dono aprovar a sessão no painel. Cada ação gera recibo
(`dispatched` até haver observação).

## Parar

- Esc duas vezes
- movimento do mouse de cerca de 40 px
- botão Parar / Parar Pilot
- 5 minutos ociosos

## Recusas

Campo de senha e pagamento. Clique ou tecla que envia, apaga, compra, instala
ou fecha pede confirmação.

Fora do Windows o Pilot informa que está indisponível. A implementação no
Windows usa UI Automation quando disponível e a árvore MSAA da janela em foco,
mais `SendInput`. Não foi validada neste ambiente Linux.
