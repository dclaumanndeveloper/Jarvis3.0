# Shell desktop

A interface é uma SPA React/Vite empacotada pelo Tauri 2. Ela não recebe URL
ou token do core no JavaScript. O backend Rust inicia o core Python no
desenvolvimento, recebe URL/token por um handshake temporário e faz o proxy das
operações locais permitidas para a UI. O JavaScript não recebe o token nem uma
URL configurável do core.

## Usar a interface

A interface organiza recursos locais em seis áreas:

- **Visão geral**: resumo de produtividade, alertas e busca rápida;
- **Conversa**: histórico, envio de turno, voz push-to-talk e contexto de
  memória já confirmado;
- **Notas**: criação, leitura e exclusão confirmada;
- **Tarefas**: agenda por data, tarefas, prazos e rotinas locais;
- **Memória**: recuperação, prévia, confirmação de uso único e gestão do
  índice;
- **Sistema**: backup/restauração, notificações, capabilities e auditoria.
- **Sistema → IA local · Ollama**: ativação, endereço loopback, teste de conexão,
  listagem/seleção de modelo e salvamento persistente. Salvar e aplicar atualiza
  o core sem reiniciar; as preferências são gerais e sobrevivem à troca de projeto.
- **Sistema → Voz local · Whisper.cpp e Piper**: caminhos persistentes dos
  executáveis/modelos, validação de arquivos, transcrição de WAV e teste de
  reprodução. Veja [preferências de voz](../../docs/VOICE_SETTINGS.md).

Criação, alteração e exclusão de notas, tarefas, rotinas e contexto seguem
proposta e confirmação. A tela de **Sistema** não ativa integrações ausentes:
os estados de capability são apenas diagnóstico. Consulte o contrato de escopo e paridade no
[`docs/CAPABILITY_PARITY.md`](../../docs/CAPABILITY_PARITY.md).

## Requisitos

- Node `24.22.1` ou superior dentro da linha 24;
- Rust `1.77` ou superior;
- Python 3.14 com `.venv` criada na raiz do repositório.

O Node é usado somente no build. O aplicativo distribuído não inicia um
servidor Node, Next.js, React Server Components ou Server Actions.

Após instalar um Node corrigido, gere e revise o lockfile:

```powershell
npm install --ignore-scripts
npm run tauri dev
```

Execute o comando dentro de `apps/desktop`. O desktop localiza a raiz pelos
diretórios ancestrais, usa `.venv/Scripts/python.exe` no Windows ou
`.venv/bin/python` no Linux/macOS e configura o código do core automaticamente.
Não é necessário ativar a venv no terminal nem declarar variáveis a cada sessão.
O core tem até 60 segundos para publicar o handshake, incluindo a verificação
opcional do Ollama. Erros Python aparecem no terminal; falhas de inicialização
também são apresentadas na interface.

`JARVIS_CORE_PYTHON` e `JARVIS_CORE_SOURCE` continuam disponíveis como overrides
opcionais com caminhos absolutos. A inicialização automática tem prioridade
sobre `JARVIS_CORE_URL`/`JARVIS_CORE_TOKEN` de uma conexão manual anterior.
Essa descoberta é para desenvolvimento em checkout; distribuição ainda requer
um sidecar Python empacotado.

Nunca defina as variáveis `JARVIS_CORE_*` em arquivos `VITE_*`, pois isso
embutiria segredos no bundle da interface. Em produção, o bootstrap deve usar
um sidecar Python empacotado no lugar das duas variáveis de desenvolvimento.
