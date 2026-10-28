# Preferências persistentes de voz

Em **Sistema → Voz local · Whisper.cpp e Piper**, informe caminhos absolutos:

- executável `whisper-cli.exe` e modelo local, como `ggml-base.bin`;
- executável `piper.exe` e arquivo de voz `.onnx`. Preserve os arquivos auxiliares
  exigidos pela distribuição do Piper, incluindo o `.onnx.json` ao lado da voz.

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

Na Conversa, o microfone continua dependendo de ativação explícita e permissão
do sistema. Configurar os arquivos não abre o microfone nem inicia gravação.

## Downloads sem terminal

Abra **Baixar arquivos pelo painel (Windows x64)**. Os botões oferecem
Whisper.cpp 1.9.2 CPU, modelo Whisper base multilíngue (~148 MB), Piper
standalone 2023.11.14-2 (~22 MB) e voz pt-BR Faber medium (~63 MB).
Após baixar, os caminhos são preenchidos no formulário; clique em **Salvar e
aplicar**. Downloads não iniciam nem executam os modelos automaticamente.

O download usa HTTPS e compara SHA-256 com um catálogo fixo no código. ZIPs
são extraídos em staging, com validação de caminhos e tamanho. Somente depois
da verificação os assets são publicados em `voice-assets` no diretório de
dados. Downloads incompletos não substituem os arquivos configurados. A UI
mostra progresso indeterminado; não há retomada parcial nesta versão.

Fontes: releases oficiais `ggml-org/whisper.cpp` e `rhasspy/piper` no GitHub;
modelos `ggerganov/whisper.cpp` e `rhasspy/piper-voices` no Hugging Face,
fixados por revisão. Hashes do Whisper vêm do release; hashes dos modelos
binários vêm dos OIDs LFS; os hashes do ZIP Piper e JSON auxiliar foram
calculados sobre os arquivos dessas URLs fixas durante a implementação.

O Piper standalone disponibilizado é da distribuição MIT antiga, arquivada.
A continuação mantida `OHF-Voice/piper1-gpl` tem distribuição diferente e não
é instalada por estes botões. Os links do painel identificam versões/fontes
e o model card Faber (dataset CC0). Não há garantia de ausência de falhas por
se tratar de um download verificado. Esta entrega não instala dependências do
sistema nem compila executáveis; mantenha os caminhos manuais para outros
modelos e plataformas.
