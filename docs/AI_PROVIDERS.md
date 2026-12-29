# Provedores e destino da conversa

Em **Sistema → Provedores de IA**, cadastre até oito perfis por projeto. Cada
perfil tem nome, provedor, identificador exato do modelo e destino. Esta fase
oferece Ollama e llama.cpp locais, OpenAI e NVIDIA NIM hospedada. Não há escolha
por IA, balanceamento, fallback ou troca de provedor após uma falha.

## Configurar e testar

1. Abra **Cadastrar perfil**, informe nome, modelo e provedor. Cloud tem destino
   HTTPS fixo; os locais aceitam somente HTTP em `127.0.0.1` ou `[::1]`, sem
   caminho, credenciais, query ou fragmento.
2. Para cloud, informe a chave no campo protegido. Revise o cadastro, prepare a
   confirmação e confirme. A chave é liberada do campo após preparar a revisão,
   fica em RAM por até cinco minutos e só vai ao cofre durante a confirmação.
   Em edição, chave vazia mantém a existente. Para trocar provedor, crie outro
   perfil. Salvar não valida a chave pela rede.
3. **Revisar teste** mostra a frase fixa de teste e o destino. Só confirmar faz
   uma geração real; pode haver cobrança. Não lista modelos nem envia histórico.
4. **Usar como padrão** altera somente a seleção inicial da conversa. Não ativa
   serviços, não inicia modelos e não autoriza uma requisição futura.

O cofre é o nativo do sistema: Credenciais do Windows, Keychain ou Secret
Service. O extra `ai` (`uv sync --locked --extra ai`) fornece keyring; o setup
de desenvolvimento instala todos os extras. Sem cofre não existe arquivo de
chaves nem fallback em texto claro. A chave é separada por projeto, provedor e
perfil; cada perfil cloud exige sua própria chave. Remover o perfil remove a
chave do cofre, mas não a revoga no provedor.

## Conversar

Na tela **Conversa**, **Destino da conversa** permite escolher um perfil ou o
**Modo local atual**, que preserva comandos locais, contexto revisado e Ollama
já configurado. Um perfil explícito recebe somente a mensagem atual e a
instrução de texto mostrada na revisão, salvo o consentimento permanente da
NVIDIA descrito abaixo. Sem histórico, memória, arquivos,
imagens, schemas de ferramentas ou comandos do computador. Mesmo “excluir
tarefa” é apenas texto para o modelo nesse modo; o resultado não passa pelo
roteador de comandos nem autoriza efeitos.

Selecione o perfil, escreva até 4.000 caracteres, **Revisar envio ao modelo**,
**Preparar confirmação de IA** e **Confirmar somente esta operação de IA**.
Destino, modelo e texto ficam congelados por cinco minutos. A geração tem até
1.024 tokens de saída e precisa terminar completamente, sem ferramentas. A
resposta completa é identificada por provedor/modelo e salva no histórico do
projeto; teste de conexão não salva uma conversa. Contexto selecionado no fluxo
de memória não é consumido nem enviado por esse caminho.

Sair da tela descarta a revisão ainda não executada. Operações de cofre e geração
rodam como um job por projeto: confirmar retorna `dispatched`; somente o recibo
final confirma o efeito. A API e os ticks de lembretes permanecem disponíveis;
o worker não grava perfil, histórico ou auditoria. O loop da API recolhe os
resultados e grava esses dados. Troca de projeto e backup/restauração são
recusados enquanto o job está em andamento.

Na interface os controles de navegação/troca de projeto ficam bloqueados durante
o acompanhamento. **Cancelar operação de IA** interrompe o processo local, mas
não desfaz uma requisição já enviada ao provedor: o resultado pode ser incerto.
O worker tem limite de 35 segundos, com até dois segundos para finalizar o
processo; fechar o app ou
perder a resposta pode deixar envio/cobrança incertos. Nessa situação confira
histórico e provedor antes de preparar outro envio. Não há retry automático.
Uma recusa de geração não prova que o texto ficou neste computador: a
requisição pode ter chegado ao provedor antes da recusa. Se o recibo confirma
a operação e só a atualização do painel falha, a UI preserva a confirmação.

## Protocolos e fronteiras

- OpenAI: destino fixo `https://api.openai.com/v1/chat/completions`, Bearer no
  cabeçalho, `max_completion_tokens=1024`, `stream=false`, `store=false`.
  Isso não é garantia de retenção zero: a política da conta/provedor se aplica.
- NVIDIA NIM: destino fixo `https://integrate.api.nvidia.com/v1/chat/completions`,
  Bearer e `max_tokens=1024`. Não é adaptador para servidor NIM próprio.

## Consentimento permanente da NVIDIA

Em **Sistema → Core em segundo plano → Consentimento NVIDIA**, o dono pode ligar,
por projeto e com revisão, quatro escopos desligados por padrão: conversa, visão,
embeddings e ferramentas do modo agente. O texto de consentimento avisa que os termos de teste da API NVIDIA
restringem dados pessoais e confidenciais.

Com o escopo de conversa ligado, mensagens ao perfil NVIDIA saem sem confirmação
por mensagem, com até 8.000 caracteres, 2.048 tokens, prazo de 45 s e até 12
mensagens recentes do histórico. Segredos e dados pessoais detectados continuam
mascarados. Cada envio gera recibo e auditoria. O modelo não executa ações.
Revogar o consentimento volta a exigir confirmação por mensagem.
- llama.cpp: servidor já iniciado pelo usuário, sem autenticação nesta fase,
  em loopback, `/v1/chat/completions`, `max_tokens=1024`. O perfil não inicia nada;
  o arquivo GGUF vem de [Modelos GGUF locais](GGUF_MODELS.md) e o servidor pode ser iniciado em
  [Servidor llama.cpp local](LLAMA_SERVER.md). Configure o nome/alias servido pelo servidor.
- Ollama: `/api/chat`, geração limitada; antes de enviar texto, verifica digest,
  capability de texto e ausência de metadados remotos/cloud. Não baixa modelos.

Worker isolado, sem ferramentas, com stdin privado, stderr descartado, saída
limitada, um pedido de geração, sem proxies do ambiente nem redirecionamentos.
Ollama faz duas consultas locais de metadados antes da geração. Modelos que
usam outro protocolo, exigem autenticação local, não retornam texto completo
ou terminam por limite são recusados sem fallback. Esta fase não oferece
Anthropic, Gemini, Azure, perfis genéricos de URL cloud ou Responses API.

O core inicia sem consultar cloud/cofre. A capability cloud fica desativada sem
perfil, degradada enquanto a conexão não foi consultada e pronta após uma
geração revisada bem-sucedida na sessão; “pronta” não autoriza o próximo envio.
API `ai_providers` só expõe operações nomeadas e vinculadas ao projeto; o token
de aprovação fica no Rust. Respostas são dados, nunca comandos executáveis.

## Persistência, backup e limites de paridade

`ai-providers.json` tem versão 1 e guarda somente perfis e seleção padrão no
workspace. Escrita atômica, máximo de 64 KiB e oito perfis; arquivo inválido é
preservado e não impede iniciar o restante do core. Chaves nunca entram nesse
arquivo, auditoria, propostas persistidas ou backup. Prévia em RAM referencia o
hash exato da configuração; alterações, descarte, reinício ou restauração pela
API invalidam revisões anteriores.

ZIP inclui o JSON e o histórico atual, sem chaves/cofre. Restaurar um backup
antigo sem o JSON remove os perfis do arquivo, mas não apaga chaves órfãs do
cofre. Restaurar perfis não restaura autorização de envio. Chaves existentes
no mesmo projeto/perfil podem continuar utilizáveis após nova confirmação;
outro projeto não compartilha o cofre.

## Reverter esta entrega sem perder histórico

O código anterior não aceita o tipo persistido `cloud_ai`. Antes de reverter o
commit, pare o desktop **e o core Python**. Na raiz desta versão, execute:

```sh
python scripts/downgrade_ai_history.py --data-dir DIRETORIO_ABSOLUTO_DE_DADOS
python scripts/downgrade_ai_history.py --data-dir DIRETORIO_ABSOLUTO_DE_DADOS --apply
```

O primeiro comando só conta mensagens cloud. O segundo cria cópias SQLite
consistentes e um manifesto em `maintenance-backups/`, com acesso restrito, e
troca somente o tipo dessas mensagens para `deterministic`. IDs e todo o texto,
incluindo o provedor/modelo, são preservados. A versão antiga passa a mostrar
um rótulo genérico; não muda a origem real das respostas. Só reverta após o
comando terminar com sucesso e uma nova consulta contar zero mensagens cloud.
Executar novamente é seguro; se falhar, preserve os backups e não reverta.

O arquivo de perfis ficará inativo na versão antiga; as chaves continuam no
cofre até remoção explícita. ZIPs desta entrega incluem campos que o restaurador
antigo não reconhece: mantenha-os para restauração em uma versão que os suporte.

Pesquisa, reuniões, visão (somente perfis locais), embeddings (somente perfis
locais) e o assistente de planos também aceitam a escolha explícita de perfis do
projeto com revisão antes de cada envio. Além disso, a **Conversa** oferece:

- **Sugestão de roteamento** (`suggest_route`, somente leitura e determinística):
  analisa o tipo de tarefa e o rascunho atual sem consultar modelos ou rede,
  **recusando sugerir nuvem** em visão, embeddings ou textos com termos sensíveis,
  e aplica a escolha apenas no seletor ao clicar;
- **Composição revisada em 2 etapas** (`compose`): permite reutilizar a última
  resposta confirmada (ou um trecho colado) como dado não confiável delimitado
  para revisão, refinamento ou comparação por outro perfil escolhido manualmente,
  abrindo uma nova revisão/confirmação de uso único e sem encadeamento ou
  fallback automático.

Testes offline (`test_ai_providers.py` e `test_ai_routing_and_composition.py`)
usam HTTP/cofre/modelos fictícios e IPC simulado no navegador. Cofre nativo,
credenciais, cobrança e inferência reais não foram validados nesta entrega e não
são acionados pelos testes.

Referências oficiais consultadas:
[OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/),
[NVIDIA NIM](https://docs.api.nvidia.com/nim/reference/mistralai-mixtral-8x22b-instruct-infer),
[llama.cpp server](https://github.com/ggml-org/llama.cpp/tree/master/tools/server) e
[vLLM OpenAI-compatible server](https://docs.vllm.ai/en/latest/serving/openai_compatible_server/) e
[SGLang OpenAI-compatible APIs](https://docs.sglang.ai/basic_usage/openai_api.html) e
[LM Studio OpenAI compatibility](https://lmstudio.ai/docs/app/api/endpoints/openai).

## vLLM local (Fase 25.1)

O perfil **vLLM** é local, opcional e compatível com a rota OpenAI Chat Completions em
`http://127.0.0.1:8000/v1/chat/completions` (a porta pode ser alterada, mas o endereço precisa
continuar em `127.0.0.1` ou `[::1]`). Ele não instala o vLLM, não baixa nem inicia modelos, não
aceita chave e não permite hosts de rede. Cada teste ou geração ainda mostra o destino e o texto
na revisão, exige confirmação única, não tem ferramentas, fallback ou repetição automática e trata
qualquer resposta apenas como texto não confiável.

## SGLang local (Fase 25.2a)

O perfil **SGLang** segue o mesmo contrato do vLLM: local, opcional e compatível com OpenAI Chat
Completions em `http://127.0.0.1:30000/v1/chat/completions` (porta padrão do SGLang; a porta pode
mudar, mas o endereço precisa continuar em `127.0.0.1` ou `[::1]`). Não instala o SGLang, não baixa
nem inicia modelos, não aceita chave e não permite hosts de rede. Prévia do destino e do texto,
confirmação única, sem ferramentas, fallback ou repetição automática; a resposta é só texto não
confiável.

## LM Studio local (Fase 25.2b)

O perfil **LM Studio** segue o mesmo contrato do vLLM e do SGLang: local, opcional e compatível com
OpenAI Chat Completions em `http://127.0.0.1:1234/v1/chat/completions` (porta padrão do servidor local
do LM Studio; a porta pode mudar, mas o endereço precisa continuar em `127.0.0.1` ou `[::1]`).
O servidor local do LM Studio é ligado por você no aplicativo dele: o Jarvis não instala o LM Studio,
não baixa nem carrega modelos, não inicia o servidor, não aceita chave e não permite hosts de rede
(`localhost`, https, caminho e credenciais na URL também são recusados). Prévia do destino e do texto,
confirmação única, sem ferramentas, fallback ou repetição automática; a resposta é só texto não
confiável. O LiteLLM fica para um PR próprio (25.2c): ele pode apontar para provedores externos e
exige uma decisão separada sobre chaves.

## Segredos antes de sair do computador (cobertura por caminho)

O [scanner determinístico](CAPABILITY_PARITY.md) (`secret_scanner.py`: chaves de API, tokens, chave privada PEM,
senhas em atribuições, cartões por Luhn, CPF e e-mail) vale para **todo** texto que segue a um provedor cloud:

| Caminho cloud | O que acontece com um achado |
| --- | --- |
| Conversa e composição (`ai_providers`, `ai_worker`) | **Mascarado** (inclui dados pessoais) antes do envio; a prévia mostra só a contagem e os tipos. |
| Atas de reunião (`meeting_worker`) | Mascarado antes do envio. |
| Síntese e comparação de pesquisa (`research_synthesis_worker`) | **Mascarado** (pergunta, critérios e texto das fontes, com dados pessoais); a resposta é validada contra o mesmo texto mascarado que o provedor viu. |
| Edição do modo Desenvolvedor (`edit_model.cloud_edit`) | **Recusado antes do envio** se a instrução ou um arquivo tiver *segredo* (sem checar e-mail, comum em código). Mascarar aqui poderia gravar o marcador no arquivo do usuário, então o fluxo para. A mensagem diz só "arquivo N" e o tipo, nunca o valor, o caminho ou a linha. |

Limites: é heurístico (padrões e dígitos verificadores), não prova a ausência de segredos; o objetivo do plano
assistido na nuvem (`plan_assistant`) ainda não passa pelo scanner. Modelos locais (Ollama, llama.cpp) não saem do
computador e não exigem recusa. Validado offline com valores sintéticos; nenhum provedor real foi chamado.
