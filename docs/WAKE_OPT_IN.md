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

## Limites e ciclo de vida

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

Testes Node cobrem buffers/rolling windows e cancelamento de permissão tardia.
Browser com microfone/IPC simulados cobre opt-in, single-flight, comando/rascunho,
parada, resultado atrasado, timeout, indisponibilidade e permissão negada.
Não é teste de microfone físico, GUI Tauri nativa, desempenho Windows ou precisão
do detector. O JSON/ONNX experimental continua sem avaliação independente aprovada.
Veja também [revisão da infraestrutura](INFRA_REVIEW.md).
