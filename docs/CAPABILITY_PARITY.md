# Contrato de paridade com Jarvis 2.0

Este é o inventário de migração validado contra o código e a documentação do
Jarvis 2.0. Uma capacidade não é considerada removida por ainda não existir no
3.0; ela fica marcada como **não migrada** até haver uma decisão de produto
explícita.

## Legenda

- **Migrada**: existe alternativa no 3.0 com contrato e testes relevantes.
- **Parcial**: existe um recorte deliberadamente menor; os limites abaixo são
  parte do contrato e não devem ser apresentados como equivalência.
- **Não migrada**: não há executor, interface ou integração correspondente no
  3.0.

| Capacidade do Jarvis 2.0 | Estado no Jarvis 3.0 | Limite ou regra de migração |
| --- | --- | --- |
| Conversa, histórico e turnos | **Parcial** | Há histórico SQLite, respostas determinísticas, cálculos restritos e Ollama opcional. [Perfis de IA](AI_PROVIDERS.md) permitem seleção explícita do destino, modelo e padrão por projeto; cada geração no novo caminho tem prévia/confirmar, sem fallback, histórico ou memória automáticos. [Comandos nativos](CONVERSATION_COMMANDS.md) de notas/tarefas/agenda continuam no modo local atual. Não há escolha de ferramentas/modelos por IA, aprendizado ou composição de provedores do 2.0. |
| Aprovação, recibos e auditoria | **Migrada para ações locais** | Proposta → aprovação de uso único → executor → recibo/auditoria. Uma capability indisponível não executa. Isto ainda não cobre os adaptadores externos do 2.0. |
| Notas locais | **Migrada** | Criar, listar, abrir, buscar e excluir exigem fluxo local e confirmação para escrita/exclusão. |
| Tarefas locais | **Parcial** | CRUD, prazo/filtros/agenda, responsável, etapas, pausa/cancelamento/retomada, tarefas de reuniões e planos MCP lineares com confirmação/revisão por etapa. IA local pode sugerir rascunho somente com objetivo/catálogo selecionados. Sem verificação automática de efeitos ou execução autônoma. |
| Rotinas | **Parcial** | Recorrência semanal/mensal persistente, geração autorizada de tarefas, prevenção de duplicatas, desativação, retomada e recuperação revisada de ocorrências perdidas. Sem sequências de comandos ou gatilhos externos. |
| Agenda e lembretes | **Parcial** | Datas/alertas de tarefas e rotinas existentes; [agenda local](LOCAL_AGENDA.md) com horário/fuso IANA, repetição semanal, comandos determinísticos de texto ou voz já transcrita e lembretes autorizados na caixa local. Recuperação sem repetição de datas perdidas/entregas incertas. Sem escuta contínua nem sincronização com os calendários externos da linha seguinte. |
| Calendários Google/Outlook | **Parcial; adaptadores e regressões offline** | [OAuth desktop PKCE](EXTERNAL_CALENDARS.md), conexão separada por provedor/projeto, cofre nativo, consulta confirmada do calendário principal e CRUD revisado de eventos simples próprios sem convidados/séries. Renovação somente dentro de envio aprovado, ETag/releitura e recibo incerto sem retry. Registro de operações no ZIP, tokens fora dele; sem desbloqueio/rede ao iniciar. Registro OAuth, contas reais, cofre e GUI nativa não validados; sem calendários compartilhados/secundários, sincronização, RSVP ou edição de séries. |
| IA local e cloud | **Parcial; adaptadores e testes sintéticos** | [Perfis por projeto](AI_PROVIDERS.md) para Ollama, servidor llama.cpp em loopback, OpenAI e NVIDIA NIM hospedada; escolha explícita na conversa, padrão sem autorização implícita, teste por frase fixa revisada, chaves só no cofre, worker limitado e recibo incerto sem retry/fallback. Nenhum envio cloud/cofre ao iniciar. Sem instalação de GGUF, autenticação local, roteamento por IA ou uso desses perfis em pesquisa/reuniões/visão/embeddings; cloud/cofre/modelos reais e GUI nativa ainda não validados. |
| Memória | **Parcial; regressões adicionadas** | Índice textual, contexto revisado de uso único, exclusões/retenção, reindexação/rollback com congelamento. [Embeddings locais opt-in](SEMANTIC_MEMORY.md), seleção e consulta confirmadas, digest e hashes; sem grafo ou inclusão automática. Regressões com modelo falso e API; modelo real e GUI permanecem pendentes. |
| Transcrição e voz | **Parcial** | Push-to-talk via whisper.cpp, revisão antes de enviar e Piper sob escolha. [Silero VAD ONNX](VOICE_SETTINGS.md) opcional. [Jarvis Wake v1](WAKE_TRAINING.md): DSP/MLP próprios, treinamento explícito CPU/export ONNX, teste WAV e pesos experimentais no checkout privado autorizado; áudios fora do Git. [Wake opt-in experimental](WAKE_OPT_IN.md): até um minuto de escuta por ativação, candidato abre captura de cinco segundos para rascunho revisável, parada/cancelamento e sem rearmar/envio/ações. Qualidade insuficiente, sem aprovação acústica independente ou validação de hardware; não é paridade de escuta contínua do 2.0. Sem Vosk, faster-whisper, Edge TTS ou reconhecimento de locutor. Whisper ≥1.9.5 ainda requer configuração manual; download 1.9.2 retirado por CVE. |
| Projetos | **Parcial** | Criar, selecionar e trocar projetos pela UI/API, workspaces isolados, caderno com objetivo/decisões/retomada e contexto revisado para IA. Sem modo Desenvolvedor completo. |
| Perfis multiusuário | **Não migrada** | Não há perfis, cofre separado ou troca de identidade no 3.0. |
| Backup e restauração | **Migrada para dados atuais** | ZIP com manifesto, prévia e cópia antes de restaurar. Runtime, memória, notas, tarefas, rotinas, caderno, reuniões e produtividade do projeto; não migra todos os formatos do 2.0. Roundtrip de planos/produtividade/saúde/vetores e controles de backup cobertos por regressão. |
| Interface desktop/HUD | **Parcial** | Tauri/React com Visão geral, Conversa, Notas, Tarefas, Memória, Reuniões, Produtividade, Saúde, Visão, Pesquisa e Sistema. Sem HUD Pulse/PyQt, janelas múltiplas ou painel de várias telas. |
| MCP local | **Parcial; regressões de schema e planos** | Configuração opt-in, descoberta, chamadas confirmadas, validação isolada/vínculos, cancelamento/recibos e planos revisados. IA local pode propor rascunhos a partir de seleção explícita de ferramentas. Sem execução autônoma ou verificação automática de efeitos externos. |
| Plugins | **Não migrada** | Não há aprovação por hash, subprocesso, RPC ou fronteira de permissões. |
| Navegador, pesquisa e monitoramento de páginas | **Parcial** | [Pesquisa web](WEB_RESEARCH.md), fontes em RAM e síntese Ollama revisada com citações/trechos validados (não fatos). [Monitoramento](PAGE_MONITORING.md): até dez URLs, diff, pausa e referência persistente somente após adoção revisada; programação opt-in finita (15–1440 min, até 24 leituras), reserva persistida antes de rede e alertas deduplicados na caixa local. Só sessão/projeto aberto; erro, atraso e reinício param sem retry. Sem serviço com app fechado, navegador autenticado, formulários ou vigilância irrestrita; sites/modelo real e GUI nativa ainda não validados. |
| Modo Desenvolvedor | **Não migrada** | Não há worktrees, propostas de commit/PR, sessões retomáveis ou publicação revisada dentro do aplicativo. |
| Reuniões e atas | **Parcial** | WAV longo em lotes, captura explícita pelo microfone com checkpoints, ata, sugestões estruturadas, publicação revisada e acompanhamento de tarefas vinculadas. Sem locutores ou áudio de outros aplicativos. |
| Visão, câmera, gestos e identificação facial | **Parcial** | [Visão local](LOCAL_VISION.md) opt-in: imagem selecionada ou quadro único de câmera/tela, quando o WebView permite; PNG/pergunta/destino/modelo revisados e confirmados. Worker Ollama sem ferramentas, download separado e resultado apenas em RAM. Testes sintéticos; hardware/modelo/GUI nativa não validados. Sem gestos, identificação facial, captura contínua ou seleção automática de janela. |
| Saúde, treinos e Apple Health | **Parcial; regressões sintéticas** | JSON/CSV e Apple Saúde XML/ZIP portados do 2.0, prévia/confirmar/cancelar, transações, deduplicação, variantes conflitantes, histórico de registros/treinos/correlações/resumos e consultas por fonte incluindo sono. Sem monitor contínuo de treino ou validação de export pessoal/GUI. |
| Foco, objetivos e digest diário | **Parcial; regressões adicionadas** | Objetivos no caderno, foco persistente com pausa/retomada, caixa local com resolver/adiar/reabrir e briefing determinístico sob consulta com fala explícita. Envio revisado do resumo ao [Telegram](TELEGRAM.md) sob demanda. Sem fontes externas; o resumo pode ser enviado ao Telegram no horário escolhido, dentro de uma autorização limitada. |
| Controle do computador e mídia | **Parcial; somente Windows, hardware não validado** | [Volume e mídia](MEDIA_CONTROL.md) por comando revisado na conversa: volume 0–100 e silenciar com leitura de confirmação; sessões de mídia do Windows (listar, pausar, retomar, próxima, anterior, alvo por aplicativo) com efeito observado, ponte portada do 2.0; teclas de mídia e `tocar` (busca do YouTube no navegador padrão, sem escolher vídeo) apenas entregues. [Abrir](DESKTOP_OPEN.md) pastas conhecidas do perfil, último download de tipo permitido, sites HTTPS e aplicativos de lista fechada, e bloqueio da tela, apenas entregues; captura de todos os monitores em PNG na pasta Imagens, confirmada quando o arquivo é encontrado. Workers isolados, alvos fixos, sem shell livre. [Fechar](DESKTOP_OPEN.md#fechar-aplicativos) bloco de notas, chrome e edge por pedido gracioso (nunca à força), confirmado só quando nenhuma janela restou. [Esvaziar a lixeira](DESKTOP_OPEN.md#esvaziar-a-lixeira) com a contagem lida na revisão e conferida de novo antes de apagar, confirmada só com a lixeira vazia. [Desligar e reiniciar](DESKTOP_OPEN.md#desligar-e-reiniciar) com prazo de 60 s e cancelamento revisado (`shutdown /a`), apenas entregues. Sem fechar aplicativos empacotados nem o Explorador, menu Iniciar por digitação, caminhos livres, navegador escolhido, hibernar ou suspender. Testes sintéticos; áudio, sessões, teclas, aberturas, captura, bloqueio, fechamento, lixeira e energia reais não validados. |
| Painel geoespacial (Olho de Deus) | **Não migrada** | Sem globo, voos, terremotos, ISS, câmeras públicas, navios ou trânsito. |
| Telegram | **Parcial; bot, cofre e rede reais não validados** | [Conexão e envio revisado](TELEGRAM.md): token validado e guardado só no cofre do sistema por projeto, mensagem de teste e resumo local sob demanda, uma mensagem por confirmação, recibo confirmado pelo identificador do Telegram e incerto sem retry. Envio automático de pendências novas (lembretes, alertas de páginas e prazos) por autorização de até 24 h, só em memória, com linha de base, 24 mensagens e 30 s entre envios. Resumo do dia agendado dentro da mesma autorização (uma vez, horário e fuso revisados, atraso máximo de 30 min, perdido sem reenvio). Sem recorrência diária sem renovar, autorização que sobreviva a reinício, leitura de mensagens, comandos pelo bot, grupos, anexos ou diagnóstico do canal. |
| Navegador revisável e comparação entre páginas | **Não migrada** | Sem sessão Playwright com revisão por etapa nem tabela comparativa de várias páginas. O diff do monitoramento compara uma página com a própria referência, não é equivalente. |
| Rotinas gravadas, por evento e planos agendados | **Parcial** | [Planos agendados](CONVERSATION_COMMANDS.md#planos-agendados): lembrete recorrente da agenda que cita um comando local; nada executa no horário e o comando exige revisão e confirmação quando enviado (divergência deliberada do 2.0, que executava sem supervisão). Sem gravação/reprodução de sequências, sem planos com vários comandos e sem regras acionadas por eventos: alertas de página, prazos de tarefas e lembretes já chegam à caixa de entrada, e uma regra só poderia acrescentar ali uma sugestão, já que ações não executam sozinhas. As linhas de rotinas e MCP cobrem somente recorrência de tarefas e planos MCP lineares revisados. |
| Desfazer e histórico comum de execução | **Parcial** | [Desfazer](CONVERSATION_COMMANDS.md#desfazer) a última ação confirmada por comando na conversa, sempre como nova proposta revisada: nota ou tarefa criada (exclui, se não mudou), lembrete criado (cancela), volume e som (restaura o estado visto na revisão). Só em memória, uma ação por vez, até 15 minutos. Recibos e auditoria por ação continuam sendo o histórico; sem histórico unificado de tentativas nem retomada de planos/rotinas, e nada de desfazer para aberturas, teclas de mídia, captura, bloqueio, Telegram ou ações feitas pelos painéis. |
| Aprendizado e cognição | **Não migrada** | Sem aprendizado por resultado de execução, padrões de uso, autoavaliação/metacognição, estado emocional, detecção de lacunas ou rascunho de skills. |
| Utilitários, diagnóstico e atualização | **Parcial** | [Diagnóstico somente leitura](SYSTEM_UTILITIES.md) na Conversa: uso de CPU, memória e disco do volume do sistema e resumo sem dados identificadores, por contadores do sistema operacional (Linux e Windows; CPU e memória indisponíveis em outras plataformas). Temporizador como atalho de lembrete da [agenda local](LOCAL_AGENDA.md), com revisão e entrega na caixa local, sem contagem regressiva visível. Sem ditado de texto, tempo de tela, calibração de microfone, atualização do aplicativo ou instalador de modelos do 2.0. Leitores do Windows sem validação em computador real. |
| Vigilância por visão, segurar para falar global e voz por gesto | **Parcial; atalho não validado em hardware** | [F8 global](GLOBAL_PUSH_TO_TALK.md): opt-in, só na sessão, segurar F8 em qualquer janela grava e soltar transcreve para rascunho revisável, pelo mesmo caminho do botão; reserva a tecla enquanto ligado. Sem monitor contínuo de câmera nem ativação/cancelamento da escuta por gesto (continuam não migrados, decisão de não implementar câmera contínua sem pedido explícito). Compilação na CI e teste do gate de pressionar/soltar; registro real do atalho, microfone e Windows não validados. |

## Invariantes que toda nova migração deve preservar

A infraestrutura de desenvolvimento agora tem [contrato para agentes](../AGENTS.md),
setup/versionamento reproduzível e [CI Linux/Windows](DEVELOPMENT.md). Isso não
altera os estados de migração acima nem valida automaticamente hardware/modelos.
O ruleset do gate foi confirmado Active via API; alterações administrativas
continuam exigindo autorização. A [fase de regressão](REGRESSION_VALIDATION.md)
acrescenta cobertura dos contratos recentes, sem declarar paridade integral.

1. Recursos opcionais começam desativados ou degradados, sem impedir o core de
   iniciar.
2. Texto de conversa, conteúdo externo, modelos e plugins nunca são uma
   autorização para executar ações.
3. Ações com efeito persistente ou externo precisam de proposta, confirmação
   explícita, recibo verificável e auditoria.
4. Dados locais existentes devem ter cópia/migração segura e caminhos absolutos
   validados; uma falha não pode apagar ou substituir dados silenciosamente.
5. Uma capability pode falhar sem derrubar conversa, notas, tarefas ou o
   processo principal.

## Critério para alterar o estado

Para marcar uma linha como **Migrada**, a entrega deve demonstrar:

1. contrato de entrada/saída e limites de autorização;
2. teste de sucesso, indisponibilidade e falha/cancelamento relevante;
3. caminho seguro para dados existentes ou declaração explícita de
   incompatibilidade;
4. documentação de dependências locais, permissões e validação no computador
   alvo quando envolver hardware, modelos ou credenciais.
