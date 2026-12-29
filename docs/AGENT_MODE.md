# Modo agente

Opt-in, desligado por padrão. Em **Sistema → Modo agente** o dono liga o modo.
Só um pedido digitado ou falado na Conversa, ou do Telegram pareado em chat
privado, inicia o laço. O modelo escolhe ferramentas de um catálogo fechado; o
core executa.

## Modelo

O padrão pretendido é NVIDIA NIM, modelo
`nvidia/nemotron-3.5-lightning-30b-a3b`, presente no catálogo
`https://integrate.api.nvidia.com/v1/models`. A chamada usa o formato OpenAI
`tools` / `tool_calls` documentado para esse modelo. Exige o escopo novo de
consentimento **ferramentas**, separado de conversa, visão e embeddings, também
desligado por padrão.

Modelo local é escolha explícita e só em loopback. Queda da NVIDIA para o local
é opção desligada por padrão e aparece na resposta quando ocorre. Nunca há
queda do local para a nuvem.

## Limites

- 8 rodadas por pedido e teto por hora (padrão 30, de 1 a 60).
- Nível 1 corre sozinho depois do pedido do dono, com Parar, teto, recibo e
  auditoria.
- Nível 2 de computador só com o grupo computador ligado e a opção de
  ferramentas do computador no painel.
- Telegram pareado inicia o laço e só executa nível 1 sozinho.
- Depois de ler e-mail, página, feed ou calendário, escrita pede confirmação.
- Trechos mascarados de conectores só vão à NVIDIA com opt-in separado.
- Sem shell livre, caminho livre, CodeAct no host, nem o modelo ligar o modo.

Na Conversa, um pedido que não é comando nativo entra no modo agente quando ele
está ligado. A resposta mostra os passos das ferramentas, o aviso se a NVIDIA
caiu para o modelo local, e botões para confirmar ou dispensar escritas que
ficaram pendentes. Abrir aplicativo aceita os nomes da lista fechada do
computador (`bloco de notas`, `calculadora` e os demais de `desktop.open_app`).
Volume é inteiro de 0 a 100. Mídia aceita `play`, `pause`, `next` e `previous`.

O Pilot está em [Pilot](PILOT.md).
