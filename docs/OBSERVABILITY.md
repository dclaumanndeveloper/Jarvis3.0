# Observabilidade do próprio Jarvis (Fase 9)

Em **Visão geral → Observabilidade do Jarvis** (botão **Consultar observabilidade**) e na Conversa
(`observabilidade`, `latência do turno`, `estado dos disjuntores`, `registro do jarvis`), o Jarvis mostra
três coisas sobre o próprio funcionamento. Tudo é **somente leitura**, calculado **só quando você consulta**,
guardado **só na memória** desta sessão (some ao fechar o app, vale para todos os projetos) e feito apenas de
**durações e contagens**: nenhum texto digitado, resposta de modelo, parâmetro, caminho, mensagem de erro ou
identificador de nota, tarefa ou conversa entra nessas estruturas. Nada é gravado em disco, enviado para fora
ou repetido. A API local expõe o mesmo relatório em `GET /v1/observability` (com o token do handshake).

## 1. Latência por etapa do turno

Cada turno marca início e fim de cada etapa com o relógio monotônico do sistema:

| Etapa | Quando acontece |
| --- | --- |
| Receber e registrar o turno | sempre (grava o turno no journal) |
| Reconhecer o comando local | comandos da Conversa (`prepare`) |
| Preparar a aprovação | comandos que geram um cartão de revisão |
| Gerar a resposta | resposta determinística ou da IA local |
| Validar a confirmação | ao confirmar um cartão (token de uso único) |
| Executar a ação | o executor da capacidade |
| Gravar o resultado | conversa ou recibo no journal |

Também há o total do turno por caminho (determinístico, IA local, IA local com contexto revisado, comando
local e confirmação/execução). Valem os **últimos 200 turnos** desde que o Jarvis abriu. O relatório mostra
contagem, média, **p50** (mediana) e **p95** (posição mais próxima) e o máximo, em milissegundos, e indica a
etapa mais lenta pelo p95. Uma etapa que lança erro continua contando a própria duração. A
[latência por tipo de ação](SELF_REPORT.md) já existente aparece no mesmo relatório em `actions`.

## 2. Disjuntores

Um disjuntor abre depois de **3 falhas seguidas** e fica aberto por **60 s**; depois deixa passar **uma única
tentativa** (meio-aberto), que o fecha se der certo ou o reabre se falhar. Um sucesso zera a contagem.

- **Aplicado — IA local da Conversa** (`local_ai_conversation`): enquanto aberto, o Ollama não é chamado e a
  resposta sai do modo determinístico, que é exatamente o que já acontecia em cada falha. A resposta começa
  avisando que a IA local está pausada e em quantos segundos haverá nova tentativa. Não há repetição da
  chamada que falhou nem troca de provedor.
- **Só observação — uma por capacidade com executor** (`capability_<nome>`): conta recibos `failed`/`uncertain`
  (e exceções) de execuções reais; propostas descartadas ou puladas não contam. O estado aparece no relatório,
  mas **nunca bloqueia** uma ação: cada execução continua exigindo a sua confirmação.

Até 32 disjuntores são acompanhados; mudanças de estado entram no registro próprio.

## 3. Registro próprio (monitor dos próprios logs)

O core não grava arquivo de log. O equivalente é um registro na memória com os **últimos 500 eventos**, cada
um só com horário, nível (`info`, `warning`, `error`), origem e código:

- respostas de erro da API local: origem é o grupo da rota (por exemplo `history`) e o código é o campo
  `error` da resposta (por exemplo `invalid_history_request`); rotas desconhecidas e pedidos sem token ficam
  como origem `api`, porque o caminho pedido é texto arbitrário;
- execuções `failed` (aviso) e `uncertain` (erro) pela capacidade e ação, e exceções do executor pelo **tipo**;
- exceções não tratadas do servidor HTTP, pelo tipo (o traceback continua indo para o stderr do sidecar,
  como antes);
- abertura e fechamento de disjuntores.

Qualquer origem ou código que não seja um identificador simples (`[a-z][a-z0-9_]{0,47}`) vira `other`, para
que texto livre nunca entre. O relatório mostra contagem por nível, os 12 códigos mais frequentes, os 20
eventos mais recentes, os da última hora, quantos já saíram do registro e uma severidade (`ok`, avisos, erros).
O [monitor operacional de logs](REVIEWED_AGENTS.md#2-monitor-operacional-de-logs-e-política-proativa-revisada-7b)
da Fase 7b continua lendo o journal (24 h/7 dias) e sugerindo ações só como propostas.

## Limites e o que não foi validado

- Sem persistência nova, sem backup novo, sem rede, sem tarefa em segundo plano.
- O relatório é por sessão do core: reiniciar o app zera tudo.
- Validado com testes sintéticos (relógio falso, executor falso, cliente de IA falso) e pela API local em
  loopback. Não validado com Ollama real, GUI nativa nem no Windows (Fase 14). O teste Playwright do painel
  existe, mas não roda neste ambiente (o download do Chromium é bloqueado).
