# Jarvis Wake v1 — artefatos experimentais

Incluídos no repositório privado por solicitação explícita do proprietário.
Nenhum áudio de referência, dataset ou captura faz parte desta pasta.

- `model.json`: inferência NumPy/DSP pelo motor Jarvis, SHA-256
  `85fcb28666841c973bb56404c0be183211720778883b73823a9be95ac94884ca`.
- `model.onnx`: normalização/MLP exportados; entrada de960 características,
  não PCM. SHA-256
  `baf68805fcfba6f08cea518fa92bef70a8deae94d284de8e5918a79618095a83`.
- `report.json`: parâmetros do run e ajuste no treino. Não é validação independente.

No checkout, abra Sistema → Voz → Jarvis Wake v1 e clique **Usar modelo incluído
no projeto**. O botão apenas preenche caminho e hash; escolha um WAV e solicite
a análise separadamente. Não abre microfone, não treina, não copia para dados do
usuário nem inicia inferência ao abrir o aplicativo. Distribuição empacotada
fora do checkout permanece com caminho manual, sem recursos Tauri adicionados.

O modelo vem de uma única origem positiva, rótulos não revisados, sem teste
independente ou taxa de falsos alarmes. Continua **não aprovado para produção**.
Confira [o contrato](../../docs/WAKE_TRAINING.md).

## Proveniência e uso

Positivos: recortes fornecidos e autorizados pelo proprietário para treinamento;
a inclusão destes pesos no projeto privado foi autorizada posteriormente.
Isso não concede uma licença pública da voz ou autorização para distribuir os
áudios. Pesos derivados da voz devem ser revisados antes de tornar o repositório
público, publicar pacotes ou redistribuir o modelo.

Negativos: MLCommons Multilingual Spoken Words Corpus, Mazumder et al. (2021),
derivado do Mozilla Common Voice, [CC BY4.0](https://creativecommons.org/licenses/by/4.0/).
Fonte: https://mlcommons.org/datasets/multilingual-spoken-words/ . Amostra
reamostrada e concatenada, com aumentos/ruído gerado descritos no contrato.

Estes pesos são o primeiro run documentado; não incluem material novo do
VoiceStudio. Novas gerações são separadas e não alteram o modelo silenciosamente.
