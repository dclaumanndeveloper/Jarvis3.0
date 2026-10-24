# Jarvis 3.0

Jarvis 3.0 é a reescrita desktop do Jarvis 2.0 com um núcleo independente de
interface, hardware e provedores de IA. A migração é guiada por paridade de
capacidade: uma função do 2.0 só pode ser removida por uma decisão explícita e
documentada; ela nunca desaparece por acidente durante a reescrita.

## Estado inicial

Este primeiro incremento contém o núcleo de configuração e o registro de
capacidades. Ele não habilita automaticamente IA, voz, visão ou automação. A
ausência dessas integrações é apresentada como `disabled`, em vez de falhar no
boot.

Consulte [o inventário de paridade](docs/CAPABILITY_PARITY.md) antes de migrar
qualquer recurso do 2.0.

O shell desktop está em [`apps/desktop`](apps/desktop/README.md). Ele usa
Tauri + React/Vite como SPA estática; Node existe apenas no fluxo de build.

## Desenvolvimento

O runtime de produção requer Python 3.14. Os testes desta fundação usam apenas
a biblioteca padrão:

```bash
python -m unittest discover -s packages/core/tests -v
```
# Voz local opcional

Para usar a transcrição local, instale o `whisper-cli` do projeto whisper.cpp e obtenha um modelo GGUF local. Antes de iniciar o desktop, defina caminhos absolutos:

```powershell
$env:JARVIS_WHISPER_CLI = "C:\\caminho\\whisper-cli.exe"
$env:JARVIS_WHISPER_MODEL = "C:\\caminho\\ggml-base.bin"
```

O Jarvis envia o áudio WAV apenas para esse processo local. Revise a transcrição antes de enviá-la ao core.

## Fala local opcional

Configure o executável Piper e seu arquivo de voz local antes de iniciar o desktop:

```powershell
$env:JARVIS_PIPER_CLI = "C:\\caminho\\piper.exe"
$env:JARVIS_PIPER_MODEL = "C:\\caminho\\voz.onnx"
```

O botão **Ouvir** envia apenas o texto escolhido ao Piper local, reproduz o WAV temporário e o remove ao terminar.

## IA local opcional (Ollama)

A inferência de texto continua desligada por padrão. Para ativá-la, instale o
[Ollama](https://ollama.com/), baixe um modelo local e inicie o serviço:

```powershell
ollama pull qwen2.5:3b
ollama serve
```

No mesmo terminal que inicia o desktop, configure explicitamente a capability:

```powershell
$env:JARVIS_LOCAL_AI_ENABLED = "true"
$env:JARVIS_OLLAMA_URL = "http://127.0.0.1:11434"
$env:JARVIS_OLLAMA_MODEL = "qwen2.5:3b"
npm run tauri dev
```

O endpoint é aceito somente em loopback. A IA local recebe apenas o texto do
turno e gera texto: ela não recebe ferramentas, permissões de arquivo, acesso
à rede nem autorização para executar ações. Se o Ollama não estiver disponível,
o Jarvis inicia normalmente e responde pelo modo determinístico.

## Memória local

A seção **Memória local** da interface recupera contexto apenas quando você faz
uma busca. Ela mantém um índice SQLite versionado de notas, tarefas e até 100
mensagens recentes, dentro do diretório de dados do Jarvis. Os resultados não
são enviados automaticamente para o Ollama e fazem parte do backup local.
Para usá-los com a IA, selecione os itens, revise a prévia e confirme: o
contexto aprovado vale somente para a próxima pergunta e não pode ser
reutilizado.
