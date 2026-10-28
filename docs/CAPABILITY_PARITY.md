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
| Conversa, histórico e turnos | **Parcial** | Há histórico SQLite, respostas determinísticas, cálculos restritos e Ollama opcional. Não há o roteamento completo, aprendizado ou a composição de provedores do 2.0. |
| Aprovação, recibos e auditoria | **Migrada para ações locais** | Proposta → aprovação de uso único → executor → recibo/auditoria. Uma capability indisponível não executa. Isto ainda não cobre os adaptadores externos do 2.0. |
| Notas locais | **Migrada** | Criar, listar, abrir, buscar e excluir exigem fluxo local e confirmação para escrita/exclusão. |
| Tarefas locais | **Parcial** | CRUD confirmado, prazo, filtros, agenda por data, alertas e resumo de produtividade. Não há plano executável, progresso, cancelamento, retomada ou verificação de efeitos externos. |
| Rotinas | **Parcial** | Rotinas semanais/mensais locais e criação manual de tarefa. Não há sequências de comandos, gatilhos de evento, execução, pausa ou retomada. |
| Agenda e lembretes | **Parcial** | Datas de tarefas, alertas locais e notificações do Windows opt-in. Não há recorrência persistente, ocorrências perdidas, comandos de voz de agenda ou caixa de entrada. |
| Calendários Google/Outlook | **Não migrada** | Qualquer leitura/escrita externa deverá ter capability separada, autorização e revisão antes de executar. |
| IA local e cloud | **Parcial** | Ollama local é opt-in e aceito somente em loopback; não recebe ferramentas. GGUF/llama.cpp, cloud, NVIDIA NIM, perfis de provedores e diagnósticos do 2.0 não foram migrados. |
| Memória | **Parcial** | Índice textual SQLite de notas, tarefas e conversas, recuperado apenas sob consulta. O usuário seleciona, revisa e confirma contexto de uso único. Não há embeddings, busca semântica, grafo, reindexação ou rollback de índice do 2.0. |
| Transcrição e voz | **Parcial** | Push-to-talk via whisper.cpp e revisão de texto antes de enviar; Piper reproduz apenas texto escolhido. Wake word, Vosk/VAD, faster-whisper, Edge TTS e reconhecimento de locutor não foram migrados. |
| Projetos | **Parcial** | Catálogo e workspaces isolados existem no core; a primeira execução cria **Pessoal** e copia dados legados sem apagá-los. Ainda não existem criação, seleção ou troca de projeto pela UI/API. |
| Perfis multiusuário | **Não migrada** | Não há perfis, cofre separado ou troca de identidade no 3.0. |
| Backup e restauração | **Migrada para dados atuais** | ZIP local com manifesto, prévia, validação de caminho e cópia de segurança antes de restaurar. Cobre runtime, memória, notas e tarefas do workspace atual; não é ainda uma migração geral dos formatos do 2.0. |
| Interface desktop/HUD | **Parcial** | Tauri/React com áreas Visão geral, Conversa, Notas, Tarefas, Memória e Sistema. Não há HUD Pulse/PyQt, janelas múltiplas, painel de várias telas ou animações equivalentes. |
| MCP local | **Não migrada** | Não há cliente `stdio`, catálogo de ferramentas ou autorização de processo. |
| Plugins | **Não migrada** | Não há aprovação por hash, subprocesso, RPC ou fronteira de permissões. |
| Navegador, pesquisa e monitoramento de páginas | **Não migrada** | Não há sessão de navegador, pesquisa com fontes, comparação ou vigilância de páginas. |
| Modo Desenvolvedor | **Não migrada** | Não há worktrees, propostas de commit/PR, sessões retomáveis ou publicação revisada dentro do aplicativo. |
| Reuniões e atas | **Parcial** | Importação de WAV, revisão e salvamento de transcrição por projeto, rascunho de ata via Ollama mediante confirmação e publicação revisada de decisões/tarefas. Sem captura ao vivo, locutores ou áudio longo em lotes. |
| Visão, câmera, gestos e identificação facial | **Não migrada** | A capability `vision` permanece desativada; não há worker nem interface de captura. |
| Saúde, treinos e Apple Health | **Não migrada** | Não há importadores, dados de saúde ou painel correspondente. |
| Foco, objetivos e digest diário | **Não migrada** | Não há temporizador de foco, objetivos, inbox ou briefing matinal. |

## Invariantes que toda nova migração deve preservar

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
