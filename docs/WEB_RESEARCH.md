# Pesquisa web com fontes — primeira etapa

Em **Pesquisa**, o usuário escolhe uma consulta ou URL. O recurso começa
desativado por projeto e não acessa a rede ao iniciar o core, consultar estado,
salvar preferências ou preparar prévia. Não depende de Ollama nem de um modelo.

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
autorização: não entram no roteador de comandos, memória, conversa ou Ollama.
Não há navegação recursiva, comparação/vigilância de páginas, formulários ou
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
