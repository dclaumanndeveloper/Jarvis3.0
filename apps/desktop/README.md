# Shell desktop

A interface é uma SPA React/Vite empacotada pelo Tauri 2. Ela não recebe URL
ou token do core no JavaScript. O backend Rust inicia o core Python no
desenvolvimento, recebe URL/token por um handshake temporário e faz o proxy das
duas operações permitidas para a UI: saúde e criação de turno.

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

Nunca defina as variáveis `JARVIS_CORE_*` em arquivos `VITE_*`, pois isso
embutiria segredos no bundle da interface. Em produção, o bootstrap deve usar
um sidecar Python empacotado no lugar das duas variáveis de desenvolvimento.
