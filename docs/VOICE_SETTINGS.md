# Preferências persistentes de voz

Em **Sistema → Voz local · Whisper.cpp, Vosk, faster-whisper e Piper**, escolha o
motor de transcrição (`whisper_cpp`, `vosk` ou `faster_whisper`) e informe
caminhos absolutos:

- **Whisper.cpp (`whisper_cpp`, padrão):** executável `whisper-cli.exe` e modelo local, como `ggml-base.bin`.
- **Vosk offline (`vosk`):** pasta absoluta de um modelo Kaldi/Vosk local já extraído e, opcionalmente, o executável Python onde o pacote `vosk` está instalado (se vazio, usa a `.venv` do core).
- **faster-whisper offline (`faster_whisper`):** pasta absoluta de um modelo CTranslate2 local contendo `model.bin` (`local_files_only=True`; nomes de repositórios do Hugging Face são recusados para impedir downloads implícitos) e, opcionalmente, o executável Python com `faster-whisper`.

O extra `stt` inclui `faster-whisper` e CTranslate2 no setup do core. Ele não
instala nenhum modelo: selecione uma pasta de modelo CTranslate2 já disponível e
ative o motor em **Sistema → Voz**. Configurações existentes não são trocadas
automaticamente. A qualidade depende do modelo, microfone e ambiente; a biblioteca
não garante transcrição perfeita. Para a instalação, execute o setup explícito
descrito em [Desenvolvimento](DEVELOPMENT.md).
- **Piper (fala local):** executável `piper.exe` e arquivo de voz `.onnx`. Preserve os arquivos auxiliares
  exigidos pela distribuição do Piper, incluindo o `.onnx.json` ao lado da voz.

Os três motores de transcrição usam o mesmo contrato (`transcribe_voice` em
Conversa, F8 global, Reuniões e testes do painel) e são verificados antes de
executar. **Não há fallback silencioso** entre motores quando o selecionado falha
ou não está configurado. O **Edge TTS permanece fora do escopo** por enviar texto
à Microsoft.

A transcrição de **faster-whisper** e **Whisper.cpp** usa o idioma **português (`pt`)
fixo, sem detecção automática**: em microfone real, frases curtas como "minhas
tarefas" eram reconhecidas como espanhol e não casavam com os comandos. Não há campo
de idioma nesta versão; o Vosk já depende do idioma do modelo escolhido.

Os dois motores também recebem uma **dica de vocabulário fixa** (`Jarvis, minhas
tarefas, minhas notas, agenda, lembrete, reunião, memória.`), constante no código e
nunca montada com dados do usuário, para favorecer as palavras da gramática de
comandos. O faster-whisper usa ainda `beam_size=5` e `condition_on_previous_text=False`
(cada fala é independente). Não troca de modelo nem baixa nada; o efeito na precisão
**não foi medido** com microfone real, e o prompt pode ser ajustado se causar falsos textos.

Clique em **Validar arquivos** para conferir a existência dos arquivos e em
**Salvar e aplicar** para persistir a configuração. Campos vazios são permitidos
para recursos que você ainda não usa. Arquivos informados que não existem ou
caminhos relativos bloqueiam o salvamento sem substituir a configuração anterior.

Os caminhos são guardados em `voice-settings.json` no diretório de dados
(`JARVIS_DATA_DIR` quando definido, ou `.jarvis3` no perfil do usuário). As
preferências são gerais e não fazem parte do backup de um projeto. Não é
necessário declarar variáveis a cada sessão. Antes do primeiro salvamento,
`JARVIS_WHISPER_CLI`, `JARVIS_WHISPER_MODEL`, `JARVIS_PIPER_CLI` e
`JARVIS_PIPER_MODEL` continuam sendo usados como valores iniciais.

Depois de salvar, use **Testar reprodução Piper** para ouvir a frase de teste
no Windows. Para transcrição, selecione um WAV de até 25 MB e clique em
**Testar transcrição do WAV**. A transcrição fica visível apenas no painel de
teste e não é enviada à IA nem à conversa. A validação de caminhos não comprova
que o executável funciona ou que o modelo é compatível: os testes reais executam
os processos e mostram erro se falharem.

Os [perfis](PROFILES.md) compartilham estes caminhos e modelos, que pertencem ao computador.

Na Conversa, o microfone continua dependendo de ativação explícita e permissão
do sistema. O [F8 global](GLOBAL_PUSH_TO_TALK.md) é um atalho opcional, desligado
por padrão, para segurar para falar em qualquer janela. Configurar os arquivos não abre o microfone nem inicia gravação.

## Downloads sem terminal

Abra **Baixar arquivos pelo painel (Windows x64)**. Os botões oferecem
modelo Whisper base multilíngue (~148 MB), Piper
standalone 2023.11.14-2 (~22 MB) e voz pt-BR Faber medium (~63 MB).
O download Whisper.cpp 1.9.2 foi retirado: use **1.9.5 ou superior** (veja abaixo).
Após baixar, os caminhos são preenchidos no formulário; clique em **Salvar e
aplicar**. Downloads não iniciam nem executam os modelos automaticamente.

O download usa HTTPS e compara SHA-256 com um catálogo fixo no código. ZIPs
são extraídos em staging, com validação de caminhos e tamanho. Somente depois
da verificação os assets são publicados em `voice-assets` no diretório de
dados. Downloads incompletos não substituem os arquivos configurados. A UI
mostra progresso indeterminado; não há retomada parcial nesta versão.

Fontes: releases oficiais `ggml-org/whisper.cpp` e `rhasspy/piper` no GitHub;
modelos `ggerganov/whisper.cpp` e `rhasspy/piper-voices` no Hugging Face,
fixados por revisão. Hashes dos modelos binários HF vêm dos OIDs LFS;
os hashes do ZIP Piper e JSON auxiliar foram
calculados sobre os arquivos dessas URLs fixas durante a implementação.

O Piper standalone disponibilizado é da distribuição MIT antiga, arquivada.
A continuação mantida `OHF-Voice/piper1-gpl` tem distribuição diferente e não
é instalada por estes botões. Os links do painel identificam versões/fontes
e o model card Faber (dataset CC0). Não há garantia de ausência de falhas por
se tratar de um download verificado. Esta entrega não instala dependências do
sistema nem compila executáveis; mantenha os caminhos manuais para outros
modelos e plataformas.

## Silero VAD ONNX opcional

Em **Sistema → Voz → Detecção de fala · Silero VAD opcional**, baixe o modelo
Silero 6.2.3 (~2,3 MB), marque **Verificar fala com VAD antes de transcrever**
e salve. Download e ativação são ações separadas. O ambiente Python precisa do
extra `vad`: o setup atualizado instala ONNX Runtime **1.31.1** e NumPy
**2.5.4**, com transitivas travadas no `uv.lock`. Não instala `silero-vad`,
`torch`, `torchaudio` ou o pacote `onnx`. Para atualizar um checkout existente,
use `python scripts/dev.py setup --scope core` uma vez, não variáveis de ambiente.

O modelo vem do repositório oficial MIT, revisão
`5cd7945676eb32225748052e2e6a0580e4686a08`; SHA-256
`1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3`.
O digest foi calculado sobre o blob oficial (`80c5592e…`), sem executar o modelo.
Tamanho e hash são conferidos **antes** de carregar os bytes no ONNX Runtime,
em cada transcrição. Um ONNX diferente, inclusive outro Silero/Piper, é recusado.
Não há busca automática, download, sessão ONNX ou import do runtime ao iniciar
o core. Aviso de licença: [Silero VAD](SILERO_LICENSE.txt).

O adapter independente usa CPU com uma thread, frames de 32 ms, contexto de
64 amostras a 16 kHz (32 a 8 kHz), estado recorrente reiniciado por WAV e padding
apenas no último frame. Três frames consecutivos com probabilidade ≥0,5 liberam
**o WAV original inteiro** ao Whisper. Não é segmentação `get_speech_timestamps`:
não corta pausas, não identifica pessoas, não aumenta a qualidade do STT em si.
Pode rejeitar voz baixa/curta e aceitar ruído; desligue o VAD se necessário.

Aceita WAV PCM16 mono/estéreo, **8 ou 16 kHz, até 5 minutos e 25 MB** por chamada.
A conversa decodifica o áudio em 16 kHz; importações/testes devem respeitar o
formato. A opção também vale para os trechos de reuniões: silêncio vira trecho
vazio no checkpoint, sem texto inventado; formatos não suportados mostram erro,
sem descartar captura/checkpoints anteriores. Desative VAD para usar o contrato
anterior do Whisper em outros formatos. Sem VAD, o fluxo não exige seu modelo
nem suas dependências. Falha do VAD não autoriza fallback silencioso.

Uma transcrição por vez, fora da thread de interface, com subprocesso VAD de
até **30 s** e Whisper de até **120 s**, stdout limitado a 64 KiB e texto a
10.000 caracteres. Temporários são removidos ao terminar/cancelar/falhar.
**Cancelar transcrição** no teste interrompe o worker; reuniões mantêm o botão
de cancelar após o trecho atual (o trecho continua sujeito a timeout).
No silêncio, a conversa preserva o rascunho. Nada é enviado automaticamente.
Configuração antiga carrega com VAD desligado. `vad_enabled` e `vad_model`
ficam no mesmo JSON geral; modelo/preferências não entram no ZIP do projeto.
Não há wake word, identificação biométrica ou escuta contínua nesta entrega.

> Atualização: wake word e escuta contínua existem hoje (veja [WAKE_OPT_IN](WAKE_OPT_IN.md)). A
> verificação opcional da **voz do dono** é biometria de voz e é um recurso separado, ainda parcial: veja
> [OWNER_VOICE](OWNER_VOICE.md). Os rótulos de locutor abaixo seguem sem identificar ninguém.

## Rótulos locais de locutor (heurística acústica, sem biometria)

Opcionalmente, tanto em **Sistema → Voz** (**Analisar rótulos de locutor no WAV**)
quanto em **Reuniões** (caixa **Rotular locutores localmente**), o Jarvis pode
segmentar pausas e agrupar trechos acusticamente semelhantes como `Locutor 1`,
`Locutor 2`… até o máximo escolhido (2 a 6):

O processo ocorre **apenas localmente** em subprocesso (`jarvis_core.speaker_worker`),
  sobre blocos de memória/temporários imediatamente apagados ao concluir ou cancelar;
- é um **rótulo aproximado da sessão**, baseado em características espectrais,
  **nunca identificação ou autenticação biométrica de pessoas**; nenhum vetor de
  voz ou amostra de áudio é salvo após o processamento.

## Ditado local e lembretes por voz (opt-in)

- **Ditado de texto local:** disponível como painel recolhível em **Notas** e
  **Conversa** (`Ditado de texto local — transcrever e revisar antes de inserir`).
  Grava pelo microfone ao clicar ou lê WAV local (até 25 MB), transcreve com o
  motor configurado (`whisper_cpp`, `vosk` ou `faster_whisper`), converte opcionalmente
  pontuação falada em português (*vírgula*, *ponto final*, *ponto de interrogação*,
  *dois pontos*, *nova linha*, *novo parágrafo*) e mostra prévia editável antes de
  **Inserir no rascunho**. Nunca salva notas, envia mensagens nem retém áudio.
- **Lembretes por voz via Piper local:** em **Sistema → Notificações**, a opção
  **Ler novos lembretes da agenda com voz local (Piper)** começa desligada, verifica
  a disponibilidade do Piper ao ativar e passa a ler somente lembretes novos da
  agenda entregues na caixa local depois de ligada (ou após troca de projeto), sem
  ler pendências antigas nem usar Edge TTS. A caixa de entrada em **Produtividade**
  também traz o botão **Ouvir** para leitura manual sob clique.

### Segurança do Whisper.cpp

[CVE-2026-110810](https://nvd.nist.gov/vuln/detail/CVE-2026-110810) afeta versões
até 1.9.4. A [release oficial 1.9.5](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.9.5)
inclui a correção, mas **não possui assets binários** na consulta de 10/11/2026.
Por isso não oferecemos ZIP antigo como se fosse corrigido. Compile 1.9.5 ou
superior seguindo o README oficial e aponte `whisper_cli` para o novo executável.
Exemplo em checkout separado da tag corrigida, com CMake/Build Tools instalados:

```powershell
git clone --branch v1.9.5 --depth 1 https://github.com/ggml-org/whisper.cpp.git whisper-fixed
cd whisper-fixed
cmake -B build
cmake --build build --config Release
```

Configure `build/bin/Release/whisper-cli.exe` pelo painel e preserve seu modelo
Whisper. O Jarvis **não identifica a versão de executáveis locais**, não os
substitui/apaga nem declara instalações antigas corrigidas. Verifique a versão
da compilação escolhida; a atualização automática do binário permanece pendente
de publicação oficial verificável.

Auditoria pontual de dependências exatas (OSV, 10/11/2026) não equivale a garantia
de ausência de CVEs futuras. Os testes desta fase usam sessões ONNX simuladas e
WAVs sintéticos, sem baixar/executar modelo real nem abrir microfone. Desempenho,
taxa de falsos positivos/negativos, execução nativa e acurácia real permanecem
para validação no computador alvo.
