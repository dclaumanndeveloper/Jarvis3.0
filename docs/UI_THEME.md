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
  Dentro da gaveta a conversa vem **primeiro**, como balões (usuário à direita, Jarvis à esquerda,
  rótulos pequenos em caixa alta), e os controles de destino e perfil ficam por último, com campos
  só com linha inferior e botões discretos. Só visual: nenhum fluxo, confirmação ou política mudou.
  A gaveta é opaca e sem `backdrop-filter`, que viraria o bloco de contenção do campo de texto fixo.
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
- **Segure Espaço para falar** (tela Conversa, só se nada que use a tecla tem foco: campo de
  texto, botão, lista, link): é o mesmo fluxo do botão "Segure para falar" (grava, transcreve
  localmente e vai para revisão); a tecla não envia nada. Com a escuta contínua ligada, a gravação
  pausa a escuta (que solta o microfone) e ela volta ao soltar a tecla. Convive com o F8 global opt-in.
  Roteiro de teste físico: [PHYSICAL_TEST](PHYSICAL_TEST.md).
- **Modal "Configurações · Voz do Jarvis"** (botão "⚙ Voz"): lista fixa de vozes Piper pt-BR que o
  Jarvis sabe instalar (Faber, Cadu, Jeff, Edresson), cada uma com origem e SHA-256 fixados no código
  (`voice_download.py`; comandos Tauri `piper_voices`, `select_piper_voice`, `speak_text(text, voice)`).
  Estados: **Em uso**, **Instalada**, **Não instalada**. **Ouvir** toca a frase de teste com aquela
  voz sem trocar a voz em uso e anima a esfera; **Usar** troca só o modelo Piper e mantém o resto das
  preferências; **Baixar** abre uma revisão com o host e o SHA-256 de cada arquivo, e o download só
  começa em **Confirmar download**. O front envia só o id da voz, nunca um caminho; a tela mostra só
  nomes de arquivo, nunca o caminho local. Uma voz configurada fora da lista aparece como uma linha
  só com o nome do arquivo. Vozes de terceiros: a qualidade "baixa" da Edresson é mais fraca.
  Hashes conferidos pelo OID LFS do Hugging Face; o download real e o áudio de cada voz não foram
  ouvidos nesta entrega.
- **Chrome mínimo** (só no app Tauri): barra de janela sem fundo nem título, com quatro pontos
  pequenos (tela cheia, minimizar, maximizar, fechar) que ganham cor ao passar o mouse. Visual
  não verificado no app nativo (o navegador não renderiza essa barra).

## Orb neural (WebGL2) e tema escuro, inspirados no OpenUltron

- `apps/desktop/src/neuralOrb.ts` e `orbStates.ts` são derivados do
  [OpenUltron](https://github.com/codeWithNitish01/OpenUltron) (Apache-2.0,
  © 2026 Nitish; o OpenUltron, por sua vez, deriva do OpenJarvis, também Apache-2.0).
  Alterações: caminhos de importação e remoção do protocolo de quadros de status
  do OpenUltron; o renderizador e as tabelas de estado são os originais. A licença
  exige manter esse aviso nos arquivos.
- O palco usa a orb WebGL2 (cerca de 96 mil grãos, 10 estados) na cor ciano do
  tema. Os modos do palco mapeiam assim: escutando → `listen`, processando →
  `normal`, respondendo → `speak`, fim do processamento → `success` (breve),
  gatilho de ativação por voz → `wake` (breve). Os estados de esforço, ferramenta e erro vêm de sinais do app: `easy` enquanto
o core processa um turno e `hard` enquanto um perfil de IA gera uma resposta;
`tool` enquanto um comando revisado confirmado está executando (o cartão de
revisão avisa por `onWorkingChange`); `error` por alguns segundos quando o envio
do turno ao core falha. Outras falhas (notas, tarefas, painéis) ainda **não**
disparam o estado de erro.
- Sem WebGL2/alvos de ponto flutuante, ou com `prefers-reduced-motion`, o palco
  mantém a esfera 2D anterior (que desenha um único quadro com movimento reduzido).
- A fala não tem áudio de saída acessível: o nível da voz da orb é modelado, como
  na esfera 2D. Validado por captura no Chromium (SwiftShader); desempenho em GPU
  real e na GUI Tauri **não** foi medido.
- `theme.css`: paleta escura do OpenUltron (superfícies planas, acento ciano); só CSS.
- **Painéis internos (Notas, Tarefas, Sistema…):** `theme.css` também refina o que ficava com cara do tema
  antigo: campos e sombras em zinco neutro (sem o resto de azul), rótulos pequenos e em cinza acima dos
  campos, caixas de seleção em ciano, seções separadas por espaço, `<details>` como cartões recolhíveis com
  seta ciano, destaque lateral nas propostas, barras de rolagem finas. **Só CSS**: nenhum texto, ordem, fluxo,
  confirmação ou acessibilidade por teclado muda, e os mesmos controles continuam nos mesmos lugares.

## Paleta "Ir para…" (Ctrl+K)

- **Ctrl+K** (ou **Cmd+K**) e o botão discreto "Ir para…" abrem uma paleta que lista as
  13 telas (inclusive as que antes só o menu lateral alcançava: Notas, Memória, Reuniões,
  Produtividade, Saúde, Visão, Pesquisa, Desenvolvedor, Olho de Deus e Sistema). Digite
  para filtrar, ↑↓ para escolher, Enter para abrir, Esc para fechar.
- A paleta **só navega entre telas**: não executa ação, não envia nada e não pula revisão
  ou confirmação. Fica desativada (com aviso) enquanto uma IA gera resposta, como o menu.
- Não funciona em janelas de painel (`#panel`), que abrem uma única tela.
- **O botão ☰ e a barra lateral foram removidos.** A paleta é o único caminho entre telas: todas as 13
  continuam acessíveis (teste e2e `command-palette.spec.mjs` abre cada uma). O botão "Ir para…" fica fixo no
  canto superior esquerdo, com a dica Ctrl+K no título, e o palco mostra só a orb. A marca e o estado do core
  da barra lateral saíram junto; o estado continua na linha de aviso ("Core local conectado.").
- Os testes e2e dos outros painéis passam por um auxiliar `goTo(page, 'Sistema')` (em
  `tests/e2e/fixtures.mjs`) que abre a paleta, filtra e confirma com Enter.
- Janelas de painel (`#panel`) seguem sem navegação, como antes.
