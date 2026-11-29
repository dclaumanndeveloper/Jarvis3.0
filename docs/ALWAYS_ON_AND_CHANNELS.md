# Serviço sempre ativo e canais (Fase 22)

Este documento descreve o núcleo sempre ativo e os canais revisados do Jarvis 3.0.

## Serviço sempre ativo (22.1)

O módulo [always_on_service.py](../packages/core/src/jarvis_core/always_on_service.py) gerencia o estado do serviço em segundo plano em `always-on-service.json` (máximo de 64 KiB, fora do backup ZIP por depender do host):

- Começa desligado (`enabled: false`, `state: "stopped"`).
- Ligar ou desligar exige revisão de uso único (`POST /v1/service/always-on/preview` → `POST /v1/service/always-on/confirm`), expondo prévia do comando seguro `schtasks` no Windows.
- O estado persistido sobrevive à reinicialização (`status()` em `GET /v1/service/always-on`).
- O botão de emergência `POST /v1/service/always-on/stop` desliga imediatamente o serviço, zera canais ativos e aciona `Autonomy.stop()` para interromper execuções autônomas.
