# Roteiro para a paridade funcional completa

Este roteiro transforma as lacunas do [inventário de paridade](CAPABILITY_PARITY.md) em fases pequenas e
verificáveis. Ele **não** substitui o inventário: o inventário diz o que existe; este documento diz o que falta e em
que ordem. Cada fase é uma ou mais entregas pequenas, seguindo o [AGENTS.md](../AGENTS.md) e o
[roteiro de capacidade nova](NEW_CAPABILITY.md).

## O que "paridade total" significa aqui

**Paridade funcional completa dentro dos invariantes do projeto.** Cada capacidade do 2.0 é reproduzida com as
regras do 3.0: modelo, conversa, documento e conteúdo externo são dados não confiáveis; efeito externo exige
proposta, confirmação de uso único, executor, recibo e auditoria; nada executa sozinho. O que o 2.0 fazia **sem
pedir** passa a **pedir**, e o inventário registra a diferença. Não é cópia de código nem de acoplamento do 2.0.

Decisões do dono do projeto que definem o escopo:

| Decisão | Resultado |
| --- | --- |
| Autonomia (agentes de vários passos, ação autônoma, câmera contínua, gestos, plugins escolhidos pela IA) | Reproduzir **com cada etapa revisada**; câmera contínua e gestos só opt-in, com limite de tempo e indicador visível. O `AGENTS.md` não muda |
| Terceiros e dados do sistema (tempo de tela, Telegram, calendários compartilhados/RSVP, edição Dev com nuvem, plugins por voz) | Construir **todos**, opt-in, com as salvaguardas de cada fase |
| Voz e interface | Incluir os motores **locais** (Vosk, faster-whisper, locutor, reuniões com locutores, janelas múltiplas). **Edge TTS fica de fora** (enviaria o texto à Microsoft). O HUD PyQt não volta: o equivalente é a interface Tauri |
| Φ, relatórios fenomenológicos, reflexões existenciais, estado emocional | Implementar **só como indicadores rotulados** de heurística de uso, sem afirmar consciência, experiência ou sentimento |

## Regras que valem para todas as fases

1. Nada executa, envia, grava ou monitora **ao iniciar** ou sozinho. Tudo opt-in, revisável e cancelável.
2. Persistência nova: contrato (formato, limites, compatibilidade), revisão do backup e teste de restauração.
3. Rede: hosts fixos, HTTPS, sem redirecionamento não conferido, tamanho e prazo limitados, e a revisão mostra o que sai.
4. Conteúdo de terceiros (mensagens, convites, páginas, saída de modelo) **nunca** é autorização.
5. Testes sem modelo, rede ou hardware reais; mutações nas garantias de segurança; e o que **não** foi validado fica escrito.
6. Cada entrega atualiza o inventário com estado honesto, o índice do README e o roteiro de validação.

## Fases

Ordem pensada para entregar valor cedo e deixar as fases de maior risco para depois de a base estar validada.

| Fase | Conteúdo | Salvaguardas principais | Critério de concluído |
| --- | --- | --- | --- |
| **1. Tempo de tela** | Tempo por aplicativo, só Windows | Opt-in; **só o nome do aplicativo, nunca o título da janela**; agregado por dia; sob consulta; apagar tudo com um clique; sem envio | Consulta, apagar e desligar cobertas; contrato do arquivo e backup |
| **2. Telegram completo** | Recorrência com autorização que sobrevive a reinício, leitura de mensagens, comandos pelo bot, grupos, anexos, diagnóstico do canal, canal de conversa pareado | Autorização limitada; mensagens recebidas são **dado não confiável**; copiar para a Conversa pede o cartão; o canal pareado só aceita o dono em chat privado e só executa nível 1 sozinho | Encaminhamento e terceiros ignorados; diagnóstico sem expor o token; bot real ainda não validado |
| **3. Calendários completos** | Compartilhados e secundários, sincronização, RSVP, edição de séries | Revisão do convite/resposta exatos; escrita só com confirmação; conflito não sobrescreve | Cada efeito tem recibo; reconciliação somente leitura |
| **4. Modo Desenvolvedor completo** | Edição com IA em nuvem; outros tipos de arquivo | Revisão do **conteúdo exato** enviado ao provedor, por arquivo, com aviso de que sai do computador; sem chave no log; limites de tamanho | Nada é enviado sem revisão; resposta do modelo continua dado |
| **5. IA em todas as capacidades** | Perfis de IA em pesquisa, reuniões, visão e embeddings; roteamento e escolha de ferramentas **propostos**; composição de provedores | Cada uso de nuvem revisado; roteamento só **sugere**; sem fallback silencioso | Perfil escolhido é o usado; recusa de nuvem onde envia dado sensível |
| **6. Voz completa** | Vosk, faster-whisper, locutor, reuniões com locutores, ditado, lembretes por voz, plugins por voz | Motores locais e opcionais; áudio nunca persistido sem pedido; plugin por voz só se **já aprovado** e com confirmação por clique; locutor como rótulo local, nunca identificação | Cada motor trocável sem mudar o contrato; nada executa por voz sem confirmação |
| **7. Agentes revisados** | Agente de vários passos, "ação autônoma", monitor de logs, aprendizado e plugins escolhidos pela IA, tudo como **propostas** | Cada passo é uma proposta; teto de passos e de tempo; plano visível antes de começar; cancelável; saída de modelo é dado | Nenhum passo executa sem confirmação; interrupção vira `uncertain` e nunca é repetida |
| **8. Rotinas e histórico** | Rotinas gravadas e por evento, planos com vários comandos, histórico unificado de execução, desfazer das ações dos painéis | Regra por evento só **sugere** na caixa de entrada; desfazer sempre como proposta | Histórico único consultável; reversão revisada |
| **9. Observabilidade** | Latência por estágio do turno, status dos circuit breakers, monitor dos próprios logs | Só duração e contagem, sem conteúdo; sob consulta | Relatório por estágio; logs sem dado pessoal |
| **10. Visão avançada** | Gestos, captura contínua opt-in, seleção automática de janela, identificação facial local opt-in | Indicador sempre visível, limite de tempo, nada gravado; **identificação facial só local, por consentimento explícito e sem nuvem** (ver abaixo) | Parada imediata; nenhum quadro persistido |
| **11. Cognição como indicadores** | "Índice de integração", relatório de estado operacional e reflexões, **rotulados como heurística de uso** | Texto que nunca afirma consciência; fórmula e limites mostrados; sob consulta; sem persistir estado emocional | Cada número explica como é calculado |
| **12. Interface e utilitários** | Janelas múltiplas e painel de várias telas, atualização do aplicativo, instalador de modelos, plugins com sandbox real | Atualização com verificação de assinatura e revisão; sandbox com limite de arquivos e rede | Atualização nunca instala sem confirmação; plugin malicioso de teste é contido |
| **13. Dados e perfis** | Importador de dados do 2.0, formatos de backup restantes, autenticação e troca de identidade em perfis | Importação revisada, só leitura da origem; senha nunca em texto | Roundtrip com dados sintéticos do 2.0 |
| **14. Validação real e fechamento** | Roteiro de [VALIDATION.md](VALIDATION.md) executado em Windows com hardware e modelos reais; inventário final | Resultados reais substituem as ressalvas | Cada linha do inventário com estado verificado |

## Fase 15: lacunas restantes

Depois da fase 14, onze lacunas do inventário foram atacadas, uma por PR, na ordem abaixo. Itens marcados
"só Windows" ou que dependem de contas reais vão até onde dá para testar offline e entram em
[VALIDATION.md](VALIDATION.md#fase-15-o-que-validar).

| Item | Conteúdo | Estado |
| --- | --- | --- |
| 15.1 | Desfazer em Agenda, Rotinas, Memória e Reuniões | Feito no código e nos testes offline |
| 15.2 | Foco e resumo do dia com calendários externos e Telegram (só leitura) | Feito no código e nos testes offline |
| 15.3 | Calendários: listar calendários, excluir ocorrência/série, sincronização incremental | Feito no código e nos testes offline |
| 15.4 | Calendários: eventos com convidados, com revisão reforçada | Feito no código e nos testes offline |
| 15.5 | Agenda sincronizada em segundo plano, opt-in com prazo e teto | Feito no código e nos testes offline |
| 15.6 | Controle do computador: apps da Store, menu Iniciar, escolha do navegador (só Windows) | Feito no código e nos testes offline; falta Windows |
| 15.7 | Telegram: grupo pelo nome e envio em lote, cada mensagem revisada | Feito no código e nos testes offline |
| 15.8 | Reuniões com áudio do sistema (loopback WASAPI, só Windows) | Feito no código e nos testes offline; falta Windows |
| 15.9 | Grafo de conhecimento: entidades e relações propostas para revisão | Feito no código e nos testes offline |
| 15.10 | Navegador com login e formulários, passo a passo revisado, sem guardar senha | Feito no código e nos testes offline; falta site real |
| 15.11 | Plugins em VM (Windows Sandbox/AppContainer, só Windows) | Feito no código e nos testes offline (Windows Sandbox); falta Windows |

Fora desta fase: acompanhamento contínuo de treino (não há sensores).

## Fase 16: até a paridade total

Pedido do dono depois da fase 15: seguir até a paridade total. As lacunas de código que restavam no inventário, uma
por PR:

| Item | Entrega | Estado |
| --- | --- | --- |
| 16.1 | Calendários: alterar e cancelar reuniões que você organiza, avisando os convidados com revisão reforçada | Feito no código e nos testes offline; falta conta real |
| 16.2 | Regras por evento com mensagem lida do Telegram e mudança da sincronização de calendário (só sugerem) | Feito no código e nos testes offline |
| 16.3 | Telegram: desfazer um envio apagando a mensagem do bot (até 48 h) | Feito no código e nos testes offline; falta bot real |
| 16.4 | Temporizador com contagem regressiva visível, som e aviso | Feito no código e nos testes offline; falta interface nativa |
| 16.5 | YouTube: escolher um vídeo da busca e abrir aquele vídeo | Feito no código e nos testes offline; falta Windows |
| 16.6 | Criptografar os arquivos do perfil com a senha, com conferência antes de apagar e volta atrás | Feito no código e nos testes offline; falta Windows |

Fora por não depender de código: webhooks de calendário (exigem servidor público), Brasil no painel geoespacial (sem API
oficial), chave de assinatura das atualizações (do dono), Edge TTS (decisão), treino contínuo (sem sensores).
A criptografia dos arquivos do perfil virou o item 16.6, por decisão do dono.

## Fase 25: infraestrutura e acesso externo

O cronograma complementar de OpenJarvis começa esta fase com motores de IA locais em entregas
separadas. Cada motor é apenas um perfil opcional: não instala dependências, não baixa modelos e
nunca inicia um servidor por conta própria.

| Item | Entrega | Estado |
| --- | --- | --- |
| 25.1 | Perfil local vLLM, compatível com OpenAI Chat Completions e restrito a loopback | Feito no código e nos testes offline; falta servidor/modelo vLLM real |
| 25.2a | Perfil local SGLang, compatível com OpenAI Chat Completions e restrito a loopback | Feito no código e nos testes offline; falta servidor/modelo SGLang real |
| 25.2b | Perfil local LM Studio, compatível com OpenAI Chat Completions e restrito a loopback | Feito no código e nos testes offline; falta servidor/modelo LM Studio real |
| 25.2c | LiteLLM (PR próprio: pode apontar para provedores externos e exige decisão sobre chaves) | Pendente |
| 25.3–25.8 | API compatível com OpenAI, servidor MCP, CLI/SDK, acesso remoto, sandbox leve e rastreio de dados sensíveis | Pendente |

## O que ainda precisa de decisão ou de você

- **Identificação facial** (Fase 10): implementada como **recurso local, opt-in e sem nuvem**, com cadastro por consentimento explícito, indicador visível quando a câmera está ativa e as salvaguardas biométricas descritas em [visão avançada](ADVANCED_VISION.md#3-identificação-facial-local-por-consentimento-10c). O limite de similaridade não foi calibrado com pessoas reais.
- **Validação real (Fase 14)**: exige o seu Windows, o runner do GitHub Actions liberado e hardware/modelos reais. O CI
  está parado por falta de runner; sem ele os gates de Linux e Windows não rodam.
- **Fases 5, 6 e 12** acrescentam dependências (motores de voz, atualizador): cada uma exige revisão do diff e das
  versões fixadas, e nada é baixado como consequência de build ou teste.

## Estado

Fase **1 (tempo de tela) concluída** no código e nos testes do Linux, **sem validação no Windows**; fase **2 (Telegram) concluída no código e nos testes do Linux, sem validação com bot real**: diagnóstico do canal (2a), recorrência persistente (2b), leitura de mensagens recebidas (2c-i), comandos pelo bot como cópia para a Conversa (2c-ii) e envio revisado de arquivo (2d); fase **3 (calendários) concluída no código e nos testes offline, sem validação com contas reais**: resposta a convites (3a), consulta de outros calendários (3b), edição de ocorrência de série (3c-i) e da série inteira só em texto (3c-ii), escrita revisada de eventos simples próprios em outros calendários editáveis (3d) e reconciliação somente leitura com transferência revisada junto à agenda local (3e); fase **4 (Modo Desenvolvedor completo) concluída no código e nos testes offline, sem validação com provedores cloud reais, cofre real, repositório real do GitHub ou GUI nativa**: ampliação dos tipos de arquivo UTF-8 editáveis com bloqueio de segredos e proposta de edição via perfis cloud (OpenAI e NVIDIA NIM) com revisão do conteúdo exato por arquivo e alerta explícito de envio para fora do computador; fase **5 (IA em todas as capacidades) concluída** no código e nos testes offline, sem validação com provedores cloud, cofre, modelos locais ou GUI nativa reais: perfis de IA locais e cloud revisados em pesquisa web (5a), reuniões (5b), perfis locais com recusa incondicional de nuvem em visão/embeddings (5c), roteamento determinístico proposto com recusa de nuvem em dados sensíveis, sugestão de ferramentas e perfis no assistente de planos e composição revisada em 2 etapas (5d); fase **6 (Voz completa) concluída** no código e nos testes offline (Windows/unitários/build), sem validação com modelos reais de Vosk/faster-whisper/Piper, microfone ou GUI nativa: motores STT intercambiáveis `whisper_cpp`/`vosk`/`faster_whisper` sem fallback silencioso (6a), rótulos acústicos locais de locutor sem biometria com renomeação revisada em reuniões e backup ZIP (6b), ditado local com pontuação falada e prévia editável, lembretes com leitura opt-in via Piper e comandos falados para plugins já aprovados por hash com confirmação por clique (6c, com Edge TTS excluído); fase **7 (Agentes revisados) concluída** no código e nos testes offline (unitários Python, frontend build/Node tests e Rust), sem validação de modelos reais ou GUI nativa (Fase 14): agentes multi-etapas com plano visível, tetos e confirmação por passo + recuperação durável `uncertain` e backup ZIP (7a), monitor operacional de logs sob consulta sem texto pessoal e política proativa somente por proposta (7b), e aprendizado proposto em `IdentityStore`, rascunhos de lacunas em `plugin_drafts/` e seleção determinística/IA restrita a plugins aprovados com execução separada (7c); fase **8 (Rotinas e histórico) concluída no código e nos testes offline do core**, sem build/testes do frontend e do Rust nesta entrega nem validação na GUI nativa ou no Windows (Fase 14): [rotinas de comandos](ROUTINES_AND_HISTORY.md) escritas ou gravadas, executadas um passo revisado por vez, regras por evento que só sugerem na caixa de entrada, histórico único de execução somente leitura e desfazer das ações dos painéis Notas e Tarefas como proposta revisada; fase **9 (Observabilidade) concluída no código e nos testes offline** (core, frontend build/Node e Rust), sem validação com Ollama real, GUI nativa ou Windows (Fase 14): [latência por etapa do turno, disjuntores e registro próprio sem conteúdo](OBSERVABILITY.md); fase **10 (Visão avançada) concluída no código e nos testes offline** (Python, Node, frontend build e Rust), sem câmera, tela, janela ou pessoas reais nem Windows (Fase 14): [visão contínua com limite de tempo, gestos heurísticos que só avisam, janela ativa no Windows e identificação facial local por consentimento](ADVANCED_VISION.md); fase **11 (Cognição como indicadores) concluída no código e nos testes offline**: [índice de integração, estado operacional e reflexões por regra](SELF_REPORT.md#indicadores-de-cognição-como-heurística-de-uso-fase-11), cada número com a fórmula, sem afirmar consciência e sem persistir estado; fase **12 (Interface e utilitários) concluída no código e nos testes offline**: [janelas múltiplas e várias telas, atualização assinada e instalador de modelos](APP_UPDATES_AND_WINDOWS.md) e [sandbox de plugins em camadas](PLUGINS.md), sem GUI nativa, Job Object ou instaladores reais validados e **sem chave de atualização fixada** (decisão sua); fase **13 (Dados e perfis) concluída no código e nos testes offline**: [importação revisada do Jarvis 2.0](LEGACY_IMPORT.md) (pasta, backup ZIP e perfil exportado; origem só lida; roundtrip com dados sintéticos nos formatos do 2.0) e [senha e troca de perfil em execução](PROFILES.md#senha) (só hash scrypt guardado), sem dados reais do 2.0, interface nativa ou Windows validados; fase **14 (validação real) preparada**: [`scripts/windows_validation.py` e a lista do que falta](VALIDATION.md#fase-14-o-que-falta-e-só-você-pode-fazer), aguardando execução no Windows, a CI e as decisões do dono; o que já existe (olho de Deus, GGUF e servidor llama.cpp, mapa de memória,
desfazer em pilha, calibração do microfone, identidade e indicadores, modo Desenvolvedor local) está no inventário. A
cada fase concluída este quadro é atualizado.
