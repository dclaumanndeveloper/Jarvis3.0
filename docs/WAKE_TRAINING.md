# Jarvis Wake v1 — treinamento próprio experimental

Esta entrega cria um classificador acústico próprio para **“Olá, Jarvis”**, não
um STT/TTS geral, verificador de identidade ou detector pronto para produção.
Não usa pesos pré-treinados do openWakeWord, sherpa-onnx ou de outra rede de voz.
“Próprio” descreve a implementação e os pesos treinados; não afirma exclusividade
jurídica sobre algoritmos, bibliotecas ou dados de terceiros.

## Contrato e segurança

- DSP NumPy: WAV PCM16 mono 16 kHz, janela fixa de três segundos, FFT de 512
  pontos sobre frames Hann de 400 amostras com passo 160; 40 bandas mel de
  60–7600 Hz, log e pooling em 24 intervalos. Entrada MLP: 960 características.
- MLP 960 → 32 ReLU → 1 sigmoid, normalização estimada somente no treino,
  otimização Adam implementada em NumPy e inicialização aleatória com seed42.
  O escore sigmoid **não é uma probabilidade calibrada**.
- Exporta `model.json` (pesos numéricos, sem pickle/código) e `model.onnx`.
  ONNX inclui normalização/MLP, **não o DSP**: entrada `features[batch,960]`;
  use o DSP do motor para obter as características, não envie PCM direto.
- JSON limitado a 4 MiB, schema/dimensões/valores finitos e escala validados,
  SHA-256 externo obrigatório. Não carrega código indicado pelo modelo.
- Worker de inferência recebe somente WAV/modelo/hash explícitos; nunca abre
  microfone, envia mensagem, instala modelo ou dispara ação. Janela deslizante
  de 250 ms com cooldown2s é apenas uma análise offline, não escuta contínua.
  Tempo reportado é o início da janela, não alinhamento exato da palavra.
- Painel: **Sistema → Voz → Jarvis Wake v1 · motor próprio experimental**.
  Se você treinou (ou copiou) um modelo em `models/jarvis-wake-v1/` (pasta **ignorada pelo
  Git**), clique **Procurar o modelo opcional em models/jarvis-wake-v1** para preencher só o
  caminho do `model.json`, sem inferência; o hash nunca vem embutido: copie `model_json_sha256`
  do `report.json`. Sem essa pasta, o botão explica que o modelo é opcional e não vem no repositório. Alternativamente,
  informe caminho absoluto de `model.json`, hash do `report.json` e um WAV
  até5min/25MB. Clique **Analisar WAV com modelo experimental**. Resultados são
  janelas candidatas, sem confirmar que a frase foi dita. Cancelável por jobID;
  subprocesso até30s, saída até64KiB, uma análise/transcrição de voz por vez.
  Não há preferência persistente: sair perde os campos e solicita cancelamento.
  Modelo/dados/resultado não entram no ZIP do projeto nem são guardados pelo
  painel. O arquivo WAV temporário é removido ao terminar/falhar/cancelar.
- Nada é treinado, baixado, importado para o core ou ativado ao iniciar o app.
  Sem UI de treinamento nesta fase. CLI explícito e Ctrl-C para interromper.

## Dependências e treinamento reproduzível

O extra `wake-training` fixa NumPy2.5.4 e ONNX1.23.2; o lock fixa transitivas.
ONNX é **somente exportador**, diferente de ONNX Runtime. Não adiciona Torch,
TensorFlow, scikit-learn ou CUDA. O setup `--all-extras` instala ferramentas,
não dados/pesos. ONNX1.21.0 foi rejeitado na revisão de 10/11/2026 por advisories;
OSV não retornou avisos para ONNX1.23.2/ml-dtypes0.6.0/typing-extensions4.16.0.
Isso não garante ausência de vulnerabilidades futuras.

Manifesto UTF-8 `{"records":[...]}` com caminhos relativos à sua pasta:

```json
{"file":"positive.wav","sha256":"<digest SHA-256>","label":1,"split":"train","group_id":"session-001","reviewed":true,"license":"<permissão dos participantes>"}
```

Cada registro exige label0/1, licença, grupo e hash; ambas as classes são
obrigatórias. Somente `split:train` é aceito, inclusive quando não há avaliação.
Caminhos que escapam da pasta e arquivos idênticos duplicados são recusados.
Use o mesmo grupo para todos os recortes de uma sessão/falante e seus aumentos;
não apresente os aumentos como novos falantes. O treinador não infere identidade
de voz nem inventa speaker IDs. Limites: 1000 vetores, 300 épocas e180s no loop
de otimização; WAV de treino até3s e1000 arquivos no manifesto. A preparação de
características ocorre antes desse timeout. Reduza o dataset se exceder vetores.

```sh
python -m jarvis_core.wake_training --manifest dataset/manifest.json --output novo_modelo --epochs 150
python -m jarvis_core.wake_worker --model novo_modelo/model.json --sha256 HASH_DO_REPORT --wav teste.wav --allow-experimental
```

Rótulos não revisados bloqueiam por padrão. `--allow-unreviewed` permite apenas
prototipagem explícita, registra isso no relatório e **não libera implantação**.
Saída deve ser pasta nova: o treinador nunca sobrescreve um modelo. Publicação
do diretório somente após pesos/ONNX/relatório completos, usando staging.

## Dados e primeiro treinamento

Os pesos JSON/ONNX e o relatório do primeiro run **não fazem parte do repositório**:
`models/` está no `.gitignore` e nenhum peso, áudio ou dataset consta no histórico do Git
(verificado antes da publicação). O modelo é **opcional**: quem quiser usá-lo treina o seu
com o CLI abaixo ou recebe os arquivos do proprietário fora do Git, e coloca `model.json` e
`report.json` em `models/jarvis-wake-v1/` (ou informa o caminho manualmente no painel).
Autorização para treinar com uma voz não equivale a licença pública dela: não publique os
pesos treinados com a voz do proprietário sem decisão dele. O teste
`test_bundled_wake.py` só confere os arquivos se existirem localmente e é ignorado sem eles.
O primeiro run autorizado usou:

- 10 positivos candidatos recortados da mesma gravação fornecida pelo usuário;
  origem humana/sintética e conteúdo não foram confirmados por escuta/ASR.
  Autorização para este treinamento não equivale a licença pública da voz.
- Amostra prefixo de240 palavras do [MSWC Português](https://mlcommons.org/datasets/multilingual-spoken-words/),
  abrangendo apenas12 palavras distintas: **CC BY4.0**, MLCommons Multilingual
  Spoken Words Corpus, Mazumder et al.2021, derivado do Mozilla Common Voice.
  URL oficial `https://mswc.mlcommons-storage.org/audio/pt.tar.gz`; os membros
  e hashes dos arquivos estão no manifesto privado. Não é o corpus completo
  nem uma amostragem representativa/estratificada de falantes.
- 60 concatenações de negativos, 7 aumentos por positivo (ganho, mudança simples
  de velocidade, deslocamento e ruído gaussiano) e40 negativos de ruído
  gaussiano gerado. **Não foi baixado RIRS_NOISES nem Common Voice completo**;
  não há gravações reais de ambientes nesta base inicial.

Total:310 arquivos de entrada e420 vetores de treino. `report.json` distingue
arquivos, grupos e aumentos; `independent_evaluation` e
`false_activations_per_hour` são **null** e `deployment_approved` é **false**.
Os contadores `training_only_*` demonstram ajuste aos próprios dados, não
acurácia, robustez, taxa de falso disparo ou reconhecimento em outros falantes.

## Antes de ativação ao vivo

1. Ouvir/revisar positivos e negativos e registrar permissões/procedência.
2. Coletar sessões reais novas, diferentes distâncias/ambientes e palavras
   confundíveis, com voluntários autorizados. Incluir fala longa e ruído real.
3. Separar treino/validação/teste por falante/sessão antes de aumentar dados.
4. Calibrar limiar na validação; medir erros por chamada e falsos disparos/hora
   no teste independente contínuo, além de latência/CPU no Windows alvo.
5. Somente então integrar escuta opt-in com indicador, parada e captura curta
   para revisão. Detectar som nunca deve executar ações ou enviar turnos sozinho.

Há agora [Wake opt-in experimental por sessão](WAKE_OPT_IN.md), solicitado pelo
proprietário apesar dos limites de qualidade. Isso não concede paridade acústica,
escuta persistente ou aprovação de implantação frente ao Jarvis2.0.
Reversão: remover código/UI e pasta de pesos incluídos; os áudios continuam separados.
Não há migração de banco, alteração de preferências ou exclusão automática de dados.
