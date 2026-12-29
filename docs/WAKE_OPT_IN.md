# Wake Word opt-in experimental

Avanço parcial em relação à ativação por voz do Jarvis 2.0, não equivalência de
qualidade ou disponibilidade. O detector próprio ainda apresenta falsos disparos
e perdas com ruído. O opt-in foi solicitado pelo proprietário apesar desse limite.

## Uso

Como alternativa ao modelo de Wake Word, escolha **Duas palmas** no seletor e
autorize a escuta da sessão. Duas palmas separadas podem iniciar a mesma captura
de comando; aguarde **Fale agora** antes de falar. A detecção usa uma heurística
local de picos de áudio, sem modelo novo nem rede. Ela pode confundir outros
ruídos com palmas ou não detectar palmas baixas; não identifica quem as produziu.
O padrão é revisar e enviar o rascunho manualmente. A opção separada **Enviar a
fala transcrita automaticamente como comando** encaminha o texto reconhecido à
Conversa: a política de autonomia pode executar ações elegíveis e as demais
continuam exigindo confirmação. Ruído ou erro de transcrição pode produzir um
comando diferente do falado. O limite de um minuto, o
botão Parar e a liberação do microfone são os mesmos do Wake Word. A precisão com
microfone e ruído reais ainda não foi validada.
O recurso não identifica quem falou: vozes de outras pessoas ou áudio reproduzido
próximo ao microfone também podem ser transcritos como comandos.

1. Abra **Conversa → Voz e contexto**, habilite **Microfone local**.
2. Expanda **Wake Word · opt-in experimental**. Informe caminho absoluto do
   `model.json` e SHA-256 correspondente do `report.json`.
3. Leia e marque a autorização desta sessão. Clique **Ativar Wake por um minuto**.
4. Após candidato, fale o comando na nova captura de cinco segundos. A transcrição
   é acrescentada ao rascunho existente, até o limite de 10 mil caracteres.
5. Por padrão, revise o rascunho e clique **Enviar mensagem**. Com a opção de
   envio automático marcada, o texto é encaminhado à Conversa e a política de
   autonomia e confirmações permanece em vigor.

Não há restauração automática da autorização ou do modelo. Cada montagem começa
desativada. Os modelos treinados fora do projeto devem ser selecionados por caminho;
esta entrega não substitui os pesos incluídos no checkout nem aprova implantação.

## Voz sempre ligada (padrão da tela Conversa)

**Mudança em relação ao contrato anterior, pedida e aprovada pelo proprietário:** na tela
Conversa a escuta por duas palmas **liga sozinha ao abrir o app**, sem botão, sem marcar
autorização e sem configurar. Os padrões passam a ser: autorização da sessão **dada**,
escuta contínua **ligada** e envio automático da fala **ligado**. A permissão de microfone
do sistema continua sendo pedida pelo próprio sistema na primeira vez.

- A pílula **JARVIS** no topo mostra a fase (`escutando`, `respondendo`, `fale agora`,
  `transcrevendo`), o pico do microfone e uma onda. Clicar nela **pausa** a escuta e libera o
  microfone; clicar de novo religa. A pausa é lembrada em `localStorage` (`jarvis.voice`,
  valor `false`; ausente ou `true` = ligada). Não há banco, backup nem dependência novos.
- **Parar**, qualquer erro (permissão, dispositivo, worker) ou pausa **não reabrem sozinhos**:
  ficam parados até um clique na pílula. Não há laço de tentativas.
- Troca de projeto, outra operação ativa (processamento, resposta falada, cartão de
  confirmação aberto) ou sair da tela Conversa interrompem a escuta; ela retoma sozinha ao
  voltar a ser possível, exceto se parada por Parar ou por erro.
- O envio automático **não elimina confirmações**: a [política de autonomia](AUTONOMY.md)
  continua valendo. Nível 3, dupla desconhecida e proposta montada a partir de texto de fora
  sempre pedem o seu clique.
- Depois das duas palmas, a fala só vira comando se a transcrição contiver
  **Jarvis** (ou **ei Jarvis**). Sem essa palavra, o texto vai para o rascunho e
  não é enviado. Isso não usa biometria de voz e não identifica quem falou.
- O microfone continua aberto na escuta contínua. Palmas mais a palavra de
  ativação reduzem o risco de fala solta virar comando; falsos positivos de
  palma e de transcrição ainda não foram medidos de novo nesta entrega.
- As opções antigas (modo, caixas de autorização, escuta contínua e envio automático)
  continuam no bloco recolhido **Wake Word · opt-in experimental** da gaveta, para quem
  quiser desligar o envio automático ou usar Wake Word com modelo. Fora da tela principal
  (componente sem `autoStart`) os padrões antigos, tudo desmarcado, continuam valendo.

## Escuta contínua (padrão ao ativar)

A caixa **Escuta contínua** vem marcada. Com ela, **Ativar escuta contínua** mantém o
microfone aberto sem o limite de um minuto e **volta a escutar 1,5 s depois de cada
comando** (transcrição, rascunho vazio, captura ou transcrição expirada). Continua
sendo opt-in fora do modo sempre ligado acima: nesse caso nada liga ao abrir o app, e a
autorização e a escuta precisam ser reativadas a cada abertura. Desmarque a caixa para o modo anterior, de até um minuto.

- Termina só em **Parar Wake e liberar microfone**, erro (permissão, dispositivo
  desconectado, falha do worker), troca de projeto, outra operação ativa ou fechar
  a janela. Erros nunca rearmam sozinhos.
- Continua com a janela **minimizada ou oculta**; o modo de um minuto ainda para.
- O push-to-talk fica bloqueado enquanto a escuta contínua está ativa (microfone
  único): pare a escuta para usá-lo. Há uma pausa de ~1,5 s entre ciclos.
- O envio automático segue separado e desmarcado por padrão. Com escuta contínua e
  envio automático, qualquer fala depois de duas palmas vira comando; a política de
  [autonomia](AUTONOMY.md) e as confirmações continuam valendo, mas prefira revisar o rascunho.
- Palmas usam captura **sem** cancelamento de eco, supressão de ruído e ganho
  automático (o processamento do Windows atenua palmas). A linha de status mostra o
  **pico do microfone** da última janela de 3 s; uma palma real passa de ~10%.
- **Resposta falada:** ao detectar o candidato (duas palmas ou Wake Word), o microfone
  fecha e o Jarvis diz **"Sim, estou ouvindo."** com o Piper local; só depois a captura
  de comando abre. Assim a própria voz não entra no microfone. Sem Piper configurado
  ou se a fala falhar (limite de 8 s de espera), o fluxo segue em silêncio, só com o aviso
  na tela. A frase é fixa, não vem de modelo, e não pode ser alterada por conteúdo externo.
- "Fale agora" só aparece depois que a captura de comando abre; falar antes perdia o
  início da frase.
- A transcrição usa **português (`pt`) fixo** em faster-whisper e whisper.cpp. Com
  detecção automática, uma fala curta em português foi reconhecida como espanhol
  ("Mi estarefas." em vez de "minhas tarefas"), o que quebrava a gramática de comandos.
  Outros idiomas não são suportados por esses dois motores nesta versão.

## Limites e ciclo de vida

Os limites abaixo valem para o modo de um minuto. No modo contínuo, só o prazo de
cada ciclo (8 s de captura de comando, 35 s de transcrição) continua valendo.

- Captura mono 16 kHz: janela móvel de três segundos, passo de um segundo. Outros
  sample rates efetivos são recusados. O worklet mantém somente uma janela fixa.
- Até um minuto por ativação, incluindo espera por permissão. Só uma inferência
  Wake por vez; frames durante processamento são descartados, não enfileirados.
- Após candidato: encerra escuta, abre captura nova de cinco segundos (até oito
  segundos incluindo inicialização), encerra microfone antes de transcrever.
  Transcrição tem prazo de 35 segundos na UI e solicita cancelamento ao expirar.
- O detector não é STT: conteúdo durante a janela de ativação não é recuperado
  como comando. Aguarde a mensagem **Fale agora**; não fale tudo junto.
- Cada candidato encerra a sessão depois da transcrição. Não há rearme, repetição
  nem reprodução automática. O envio da transcrição é opcional e não usa o
  contexto ou o rascunho que estavam preparados na tela.
- Indicador e botão **Parar Wake e liberar microfone** permanecem visíveis mesmo
  ao recolher os detalhes. Ocultar a página, sair da conversa, trocar projeto,
  desabilitar microfone ou iniciar outra operação interrompe captura/job.
- Resultados atrasados de sessão encerrada são ignorados. Permissão resolvida
  depois de cancelar tem os tracks imediatamente fechados, sem abrir contexto.
- O botão push-to-talk é bloqueado durante a sessão Wake. O backend já reserva
  uma única análise/transcrição de voz; conflito com outro cliente para sem retry.
- Falha de modelo, hash, runtime, permissão ou dispositivo encerra a sessão.
- Nenhum áudio é salvo no frontend. O proxy existente cria WAV temporário para
  o worker e usa a limpeza, cancelamento e limites de saída existentes.
- Nenhuma mudança de banco, backup, permissão Tauri ou dependência. Para reverter,
  remova o componente, helper e worklet; o caminho por push-to-talk permanece.

## Evidências e pendências

**Medição em microfone real (05/12/2026, headset HB300, Windows 11, gravações
temporárias descartadas):** palmas a 0,09–0,2 de RMS por quadro de 10 ms, decaindo em
menos de 100 ms; fala sem palmas não disparou o detector (limiar 0,08). Baixar o
limiar para 0,02 não trouxe ganho nessa amostra e foi descartado. O STT com `pt` fixo
devolveu "Minhas tarefas." onde a detecção automática devolveu "Mi estarefas.". No app
(`tauri dev`), observado em capturas de tela: "Segure para falar" gerou "Minhas
tarefas." e o envio mostrou a lista local de tarefas; com a escuta contínua, o
rascunho vazio passou a "Minhas tarefas." depois das palmas. Amostra pequena, um
microfone, uma pessoa: não é taxa de falsos positivos nem validação de ruído.

Testes Node cobrem buffers/rolling windows e cancelamento de permissão tardia.
Browser com microfone/IPC simulados cobre opt-in, single-flight, comando/rascunho,
parada, resultado atrasado, timeout, indisponibilidade e permissão negada.
Não é teste de microfone físico, GUI Tauri nativa, desempenho Windows ou precisão
do detector. O JSON/ONNX experimental continua sem avaliação independente aprovada.
Veja também [revisão da infraestrutura](INFRA_REVIEW.md).
