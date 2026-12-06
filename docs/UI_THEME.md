# Tema holográfico da interface

Referência visual: holograma azul-ciano, com o assistente no centro e painéis de vidro translúcidos
ao redor (arte de capa do vídeo "Como MONTEI meu próprio JARVIS com IA", de Matheus Tilli). Só a
**aparência** foi adotada; nenhum código, texto ou imagem do vídeo foi copiado.

## O que mudou

- `apps/desktop/src/hologram.css`, importado depois de `styles.css` em `main.tsx`: cores, vidro
  (`backdrop-filter`), bordas e brilho ciano, botões em gradiente e o orbe do assistente com anéis.
- **Não** muda layout, estrutura, textos, rotas, estado nem o fluxo de aprovação. Para voltar ao
  visual anterior basta remover a importação.

## Acessibilidade

- Texto claro sobre fundo escuro, sem reduzir o contraste dos painéis.
- Anéis do orbe só animam com `prefers-reduced-motion: no-preference`.
- `prefers-contrast: more` troca o vidro por fundo sólido e desliga o desfoque.
- Foco visível (`:focus-visible`) em ciano para teclado.

## Validação

Conferido só com uma página estática (Chromium) usando as classes reais; o app completo
(`npm run build`, testes Node e Playwright) e a GUI nativa Tauri não foram executados nesta entrega.

## Palco do assistente (tela Conversa)

Referência: o vídeo "Como MONTEI meu próprio JARVIS com IA" (fundo preto, pílula compacta
no topo, esfera de pontos finos sem borda). Sem imagens, arte ou logos do vídeo.

- **Uma tela só, sem scroll** (verificado em 1280×800 e 480×900): a esfera ocupa a janela, o
  campo de texto flutua embaixo e o histórico, o destino da conversa e "Voz e contexto" ficam
  numa **gaveta** aberta pelo botão "Histórico" (a escolha fica em `localStorage`
  `jarvis.history`; abre sozinha quando há comando aguardando confirmação). A navegação é uma
  sobreposição acima do palco. Barra de janela e topo ficam translúcidos.
- O orbe é uma esfera de ~5 200 pontos em `canvas` 2D (semente fixa; mesmo conjunto em todos os
  estados, sem "salto"). Ocioso respira devagar; ouvindo incha com o nível do microfone;
  pensando gira mais rápido com onda para dentro; **falando** pulsa em ritmo de sílabas (~4/s,
  em palavras com pausas) e cada ponto é projetado para fora por uma quantidade diferente. Não
  há áudio real ligado à animação: o ritmo é modelado. **Estática** com
  `prefers-reduced-motion: reduce`; pausa quando a janela está oculta.
- A pílula **JARVIS** mostra fase, pico do microfone (%) e uma onda; é um botão que pausa e
  religa a escuta (`aria-pressed`, rótulo "JARVIS: <fase>. Pausar/Ligar escuta"). Usa a classe
  `quiet-button` para escapar do gradiente global dos botões.
- **Balão** com o último pedido do usuário e a fonte da resposta; **cartões** de contexto ao
  lado da esfera (resposta com o dado em destaque, tarefas abertas, "Aguardando você" sem
  botões — a confirmação segue no fluxo existente). O dado em destaque (`stageHighlight.ts`) é
  só texto exibido; a resposta continua dado não confiável.
- Resposta **falada** só para pedidos que vieram por voz (trecho de até 400 caracteres, Piper
  local); texto digitado não é falado.
- Pendente: modal de voz com lista e "Ouvir", push-to-talk por espaço, chrome só com pontos
  de janela.
