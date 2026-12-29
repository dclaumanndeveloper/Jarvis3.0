# Voz do dono (verificação local, opcional, por consentimento)

**Estado: completo de ponta a ponta, mas só como verificação sob pedido.** Existem o armazenamento e a
comparação (`packages/core/src/jarvis_core/owner_voice.py`, capacidade `owner_voice`, nível 3: cadastrar e
apagar sempre pedem confirmação), o cálculo do vetor a partir de áudio (`owner_voice_embedding.py`), a rota
do núcleo, o comando tipado do Rust e a tela (Sistema → Voz → "Voz do dono", recolhida por padrão). O modelo
local (WeSpeaker ResNet34-LM) só é baixado pelo Instalador de modelos **quando o usuário confirma**. Nada usa
o resultado: ele não libera ação, não filtra a escuta contínua e não muda o que o Jarvis faz.

Isto é **biometria de voz**, diferente dos rótulos `Locutor 1`, `Locutor 2`… de
[VOICE_SETTINGS](VOICE_SETTINGS.md#rótulos-locais-de-locutor-heurística-acústica-sem-biometria), que
continuam sendo só agrupamento acústico da sessão, sem identificar ninguém.

## Salvaguardas (aplicadas no código)

- **Só local.** Sem nuvem e sem envio. O arquivo `owner-voice.json` fica na pasta de dados do perfil, com
  permissão 0600 onde o sistema permite, **fora do backup ZIP do projeto**, e some junto com o perfil.
- **Consentimento antes de tudo.** Cadastrar exige marcar o texto de consentimento, **três amostras**
  parecidas entre si (similaridade mínima 0,60) e uma revisão com confirmação de uso único. Há **um único
  dono**; um segundo cadastro só depois de apagar o primeiro.
- **Sem áudio.** O arquivo guarda só as datas, o nome do modelo e o vetor médio (256 números).
- **Só quando você pede.** Verificar compara um vetor com o cadastro e responde "parece a sua voz" ou não
  (limite 0,50, **fixo e não calibrado**). Nada é guardado: sem resultado salvo, sem histórico, sem auditoria
  de quem falou. No máximo 20 verificações por minuto.
- **Fácil de apagar.** Apagar é revisado e confirmado e também remove um arquivo inválido.
- **Não libera nada.** O resultado não autoriza ação alguma, não filtra a escuta contínua e nenhuma outra
  parte do Jarvis o usa. A palavra falada **Jarvis** depois das palmas também não é biometria: só
  exige um gatilho deliberado na transcrição.
- **É heurística.** Ruído, resfriado e microfone mudam o resultado; uma gravação da sua voz pode passar; o
  limite não foi calibrado com a sua voz.

## Do áudio ao vetor (código do núcleo, sem uso ainda)

`owner_voice_features.py` calcula, só com NumPy, as 80 características de filtro Mel no formato do
Kaldi/WeSpeaker (16 kHz, janela de 25 ms a cada 10 ms, 20 Hz a 8 kHz, janela Povey, pré-ênfase 0,97, sem
ruído, amostras na escala de 16 bits e subtração da média no tempo). `owner_voice_embedding.py` é o
trabalhador local, no mesmo molde do detector de fala Silero (`python -m jarvis_core.owner_voice_embedding
--audio WAV --model ONNX [--delete-input]`):

- **Modelo conferido antes de carregar:** caminho absoluto, sem link simbólico, tamanho e SHA-256 fixos.
  Só roda com o ONNX Runtime 1.31.1 fixado e só com o modelo já baixado pelo painel; nunca baixa nada.
- **Entrada restrita:** WAV PCM16 mono de 16 kHz, de 3 a 15 segundos e até 1 MB. Recusa silêncio (RMS
  abaixo de 0,005), áudio estourado (mais de 1% das amostras no limite), arquivo truncado, link simbólico
  e caminho relativo.
- **Saída:** 256 números pela mesma validação do cadastro. Em qualquer erro, só uma mensagem fixa, sem
  caminho, áudio nem diagnóstico nativo.
- **Nada fica gravado:** com `--delete-input` o WAV temporário é apagado ao fim, inclusive em erro e em
  pedido de parada (SIGTERM, no POSIX). No Windows, uma parada forçada não deixa o processo apagar o arquivo,
  então **quem chamar (PR 4) também precisa apagar o temporário** e dar um limite de tempo ao processo.
- **Sem rede e sem decisão:** o vetor só alimenta `OwnerVoice`; o resultado não autoriza nada.

## Rota e comando (PR 4a)

- **Núcleo:** `GET /v1/owner_voice` (estado), `POST /v1/owner_voice/preview`, `/proposals`, `/discard`,
  no mesmo molde da identificação facial (revisão com validade de 5 min e no máximo 3 pendentes, proposta,
  confirmação de uso único, recibo). Cadastrar e apagar passam sempre por confirmação; capacidade de nível
  3, sem mudar a tabela de autonomia. `POST /v1/owner_voice/verify` só compara e **não grava nada**; no
  máximo 20 por minuto. Trocar de projeto descarta as revisões pendentes.
- **Rust:** o comando `owner_voice` (`owner_voice.rs`) recebe da tela só **gravações WAV** e devolve só o
  resultado do núcleo: a tela nunca vê o vetor, o endereço nem o token. O cadastro (`enroll_preview`, com
  as 3 gravações e o consentimento) e a verificação (`verify`, com 1 gravação) só existem aqui; a tela não
  consegue enviar vetores. Cada gravação vai para um diretório temporário, é processada pelo trabalhador
  acima com `--delete-input` e limite de 60 s, e o diretório inteiro é apagado ao fim (o vetor passa por um
  arquivo temporário de saída nesse mesmo diretório). Divide a trava de um trabalho de voz por vez com a
  transcrição e pode ser cancelado pelo mesmo comando de cancelamento.
- **Modelo:** procurado só na pasta fixa do instalador (`voice-assets/owner_voice_model-pinned-v1/`), sem
  configuração nova e sem link simbólico; o trabalhador confere tamanho e SHA-256. Sem o modelo baixado, a
  mensagem manda usar o Instalador de modelos.
## Tela (PR 4b)

Em Sistema → Voz, a seção recolhida "Voz do dono (opcional, só quando você pede)" (`OwnerVoice.tsx`):

- Mostra a declaração do núcleo, o consentimento, e a nota fixa de que é **estimativa local**, que o limite é
  fixo e **não foi calibrado com a sua voz**, que não libera ações e não filtra o que o Jarvis ouve.
- **Cadastro:** consentimento marcado, depois três frases curtas e fixas (`ownerVoiceClip.ts`), 6 s cada, com
  contagem e botão "Parar agora". O microfone abre só durante cada gravação e é liberado ao fim (inclusive ao
  cancelar ou fechar a tela). O áudio fica só na memória até ir ao Rust; a tela não recebe vetores. Depois vem a
  revisão do núcleo, "Preparar confirmação" e "Confirmar" (uso único). Gravação com menos de 3 s é recusada.
- **Verificação:** "Verificar se é a minha voz" grava uma frase livre de 6 s e mostra "parece / não parece a
  sua voz", a similaridade e o limite. Nada é guardado; o núcleo limita a 20 por minuto.
- **Apagar:** "Apagar o cadastro da minha voz" fica sempre visível quando há cadastro (ou arquivo inválido) e
  passa por revisão e confirmação como o cadastro.
- Trocar de projeto ou sair da tela descarta a revisão e solta o microfone.
- Cancelar uma gravação em andamento no Rust usa o mesmo cancelamento da transcrição.

**Não validado:** gravação real com microfone, qualidade do vetor com vozes reais e o comportamento no
Windows/WebView2. O teste de interface simula o Tauri e cobre consentimento, revisão e apagar; a captura de
áudio em si não é simulada.

## Contrato do arquivo

JSON `{"version": 1, "model": "wespeaker-resnet34-lm", "owner": {...}}`, até 16 KB, com `owner` contendo
exatamente `id` (16 caracteres), `created_at`, `consent_at` (ISO 8601) e `embedding` (256 números finitos).
Arquivo inválido, de outro modelo ou link simbólico é ignorado (nada é comparado) e pode ser apagado pela
revisão de "apagar". Trocar de modelo exige apagar e cadastrar de novo.

## Avaliação de impacto à privacidade (antes de construir)

Feita como checklist a partir da skill `privacy-impact-assessment-and-privacy-by-design` do repositório
`dclaumanndeveloper/mega-skills`, lida só para consulta (nada foi copiado para este repositório). **Não é
parecer jurídico.** A classificação do vetor de voz e a base legal precisam de revisão de quem responde pela
proteção de dados; até lá a base adotada é o consentimento expresso do próprio dono.

| Item | Situação |
| --- | --- |
| Finalidade | Responder "parece a sua voz?" quando o dono pede. Nada mais. |
| Dado tratado | Vetor médio de 256 números do próprio dono, datas de cadastro e consentimento, nome do modelo. Sem áudio. O vetor é tratado como **dado biométrico (sensível)** até o jurídico decidir o contrário. |
| Fonte | Três frases faladas pelo dono no cadastro. Vozes de terceiros no ambiente não são cadastradas, mas podem ser captadas pelo microfone; o worker futuro não pode guardar esse áudio. |
| Armazenamento | Um arquivo local (`owner-voice.json`, 0600 onde possível), **sem criptografia em repouso** e fora do backup. |
| Destinatários | Nenhum. Sem nuvem, sem provedor, sem telemetria. |
| Retenção | Até o dono apagar ou o perfil ser removido. O resultado de uma verificação não é guardado. |
| Base e consentimento | Consentimento expresso, separado por finalidade, registrado com data no arquivo. Retirar é apagar, com a mesma revisão e confirmação do cadastro. Base legal formal: **pendente de revisão jurídica**. |

Riscos e salvaguardas:

| Risco | Salvaguarda | Risco residual |
| --- | --- | --- |
| Uso para outro fim (filtrar vozes na escuta contínua, liberar ações) | Contrato: o resultado não autoriza nada e nada o consome. Mudar a finalidade exige nova avaliação e decisão própria. | Baixo, enquanto o contrato for mantido. |
| Falso aceite (gravação, voz parecida) | O resultado é só informativo e não é autenticação. | Médio: o limite 0,50 não foi calibrado. |
| Falso recuso | Nada depende do resultado, então não há comando perdido. | Baixo. |
| Vazamento do arquivo | Local, 0600, fora do backup, sem áudio. | Médio: o vetor não é criptografado e serve para comparar com outra gravação. |
| Perda do cadastro ao restaurar um backup | Aceita de propósito, para o vetor não viajar em cópias. | Baixo: basta cadastrar de novo. |
| Cadastro sem querer ou por outra pessoa | Consentimento marcado, três amostras coerentes entre si e confirmação de uso único. | Baixo. |
| Termos dos dados de treino do modelo | Licença e origem mostradas ao usuário antes do download, que só ocorre com autorização dele. | **Decidido:** o dono aceitou os termos do VoxCeleb em 28/12/2026 (ver «Decisão do dono sobre os termos do VoxCeleb»). Os termos não constam no cartão do modelo. |

Decisão: **prosseguir sob condições**, só com o código de armazenamento e comparação (este estado). Os passos
seguintes só entram se estas condições, verificáveis, forem cumpridas e testadas:

1. Nenhum áudio do cadastro ou da verificação é gravado em disco além do arquivo temporário necessário, que é
   apagado logo após o cálculo (inclusive em erro ou cancelamento), com teste.
2. O cálculo e a comparação não fazem chamada de rede (teste com rede bloqueada, como nas outras capacidades).
3. O download do modelo só acontece por botão explícito, com URL, revisão, tamanho e SHA-256 fixos, conferidos
   antes de carregar o arquivo, e só depois de o usuário ver tamanho, hash e licença e autorizar.
4. A tela mostra o texto de consentimento, o estado (cadastrado ou não) e o botão de apagar sempre visível, e
   diz que o resultado é heurístico.
5. Antes de qualquer resultado ser mostrado como "confiável", o limite é calibrado com a voz do próprio dono
   em seu microfone, ou o resultado continua sendo apresentado como estimativa.
6. Reavaliar se mudarem a finalidade, o modelo, o armazenamento (por exemplo, criptografar ou sincronizar) ou
   se houver mais de um dono.

## Ficha do modelo escolhido (WeSpeaker ResNet34-LM)

O dono escolheu a variante **LM** (fine-tuning com margem grande). Montada com a skill
`ml-model-lifecycle-and-registry` (cartão do modelo e registro de versão). Os valores ficam fixos em
`owner_voice_model.py` e no catálogo de `voice_download.py`.

| Campo | Valor |
| --- | --- |
| Repositório | `Wespeaker/wespeaker-voxceleb-resnet34-LM`, revisão `f0c48c298fd835726c27956a5d617bad7115627e` |
| Arquivo | `voxceleb_resnet34_LM.onnx`, 26.530.309 bytes |
| SHA-256 | `7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068` (conferido em um download real, ver abaixo) |
| Licença | CC-BY-4.0: exige **citar a fonte** (modelo oficial do projeto [Wespeaker](https://github.com/wenet-e2e/wespeaker), ResNet34 r-vector, treinado no VoxCeleb2 Dev, 5994 falantes) |
| Dados de treino | VoxCeleb2, cujos termos próprios não aparecem no cartão: **o dono os aceitou em 28/12/2026** |
| Entrada e saída | `feats` `[B, T, 80]` (características de filtro Mel de 80 bandas, float) e `embs` `[B, 256]` (vetor de 256 números) |
| Uso previsto | comparar a voz do dono com o cadastro, sob pedido |
| Usos não adequados | autenticar, liberar ação, filtrar quem fala |
| Avaliação publicada | VoxCeleb1-O, taxa de erro 0,797% com a variante LM (0,867% sem ela); em inglês. **Nada medido em português do Brasil.** |
| Identificador no arquivo | `wespeaker-resnet34-lm`: vetores de outro modelo, inclusive a variante sem LM, não são comparáveis e são recusados |
| Reversão | trocar de modelo exige apagar e cadastrar de novo |

### O que foi verificado no download

Em 25/12/2026, **uma vez**, no ambiente de testes na nuvem (Linux), com autorização do dono, pelo mesmo
`install()` do catálogo: tamanho e SHA-256 completos bateram com os valores acima. O arquivo carregou no
`onnxruntime` 1.29.0 e, com entradas sintéticas (ruído, 200 e 300 quadros), devolveu `[1, 256]` finito e
determinístico. Isso só mostra que o contrato de entrada e saída é o esperado. **Não** mostra que a
verificação funciona: nenhuma voz real foi usada e o cálculo das características de filtro Mel a partir do
áudio ainda não existe.

## O que vem depois (não está feito)

1. **Download do modelo, feito no catálogo:** o ativo `owner_voice_model` está em `voice_download.py`, com
   endereço, revisão, tamanho e SHA-256 fixos, e aparece no Instalador de modelos como "só baixa e confere".
   O download só começa quando o usuário confirma no painel (Windows x64, como os outros). Nada o usa ainda.
   Os termos do VoxCeleb foram aceitos pelo dono em 28/12/2026.
2. **Feito no núcleo:** calcular o vetor a partir do áudio no worker local, com testes que não dependem do
   modelo real. Falta chamá-lo (PR 4).
3. **Rota, proxy tipado no Rust e tela, feitos (PR 4a e 4b).** Cadastro de três frases, verificação
   sob pedido e apagar.
4. Opcional e em entrega à parte: ignorar outras vozes na escuta contínua. **Não** está decidido; um erro
   aí descartaria comandos legítimos do dono.

## O que não foi validado

Testes sintéticos (`test_owner_voice.py` e `test_owner_voice_embedding.py`, este com rede bloqueada e um
dublê no lugar do modelo). As características de áudio foram comparadas com a implementação de
referência `kaldi-native-fbank` (instalada só num ambiente de testes, fora do projeto) em três sinais
sintéticos de 3 a 4 s: mesmo formato e diferença máxima de 0,0003 em valores entre -7 e +3; esse teste
só roda quando o pacote existe e **não** roda na CI. O modelo real só foi carregado uma vez, no PR
anterior, com ruído sintético; este PR não o baixou de novo. Nenhum microfone, voz real, Windows ou GUI
foi usado. A qualidade da verificação em português do Brasil é desconhecida.

## Decisão do dono sobre os termos do VoxCeleb

- **Decisão:** em 28/12/2026 o dono do Jarvis 3.0 decidiu **aceitar** os termos de uso dos dados de
  treino do modelo (VoxCeleb2). Isso fecha o item que estava aberto na tabela de riscos.
- **O que este registro não afirma:** não diz que os termos foram lidos, conferidos ou interpretados por
  quem escreveu o código nem pelo dono, e não é parecer jurídico. A página oficial dos termos não foi
  aberta nesta entrega. O registro é só a decisão do dono.
- **Terceiros:** quem publicar, vender ou redistribuir o Jarvis, ou usar o modelo por conta própria,
  precisa conferir os termos do VoxCeleb e a licença CC-BY-4.0 do modelo por conta própria. O `NOTICE`
  mantém esse aviso. O aceite do dono não vale por eles.
- **Efeito no código:** nenhum. O modelo continua não vindo no repositório, o download só ocorre quando o
  usuário confirma no painel, e a verificação de voz continua só sob pedido.
