# Jarvis 3.0

## Desenvolvimento com agentes

Comece por [AGENTS.md](AGENTS.md) e pelo
[guia de desenvolvimento](docs/DEVELOPMENT.md): versões fixadas, setup,
lockfiles Python/npm/Cargo, verificação única e CI Linux/Windows.

```sh
python scripts/dev.py setup
python scripts/dev.py doctor
python scripts/dev.py check
```

O check padrão não executa testes; `--tests` é opt-in. O workflow de CI os
habilita explicitamente e publica **Agentic gate**. Proteção obrigatória de
`main` requer configuração administrativa no GitHub; não é criada só pelo YAML.

O painel **Produtividade** reúne foco persistente, caixa de entrada de pendências
e resumo local do dia. Consulte [Produtividade](docs/PRODUCTIVITY.md) para limites.
Opcionalmente, o resumo pode ser enviado a um chat seu pelo [Telegram](docs/TELEGRAM.md),
uma mensagem por confirmação, com o token do bot guardado só no cofre do sistema.
O canal de conversa pareado, opt-in, aceita comandos só da conta do dono em chat privado
e responde no mesmo chat; nível 2 e 3 pedem confirmação no aplicativo.
Uma autorização limitada (até 24 h, só nesta sessão) também pode encaminhar pendências novas
da caixa de entrada e enviar o resumo do dia uma vez, num horário escolhido; parável a qualquer momento.
Em **Conversa**, [comandos locais](docs/CONVERSATION_COMMANDS.md) consultam notas,
tarefas e agenda; escritas por texto ou voz já transcrita exigem um cartão de
confirmação individual, sem depender de IA nem executar respostas de modelos.
`desfazer` prepara, também com revisão, a reversão da última nota, tarefa, lembrete, volume ou
som criados ou alterados por comando, e das ações confirmadas nos painéis Notas, Tarefas, Agenda, Rotinas,
Memória e Reuniões ([detalhes](docs/CONVERSATION_COMMANDS.md#desfazer)).
No Windows, os mesmos comandos revisados ajustam [volume e mídia](docs/MEDIA_CONTROL.md):
volume, sessões de mídia com efeito observado e busca no YouTube pelo navegador.
Teclas de mídia e a busca são apenas entregues ao sistema, sem efeito verificado.
Também no Windows, [abrir pastas, sites e aplicativos](docs/DESKTOP_OPEN.md) de listas
fechadas, capturar a tela para a pasta Imagens e bloquear o computador seguem a
mesma revisão; aberturas e bloqueio são entregues ao sistema, não verificados.
Em **Conversa**, consultas de [diagnóstico local](docs/SYSTEM_UTILITIES.md) (CPU, memória, disco,
resumo do sistema) são somente leitura, e `criar timer 5 minutos` vira um lembrete revisado da agenda.
Em **Pesquisa**, [pesquisa web com fontes](docs/WEB_RESEARCH.md) é opt-in:
SearXNG configurável e leitura de URLs HTTPS públicas, cada envio revisado e
confirmado, resultados em RAM e cancelamento. Fontes já lidas podem ser
selecionadas para uma síntese Ollama local, com aprovação separada e validação
de rótulos/trechos citados (não de fatos). Sem navegador autenticado ou IA
executando instruções de páginas. Ler URL não exige configurar um buscador.
Em **Pesquisa → Monitorar páginas**, [monitoramento de páginas](docs/PAGE_MONITORING.md)
compara leituras confirmadas com uma referência revisada, com pausa, diff e alerta
no painel. Adotar o texto como referência exige outra confirmação e grava no
projeto/backup ZIP; nunca há substituição automática. Opcionalmente, autorize
uma sequência limitada (15–1440 minutos, até 24 leituras) com alertas na caixa
local, somente nesta sessão/projeto aberto. Reinício, erro ou horário perdido
param a sequência, sem reenvio automático.
Em **Tarefas → Agenda**, [compromissos e lembretes locais](docs/LOCAL_AGENDA.md)
têm horário/fuso, repetição semanal e comandos de texto ou voz já transcrita,
sempre com revisão e confirmação. Datas perdidas não são repetidas ao reiniciar.
Em **Tarefas → Calendários externos**, [Google Calendar e Outlook](docs/EXTERNAL_CALENDARS.md)
têm OAuth desktop com PKCE, tokens no cofre do sistema e consulta/criação/edição/
exclusão revisadas no calendário principal. Exigem aplicativos OAuth próprios;
não há sincronização automática, convites ou edição de séries. Contas reais e
cofre nativo ainda precisam de validação no computador alvo.
O painel [Visão local](docs/LOCAL_VISION.md) analisa uma imagem ou um quadro
explicitamente capturado, com prévia/confirmar e modelo visual Ollama separado.
Começa desativado; sem reconhecimento facial, monitoramento ou ações automáticas.
Em **Memória**, [manutenção do índice](docs/MEMORY_MAINTENANCE.md) permite
reindexação e rollback confirmados, sem modificar os arquivos originais.
Em **Saúde**, [treinos JSON/CSV](docs/WORKOUTS.md) podem ser revisados e importados
localmente, preservando fontes, unidades e rejeitando conflitos.
O painel [Apple Saúde](docs/APPLE_HEALTH.md) importa XML/ZIP com prévia e
cancelamento e consulta métricas por fonte, sem IA ou diagnóstico.
Em **Sistema**, [MCP local](docs/LOCAL_MCP.md) cadastra servidores, descobre
ferramentas e permite [chamadas individuais revisadas](docs/MCP_CALLS.md), com
validação isolada de argumentos e confirmação separada.
Em **Tarefas → Planos de execução MCP**, [planos revisáveis](docs/EXECUTION_PLANS.md)
organizam etapas com confirmação individual, pausa/retomada e recuperação sem
repetição automática; não certificam efeitos externos.
O [assistente de planos](docs/PLAN_ASSISTANT.md) sugere rascunhos com o Ollama
local somente a partir de objetivo e ferramentas selecionados; não salva nem
executa ações automaticamente.

Jarvis 3.0 é a reescrita desktop, local-first e orientada a capacidades do
Jarvis 2.0. O núcleo Python não depende da interface, de hardware ou de um
provedor de IA para iniciar. A interface Tauri/React conversa apenas com o
core local em loopback, por meio de um handshake temporário.

O objetivo não é declarar equivalência antes da hora: uma função do 2.0 só é
considerada migrada quando sua alternativa no 3.0 possui contrato, testes e
limites documentados. Veja o estado verificado em
[docs/CAPABILITY_PARITY.md](docs/CAPABILITY_PARITY.md).

## O que já funciona

- [reuniões locais](docs/MEETINGS.md) por projeto: importação de WAV,
  transcrição revisada, rascunho de ata com consentimento e publicação revisada
  de decisões/tarefas;

- conversa local com histórico persistente, respostas determinísticas e
  cálculos restritos;
- IA opcional com Ollama em loopback, sem ferramentas ou acesso automático a
  arquivos, rede ou automações;
- perfis de IA por projeto para Ollama/llama.cpp/OpenAI/NVIDIA NIM, com escolha
  explícita na conversa, revisão por envio e chave cloud somente no cofre;
- notas, tarefas locais, prazos, agenda por data, alertas e rotinas simples,
  sempre com proposta; pela Conversa, executadas sozinhas pela
  [autonomia por nível](docs/AUTONOMY.md), com botão Parar e desfazer;
- memória local textual de notas, tarefas e conversas: busca, seleção,
  prévia, confirmação e uso único como contexto para a IA;
- backup ZIP, prévia de restauração, cópia de segurança antes de restaurar e
  auditoria local de aprovações e recibos;
- transcrição opcional e intercambiável via `whisper.cpp`, `Vosk` ou `faster-whisper` offline, rótulos acústicos locais de locutor (`Locutor 1`, `Locutor 2`…, sem biometria), ditado local revisável e fala/lembretes opt-in via Piper (sem Edge TTS);
- workspaces por projeto: **Pessoal** é criado na primeira execução e recebe
  uma cópia segura dos dados legados; criação e seleção de projetos estão no
  cabeçalho da interface;
- interface desktop organizada em Visão geral, Conversa, Notas, Tarefas,
  Memória, Reuniões, Produtividade, Saúde e Sistema.

## Limites importantes

O [caderno de projetos](docs/PROJECTS.md) registra objetivo, descrição, decisões
e ponto de retomada. Tarefas permitem registrar um responsável local.

Tarefas também oferecem [etapas e progresso](docs/TASK_PROGRESS.md), com pausa,
cancelamento e retomada manual, preservação nos backups e auditoria.

O Jarvis 3.0 ainda **não** substitui o 2.0 por completo. Rotinas de comandos, janelas múltiplas,
atualização assinada (ainda sem chave fixada), sandbox de plugins, visão contínua e importador 2.0
existem em recortes documentados. Contas, microfone, instalador e GUI nativa reais continuam
pendentes de validação no computador do dono. Os [perfis](docs/PROFILES.md) permitem criar pastas
de dados separadas, escolher a da próxima abertura, exportá-las em ZIP e excluí-las junto com
as credenciais do cofre. Memória possui
[busca semântica opt-in](docs/SEMANTIC_MEMORY.md) e [mapa de relações](docs/MEMORY_GRAPH.md). Voz local agora inclui motores intercambiáveis (`whisper.cpp`, `Vosk`, `faster-whisper`), rótulo de locutores em reuniões (heurístico, sem biometria), ditado local, lembretes por voz e plugins aprovados por voz com confirmação por clique (Edge TTS fica de fora por privacidade). Calendários externos, MCP, planos, reuniões, saúde, modo Desenvolvedor e Olho de Deus possuem recortes documentados cuja validação com contas, modelos e hardware reais segue para o roteiro final.
O [modo Desenvolvedor](docs/DEVELOPER_MODE.md) prepara cópias Git isoladas, propõe edições revisadas com a IA local, roda o pytest, faz commits locais revisados, publica a branch no GitHub, abre PR rascunho e reconcilia o estado com o GitHub.
O [Olho de Deus](docs/EARTH_PANEL.md) consulta terremotos, ISS, voos, navios, trânsito e câmeras (Finlândia) públicos só sob revisão, sem atualização automática, e os mostra num globo.
Os [plugins](docs/PLUGINS.md) têm aprovação por hash do código-fonte e execução de comandos revisada a cada chamada, sem sandbox contra código malicioso.
Tarefas, agenda, projetos e
rotinas atuais são funcionalidades locais menores que as equivalentes do 2.0.

## Desenvolvimento

O runtime usa Python 3.14; o ambiente de desenvolvimento fixa versões no
[guia de desenvolvimento](docs/DEVELOPMENT.md). Os testes do core usam unittest,
com dependências opcionais instaladas pelo setup. Quando autorizado:

```bash
python scripts/dev.py check --tests
```

O shell desktop está em [`apps/desktop`](apps/desktop/README.md). Ele usa
Tauri + React/Vite; Node é necessário somente no fluxo de build. Consulte o
README do shell para conferir os pré-requisitos nativos e iniciar após o setup:

```powershell
cd apps\desktop
npm run tauri dev
```

## Recursos opcionais

### IA local — Ollama

Para vários modelos/destinos, veja [Provedores de IA](docs/AI_PROVIDERS.md):
**Sistema → Provedores de IA** cadastra perfis por projeto de Ollama, servidor
llama.cpp, OpenAI ou NVIDIA NIM. Na **Conversa**, selecione o destino e revise
cada envio. Cloud exige chave no cofre e confirmação; não há fallback automático.
Pesquisa, reuniões e memória continuam no fluxo local descrito abaixo.

Instale o [Ollama](https://ollama.com/), baixe um modelo e inicie o serviço:

```powershell
ollama pull qwen2.5:3b
ollama serve
```

Na interface, abra **Sistema → IA local · Ollama**. Informe o endereço local,
clique em **Testar conexão e listar modelos**, selecione o modelo instalado,
marque **Ativar IA local** e clique em **Salvar e aplicar**. A configuração é
aplicada imediatamente e carregada nas próximas inicializações.

Não é mais necessário declarar variáveis a cada sessão. Para compatibilidade,
estas variáveis ainda fornecem os valores iniciais quando não há configuração
salva:

```powershell
$env:JARVIS_LOCAL_AI_ENABLED = "true"
$env:JARVIS_OLLAMA_URL = "http://127.0.0.1:11434"
$env:JARVIS_OLLAMA_MODEL = "qwen2.5:3b"
```

Somente endpoints loopback são aceitos. Se o Ollama estiver indisponível, o
Jarvis continua operando com respostas determinísticas.

As preferências gerais ficam em `local-ai.json` no diretório de dados do
Jarvis (`.jarvis3` no perfil do usuário por padrão), fora dos projetos. Uma
configuração salva tem prioridade sobre as variáveis iniciais. O Jarvis conecta
ao serviço Ollama; sua instalação e inicialização continuam sendo externas.

### Voz e fala locais

VAD Silero ONNX opcional (sem PyTorch) filtra silêncio antes do Whisper;
o [Jarvis Wake v1 experimental](docs/WAKE_TRAINING.md) tem treinador próprio
e análise manual de WAV, sem habilitar microfone ou escuta contínua. O modelo
de wake word é **opcional e não vem no repositório** (a pasta `models/` é
ignorada pelo Git): treine um ou informe o caminho do seu `model.json`.
Opcionalmente, a [voz do dono](docs/OWNER_VOICE.md) (Sistema → Voz → "Voz do dono")
verifica sob pedido, e só com consentimento, se uma gravação parece a sua voz:
estimativa local, sem filtrar a escuta contínua, sem liberar ações e com o limite
ainda não calibrado; o modelo (WeSpeaker, CC-BY-4.0) só é baixado quando você clica.
veja [configuração, limites e atualização de segurança do Whisper](docs/VOICE_SETTINGS.md).
Configure uma vez em **Sistema → Voz local · Whisper.cpp e Piper**, valide os
arquivos e clique em **Salvar e aplicar**. Os caminhos ficam persistidos para
as próximas sessões, sem precisar declarar variáveis. O painel também permite
testar transcrição de WAV e reprodução local. Veja o
[guia de preferências de voz](docs/VOICE_SETTINGS.md). Opcionalmente, o [F8 global](docs/GLOBAL_PUSH_TO_TALK.md) segura-para-falar em qualquer janela, ligado só por sessão.

As variáveis abaixo permanecem disponíveis como valores iniciais antes do
primeiro salvamento pela interface:

Para transcrever, configure caminhos absolutos do `whisper-cli` do
whisper.cpp e de um modelo GGUF:

```powershell
$env:JARVIS_WHISPER_CLI = "C:\\caminho\\whisper-cli.exe"
$env:JARVIS_WHISPER_MODEL = "C:\\caminho\\ggml-base.bin"
```

Para fala, configure o executável Piper e a voz ONNX:

```powershell
$env:JARVIS_PIPER_CLI = "C:\\caminho\\piper.exe"
$env:JARVIS_PIPER_MODEL = "C:\\caminho\\voz.onnx"
```

O áudio e o texto selecionado são enviados apenas aos processos locais. A
transcrição é sempre revisável antes do envio; uma resposta nunca é falada
automaticamente.

## Índice da documentação

Cada guia de capacidade, contrato e limite fica em `docs/`. Um teste de contrato exige que todo
documento novo apareça nesta lista.

- [Provedores e destino da conversa](docs/AI_PROVIDERS.md)
- [Apple Saúde — importação e consultas locais](docs/APPLE_HEALTH.md)
- [Agentes revisados (Fase 7)](docs/REVIEWED_AGENTS.md)
- [Rotinas de comandos, regras por evento, histórico de execução e desfazer nos painéis (Fase 8)](docs/ROUTINES_AND_HISTORY.md)
- [Observabilidade: latência por etapa do turno, disjuntores e registro próprio (Fase 9)](docs/OBSERVABILITY.md)
- [Visão avançada: contínua com limite de tempo, gestos, janela ativa e rosto local por consentimento (Fase 10)](docs/ADVANCED_VISION.md)
- [Voz do dono: verificação local, sob pedido e por consentimento (cadastro, verificação e apagar)](docs/OWNER_VOICE.md)
- [Cognição como indicadores: índice de integração, estado operacional e reflexões por regra (Fase 11)](docs/SELF_REPORT.md#indicadores-de-cognição-como-heurística-de-uso-fase-11)
- [Janelas múltiplas e várias telas, atualização assinada e instalador de modelos (Fase 12)](docs/APP_UPDATES_AND_WINDOWS.md); sandbox de plugins em [Plugins](docs/PLUGINS.md)
- [Importar do Jarvis 2.0 (Fase 13a)](docs/LEGACY_IMPORT.md) e [senha e troca de perfil em execução (Fase 13b)](docs/PROFILES.md#senha)
- [Arquitetura e fronteiras para desenvolvimento](docs/ARCHITECTURE.md)
- [Autonomia por nível: o que o Jarvis faz sozinho, o que pede e o botão Parar](docs/AUTONOMY.md)
- [Modo agente opt-in](docs/AGENT_MODE.md)
- [Pilot: mouse e tela no Windows](docs/PILOT.md)
- [Core em segundo plano e agendador](docs/BACKGROUND_CORE.md)
- [Contrato de paridade com Jarvis 2.0](docs/CAPABILITY_PARITY.md)
- [Comandos locais na conversa](docs/CONVERSATION_COMMANDS.md)
- [Dependências e proteções do repositório](docs/DEPENDENCY_SECURITY.md)
- [Abrir, capturar a tela e bloquear por comando revisado](docs/DESKTOP_OPEN.md)
- [Modo Desenvolvedor (fases 9a–9f): cópia Git isolada, edição, testes, commit, publicação, PR rascunho e retomada](docs/DEVELOPER_MODE.md)
- [Desenvolvimento agentic-first](docs/DEVELOPMENT.md)
- [Olho de Deus (fases 11a–11d): dados públicos, só sob revisão](docs/EARTH_PANEL.md)
- [Planos de execução MCP revisáveis](docs/EXECUTION_PLANS.md)
- [Google Calendar e Outlook com revisão](docs/EXTERNAL_CALENDARS.md)
- [F8 global: segurar para falar em qualquer janela](docs/GLOBAL_PUSH_TO_TALK.md)
- [Encerramento HTTP e recusas de autenticação](docs/HTTP_TRANSPORT.md)
- [Modelos GGUF locais — importar, baixar e apagar](docs/GGUF_MODELS.md)
- [Mapa de relações da memória](docs/MEMORY_GRAPH.md)
- [Calibração do microfone — medir ruído e nível da voz](docs/MIC_CALIBRATION.md)
- [Roteiro para a paridade funcional completa](docs/PARITY_ROADMAP.md)
- [Fundações de leitura e segurança (Fase 17)](docs/SECURITY_AND_READING_FOUNDATIONS.md)
- [Memória de documentos e conhecimento (Fase 18)](docs/DOCUMENT_MEMORY.md)
- [Conectores pessoais somente leitura (Fases 19–20)](docs/CONNECTORS.md)
- [Agendador genérico (Fase 21)](docs/SCHEDULER.md)
- [Serviço sempre ativo e canais (Fase 22)](docs/ALWAYS_ON_AND_CHANNELS.md)
- [Agentes avançados revisados (Fase 23)](docs/ADVANCED_AGENTS.md)
- [Skills e ferramentas revisadas (Fase 24)](docs/SKILLS_AND_TOOLS.md)
- [Lacunas em relação ao OpenJarvis (levantamento, sem implementação)](docs/OPENJARVIS_GAP.md)
- [Tempo de tela — programas em foco por dia](docs/SCREEN_TIME.md)
- [Servidor llama.cpp local — iniciar e parar](docs/LLAMA_SERVER.md)
- [Identidade do Jarvis (fase 12c)](docs/IDENTITY.md)
- [Revisão da infraestrutura — recorte Wake opt-in](docs/INFRA_REVIEW.md)
- [Agenda local com revisão](docs/LOCAL_AGENDA.md)
- [MCP local — configuração e descoberta](docs/LOCAL_MCP.md)
- [Visão local: um quadro revisado](docs/LOCAL_VISION.md)
- [Chamadas MCP revisadas](docs/MCP_CALLS.md)
- [Volume e mídia por comando revisado](docs/MEDIA_CONTROL.md)
- [Reuniões locais](docs/MEETINGS.md)
- [Navegador passo a passo — login e formulários revisados](docs/BROWSER_FORMS.md)
- [Manutenção do índice de memória](docs/MEMORY_MAINTENANCE.md)
- [Roteiro: adicionar uma capacidade nova](docs/NEW_CAPABILITY.md)
- [Monitoramento de páginas](docs/PAGE_MONITORING.md)
- [Rascunho de plano por IA local](docs/PLAN_ASSISTANT.md)
- [Plugins (fases 10a–10c): aprovação por hash, execução revisada e conversa](docs/PLUGINS.md)
- [Produtividade local](docs/PRODUCTIVITY.md)
- [Perfis: uma pasta de dados por pessoa](docs/PROFILES.md)
- [Caderno e retomada de projetos](docs/PROJECTS.md)
- [Ocorrências de rotinas](docs/RECURRENCE.md)
- [Estabilização e regressão dos fluxos críticos](docs/REGRESSION_VALIDATION.md)
- [Estado funcional, autoconhecimento e reflexão (fase 12c)](docs/SELF_REPORT.md)
- [Busca semântica local (parcial)](docs/SEMANTIC_MEMORY.md)
- [Utilitários e diagnóstico local](docs/SYSTEM_UTILITIES.md)
- [Etapas e progresso](docs/TASK_PROGRESS.md)
- [Telegram: conexão e envio revisado](docs/TELEGRAM.md)
- [Padrões do seu histórico (Fase 12a)](docs/USAGE_INSIGHTS.md)
- [Validação em máquina real e estado do CI](docs/VALIDATION.md)
- [Tema holográfico da interface](docs/UI_THEME.md)
- [Roteiro de teste físico — microfone, voz e app nativo no Windows](docs/PHYSICAL_TEST.md)
- [Preferências persistentes de voz](docs/VOICE_SETTINGS.md)
- [Wake Word opt-in experimental](docs/WAKE_OPT_IN.md)
- [Jarvis Wake v1 — treinamento próprio experimental](docs/WAKE_TRAINING.md)
- [Pesquisa web com fontes — primeira etapa](docs/WEB_RESEARCH.md)
- [Treinos locais JSON/CSV](docs/WORKOUTS.md)

## Licença

Distribuído sob a [Apache License 2.0](LICENSE). O [NOTICE](NOTICE) mantém os
avisos de terceiros: partes da interface (orb neural, tabelas de estado e a
paleta escura) derivam do [OpenUltron](https://github.com/codeWithNitish01/OpenUltron)
(Apache-2.0, © 2026 Nitish), que por sua vez deriva do
[OpenJarvis](https://github.com/open-jarvis/OpenJarvis). O modelo de voz opcional
(WeSpeaker, CC-BY-4.0) não é distribuído aqui. Modelos, bancos locais e
credenciais ficam fora do Git (`.gitignore`).
