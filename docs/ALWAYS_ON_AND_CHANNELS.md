# Serviço sempre ativo e canais (Fase 22)

Este documento descreve o núcleo sempre ativo e os canais revisados do Jarvis 3.0.

## Serviço sempre ativo (22.1)

O módulo [always_on_service.py](../packages/core/src/jarvis_core/always_on_service.py) gerencia o estado do serviço em segundo plano em `always-on-service.json` (máximo de 64 KiB, fora do backup ZIP por depender do host):

- Começa desligado (`enabled: false`, `state: "stopped"`).
- Ligar ou desligar exige revisão de uso único (`POST /v1/service/always-on/preview` → `POST /v1/service/always-on/confirm`), expondo prévia do comando seguro `schtasks` no Windows.
- O estado persistido sobrevive à reinicialização (`status()` em `GET /v1/service/always-on`).
- O botão de emergência `POST /v1/service/always-on/stop` desliga imediatamente o serviço, zera canais ativos e aciona `Autonomy.stop()` para interromper execuções autônomas.

## Telegram como canal de conversa (22.2)

O módulo [telegram_channel.py](../packages/core/src/jarvis_core/telegram_channel.py) (`/v1/channels/telegram*`) responde a mensagens do chat dono configurado e ignora silenciosamente qualquer outro `chat_id` ou `sender_id` (`ignored: true`):

- Nenhum token de bot é gravado no arquivo local `telegram-channel.json`.
- Ações pedidas por mensagem passam por `Autonomy.decide` (começando com `owner_autonomy_enabled: false`, o que transforma qualquer pedido em proposta; quando habilitado pelo dono, apenas ações permitidas executam e o restante vira proposta).
- Mensagens recebidas passam por `mask_secrets` e `inspect_untrusted_text` (`untrusted_content: true`).

## Webchat e webhook em loopback (22.4)

O módulo [webchat_webhook.py](../packages/core/src/jarvis_core/webchat_webhook.py) expõe interface HTML local autossuficiente e webhook autenticado, sempre restritos a IPs de loopback (`127.0.0.1` / `::1`, recusando `0.0.0.0` ou IPs externos):

- `GET /v1/webchat`: página HTML local sem CDN externo e sem embutir o token da sessão no HTML.
- `POST /v1/webchat/message`: processa mensagem local mascarando segredos.
- `POST /v1/webhook/inbound`: exige autenticação Bearer/`X-Webhook-Token`, limita o payload a `32 KiB`, sinaliza `prompt_injection` e nunca dispara efeitos automáticos (`auto_executed: false`).
