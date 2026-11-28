# Visão avançada: contínua, gestos, janela ativa e rosto local (Fase 10)

Tudo fica no painel **Visão**, abaixo da análise de um quadro, e cada parte é **opcional**. Nenhuma delas
abre câmera ou tela ao iniciar, nenhuma grava quadros e nenhuma envia imagem para fora do computador.

## 1. Visão contínua com limite de tempo e gestos (10a)

**Começar visão contínua** abre a câmera ou o seletor de tela do WebView, por **1 a 10 minutos** (padrão 2).

- Cada amostra é desenhada numa grade de **32 × 24** tons de cinza e comparada só com a anterior. A grade
  anterior é a única coisa mantida, na memória, e some ao parar. **Nenhum quadro é guardado, mostrado,
  enviado ao core ou a um modelo**; o core nem participa.
- **Movimento** (1 amostra/s): avisa quando pelo menos 5% da grade muda, no máximo a cada 10 s.
- **Gestos** (5 amostras/s): heurística sobre o centro das células que mudaram nos últimos ~3 s — **aceno**
  (duas inversões horizontais), **deslizar** para esquerda, direita, cima ou baixo (deslocamento contínuo de
  pelo menos 35% do quadro). Não é reconhecimento de mãos: qualquer coisa que se mova assim conta, e um gesto
  só aparece como aviso no painel. **Nada é executado por gesto.**
- **Indicador sempre visível** no canto superior direito ("Câmera ativa" ou "Tela compartilhada ativa",
  modo e tempo restante) com **Parar agora**.
- **Para na hora**, de forma síncrona (limpa os temporizadores, encerra todas as trilhas e descarta a grade):
  ao clicar em Parar, ao acabar o tempo, se a câmera ou o compartilhamento terminar, se a janela do Jarvis sair
  de vista (`visibilitychange`), ao sair do painel ou ao trocar de projeto. Se a permissão chegar depois de
  parar, a trilha é fechada sem amostrar. Trilhas com áudio são recusadas.

## 2. Janela ativa escolhida automaticamente (10b, Windows)

**Capturar a janela ativa em 3 s (Windows)** faz uma contagem para você clicar na janela desejada e então o
core lê **uma vez** os pixels da janela que está na frente (`GetForegroundWindow` + `PrintWindow`), sem abrir
o seletor do WebView. O **título da janela não é lido**; só o nome do aplicativo é mostrado. O quadro é
reduzido ao mesmo PNG canônico do painel (até 768 px por lado e 512 KiB, passado pelo mesmo validador) e
volta para revisão; analisá-lo segue a confirmação de uso único de sempre, com origem "janela ativa". Nada é
guardado. A própria janela do Jarvis, janela minimizada ou nenhuma janela na frente são recusadas. Fora do
Windows o botão responde que a captura automática não existe ali.

## 3. Identificação facial local, por consentimento (10c)

Salvaguardas biométricas, todas aplicadas no código:

- **Só local, sem modelo e sem nuvem.** O painel tira a região central de um quadro (o guia pede o rosto no
  centro), reduz a 64 × 64 em cinza e calcula **padrões binários locais uniformes** (LBP, 8 vizinhos, raio 1)
  em 4 × 4 regiões: **944 números de 0 a 255**. Só esse descritor vai ao core. Não há detector de rosto nem
  download de modelo.
- **Consentimento antes de tudo.** Cadastrar exige marcar o texto de consentimento da pessoa, **três amostras**
  parecidas entre si (similaridade mínima 0,80) e uma **revisão com confirmação de uso único**. Até 5 pessoas.
- **Sem imagens.** O arquivo `face-templates.json` guarda só nome, datas e o descritor médio. Fica na **pasta
  de dados do perfil**, com permissão 0600 onde o sistema permite, **fora do backup ZIP do projeto e da
  exportação de perfil**, e é apagado junto com o perfil.
- **Só quando você pede.** **Comparar o rosto agora** tira uma amostra e o core responde o cadastro mais
  parecido pela similaridade de cosseno. Acima de **0,92** diz "parece com"; abaixo, que não parece com
  nenhum. Nada da comparação é guardado (sem histórico, sem auditoria de quem foi visto). No máximo 20
  comparações por minuto.
- **Fácil de apagar.** Apagar um cadastro ou **todos** (inclusive um arquivo inválido) é revisado e confirmado.
- **É heurística.** Luz, ângulo e óculos mudam o resultado, uma foto da pessoa pode coincidir e o limite fixo
  **não foi calibrado com pessoas reais**. O resultado não prova identidade, não libera nenhuma ação e não é
  usado por nenhuma outra parte do Jarvis.

Contrato do arquivo: JSON `{"version": 1, "people": [...]}`, até 64 KB, cada pessoa com exatamente `id`
(16 hex), `label` (1–40), `created_at`, `consent_at` (ISO 8601) e `descriptor` (944 inteiros 0–255). Arquivo
inválido ou link simbólico é ignorado (nada é comparado) e pode ser apagado pela revisão de "apagar todos".

## O que não foi validado

Testes sintéticos: Node (`visionMotion.test.mjs`, `faceTemplate.test.mjs`) com temporizadores e trilhas
falsos, e Python (`test_face_identity.py`, `test_window_capture.py`) com adaptador do Windows falso. **Não**
validados: câmera, tela e janela reais, `PrintWindow` em DPI alto ou janelas aceleradas por GPU, gestos e
rosto com pessoas reais, GUI Tauri nativa e Windows (Fase 14).
