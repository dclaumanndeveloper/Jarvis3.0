# Validação em máquina real e estado do CI

Este guia separa o que **já foi comprovado** do que só pode ser validado no **seu** computador, com os
comandos e o que relatar de volta. Vale para as linhas "não validado" do
[inventário de paridade](CAPABILITY_PARITY.md).

## O que o CI já comprovou, e quando parou de comprovar

Consulta da API do GitHub Actions em 19/11/2026:

- **Último run com todos os jobs executados**: commit `3365813` (Modo Desenvolvedor 9c, 18/11 às 01:26 UTC).
  Nele, os **6 jobs** (core, frontend e rust, em `ubuntu-24.04` e `windows-2025`) rodaram todos os passos e
  passaram, incluindo a suíte do core no Windows, o build do frontend com os testes de navegador e
  `cargo test` nos dois sistemas. Foi a única evidência real de Windows até agora.
- **Desde então, nenhum job recebeu runner.** O `Agentic gate` desse mesmo run falhou **sem `runner_id` e sem
  passos**, e todos os runs seguintes (mais de 40 commits no `main`) falham em cerca de 2 s, com
  `runner_id: 0`, para todos os jobs. Um disparo manual (`workflow_dispatch`) no `main` em 19/11 repetiu o
  resultado. Isso não é falha de código: é o GitHub não atribuindo runners à conta.
- **Causa provável**: limite de gastos ou cobrança de GitHub Actions. Não é confirmável pela API de
  leitura; os logs ficam atrás de uma URL assinada que este ambiente não alcança. Confira em
  *Settings → Billing and plans → Actions* (ou na organização dona do repositório) e, para repositório
  privado, em *spending limit* e *payment method*.
- **Para retomar**: depois de liberar a conta, rode *Actions → Development checks → Run workflow* no `main`.
  Todo o código posterior a `3365813` (inclusive Olho de Deus, Plugins, Modo Desenvolvedor 9d a 9f, identidade,
  padrões, desfazer e a refatoração de `local_api.py`) só passou nos testes locais em Linux: o CI de Windows
  ainda não o viu.

## Roteiro no seu computador

Faça na ordem; cada etapa diz o que relatar. Nenhuma altera dados reais além do que o comando descreve.

### 1. Ambiente e verificação completa (Windows e Linux)

```sh
python scripts/dev.py doctor
python scripts/dev.py setup
python scripts/dev.py check --tests        # core, frontend (com navegador) e rust
```

Relate o sistema operacional, as versões que o `doctor` imprimiu e qualquer teste que falhe (com a saída).
No Windows, falhas em testes de caminho, fim de linha ou processo são esperadas como as primeiras a aparecer.

**Atalho da Fase 14:** depois do `setup`, `python scripts/windows_validation.py` roda o `doctor` e o
`check --tests` de cada parte, mais três sondas só de leitura do Windows (nome do aplicativo em primeiro
plano, cofre do Windows disponível e Job Object no isolamento de um plugin de teste), e grava um relatório em
`.artifacts/validacao-windows-<data>.md` com o roteiro manual abaixo em forma de lista para marcar. O script
não instala nada, não lê dados pessoais e não envia nada; o relatório mostra os comandos sem os caminhos das
suas pastas. Envie esse arquivo preenchido.

### 2. Olho de Deus de ponta a ponta

```sh
python scripts/earth_smoke.py          # só mostra o plano
python scripts/earth_smoke.py --yes    # uma consulta por camada e uma imagem por fornecedor de câmera
```

Relate a saída inteira. É o único teste do worker real com DNS próprio e IP fixado, que não funciona no
ambiente de desenvolvimento em nuvem. Veja [EARTH_PANEL.md](EARTH_PANEL.md).

### 3. Aplicativo, cofre e atalho (Windows)

1. Abra o app (`npm run tauri dev`, em `apps/desktop`, ou o instalador) e confirme que o core conecta.
2. **Cofre**: cadastre um perfil de IA em nuvem de teste (chave descartável) e confirme que a chave aparece nas
   *Credenciais do Windows*, não em arquivo ([AI_PROVIDERS.md](AI_PROVIDERS.md)); remova o perfil e confirme que a
   entrada some.
3. **F8 global**: habilite em Voz, segure F8 em outra janela e confirme gravação e rascunho
   ([GLOBAL_PUSH_TO_TALK.md](GLOBAL_PUSH_TO_TALK.md)).
4. **Controle do computador**: peça pelo chat *volume 30*, *silenciar*, *abrir pasta downloads* e *bloquear a
   tela*, sempre revisando e confirmando ([MEDIA_CONTROL.md](MEDIA_CONTROL.md), [DESKTOP_OPEN.md](DESKTOP_OPEN.md)).
   **Não** teste desligar, reiniciar, hibernar ou suspender com trabalho aberto.
5. **Notificações**: ative em Visão geral e confirme o aviso de uma tarefa com prazo hoje.

### 4. Modelos locais

- **Ollama**: com um modelo de texto baixado por você, gere uma resposta pela conversa e uma proposta de edição
  no Modo Desenvolvedor ([DEVELOPER_MODE.md](DEVELOPER_MODE.md)).
- **Modelos GGUF** ([GGUF_MODELS.md](GGUF_MODELS.md)): importe um `.gguf` real de alguns GiB, cancele uma cópia no meio e confira que não sobra `.part`; relate o tempo, o SHA-256 mostrado (compare com `sha256sum`/`Get-FileHash`) e o comportamento no Windows. **Download**: baixe um GGUF pequeno e público por URL (por exemplo do Hugging Face), com e sem SHA-256 esperado, cancele um download no meio, e relate o servidor final mostrado no andamento, o tamanho e o tempo.
- **Servidor llama.cpp** ([LLAMA_SERVER.md](LLAMA_SERVER.md)): com o seu `llama-server` real e um GGUF pequeno, inicie pela tela, confirme que aparece "Pronto", cadastre o perfil e gere uma resposta; pare, feche o app com o servidor ligado e confira que o processo não sobra; relate a versão do llama.cpp, se `--alias`/`-ngl` foram aceitos e o comportamento no Windows.
- **llama.cpp (GGUF)**: suba um servidor em `127.0.0.1`, cadastre o perfil e gere uma proposta de edição. Relate a
  resposta de `GET /v1/models` e o tipo de `response_format` aceito pela sua versão: é o ponto mais provável de
  diferença entre versões.
- **Whisper, Vosk, faster-whisper, locutores, ditado e Piper**: configure ao menos um motor STT
  (`whisper.cpp`, pasta de modelo Vosk ou pasta offline CTranslate2 `faster-whisper`) e Piper em
  Sistema → Voz ([VOICE_SETTINGS.md](VOICE_SETTINGS.md)); teste WAV curto, agrupamento acústico local de
  locutores em Reuniões (verificando renomeação revisada e ausência de áudio persistido), ditado em Notas/Conversa,
  leitura opt-in de novo lembrete via Piper e proposta por voz para um plugin já aprovado confirmada apenas por clique.
- **Agentes revisados, monitor proativo e aprendizado por IA** ([REVIEWED_AGENTS.md](REVIEWED_AGENTS.md)):
  com Ollama ou perfil real e um plugin aprovado por hash, teste um rascunho de etapas em Tarefas,
  o monitor operacional de logs em Início (verificando ausência de texto pessoal) e uma sugestão de
  plugin em Sistema → Aprendizado proposto com confirmação separada antes da execução.

- **Rotinas de comandos, regras e histórico** ([ROUTINES_AND_HISTORY.md](ROUTINES_AND_HISTORY.md)): na Conversa,
  salve uma rotina, rode-a com `próximo passo` (confirme um passo e descarte outro), grave outra com
  `gravar rotina`, crie uma regra para lembretes e confira a sugestão na caixa de entrada; crie e exclua uma
  nota pelo painel e use `desfazer`; abra Visão geral → Histórico de execução e confira origem, filtros e que
  nenhum texto digitado aparece.
- **Observabilidade** ([OBSERVABILITY.md](OBSERVABILITY.md)): envie algumas mensagens e um comando com cartão,
  confirme-o e abra Visão geral → Observabilidade do Jarvis; confira as etapas e que nenhum texto aparece. Com a
  IA local ligada, pare o Ollama, mande três mensagens e confira o disjuntor aberto, a resposta avisando a pausa
  e, depois de 60 s com o Ollama de volta, o disjuntor fechado.
- **Visão avançada** ([ADVANCED_VISION.md](ADVANCED_VISION.md)): comece a visão contínua pela câmera em modo
  gestos, confira o indicador, acene e deslize, e pare por Parar agora, por minimizar o Jarvis e pelo fim do
  tempo, conferindo que a luz da câmera apaga na hora; repita com uma tela compartilhada. Capture a janela
  ativa com outro aplicativo na frente (e com o Jarvis na frente, que deve ser recusado). Cadastre seu rosto
  com consentimento, compare, peça para outra pessoa (com consentimento) comparar, e apague tudo.
- **Cognição como indicadores** ([SELF_REPORT.md](SELF_REPORT.md#indicadores-de-cognição-como-heurística-de-uso-fase-11)):
  depois de usar notas, tarefas e agenda em sequência, consulte Visão geral → Estado e autoconhecimento e
  confira o índice de integração e a conta mostrada; envie `estado operacional` e `reflexões` na Conversa e
  confira que cada frase mostra a regra e que nenhuma afirma sentimento.
- **Interface e utilitários** ([APP_UPDATES_AND_WINDOWS.md](APP_UPDATES_AND_WINDOWS.md)): com dois monitores,
  abra Tarefas e Conversa em janelas na outra tela e confirme uma proposta numa delas; gere um par Ed25519, fixe
  a chave pública, assine um manifesto de teste e instale pela revisão (e confira a recusa com um instalador
  trocado); baixe a voz Piper pelo instalador de modelos; aprove um plugin de teste que tenta ler, escrever, abrir
  rede e iniciar programas e confira que tudo é negado e que o resultado lista `job_object`.

- **Dados e perfis** ([LEGACY_IMPORT.md](LEGACY_IMPORT.md), [PROFILES.md](PROFILES.md#senha)): com o Jarvis 2.0
  fechado, importe `%APPDATA%\Jarvis2.0` num projeto de teste, confira as contagens da revisão contra o 2.0 e
  repita para ver que nada duplica; importe também um backup ZIP do 2.0; defina senha num perfil de teste,
  feche e abra o Jarvis e confirme que nada carrega antes da senha; use *Trocar agora* entre dois perfis e
  confira que as notas de um não aparecem no outro e que uma aprovação pendente some na troca.

### 5. Contas externas (use contas de teste)

- **Telegram**: crie um bot de teste, cadastre o token e envie a mensagem de teste ([TELEGRAM.md](TELEGRAM.md)).
- **Google e Outlook**: registre um app OAuth de teste, conecte e leia o calendário principal
  ([EXTERNAL_CALENDARS.md](EXTERNAL_CALENDARS.md)).
- **GitHub**: com `gh` autenticado, publique uma branch de teste e abra um PR rascunho no Modo Desenvolvedor.

### 6. O que relatar

Para cada etapa: passou, falhou ou não testou; versão do sistema; e a saída de qualquer falha. Com isso, as
linhas correspondentes do inventário podem ser promovidas de "não validado" para "validado em <sistema>", e só
então para **Migrada**, conforme o critério do próprio inventário.

## Fase 14: o que falta e só você pode fazer

O código das fases 1 a 13 está na `main`, verificado só em Linux. Para fechar a paridade faltam:

1. **CI:** liberar a cobrança do GitHub Actions e rodar *Development checks* no `main`, até o `Agentic gate`
   ficar verde em Linux e Windows.
2. **Windows real:** rodar `python scripts/windows_validation.py` e o roteiro manual acima.
3. **Chave de atualização:** gerar o par na sua máquina com `python scripts/update_keys.py generate`,
   fixar só a pública com `install` e assinar o manifesto. Sem chave em `update_keys.json`,
   toda atualização é recusada ([APP_UPDATES_AND_WINDOWS.md](APP_UPDATES_AND_WINDOWS.md)).
   Esta entrega não gerou chave privada na VM.
4. **Dados reais do 2.0:** importar uma cópia de `%APPDATA%\Jarvis2.0` num projeto de teste
   ([LEGACY_IMPORT.md](LEGACY_IMPORT.md)).
5. **Contas e hardware:** modelos locais, microfone, câmera, dois monitores e contas de teste (seções 4 e 5).
   Também falta validar de verdade: bot Telegram e pareamento, OAuth Gmail/Drive, token Notion,
   cofre do sistema, palavra **Jarvis** após as palmas e o modo leve na GUI nativa.

Só depois disso cada linha do inventário pode passar de "não validado" para "validado em <sistema>".

## Fase 15: o que validar

Cada item da [fase 15](PARITY_ROADMAP.md#fase-15-lacunas-restantes) foi testado só offline, no Linux. Confira na
interface nativa:

- **15.1 Desfazer nos painéis:** crie, cancele e reagende um compromisso de teste na Agenda; crie e exclua uma
  rotina; exclua um item em Memória; salve uma reunião de teste. Depois de cada ação, `o que posso desfazer` na
  Conversa deve listá-la como "pelo painel", e `desfazer` deve abrir um cartão que só altera algo ao confirmar.
- **15.2 Fontes externas no resumo:** com uma conta de teste, confirme uma consulta de hoje em Calendários externos,
  leia mensagens do bot em Telegram e, em até 5 minutos, clique **Incluir fontes externas** em Produtividade.
  Os eventos devem aparecer no seu fuso; com um foco em andamento, um evento dentro dele deve gerar o aviso.
- **15.3 Calendários:** reconecte uma conta Google de teste (o escopo novo `calendar.calendarlist.readonly` deve
  aparecer no consentimento) e liste os calendários. Numa série de teste, exclua uma ocorrência e confira que as
  outras continuam; leia outra série de teste e exclua-a inteira. Sincronize o principal, mude um evento pelo site
  do provedor e sincronize de novo: só a mudança deve aparecer. Faça o mesmo com o Outlook.
- **15.4 Convites:** com contas de teste suas, crie um evento convidando um segundo endereço de teste. A revisão
  deve listar o endereço e exigir a contagem; o convite deve chegar só depois de confirmar, nos dois provedores.
- **15.5 Segundo plano:** arme com intervalo de 15 min, prazo de 1 h e teto de 3 leituras. Mude um evento pelo site;
  na leitura seguinte a mudança aparece sem você consultar. Confira que para sozinho no teto, que **Parar agora**
  funciona e que reiniciar o app não volta a ler.
- **15.6 Controle do computador (Windows):** com a Calculadora aberta, `fechar aplicativo calculadora` deve fechá-la
  sem tocar outros apps da Store. `abrir no menu iniciar Spotify` (ou outro app seu) deve abrir o app certo, e
  `abrir no menu iniciar prompt de comando` deve ser recusado. `abrir site github no firefox` deve abrir no Firefox.
- **15.7 Telegram em grupo:** crie um grupo de teste com o bot, acrescente-o pelo ID e mande uma mensagem pelo nome.
  Prepare um lote de 3 mensagens e confira que cada uma pede a sua própria confirmação.
- **15.8 Áudio do sistema:** no Windows, grave 1 minuto com "Microfone e áudio do sistema" durante um vídeo ou chamada de teste; confira que o seletor pede a tela inteira com áudio, que a transcrição traz as duas vozes e que parar o compartilhamento pela barra do sistema encerra a gravação.
- **15.9 Grafo de conhecimento:** escreva uma nota com "A Ana trabalha na Acme. Minha irmã é a Beatriz.", sugira os fatos, confirme um, edite a nota e veja o outro ser recusado; confira que um backup restaurado traz o fato.
- **15.10 Navegador passo a passo:** entre numa conta de teste de um site simples sem JavaScript (por exemplo um fórum ou biblioteca), confira que a revisão mascara a senha, que a página da conta aparece depois e que encerrar a sessão pede login de novo.
- **15.11 Plugins na máquina virtual:** num Windows Pro com a Área Restrita do Windows ativada, rode um plugin de teste com "Máquina virtual descartável"; confira que a janela do Sandbox abre e fecha sozinha, que o resultado volta, que sem `network` o plugin não acessa a rede e que um plugin que grava arquivos não deixa nada no seu computador.

## Fase 16: o que validar

- **16.1 Reuniões com convidados:** com contas de teste, crie uma reunião com um segundo endereço, consulte, altere o
  horário (o convidado deve receber a atualização) e depois cancele (o convidado deve receber o cancelamento), no
  Google e no Outlook.
- **16.2 Regras com gatilhos externos:** crie `quando chegar mensagem do Telegram com "teste" sugira minhas tarefas`,
  mande "teste" ao bot, leia as mensagens em Telegram e confira a sugestão em Produtividade; faça o mesmo com
  `quando houver mudança no calendário sugira minhas notas` após mudar um evento e sincronizar de novo.
- **16.3 Desfazer envio no Telegram:** mande uma mensagem de teste ao chat e a um grupo de teste, apague cada uma por
  Enviadas nesta sessão e confira no Telegram que sumiram para todos.
- **16.4 Temporizador visível:** diga ou escreva `timer de 1 minuto`, confirme e confira a contagem no canto da tela,
  o aviso "terminou" e os três bipes; desmarque o som e repita; cancele um temporizador e veja que some sem aviso.
- **16.5 Vídeo do YouTube:** no Windows, escreva `tocar o vídeo` seguido de um link do YouTube com `&t=` ou `&list=`,
  confirme e veja que o navegador abre só aquele vídeo, sem o tempo nem a lista.
- **16.6 Criptografia do perfil:** antes, exporte o perfil de teste (Exportar…) como garantia. Num perfil **de teste**
  com senha e alguns projetos e notas, use Criptografar arquivos… com ele fechado e confira que a pasta
  `profiles\<id>` fica só com `.jarvis-vault` (e `models`, se houver). Troque para ele, confira que tudo voltou,
  crie uma nota, troque de volta e confira de novo a pasta. Feche o Jarvis com o perfil aberto e veja que ele é
  criptografado ao sair. Encerre o Jarvis pelo Gerenciador de Tarefas com o perfil aberto e confira o aviso "aberto sem
  criptografia" e a abertura seguinte. Troque a senha e abra com a nova. Por fim, Desativar criptografia… e confira
  que a pasta voltou igual. Só depois considere usar no Principal.

## Fase 17: o que validar

- **17.1 Leitor passivo de PDF:** abra **Memória → Leitor passivo de PDF** no Windows e teste um `.pdf` real não protegido (verificando texto e contagem de páginas), um `.pdf` protegido por senha (deve recusar) e um arquivo corrompido (deve recusar sem travar).
- **17.2 Scanner de segredos e PII:** na prévia de envio para provedor cloud (**Sistema → Provedores de IA**), informe um CPF ou chave fictícia no texto de revisão e confirme que o texto enviado e a prévia mascaram o valor antes do envio sem expor o valor bruto nos detalhes.
- **17.3 Detector de injeção de prompt:** leia em **Memória → Leitor passivo de PDF** um PDF com trecho de teste de injeção e confirme o banner `role="alert"` indicando dado não confiável; confirme também um texto técnico comum sem falsos alarmes.
- **17.4 Guarda SSRF centralizada:** tente informar endereços internos (`http://127.0.0.1`, `https://169.254.169.254`, `https://0x7f000001`) em **Pesquisa na Web**, **Modelos GGUF** ou **Navegador** e confirme que são bloqueados antes da conexão.
- **17.5 Limite de taxa por capacidade:** em **Sistema → Autonomia → Limites por capacidade**, ajuste temporariamente para `1/min` e dispare duas ações seguidas; confirme o bloqueio da segunda com recibo de falha e retorno ao normal após salvar um teto maior.
- **17.6 Feedback explícito por resposta:** na **Conversa**, envie uma mensagem ao Jarvis, clique em `👍 Útil` e depois em `👎 Não útil` (preenchendo um motivo opcional curto e salvando); faça backup local ZIP, restaure ou reinicie e confira que a avaliação permanece salva sem aparecer nas próximas mensagens enviadas ao modelo.

## Fase 18: o que validar

- **18.1 Memória de documentos (ingestão de pastas):** abra **Memória → Memória de documentos**, informe uma pasta local real com Markdown/código/PDF/DOCX, revise a prévia (conferindo que `.env`/binários foram pulados) e confirme; altere um arquivo, use **Reindexar por hash** e depois teste **Remover** confirmando que os arquivos no disco permanecem intactos.
- **18.2 Busca híbrida BM25 + embeddings locais:** com Ollama ou `llama.cpp` local de embeddings ativo, consulte `/v1/documents/search` com `use_dense: true` comparando pesos RRF e confirme a recusa ao informar um perfil cloud.
- **18.3 Pesquisa profunda com citações verificáveis:** dispare `/v1/deep_research/preview` → `/proposals` → `/confirm` com `max_hops` entre 1 e 3 sobre pastas indexadas e fontes web já lidas; confira trechos `"cited"` com citação literal vs `"opinion"` sem lastro e a detecção prévia de segredos/injection.
- **18.4 Sugestão revisada de contexto com teto de tokens:** consulte `POST /v1/memory/suggestions`, confirme um `document_chunk_id` em `/v1/context-proposals` e verifique que `/v1/turns` só consome o contexto quando `context_id` é informado explicitamente.
- **18.5 Extração revisada de fatos:** envie mensagens do usuário na **Conversa**, liste candidatos em `POST /v1/facts/candidates`, aceite um fato e rejeite outro; confirme que segredos são pulados e o fato rejeitado não volta a ser proposto.
- **18.6 Perfil do usuário:** em **Sistema → Perfil do usuário**, preencha nome, função e estilo, tente incluir uma chave fictícia (deve recusar), prepare/confirme sem segredos, confira `combined_preface` e a inclusão de `user-profile.json` no backup ZIP.
- **18.7 SQL somente leitura e varredura local:** execute um `SELECT` limitado em `POST /v1/knowledge/sql`, tente `DELETE`/`PRAGMA`/múltiplas instruções (devem ser bloqueados) e consulte `POST /v1/knowledge/scan` confirmando a recusa de perfis cloud.
- **18.8 Resumo de sessão longa:** na **Conversa**, após vários turnos longos, abra **Resumo de sessão longa — preserva histórico** e clique em **Gerar resumo da sessão**; confirme que segredos ficam mascarados e o histórico completo da sessão continua intacto no banco.

## Fase 19: o que validar

- **19.1 Motor incremental de conectores:** cadastre um conector revisado via `/v1/connectors/preview`, sincronize múltiplas páginas simulando queda na segunda página e confira retomada sem duplicatas, mascaramento, inclusão no backup ZIP e limpeza total ao remover o conector.
- **19.2 Gmail / IMAP:** valide em conta de teste apenas com `gmail.readonly` ou IMAPS (porta 993), confirme recusa de hosts internos/porta 143 e confira resumo + alerta de injection em `POST /v1/connectors/gmail/summary`.
- **19.3 Outlook Mail:** valide em conta Microsoft 365 apenas com `Mail.Read`, confirme recusa de `Mail.Send`/URLs fora de `graph.microsoft.com/v1.0/` e confira resumo + delta cursor em `POST /v1/connectors/outlook/summary`.
- **19.4 Google Drive:** autorize apenas pastas/arquivos específicos em `drive.readonly`, verifique que itens fora da allowlist, nomes secretos (`.env`) e arquivos `> 20 MiB` são pulados e confira `POST /v1/connectors/gdrive/files`.
- **19.5 Google Contatos/Tasks e painel Desktop:** abra **Memória → Conectores pessoais**, cadastre um conector sob revisão, busque itens sincronizados via FTS5 e confirme que tarefas externas do Google Tasks aparecem separadas das tarefas locais.

## Fase 20: o que validar

- **20.1 Obsidian local:** informe um cofre Markdown real em `POST /v1/connectors/obsidian/sync` e confirme que `.obsidian/` e arquivos secretos foram pulados, `[[wikilinks]]` indexados e uma nova chamada deduplica arquivos inalterados.
- **20.2 Notion:** autorize apenas IDs específicos em `allowed_page_ids`/`allowed_database_ids`, confirme recusa a URLs fora de `api.notion.com/v1/` e confira `POST /v1/connectors/notion/pages`.
- **20.3 Apple Notes (exportação local):** importe uma pasta ou `.zip` exportado em `POST /v1/connectors/apple-notes/import`, verificando remoção de `<script>`/HTML e bloqueio de arquivos `.env` ou traversal `..`.
- **20.4 Granola, Dropbox e notificações GitHub:** verifique recusa sem `allowed_prefixes` no Dropbox e sem escopo `notifications` no GitHub, e confira `POST /v1/connectors/work/items`.
- **20.5 Clima, RSS e Hacker News:** sincronize feeds configurados e consulte `GET /v1/connectors/feeds/digest`, confirmando bloqueio de XML DTD/IPs privados e alertas de `prompt_injection`.
- **20.6 Spotify e Apple Music:** valide recusa a escopos de modificação (`user-modify-playback-state`) e confira histórico e "tocando agora" em `POST /v1/connectors/music/snapshot`.
- **20.7 Oura, Strava e catálogo Desktop:** valide recusa de `activity:write`, confira métricas lado a lado em `GET /v1/connectors/health/overview` e confira os novos tipos em **Memória → Conectores pessoais**.

## Fase 21: o que validar

- **21.1 Agendador genérico:** cadastre tarefas `once`, `interval` e `cron` em `/v1/scheduler/tasks`, teste pausa/retomada em `/pause` e `/resume`, dispare `/v1/scheduler/tick` e confirme que ações fora do nível de autonomia (nível 3, grupo nível 2 desligado, origem `external` ou autonomia parada) geram propostas em vez de execução direta; valide também a presença de `scheduler.json` no backup ZIP.
- **21.2 Briefing matinal com áudio:** dispare `POST /v1/briefing/morning/generate` sem conectores e com um subconjunto (ex.: clima + notícias ou e-mail + saúde), confira histórico em `GET /v1/briefing/morning`, valide a geração de áudio `.wav` com Piper local configurado (`JARVIS_PIPER_CLI`/`JARVIS_PIPER_MODEL`) e fallback sem Piper.
- **21.3 Perfis prontos de agentes:** consulte os 5 perfis em `GET /v1/agents/templates`, gere um plano em `POST /v1/agents/templates/plan` (testando contexto com segredo fictício e trecho de injection) e valide em `ReviewedAgents` que nem a sessão nem cada etapa executam antes da confirmação individual.

## Fase 22: o que validar

- **22.1 Serviço sempre ativo:** ative por revisão em `/v1/service/always-on/preview` → `/confirm`, confira que o estado `running` persiste ao reiniciar o core e confirme que `/v1/service/always-on/stop` interrompe serviço, canais e autonomia imediatamente.
- **22.2 Telegram como canal:** cadastre o `owner_chat_id` em `/v1/channels/telegram/configure`, envie mensagens de um remetente não dono e de dono em `/v1/channels/telegram/inbound` confirmando que estranhos são ignorados (`ignored: true`) e ações fora da autonomia viram propostas.
- **22.4 Webchat e webhook:** abra `GET /v1/webchat` no loopback informando o token da sessão, envie mensagens em `/v1/webchat/message`, teste `POST /v1/webhook/inbound` sem token (deve retornar `401`) e confirme recusa de hosts não loopback como `0.0.0.0`.
- **22.6 Sessões entre canais:** crie uma sessão em `/v1/channels/sessions` no `profile_a`, adicione mensagens de `desktop`, `telegram` e `webchat`, confirme que `profile_b` não lista nem acessa a sessão e valide a inclusão de `channel-sessions.json` no backup ZIP.
- **22.3 WhatsApp (API oficial e Baileys):** configure os modos `official_api` (`phone_number_id` + `graph.facebook.com`) e `baileys` (`127.0.0.1:3001`) em `/v1/channels/whatsapp/configure`, teste webhooks em `/v1/channels/whatsapp/inbound` para dono e não-dono e confira recusa de pontes não loopback.
- **22.5a Discord:** configure `owner_user_id` (snowflake) em `/v1/channels/discord/configure`, teste mensagens de dono e não-dono em `/v1/channels/discord/inbound` e confirme recusa de URLs fora de `https://discord.com/api/`.
- **22.5b Slack:** configure `owner_user_id` (`U...`/`W...`) em `/v1/channels/slack/configure`, valide eventos em `/v1/channels/slack/inbound` para dono e não-dono e recusa de URLs fora de `https://slack.com/api/`.
- **22.5c Signal:** configure `owner_phone` (E.164) e `bridge_url` em loopback em `/v1/channels/signal/configure`, valide `envelope` em `/v1/channels/signal/inbound` e recusa de pontes não loopback.
- **22.5d Matrix:** configure `owner_mxid` (`@usuario:servidor`) e `homeserver_url` HTTPS público em `/v1/channels/matrix/configure`, valide eventos em `/v1/channels/matrix/inbound` e bloqueio SSRF.
- **22.5e Microsoft Teams:** configure `owner_user_id` e `service_url` Bot Framework/Graph em `/v1/channels/teams/configure`, valide eventos em `/v1/channels/teams/inbound` para dono e não-dono e bloqueio SSRF.

## Fase 23: o que validar

- **23.1 Orquestrador de ferramentas:** proponha uma chamada em `/v1/agents/orchestrator/propose`, confira mascaramento de segredos e recusa de ferramentas fora do catálogo, confirme em `/confirm` e valide `tool-orchestrator.json` no backup ZIP.
- **23.2 ReAct e CodeAct:** teste o laço `/v1/agents/react/step` (proposta + confirmação por iteração) e `/v1/agents/codeact/preview` → `/confirm` verificando recusa sem Windows Sandbox habilitado.
- **23.3 Operadores e TOML:** liste os 4 operadores em `GET /v1/agents/operators`, teste `/v1/agents/operators/run` confirmando `requires_confirmation: true` e recusa de `proposal_only = false` em `/v1/agents/operators/parse-toml`.
- **23.4 Workflows DAG:** envie um grafo com ciclo em `/v1/workflows/dag/preview` (deve recusar), envie um DAG válido e execute `/v1/workflows/dag/confirm` conferindo histórico e inclusão no backup ZIP.
- **23.5 Híbrido local + nuvem:** prepare envio em `/v1/agents/hybrid/preview` com PII/chave fictícia conferindo mascaramento no `sent_text`, alerta sensível e confirmação em `/confirm`.
- **23.6 Delegação de código:** teste `/v1/agents/code-bridge/preview` apontando para o repositório principal (deve recusar) e para uma cópia `.git` isolada.
- **23.7 Protocolo A2A:** consulte `GET /.well-known/agent.json` e `POST /v1/a2a/tasks` sem token (`401`) e com Bearer em loopback confirmando `loopback_only: true` e `status: "input-required"`.

## Fase 24: o que validar

- **24.1–24.4 Catálogo, importação, assinatura Ed25519 e benchmark:** registre um `SKILL.md` em `/v1/skills/catalog/register`, prepare/confirme importação em `/v1/skills/import/prepare` → `/confirm` (conferindo bloqueio SSRF e revisão do código inteiro), valide assinatura em `/v1/skills/manifest/verify`, registre benchmark em `/v1/skills/benchmarks` e confira `skills-catalog.json` no backup ZIP.
- **24.5 HTTP e SQL:** valide bloqueio SSRF em `/v1/tools/http/request`, fluxo prévia/confirmação em `/v1/tools/http/prepare` → `/confirm` e recusa de escrita em `/v1/tools/sql/query` (SQLite/PostgreSQL).
- **24.6 Git, arquivos e patches:** confirme bloqueio de travessia (`../`, `.git/`) em `/v1/tools/workspace/inspect` e trava otimista em `/v1/tools/workspace/patch/prepare` → `/confirm`.
- **24.7–24.9 Código, imagem e voz:** confirme recusa de código sem Windows Sandbox ativo em `/v1/tools/code/*`, validação loopback/SSRF em `/v1/tools/image/*` e bloqueio antes de opt-in em `/v1/tools/voice/*`.
- **24.10–24.11 Clima/câmbio e navegador a11y:** valide `GET /v1/tools/weather`, `GET /v1/tools/fx` e fluxo `/v1/browser/a11y/snapshot` → `/action/prepare` → `/action/confirm` confirmando recusa de campos sensíveis (`cc-number`, senha, CPF).

## Fase 25: o que validar

- **25.1 vLLM local:** inicie manualmente um servidor vLLM de teste em `127.0.0.1:8000` com um modelo já disponível. Em **Sistema → Provedores de IA**, cadastre um perfil `vLLM`, confira na prévia o destino `/v1/chat/completions` e que não há campo de chave, execute o teste somente após confirmar e valide uma resposta de texto. Tente um endereço fora do loopback (deve recusar). O Jarvis não instala, baixa nem inicia o vLLM.
- **25.2a SGLang local:** igual ao 25.1, com um servidor SGLang de teste iniciado manualmente em `127.0.0.1:30000`; cadastre um perfil `SGLang`, confira a prévia (`/v1/chat/completions`, sem campo de chave) e recuse um host fora do loopback.
- **25.2b LM Studio local:** igual ao 25.1, com o servidor local do LM Studio ligado manualmente por você em `127.0.0.1:1234` e um modelo já carregado; cadastre um perfil `LM Studio`, confira a prévia (`/v1/chat/completions`, sem campo de chave) e recuse um host fora do loopback. O Jarvis não instala o LM Studio nem carrega modelos.

## Autonomia por nível: o que validar

Use um perfil **de teste**. Veja [Autonomia por nível](AUTONOMY.md).

- **Nível 1 sozinho:** na Conversa, escreva `anote teste de autonomia`, `crie uma tarefa revisar autonomia` e
  `timer de 1 minuto`. Nenhum cartão deve aparecer: a resposta diz "Fazendo sozinho" e o resultado vem logo abaixo.
  Confira a nota, a tarefa e a contagem do timer. Escreva `desfazer` e veja a última ação voltar, também sem cartão.
- **Ainda com cartão:** `exclua a nota <id>`, `desligar o computador` e `esvaziar a lixeira` devem mostrar o cartão.
- **Nível 2 desligado e ligado:** `abrir aplicativo calculadora` mostra o cartão. Em Sistema →
  Autonomia, marque "Sozinho" em controle do computador, confirme e repita: deve abrir sem cartão. Desmarque.
- **Telegram e calendários (nível 2):** com o grupo desligado, enviar texto no painel do Telegram e criar um evento
  de teste no Google ou Outlook pedem o botão Confirmar. Ligue **Telegram** e **Calendários externos** em Sistema →
  Autonomia e repita: "Preparar" já envia a mensagem e cria o evento, com "Feito sozinho" no aviso. Teste também um
  convite a um segundo endereço de teste. Excluir o evento e enviar arquivo ainda pedem Confirmar. Desligue os
  dois grupos ao terminar.
- **Parar:** clique em **■ Parar autonomia** no topo; `anote depois do parar` deve mostrar o cartão. Feche e abra
  o Jarvis: continua parada. Religue em Sistema → Autonomia.
- **Teto por hora:** em Tetos por hora, ponha 1 para notas, tarefas e agenda, crie duas notas seguidas e veja a
  segunda pedir cartão. Volte o teto para 60.
- **Texto de fora:** em Produtividade → Telegram, leia mensagens, use "Copiar para a conversa" numa mensagem como
  `anote veio do telegram` e envie: deve mostrar o cartão mesmo com a autonomia ligada.
- **Registro:** em Sistema → Autonomia, abra o registro e confira o que foi feito sozinho; em Visão geral →
  Histórico de execução e desfazer, filtre a origem por "Sozinho (autonomia)".
- **Backup:** faça um backup, restaure e veja que a autonomia não religou se estava parada.

## Limites desta validação

Nada aqui substitui o CI: depois que o runner voltar, o `Agentic gate` precisa ficar verde em Linux e Windows
para cada PR, como exige o [contrato de agentes](../AGENTS.md).
