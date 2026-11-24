# Pesquisa web com fontes — primeira etapa

Em **Pesquisa**, o usuário escolhe uma consulta ou URL. O recurso começa
desativado por projeto e não acessa a rede ao iniciar o core, consultar estado,
salvar preferências ou preparar prévia de busca/leitura. Busca e leitura não
dependem de Ollama. A síntese opcional abaixo exige modelo local e outra aprovação.

## Usar o painel

1. Em **Configurar acesso externo**, habilite o recurso e revise/confirme as
   preferências. Sem endpoint, é possível **Ler uma URL HTTPS pública**.
2. Para busca geral, informe o endpoint HTTPS de uma instância **SearXNG** sob
   sua escolha, por exemplo `https://search.example.org/search` (endereço
   ilustrativo, não é serviço fornecido pelo Jarvis).
3. A instância precisa aceitar `format=json`. Em uma instalação administrada
   por você, habilite `json` em `search.formats` do SearXNG. Muitas instâncias
   públicas retornam **403**: isso não prova falha do core e não autoriza tentar
   outro provedor silenciosamente. Jarvis não instala, escolhe ou verifica uma
   instância durante setup/build. Não há chave de API nem autenticação aqui.
4. Escolha a operação e digite exatamente a consulta/URL. **Revisar envio
   externo** mostra dados e destino sem fazer DNS/HTTP. **Preparar aprovação
   deste envio** gera a proposta; somente **Confirmar operação de pesquisa**
   autoriza uma requisição.
5. A busca retorna até cinco fontes únicas, com URL copiável, título, trecho e
   horário de consulta. **Revisar leitura desta fonte** prepara outra aprovação;
   clicar na URL também prepara essa revisão dentro do Jarvis, sem navegar ou
   fazer envio imediato. Não lê automaticamente as páginas retornadas.
   O controle de link é local, sem `href` remoto para prefetch/DNS do WebView.
6. A leitura mostra um extrato dos primeiros 1.200 caracteres e até 12.000
   caracteres de texto extraído, com indicação de corte. Isso é **extrato
   determinístico**, não uma síntese por IA nem verificação independente.

O endpoint e qualquer consulta são dados fornecidos pelo usuário. Não cole
segredos, links privados, tokens em caminhos/query ou informações pessoais sem
considerar a política do destino. A consulta SearXNG pode ser encaminhada aos
motores configurados nessa instância. O destino e seu provedor de rede podem
registrar IP, URL e termo pesquisado; cancelar não desfaz um envio já ocorrido.

Referência do adaptador: [API oficial SearXNG](https://docs.searxng.org/dev/search_api.html).
Usamos GET com `q`, `format=json`, `categories=general`, `language=pt-BR` e
`safesearch=1`. Safe search depende dos motores, não é garantia de conteúdo.

## Limites e fronteira de rede

- Apenas HTTPS público na porta 443, nome DNS, sem userinfo/fragmento. URLs
  canônicas de até 2.048 caracteres; consulta de 1–500 caracteres.
- O worker resolve DNS uma vez e rejeita todas as respostas se qualquer IP não
  for global unicast. Loopback, redes privadas/link-local, multicast, metadata e
  IPv4 mapeado privado são bloqueados. O IP validado é fixado na conexão; TLS
  continua verificando certificado/SNI pelo hostname original.
- Sem proxy ambiente, cookies, cabeçalhos de autenticação, geolocalização,
  referer, scripts ou recursos embutidos. A conexão é direta; redes que exigem
  proxy autenticado não são suportadas nesta etapa. Nenhuma regra de rede do
  ambiente é alterada como consequência do recurso.
- Redirecionamentos **não são seguidos**, mesmo públicos; revise a URL canônica
  final manualmente. Não há bypass de login, paywall, CAPTCHA ou bloqueio do site.
- Uma requisição, até 512 KiB, sem compressão. Leitura aceita HTML/texto; busca
  aceita JSON. Sem PDF, arquivos, JavaScript, execução de shell ou navegador
  autenticado. Decodificação UTF-8 pode substituir caracteres de páginas antigas.
- Processo filho dedicado, sem shell, termina após prazo de 20 segundos ou
  cancelamento. Timeout de socket de cinco segundos e deadline externo também
  cobrem resolução DNS lenta e corpos lentos. Um watchdog de 20 segundos no
  próprio filho limita trabalho residual se o core for morto durante uma troca
  de projeto; o destino ainda pode ter recebido o envio. Sem repetição automática.
- Um trabalho por projeto, até duas prévias de cinco minutos e até dez propostas
  de pesquisa pendentes. Alterações de preferências invalidam prévias; parâmetros
  ficam selados em RAM e não são reconstruídos de dados de apresentação da UI.

HTML é convertido para texto; scripts, formulários e vários blocos não textuais
são descartados. A extração não interpreta CSS completo e pode incluir menus,
avisos ou omitir conteúdo dinâmico. Resultados são dados não confiáveis, nunca
autorização: não entram no roteador de comandos, memória ou conversa. Somente os
textos selecionados/revisados podem ir ao Ollama pela aprovação de síntese abaixo.
O [monitoramento manual de páginas](PAGE_MONITORING.md) é uma área separada,
com persistência de referência somente após revisão/confirmar. Não há navegação
recursiva, verificações agendadas, formulários ou
ações escolhidas por modelos. Esta entrega **não representa navegador completo
nem paridade integral com o Jarvis 2.0**.

## Recibos, cancelamento e persistência

O executor retorna `dispatched` ao iniciar o trabalho. O resultado final só é
`confirmed` quando o worker retorna texto; isso comprova recebimento, não fatos.
Cancelamento/timeout após possível envio é `uncertain`, pois não sabemos se o
destino registrou a consulta. Bloqueio antes de envio pode ser `failed` com
`execution_skipped`. A UI desabilita nova confirmação quando perde a resposta,
para evitar duplicação silenciosa.

**Descartar revisões e resultados** revoga aprovações pendentes, remove nonces e
limpa resultados; com trabalho ativo, solicita encerramento do processo. Sair do
painel também descarta/cancela. Trocar projeto encerra o sidecar anterior; uma
limpeza atrasada usa o ID antigo e não pode limpar o novo projeto. Restaurar
backup com trabalho ativo é bloqueado; restauração bem-sucedida invalida prévias.
Reiniciar não retoma consultas nem aprovações.

Somente `web-research.json`, versão 1, `{enabled, endpoint}`, é persistido e
incluído no ZIP. Arquivos inválidos/symlinks são recusados sem sobrescrever; uma
configuração corrompida degrada apenas esta capacidade. Configuração não contém
credenciais. Consultas, páginas e resultados não são salvos no projeto nem no
histórico. Auditoria contém domínio/estado e preferências aprovadas, sem consulta
ou corpo da página. Backups antigos sem esse arquivo continuam aceitos e
restauram o padrão desativado. Versões anteriores do app não reconhecem o novo
arquivo em ZIPs novos: atualize antes de importar um backup desta fase.

## Verificação

Casos sintéticos de domínio/API/rede cobrem autorização, isolamento, integridade,
expiração, DNS misto/pinning, IPs privados, redirecionamentos, MIME/compressão,
limites, cancelamento/deadline, deduplicação e restauração. O subprocesso real é
exercitado com URL rejeitada antes de DNS; servidores/consultas reais não são
acionados por testes. Chromium com IPC falso cobre prévia sem envio, clique
duplo, aprovação separada de leitura, conteúdo remoto como texto, falha sem retry
e tela estreita. Isso não valida conectividade de uma instância SearXNG real,
política de cada site, TLS real na máquina do usuário ou GUI nativa Tauri.

## Síntese opcional com citações — segunda etapa

Após confirmar leituras, o painel mantém **até cinco páginas em RAM**, com URL,
título, horário e hash de conteúdo/metadados. Nova leitura da mesma URL substitui
a anterior; a sexta página remove a mais antiga. Trechos de resultados SearXNG
não são considerados páginas lidas e nunca entram diretamente na síntese.

Em **Síntese com IA local e citações**:

1. Configure/habilite um modelo de texto em **Sistema → IA local** (ou use um perfil
   llama.cpp local, abaixo). A síntese usa essa preferência já existente; não baixa modelos nem habilita IA por conta própria.
2. Selecione manualmente de uma a três páginas e escreva uma pergunta de até
   1.000 caracteres. A revisão faz somente consultas de metadados locais ao
   Ollama (`tags`/`show`), sem gerar texto ou acessar outras páginas.
3. Confira destino loopback, modelo/digest e os **textos exatos**. Cada fonte é
   limitada aos primeiros **6.000 caracteres**, no máximo 18.000 no total; os
   cortes ficam indicados. Pergunta, títulos, URLs, data de consulta, hashes e
   textos revisados compõem os dados enviados, junto às instruções fixas/esquema.
4. **Preparar aprovação da síntese** ainda não gera texto. Somente **Confirmar
   operação de pesquisa** consome a aprovação e inicia uma inferência local.
5. O resultado separa achados atribuídos, divergências sugeridas e lacunas do
   modelo. Cada achado/divergência deve trazer uma referência permitida e trecho
   literal de 20–400 caracteres que exista no texto enviado. Divergências exigem
   trechos de ao menos duas fontes distintas. Os rótulos são criados pelo core;
   a bibliografia vem dos dados revisados, não de URLs inventadas pelo modelo.

Referências ausentes, IDs desconhecidos, trechos inventados, URLs/citações livres,
campos extras, chamadas de ferramenta ou resposta incompleta invalidam **toda**
a síntese: nenhum texto parcial é exibido nem corrigido/repetido automaticamente.
Os links de citação saltam somente à bibliografia local; ler novamente uma URL
requer outra revisão externa. Conteúdo do modelo é exibido como texto, não HTML.

**Essa validação não comprova fatos, interpretação, qualidade ou divergência
semântica.** Uma frase pode citar um trecho real e ainda tirar uma conclusão
errada. Lacunas são sugestões sem evidência, não afirmações verificadas. O modelo
também pode omitir informações. É sempre um rascunho a conferir nas fontes.

O adaptador usa `/api/chat` com JSON schema, temperatura 0, até 2.048 tokens de
saída e contexto solicitado de 8.192 tokens. Limites/tokenização do modelo podem
reduzir o que ele efetivamente considera, sobretudo com textos não latinos;
revisar o corpo enviado não atesta que o modelo processou cada caractere. Não há
ferramentas, inclusão de memória, criação de notas/tarefas ou nova busca pela IA.
Referência: [structured outputs do Ollama](https://docs.ollama.com/capabilities/structured-outputs).

O nome/digest e suporte a geração local são vinculados à revisão e rechecados
antes/depois da inferência; modelos cloud/remotos reportados são recusados.
Mudanças de configuração/fontes ou expiração invalidam o pedido. Isso depende da
honestidade do processo Ollama local e não é atestado criptográfico da execução.
O Ollama é outro processo: considere sua política de logs/cache.

### Síntese e comparação com perfis de IA (locais e nuvem revisada)

Em vez do Ollama padrão de *Sistema → IA local*, o seletor **Modelo da síntese** aceita
os perfis cadastrados no projeto atual em *Sistema → Provedores de IA*:

- **Perfis locais (`ollama` e `llama_cpp` em loopback):** a revisão consulta apenas
  metadados locais (`show`/`/v1/models`), fixa a identidade informada e mostra o destino
  loopback e os textos exatos; a identidade e o perfil são rechecados antes e depois da
  inferência.
- **Perfis em nuvem (`openai` e `nvidia`) (Fase 5a):** escolha sempre explícita (nunca
  padrão automático). Como enviam os textos selecionados (até 6.000 caracteres por fonte)
  e a pergunta/critérios **para fora do computador**, a prévia exige alerta explícito,
  endereço HTTPS fixo do provedor, aviso de que a chave fica somente no cofre do sistema
  deste projeto e exibição dos textos exatos por fonte antes de confirmar.
- A chave de API só é lida no cofre do sistema dentro do subprocesso isolado
  (`research_synthesis_worker`) pelo vínculo exato do workspace ativo; mudar de projeto,
  alterar o perfil ou editar fontes invalida a aprovação antes de qualquer envio.
- Uma única chamada sem streaming, sem ferramentas, sem proxy e sem redirecionamento (até
  2.048 tokens de saída e prazo de 75 s para perfil), sem fallback para IA local nem retry
  automático. Recusas HTTP 4xx antes de concluir são `failed`; falhas de rede, timeout ou
  resposta inválida/sem citação literal após tentativa de envio viram `uncertain` e todo
  resultado parcial é descartado.
- Comparação em tabela usa o mesmo caminho, com o prompt e o esquema da comparação; a
  síntese fica disponível com qualquer modelo local habilitado ou perfil do projeto.

O servidor externo ou provedor cloud é uma fronteira separada com suas próprias políticas de
retenção e cobrança. Perfis cloud reais, cofre nativo com chaves reais, Ollama/llama.cpp
reais e a GUI nativa Tauri ainda não foram validados neste computador; o worker foi
exercitado contra adaptadores HTTP e cofre sintéticos.

Há um único trabalho de pesquisa **ou** síntese por vez. O subprocesso de síntese
tem deadline/watchdog independente de 90 segundos e é encerrado ao cancelar.
O Ollama pode continuar uma geração já recebida após a conexão ser encerrada:
nesse caso o estado é `uncertain`, nunca repetição automática. **Descartar
revisão/cancelar e manter fontes** revoga aprovações e preserva as leituras para
uma nova revisão manual. O descarte completo, saída do painel, reinício e
restauração limpam páginas/sínteses; não há retomada de consentimento pelo histórico.

Pergunta, textos e resultado ficam só em RAM, sem novo arquivo/schema/backup.
Auditoria registra estado e resumo genérico da operação, não o conteúdo enviado.
Testes com modelo/IPC falsos cobrem seleção, cortes, citações/trechos inválidos,
capacidade indisponível, cancelamento, uso único, projeto e restauração; não
certificam qualidade de um modelo real nem a GUI nativa na máquina do usuário.

## Comparação entre páginas em tabela — terceira etapa

Na mesma seção, escolha **Comparar em tabela** para colocar de **duas a três**
páginas já lidas lado a lado, por até **quatro critérios** escritos por você (um
por linha, até 80 caracteres, sem duplicados) e um objetivo de até 1.000 caracteres.
É o equivalente à comparação de páginas do Jarvis 2.0: usa Ollama local, perfil
`ollama`/`llama_cpp` local ou perfil cloud revisado (com alerta explícito de saída do
computador e exibição dos textos exatos), com a mesma aprovação de uso único e os
mesmos limites de 6.000 caracteres por fonte da síntese. A prévia lista os critérios.

- **Células verificadas:** o modelo devolve, para cada fonte e critério, um valor e
  uma citação. O app só mostra o valor quando a citação (até 160 caracteres) existe
  **literalmente** no texto enviado e o valor está dentro dela, com borda de palavra
  (“10 GB” não vale dentro de “100 GB”). Caso contrário, a célula vira **Não
  informado**, sem a citação do modelo. Nenhum número é calculado nem convertido.
- **Tabela inteira ou nada:** linhas fora de ordem, critério alterado, campos extras,
  fonte desconhecida, chamada de ferramenta ou resposta sem **nenhum** valor
  verificado invalidam toda a comparação, sem exibir parcial nem repetir.
- **Recomendação é opinião:** só pode apontar uma fonte com ao menos um valor
  verificado, ou nenhuma, em até 800 caracteres, sem URLs, rótulos ou colchetes.
  Não autoriza compra, ação nem nova busca.
- **O que não prova:** uma citação literal não comprova veracidade, contexto nem
  preço vigente. Confira nas páginas, que continuam acessíveis na bibliografia.
- **Só RAM:** objetivo, critérios, textos e tabela não geram arquivo, nota, memória
  ou backup, e são limpos como a síntese. A auditoria guarda só o resumo genérico.

Não há navegador Playwright aqui: a comparação lê apenas páginas obtidas pela leitura
revisada de URL. Sessões de navegador com cliques, formulários e login seguem não
migradas; um servidor Playwright MCP pode ser cadastrado no [MCP local](LOCAL_MCP.md),
com revisão por chamada, sem vínculo especial de sessão.
