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
