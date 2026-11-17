# F8 global: segurar para falar em qualquer janela

O botão **Segure para falar** da Conversa tem uma extensão opcional: com o F8
ligado, segurar a tecla F8 **em qualquer aplicativo** grava o microfone e soltá-la
transcreve, exatamente como o botão. Equivale ao atalho global F8 do Jarvis 2.0.

## Como ligar

Em **Conversa → Voz e contexto**, ative **Microfone local** e depois
**F8 global (segurar para falar)**. Desligar qualquer um dos dois libera a tecla.

- **Desligado por padrão e só nesta sessão.** Nada é registrado ao iniciar o
  Jarvis e a escolha não é gravada em disco, no projeto nem no backup: ao fechar o
  aplicativo, o F8 volta a ser de todos os outros programas.
- **Reserva a tecla enquanto ligado.** Outro aplicativo que use F8 deixa de
  recebê-lo. Se o Windows recusar o registro (a tecla já pertence a outro
  programa), o painel avisa e o atalho fica desligado.
- **Só o F8, sem modificadores.** Não há outras teclas, combinações nem
  configuração; o Rust apenas avisa a janela principal se a tecla desceu ou subiu.

## O que acontece ao segurar

1. Descer o F8 chama o mesmo início de gravação do botão. Repetição da tecla
   enquanto segura não reinicia nada; soltar sem ter pressionado é ignorado.
2. Soltar o F8 encerra a gravação e a transcrição local (whisper.cpp) começa.
3. O texto entra no campo de mensagem como **rascunho para revisar**. Nada é
   enviado, e comandos ou ações continuam exigindo revisão e confirmação.
4. Desligar o atalho com a tecla pressionada também encerra a gravação.

O microfone só abre quando você segura a tecla, usa a permissão do sistema já
concedida ao Jarvis e respeita o mesmo bloqueio do botão: com a escuta por
ativação ocupada, descer o F8 é ignorado, mas o atalho continua ligado. Nenhum áudio ou texto passa pelo módulo do atalho.

## Limites

- Só Windows tem validação prevista; o atalho depende de a janela principal do
  Jarvis estar aberta (minimizada serve, fechada não).
- Não substitui a escuta contínua nem a voz por gesto do 2.0 (veja a
  [paridade](CAPABILITY_PARITY.md)).
- A permissão de microfone do WebView pode pedir confirmação na primeira vez; faça
  essa primeira gravação com o botão da interface.
- Não validado com teclado, microfone e Windows reais: há testes do gate de
  pressionar/soltar e verificação de compilação na CI, mas nenhum registro real do
  atalho foi exercitado.

## Dependência

`tauri-plugin-global-shortcut` 2.x, plugin oficial do Tauri. O `Cargo.lock` foi
atualizado pelo `cargo` e acrescentou apenas o plugin e suas dependências diretas
(`global-hotkey`, `keyboard-types`, `x11rb`, `xkeysym`, `gethostname`,
`windows-sys` adicional). Nenhuma permissão de JavaScript para atalhos foi
concedida: só o código Rust registra e libera a tecla.
