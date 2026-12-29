# Autonomia por nível

O Jarvis 3.0 nasceu com uma regra única: toda escrita ou efeito externo passa por
proposta, confirmação de uso único, executor, recibo e auditoria. A autonomia por
nível mantém proposta, executor, recibo e auditoria para tudo, e troca a
confirmação por clique por uma política explícita em três níveis. A política mora
no core; a interface só mostra o que o core decidiu.

## Os três níveis

| Nível | Quando executa sozinho | Exemplos |
| --- | --- | --- |
| 1. Sozinho desde o início | Autonomia ligada (padrão) | notas, tarefas, agenda local, lembretes, rotinas, pesquisa |
| 2. Sozinho se você ligar | Autonomia ligada **e** o grupo ligado no painel (padrão: desligado) | Telegram, calendários externos (inclusive com convidados), controle do computador, plugins |
| 3. Sempre pede confirmação | Nunca | apagar sem volta, desligar/reiniciar/suspender, fechar aplicativo, esvaziar lixeira, enviar arquivo, preencher login ou formulário, conectar contas |

Regras que valem para todos os níveis:

- **Texto de fora cai no nível 3.** Uma proposta montada a partir de conteúdo
  externo (página web, e-mail, evento de calendário de terceiros, nota importada,
  saída de modelo, regra disparada por evento externo, agente ou assistente
  proativo, mensagem do Telegram copiada para a Conversa) sempre pede
  confirmação, mesmo que a capacidade esteja no nível 1 ou 2. Contam como pedido
  do usuário o texto digitado ou falado na Conversa e o comando da conta
  Telegram pareada, só em chat privado e sem encaminhamento.
- **Telegram pareado: só nível 1.** Com o canal ligado e a conta pareada, um
  comando do dono pode executar sozinho uma ação de nível 1, com teto, recibo,
  auditoria e botão Parar. Nível 2 e nível 3 pedem confirmação no aplicativo.
  Encaminhamento, grupo, canal e qualquer outra pessoa são ignorados.
- **Rotina com plano aprovado.** Depois de ver o plano e enviar
  `aprovar plano da rotina`, os passos de nível 1 seguem em sequência sem um
  clique por passo. Passo de nível 2 ou 3 para e pede confirmação. Falha ou
  recibo incerto interrompe a rotina; nada é repetido sozinho.
- **Desconhecido é nível 3.** Uma dupla capacidade/ação que não está na tabela da
  política pede confirmação. Capacidade nova entra no nível 3 até o usuário pedir
  outro nível.
- **Botão Parar.** Um botão sempre visível desliga a autonomia na hora; tudo volta
  a pedir confirmação. O estado desligado é gravado e sobrevive a reinícios.
  Religar é uma ação do próprio usuário no painel, nunca um comando da Conversa.
- **Teto por hora.** Cada grupo tem um teto de execuções sozinhas por hora (nível 1:
  60; cada grupo do nível 2: 20, ajustável de 1 a 60). Ao atingir o teto, a ação
  volta a pedir confirmação até a janela de uma hora andar.
- **Registro de tudo.** Toda execução sozinha gera o mesmo recibo e a mesma
  auditoria de uma confirmada, com a marca do nível que a liberou, e aparece no
  registro do painel Autonomia.
- **Recibo continua honesto.** `dispatched` não é `confirmed`; um efeito incerto
  nunca é repetido sozinho.
- **Desfazer.** Ações do nível 1 feitas pela Conversa entram na mesma lista de
  desfazer em RAM que já existe para notas, tarefas, agenda e rotinas.

## Persistência

`autonomy.json` na pasta do perfil guarda apenas: autonomia ligada ou não, grupos do
nível 2 ligados e os tetos. Não guarda texto de comando nem dados pessoais. Fica
**fora do backup**: restaurar um backup não religa autonomia. Arquivo ausente,
corrompido ou de versão desconhecida vale como "nível 1 ligado, nível 2
desligado". O registro de execuções sozinhas fica em RAM; a auditoria permanente é
a mesma do histórico de execuções.

## API local

- `GET /v1/autonomy`: chave geral, grupos com teto e uso na última hora, o que
  sempre pede confirmação e o registro das execuções sozinhas (até 200, em RAM).
- `POST /v1/autonomy/stop`: desliga na hora, com qualquer corpo ou sem corpo.
- `POST /v1/autonomy/settings`: `{"enabled": bool, "groups": {"telegram": bool, ...},
  "caps": {"local": 1-60, ...}}`; campo desconhecido ou valor fora da faixa é recusado
  sem mudar nada. Só o painel chama esta rota; a Conversa não tem comando para ela.

A decisão (`Autonomy.decide`) recebe capacidade, ação, subação e a origem (`user`
ou `external`). O teto é reservado no momento da decisão, para que dois pedidos ao
mesmo tempo não passem juntos de um teto que só tem lugar para um.

## Na Conversa

A rota da Conversa consulta a política para cada comando revisado com origem
`user`. Quando libera, o core confirma e executa na hora, pelo mesmo
`confirm_and_execute`, e a resposta traz `autonomy` com a decisão e o recibo; o
recibo ganha `autonomy_level` e `autonomy_group` na evidência, e o histórico de
execuções mostra a origem "Sozinho (autonomia)". Quando não libera, o cartão de
sempre aparece, e `autonomy.reason` diz por quê (`stopped`, `group_off`,
`cap_reached`, `level_3`). Para a agenda, a subação é a operação revisada
(`create`, `cancel`, `remove`...).

## Texto de fora

- Só a rota da Conversa (`/v1/turns`) e os painéis do Telegram e dos calendários
  externos consultam a autonomia, e o runtime recusa a marca de autonomia em
  qualquer outra capacidade. Os demais painéis, monitor de páginas, assistente
  proativo, aprendizado, agentes e navegador seguem com o clique de sempre.
- Regras por evento (mensagem do Telegram, mudança no calendário) só sugerem o
  texto; nada chega à Conversa sem você enviar.
- Uma mensagem do Telegram copiada para a Conversa ("Copiar para a conversa")
  marca o rascunho como `external`. Ele continua externo mesmo se você editar,
  até a caixa ficar vazia; a voz ou o texto que você digita do zero são `user`.
  O core recebe `origin` no turno, recusa valor desconhecido, e um rascunho
  externo sempre mostra o cartão (`reason: external_origin`).
- O canal de conversa do Telegram é outro caminho: depois do pareamento, o
  comando do dono em chat privado entra como pedido de nível 1. Não reabre a
  regra do rascunho copiado.

## Painéis do Telegram e dos calendários (nível 2)

Com o grupo **Telegram** ou **Calendários externos** ligado em Sistema → Autonomia
(desligados por padrão), o clique em "Preparar" do painel já executa: o core
decide ao criar a aprovação (`autonomy` na resposta de `/v1/telegram/proposals` e
`/v1/calendars/proposals`), e o app confirma na mesma hora pela confirmação de
sempre (`/v1/note-proposals/{id}/confirm`), que grava a marca de autonomia no recibo
e no registro.

- Telegram: só `send_text` e `send_group` (mensagem que você escreveu no painel).
  Enviar arquivo, apagar mensagem enviada, resumo do dia, envio automático,
  conectar e desconectar seguem com o clique.
- Calendários: criar, alterar, convidar, responder e ler a série. Excluir,
  conectar contas, sincronizar e apagar histórico seguem com o clique.
- Se você apertar Parar ou desligar o grupo entre a revisão e a execução, o core
  recusa (`409 autonomy_changed`), cancela a aprovação e nada é enviado; o painel
  diz isso e pede para preparar de novo.
- O teto por hora de cada grupo vale igual ao da Conversa.

## No app

- **Topo de todas as telas:** o botão **■ Parar autonomia** desliga na hora, sem
  pergunta. Com a autonomia parada, o lugar do botão mostra "Autonomia parada".
- **Sistema → Autonomia:** a situação em uma frase, Parar ou Religar (religar pede
  confirmação), os grupos com o uso na última hora, a caixa "Sozinho" de cada grupo
  do nível 2 (ligar pede confirmação), os tetos por hora, a lista do que sempre pede
  confirmação e o registro do que foi feito sozinho nesta sessão. Avisa quando a
  escolha não pôde ser gravada ou quando um teto foi atingido.
- O comando Tauri `autonomy` (`status`, `stop`, `settings`, `rate_limits`,
  `rate_limits_settings`) só repassa ao core; o core valida tudo de novo.
- Limites adicionais de taxa em janela deslizante por minuto e por hora (`rate_limits.py`,
  `data_dir/rate-limits.json`) também freiam chamadas excessivas sem alterar a tabela de níveis.

## Entregas

1. Este documento e a mudança do contrato em `AGENTS.md`.
2. Política no core (`autonomy.py`): tabela de níveis, origem, teto, Parar,
   persistência e rotas `/v1/autonomy`.
3. Conversa executando sozinha o que a política libera, com recibo na resposta e
   desfazer.
4. Painel Autonomia no app (Tauri + React): Parar sempre visível, grupos do nível 2,
   tetos e registro.
5. Texto de fora marcado como `external` na Conversa e guarda no runtime.
6. Painéis do Telegram e dos calendários seguindo o nível 2.

## Fora deste recorte

- Os outros painéis continuam com o botão Confirmar: quem clica no painel já está pedindo.
- O dono autorizou o trabalho agendado de nível 1 a rodar sem confirmação a cada
  execução: lembretes da agenda e briefing matinal, pelo agendador no loop do
  core, com teto, recibo, auditoria e botão Parar. Efeito incerto não é repetido.
  Nível 3 e texto de fora continuam pedindo confirmação.
- Agentes revisados continuam pedindo confirmação a cada efeito. Rotinas de
  comandos só avançam sozinhas depois da aprovação única do plano visível, e
  só nos passos de nível 1.
- Com o modo agente desligado, o modelo de IA nunca escolhe ações; a Conversa
  reconhece comandos por regras.
- Com o [modo agente](AGENT_MODE.md) ligado, e só depois de um pedido do dono, o
  modelo escolhe ferramentas de um catálogo fechado. O core aplica esta política,
  o teto de 8 rodadas, o teto por hora do modo, recibo e auditoria. Nível 1 corre
  sozinho; nível 2 só com o grupo ligado; Telegram pareado continua só nível 1
  sozinho. Depois de ler conteúdo externo, escrita pede confirmação.
- Consentimento permanente da NVIDIA, desligado por padrão, pode enviar mensagens
  de conversa sem confirmação por mensagem. O escopo de ferramentas é separado e
  também desligado por padrão.
