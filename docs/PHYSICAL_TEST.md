# Roteiro de teste físico (Windows, app Tauri nativo)

Este roteiro cobre o que os testes automáticos **não** provam: microfone e caixas de som
reais, o app Tauri nativo e a aparência da animação. Preencha a coluna "Observado" só com
o que você viu e ouviu; um passo não executado fica em branco, nunca marcado como feito.
Os testes automáticos usam microfone simulado e capturas de tela do Playwright.

## Preparação

1. Branch atualizada na `main` e `python scripts/dev.py doctor` sem pendência nos escopos
   que você vai usar.
2. Em **Sistema → Voz local**, confirme o motor de transcrição (whisper.cpp, Vosk ou
   faster-whisper) e a voz Piper (`speech_status` deve dizer "Worker Piper local pronto.").
   Baixar arquivos exige a sua autorização no painel; nada baixa sozinho.
3. Use um projeto de teste (sem dados pessoais reais) e um ambiente silencioso.
4. Dentro de `apps/desktop`: `npm run tauri dev`.
5. Anote: commit (`git rev-parse --short HEAD`), microfone, motor de transcrição, voz Piper.

## Passos

| # | O que fazer | O que deve acontecer | Observado | OK? |
|---|---|---|---|---|
| 1 | Abrir o app na tela Conversa. | Pede permissão de microfone uma vez. Pílula **JARVIS · Escutando**, esfera parada e respirando, **sem scroll**, barra de janela só com quatro pontos pequenos. | | |
| 2 | Hover em cada ponto da barra; arrastar a janela pela faixa do topo. | Pontos ganham cor (azul, amarelo, verde, vermelho); a janela move. | | |
| 3 | Duas palmas separadas (cerca de meio segundo), a uns 30 cm do microfone. | O Jarvis diz **"Sim, estou ouvindo."**; a pílula passa por "Abrindo o microfone"/"Respondendo" e só depois mostra **"Fale agora"**. | | |
| 4 | Depois de "Fale agora", dizer "Jarvis, minhas tarefas". Sem a palavra Jarvis, o texto deve ir ao rascunho e não virar comando. | "Transcrevendo"; balão com o pedido e a fonte; cartão **Resposta** com o número em destaque; o Jarvis **fala** a resposta. A esfera "fala" durante a voz. | | |
| 4b | Ligar **Modo leve**. | Orb animada some, polling da interface fica mais lento e a escuta começa desligada. | | |
| 5 | Esperar uns 3 s. | A escuta volta sozinha (pílula "Escutando"). | | |
| 6 | Dizer "crie uma tarefa para estudar Rust amanhã" depois de duas palmas. | Aparece **"Aguardando você"** e o cartão de confirmação; **nada é criado** antes de você clicar em confirmar. Confirme e veja a tarefa. | | |
| 7 | Clicar em **Parar** (topo). | A escuta para e **não recomeça** sozinha. Tocar na pílula religa. | | |
| 8 | Clicar na pílula **JARVIS** com a escuta ligada. | "Voz pausada"; o microfone fecha. Recarregar o app: continua pausada. Tocar de novo religa. | | |
| 9 | Clicar numa área vazia da tela, **segurar Espaço**, falar por 3 s e soltar. | A pílula mostra "Gravando"; ao soltar, transcreve e o texto vai para **revisão** (nada é enviado sozinho). Depois a escuta contínua volta. | | |
| 10 | Digitar um espaço no campo de texto, e com um botão em foco apertar Espaço. | Não grava (espaço no campo é espaço; no botão aciona o botão). | | |
| 11 | Abrir **⚙ Voz** e clicar em **Ouvir**. | Mostra só o nome do arquivo da voz, a frase de teste toca e a esfera anima enquanto fala. Esc fecha. | | |
| 12 | Comparar a esfera falando com o vídeo de referência. | Anote o que difere (ritmo, tamanho, brilho, dispersão dos pontos). | | |
| 13 | Minimizar a janela e dar duas palmas. | A escuta continua com a janela minimizada. | | |
| 14 | Desconectar o microfone com a escuta ligada. | Mensagem de erro, escuta parada, **sem loop de tentativas**. | | |
| 15 | Reduzir a janela até ficar estreita. | Sem scroll; cartões embaixo da esfera; botão **Histórico** abre a gaveta. | | |
| 16 | Falso positivo: 5 minutos falando normalmente, digitando e com música baixa, **sem** palmas. | Conte ativações indevidas. Meta de aceitação: definir com você antes (hoje não há medição). | | |

## O que me enviar

- Passos com "não" ou "quase", com o que aconteceu de fato.
- Tempo entre as palmas e o "Fale agora"; tempo entre falar e a resposta.
- Se a transcrição errou, o que você disse e o que o Jarvis entendeu.
- Mensagens de erro na tela. Não cole caminhos pessoais nem conteúdo de conversas reais.

## Limites

Um teste com um único microfone e ambiente não generaliza para outros. Este roteiro não mede
precisão de transcrição nem a taxa de falsos positivos de forma estatística.
