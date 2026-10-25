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

Criação, alteração e exclusão de notas, tarefas, rotinas e contexto seguem
proposta e confirmação. A tela de **Sistema** não ativa integrações ausentes:
os estados de capability são apenas diagnóstico. Consulte o contrato de escopo e paridade no
[`docs/CAPABILITY_PARITY.md`](../../docs/CAPABILITY_PARITY.md).

## Requisitos

- Node `24.22.1` ou superior dentro da linha 24;
- Rust `1.77` ou superior;
- runtime Python do core já iniciado no loopback.

O Node é usado somente no build. O aplicativo distribuído não inicia um
servidor Node, Next.js, React Server Components ou Server Actions.

Após instalar um Node corrigido, gere e revise o lockfile:

```powershell
$env:JARVIS_CORE_PYTHON = "$PWD\..\..\.venv\Scripts\python.exe"
$env:JARVIS_CORE_SOURCE = "$PWD\..\..\packages\core\src"
npm install --ignore-scripts
npm run tauri dev
```

Execute o comando dentro de `apps\\desktop` com a `.venv` de Python 3.14
ativada. `JARVIS_CORE_PYTHON` aponta para o executável Python da `.venv` do
repositório e `JARVIS_CORE_SOURCE` para `packages\\core\\src`.

Nunca defina as variáveis `JARVIS_CORE_*` em arquivos `VITE_*`, pois isso
embutiria segredos no bundle da interface. Em produção, o bootstrap deve usar
um sidecar Python empacotado no lugar das duas variáveis de desenvolvimento.
