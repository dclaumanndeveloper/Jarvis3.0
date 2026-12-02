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
