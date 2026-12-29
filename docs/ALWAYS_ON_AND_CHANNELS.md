# Serviço sempre ativo e canais (Fase 22)

Este documento descreve o núcleo sempre ativo e os canais revisados do Jarvis 3.0.

## Serviço sempre ativo (22.1)

O módulo [always_on_service.py](../packages/core/src/jarvis_core/always_on_service.py) gerencia o estado do serviço em segundo plano em `always-on-service.json` (máximo de 64 KiB, fora do backup ZIP por depender do host):

- Começa desligado (`enabled: false`, `state: "stopped"`).
- Ligar ou desligar exige revisão de uso único (`POST /v1/service/always-on/preview` → `POST /v1/service/always-on/confirm`), expondo prévia do comando seguro `schtasks` no Windows. No Windows o runner real grava `always-on-launch.cmd` e registra a tarefa; o painel fica em **Sistema → Core em segundo plano**.
- O estado persistido sobrevive à reinicialização (`status()` em `GET /v1/service/always-on`).
- O botão de emergência `POST /v1/service/always-on/stop` desliga imediatamente o serviço, zera canais ativos e aciona `Autonomy.stop()` para interromper execuções autônomas.

## Telegram como canal de conversa (22.2)

O módulo [telegram_channel.py](../packages/core/src/jarvis_core/telegram_channel.py) (`/v1/channels/telegram*`) atende o dono pareado em chat privado. Long polling (`telegram_poll.py`) roda no core, inclusive em segundo plano, só com a escuta ligada. Respostas voltam ao mesmo chat.

- Nenhum token de bot é gravado no arquivo local `telegram-channel.json`.
- Pareamento por código de 6 dígitos. Grupo, outra pessoa e encaminhamento são ignorados.
- Comando do dono pareado pode executar só ação de nível 1; o restante pede confirmação no aplicativo.
- Mensagens recebidas passam por `mask_secrets` e `inspect_untrusted_text` (`untrusted_content: true`).
- Bot, cofre e Telegram reais não foram validados nesta entrega.

## Webchat e webhook em loopback (22.4)

O módulo [webchat_webhook.py](../packages/core/src/jarvis_core/webchat_webhook.py) expõe interface HTML local autossuficiente e webhook autenticado, sempre restritos a IPs de loopback (`127.0.0.1` / `::1`, recusando `0.0.0.0` ou IPs externos):

- `GET /v1/webchat`: página HTML local sem CDN externo e sem embutir o token da sessão no HTML.
- `POST /v1/webchat/message`: processa mensagem local mascarando segredos.
- `POST /v1/webhook/inbound`: exige autenticação Bearer/`X-Webhook-Token`, limita o payload a `32 KiB`, sinaliza `prompt_injection` e nunca dispara efeitos automáticos (`auto_executed: false`).

## Sessões entre canais com isolamento de perfil (22.6)

O módulo [channel_sessions.py](../packages/core/src/jarvis_core/channel_sessions.py) (`/v1/channels/sessions*`) permite continuar a mesma conversa entre `desktop`, `telegram`, `webchat` e `webhook` sem vazar histórico nem contexto revisado entre perfis:

- Cada sessão nasce vinculada de forma imutável a um `profile_id` em `channel-sessions.json` (incluído no backup ZIP, até 50 sessões / 100 mensagens por sessão).
- Leituras, vínculos de thread externa (`link_channel`) e inserções de mensagem ou contexto revisado exigem correspondência exata do `profile_id` dono da sessão.
- Entradas vindas fora do `desktop` passam por `mask_secrets` e `inspect_untrusted_text` com `untrusted_content: true`.

## WhatsApp: API oficial e ponte Baileys (22.3)

O módulo [whatsapp_channel.py](../packages/core/src/jarvis_core/whatsapp_channel.py) (`/v1/channels/whatsapp*`) atende ambos os modos escolhidos pelo usuário, sem gravar tokens ou chaves Baileys em disco:

- **`official_api`**: valida URL pública exclusivamente em `https://graph.facebook.com/...` via guarda SSRF, processa webhooks do Meta Cloud API e gera envelope `messaging_product: "whatsapp"`.
- **`baileys`**: aceita ponte local restrita a IP de loopback (`127.0.0.1` / `::1`) e normaliza JIDs (`@s.whatsapp.net`, `@c.us`).
- Ambos aplicam bloqueio estrito fora do `owner_phone`, mascaramento de segredos, detecção de injection e gating pela `Autonomy`.

## Discord (22.5a)

Os canais da Fase 22.5 compartilham a base [messaging_channel.py](../packages/core/src/jarvis_core/messaging_channel.py) (bloqueio de não-donos, sem tokens em disco, mascaramento de segredos, detecção de `prompt_injection` e checagem de autonomia):

- **Discord** ([discord_channel.py](../packages/core/src/jarvis_core/discord_channel.py), `/v1/channels/discord*`): valida ID snowflake (`15–22` dígitos) e URL exclusivamente em `https://discord.com/api/...` via guarda SSRF.
- **Slack** ([slack_channel.py](../packages/core/src/jarvis_core/slack_channel.py), `/v1/channels/slack*`): valida ID Slack (`U...`/`W...`) e URL exclusivamente em `https://slack.com/api/...` via guarda SSRF.
- **Signal** ([signal_channel.py](../packages/core/src/jarvis_core/signal_channel.py), `/v1/channels/signal*`): valida telefone E.164 e restringe `bridge_url` (`signal-cli-rest-api`) exclusivamente a IP de loopback.
- **Matrix** ([matrix_channel.py](../packages/core/src/jarvis_core/matrix_channel.py), `/v1/channels/matrix*`): valida MXID (`@usuario:servidor`) e exige homeserver HTTPS público validado via guarda SSRF.
- **Microsoft Teams** ([teams_channel.py](../packages/core/src/jarvis_core/teams_channel.py), `/v1/channels/teams*`): valida ID AAD/BotFramework e restringe `service_url` a `graph.microsoft.com`, `*.botframework.com` ou `smba.trafficmanager.net`.
