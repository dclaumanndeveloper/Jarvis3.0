# Agendador genérico (Fase 21)

O loop da API local chama este agendador. Trabalho agendado de nível 1 autorizado pelo dono (briefing matinal e criação local com texto explícito) pode executar sem confirmação a cada vez; nível 3 e efeito incerto não. Detalhes em [Core em segundo plano](BACKGROUND_CORE.md).

O módulo [scheduler.py](../packages/core/src/jarvis_core/scheduler.py) adiciona um agendador local persistente (`scheduler.json`, incluído no backup ZIP e limitado a 256 KiB, 50 tarefas, 50 propostas pendentes e 200 entradas de log) com suporte a três tipos de agenda:

- **`once`**: execução única em `run_at` (epoch UTC).
- **`interval`**: repetição periódica entre `60` e `2.592.000` segundos.
- **`cron`**: expressão de 5 campos (`min hora dia mês dia-da-semana`, com passo/intervalos/listas e fuso IANA validado por `ZoneInfo`).

## Autonomia e segurança

Toda execução vencida passa por [autonomy.py](../packages/core/src/jarvis_core/autonomy.py):

- Ações no nível 1 (`notes`, `tasks`, `agenda`, `routines`, `command_routines`, `research`) com origem `user` e autonomia ligada podem executar automaticamente quando um executor é fornecido e dentro do teto por hora.
- Ações no nível 3, pares desconhecidos, grupos de nível 2 desligados, teto atingido, autonomia parada (`■ Parar`) ou itens com origem `external` **nunca** executam automaticamente: viram propostas pendentes com motivo explícito para revisão humana.
- Tarefas pausadas (`pause_task`) são ignoradas até serem retomadas explicitamente (`resume_task`).

## Rotas HTTP locais

- `GET /v1/scheduler`: estado atual de tarefas, propostas pendentes, histórico e limites.
- `POST /v1/scheduler/tasks`: cria tarefa (`once`, `interval`, `cron`).
- `POST /v1/scheduler/pause` / `POST /v1/scheduler/resume` / `POST /v1/scheduler/delete`: controla o ciclo de vida da tarefa.
- `POST /v1/scheduler/tick`: avalia tarefas vencidas emitindo propostas revisáveis para qualquer ação que exija confirmação.

## Briefing matinal com áudio (Fase 21.2)

O módulo [morning_briefing.py](../packages/core/src/jarvis_core/morning_briefing.py) gera briefings matinais locais e opcionais sob demanda ou via tarefa `cron` registrada no `GenericScheduler`:

- Consome qualquer subconjunto disponível entre `email`, `calendar`, `health`, `weather` e `news`, sempre sem rede própria e sem falhar quando fontes estão desconectadas (`status: "unavailable"`).
- Aplica `mask_secrets` e `inspect_untrusted_text` em itens vindos de conectores externos (`untrusted_content: true`).
- Sintetiza áudio `.wav` localmente quando o executável/modelo Piper configurados estão disponíveis (`audio_status: "generated"`), mantendo fallback textual (`"tts_not_configured"`) sem Piper.
- Persiste até 30 execuções em `morning-briefings.json` (incluído no backup ZIP) e expõe `GET /v1/briefing/morning` e `POST /v1/briefing/morning/generate`.
