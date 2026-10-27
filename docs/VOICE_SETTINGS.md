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
