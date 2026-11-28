# Google Calendar e Outlook com revisão

Abra **Tarefas → Calendários externos — Google Calendar e Outlook**. Cada projeto
tem uma conexão por provedor, independente da agenda/lembretes locais. Não há
consulta, renovação de token, sincronização ou desbloqueio do cofre ao iniciar.
Não é necessário declarar variáveis de ambiente.

## Preparação (uma vez por aplicativo)

O Jarvis não distribui Client IDs compartilhados nem cria registros/consentimentos
nas contas do usuário. Registre seus próprios aplicativos e informe os dados no
painel. **Não envie credenciais pelo chat nem as versione.** Políticas de conta
corporativa podem exigir aprovação de administrador; não são contornadas.

### Google

1. No Google Cloud, habilite a **Google Calendar API** e configure a tela de
   consentimento. Se estiver em teste, adicione a conta como usuário de teste.
2. Crie um cliente OAuth do tipo **Desktop app**, não Web/SPA/mobile. Copie o
   Client ID para o painel. Se o aplicativo exigir Client secret na troca do
   código, informe o secret do cliente Desktop no campo protegido do Google.
3. O callback usa `http://127.0.0.1:<porta-efêmera>/oauth/callback`. O fluxo loopback
   ainda é suportado para Desktop; não use o fluxo OOB de copiar código.
4. Escolha somente leitura ou leitura/escrita, revise a conexão, prepare a
   aprovação e confirme. Use **Abrir login no navegador do sistema**, escolha
   a conta e confira o consentimento no Google. Retorne ao Jarvis.

Escopos: `openid email` para conferir a identidade mais
`https://www.googleapis.com/auth/calendar.events.readonly` ou
`https://www.googleapis.com/auth/calendar.events`. Eles podem conceder acesso a
eventos além do calendário principal; o adaptador do Jarvis restringe seus caminhos
a `calendars/primary/events` ou ao `calendars/<id-validado>/events` escolhido. Apps em teste podem ter refresh tokens de curta
validade (incluindo sete dias); consentimento/renovação podem exigir reconexão.

### Outlook / Microsoft 365

1. Registre um aplicativo no Microsoft Entra para **contas em qualquer diretório
   organizacional e contas Microsoft pessoais**. O adaptador usa a autoridade
   pública mundial `/common`; apps single-tenant e nuvens soberanas não estão
   cobertos nesta versão.
2. Em autenticação, configure **Mobile and desktop applications**, cliente
   público, com redirect `http://localhost/oauth/callback`. O fluxo usa porta
   efêmera: a exceção de correspondência de portas do Microsoft identity platform
   vale para `localhost`. Não cadastre como SPA nem crie secret de cliente Web.
3. Use permissões **delegadas** `User.Read` e `Calendars.Read` ou
   `Calendars.ReadWrite`; o fluxo solicita ainda `openid offline_access`. Não usa
   permissões de aplicativo/app-only. Administradores podem restringir consentimento.
4. Informe Application (client) ID no painel, escolha permissões e confirme a
   conexão revisada. Abra o login no navegador do sistema, escolha a conta e
   retorne. O adaptador só usa `/me/calendar/...`, `/me/calendars` e `/me/calendars/<id-validado>/...`, nunca endpoints de outros usuários.

## Dependências e cofre

Após atualizar um checkout existente, execute o setup reproduzível uma vez:

```sh
python scripts/dev.py setup --scope core
```

Ele instala extras fixados, incluindo `calendars` / `keyring==25.7.0`; não conecta
contas. Build/teste não lê cofre pessoal nem abre navegador. Windows usa o Windows
Credential Manager (`WinVaultKeyring`), Linux exige Secret Service/DBus e uma sessão
desbloqueável. macOS tem adaptador Keychain, mas não faz parte da matriz CI.
Sem backend seguro/disponível, a conexão falha; não há backend genérico, chaining,
arquivo de tokens, fallback em texto claro ou configuração `VITE_*`.

Tokens, refresh token, identidade e parâmetros do cliente ficam no cofre por
hash do caminho absoluto do projeto + provedor. Mover o projeto não transfere o
vínculo: reconecte no novo caminho. Entradas grandes são divididas em partes ASCII
de até 500 caracteres para respeitar o limite do cofre Windows. Manifesto protegido
reserva geração/partes antes de gravar; somente uma geração integral e verificada
vira ativa. Partes pendentes/aposentadas ficam rastreadas para limpeza/remoção.
Não há transação com o provedor ou garantia contra falha de energia/defeito do cofre.

Ao reabrir, use **Revisar carregamento da conexão salva** e confirme. Isso lê só
o cofre local; uma credencial expirada pode ser renovada apenas dentro de uma
consulta/alteração externa explicitamente aprovada. Não há renovação periódica ou
retry automático após 401/429/5xx. Falha durante rotação pode exigir reconectar.

**Esquecer conexão local** exige revisão e remove a conexão carregada e as gerações
rastreadas do cofre desse provedor/projeto. Não exclui eventos e **não revoga** a
permissão no Google/Microsoft. Revogue também nas páginas de permissões da conta
se não quiser mais acesso pelo aplicativo registrado. Uma nova conexão substitui
a salva desse provedor; para trocar uma conta já carregada, esqueça antes.

## Consultar e alterar

- Informe início/fim civis e fuso IANA. Há escolhas separadas de primeira/segunda
  ocorrência de horário de verão; lacunas são recusadas. A prévia mostra UTC.
- **Revisar consulta deste período**: até 31 dias, 50 eventos e 2 MiB de resposta.
  Indica paginação pendente, sem seguir links. Reduza o intervalo se parcial.
  Resultado em RAM por cinco minutos, sem inclusão na conversa, memória ou IA.
- **Revisar criação do evento**: título 1–200 caracteres, texto até 2.000, local
  até 300; duração positiva até sete dias. Sem participantes, repetição, chamada
  online ou lembretes configurados pelo Jarvis. Preferências/automações do provedor
  ainda podem emitir avisos próprios. Conteúdo externo é dado, nunca ferramenta.
- Para editar/excluir, primeiro confirme uma consulta e selecione um evento nela.
  ID arbitrário, consulta expirada e evento sem ETag não autorizam alteração.
  Somente eventos com horário, próprios, simples e sem convidados/reuniões/séries
  são editáveis; campos extensos ficam somente para consulta. All-day/ocorrências
  recorrentes/convites não são convertidos silenciosamente em eventos simples.
- Selecionar para editar preenche horários em **UTC**, explicitamente indicado.
  Confira antes de confirmar. Na edição, só campos realmente alterados são enviados
  no PATCH; descrição não modificada conserva sua formatação no provedor.
- Alterar/excluir inclui GET anterior, comparação da versão revisada e envio de
  `If-Match`, sem resolver conflitos automaticamente. Google documenta essa
  pré-condição; o adaptador Microsoft exige `@odata.etag` e envia o mesmo header.
  Seu comportamento real/atomicidade no Outlook ainda precisa de validação com
  conta real; não se presume garantia apenas pelos testes falsos.
- Criação/edição têm GET posterior dos campos enviados; exclusão tem GET posterior
  confirmando ausência (404/410). Resposta perdida, divergência, timeout, falha de
  cofre ou erro ao registrar resultado produzem recibo **incerto**, sem reenvio.
  Confira no provedor antes de preparar uma nova alteração.

### Outros calendários da conta (consulta e escrita revisada em editáveis)

Além do calendário principal, é possível consultar e — quando o provedor confirmar
permissão de edição — criar, alterar e excluir **eventos simples próprios** em outro
calendário da conta. Só a lista do Google pede um escopo novo, somente leitura (abaixo).

- **Outlook:** **Revisar lista de calendários da conta** (`GET /me/calendars`, até 50,
  só nome, ID e `canEdit`). Depois de confirmada, a lista aparece no seletor; o
  calendário padrão equivale ao principal. Um ID que não esteja na lista confirmada é
  recusado. Se `canEdit=true` e a conta for gravável, criar/editar/excluir eventos
  simples próprios fica habilitado após revisão; caso contrário (*fail-closed*),
  permanece somente consulta. Calendários compartilhados por outras pessoas só
  aparecem se o Graph os devolver com a permissão atual (`Calendars.Read` /
  `Calendars.ReadWrite`).
- **Google (fase 15.3):** **Revisar lista de calendários da conta** lê
  `users/me/calendarList` (até 50, só nome, ID, principal e `accessRole`), com o escopo
  **`calendar.calendarlist.readonly`**, que só lê a lista e passou a ser pedido ao conectar.
  Contas conectadas antes desta versão não têm esse escopo: o Google recusa e o Jarvis
  pede para reconectar (nada mais muda). Com a lista confirmada, o seletor mostra os
  calendários e `writer`/`owner` libera a escrita revisada. Sem a lista, continua valendo
  informar o **ID do calendário** (por exemplo `equipe@group.calendar.google.com`) no
  campo da consulta; o escopo `calendar.events` cobre os calendários a que a conta tem
  acesso. O ID é validado
  (`[A-Za-z0-9_.@#+-]`, sem `..`, 3–200 caracteres) e vai codificado no caminho. Na
  resposta da consulta, o adaptador verifica `accessRole`: somente `writer` ou
  `owner` (com conta gravável) liberam criação, edição e exclusão revisadas de
  eventos simples próprios naquele snapshot; `reader`, `freeBusyReader` ou papel
  ausente mantêm o calendário somente para consulta.
- **Limites preservados:** mesmo em calendários secundários editáveis, **não** há
  resposta a convites (RSVP), leitura ou edição de ocorrências/séries nem escrita em
  eventos sem ETag ou de outros organizadores. A lista/permissão fica **só em
  memória** por cinco minutos, nunca vai ao histórico (`external-calendars.json`), ao
  backup nem à auditoria, e todas as URLs continuam conferidas contra padrão fechado
  sem seguir links nem permitir path traversal.

### Editar uma ocorrência de série

Eventos de uma série recorrente aparecem na consulta como **ocorrências** (Google:
instâncias expandidas; Outlook: `occurrence`/`exception`). Se a ocorrência é sua, tem
horário, não tem participantes, reunião online nem cancelamento e traz ETag, ela pode ser
**alterada** (título, descrição, local, início, fim) pelo mesmo ciclo revisar → aprovar →
confirmar das alterações simples.

- **Só aquela ocorrência.** A revisão mostra "Altera SOMENTE esta ocorrência da série". O
  PATCH vai para o ID da própria ocorrência, com a ETag dela e só com os campos que você
  mudou; o evento-mestre e as demais ocorrências nunca são lidos nem escritos pelo Jarvis.
  Mudar o horário cria, no provedor, uma exceção daquela ocorrência.
- **Excluir só esta ocorrência (fase 15.3):** **Revisar exclusão só desta ocorrência** envia
  `DELETE` para o ID da ocorrência, com a ETag dela, depois de reler e conferir que ela está
  igual à revisada. A série e as outras ocorrências continuam; a verificação posterior aceita
  `404/410` ou, no Google, a instância marcada como cancelada.
- Mudar a regra de repetição ou os horários da série continua indisponível; a série inteira
  só muda em texto ou é excluída inteira, como descrito abaixo.
- Mestres de série, ocorrências de outros organizadores, com convidados/reunião, de dia
  inteiro, cancelados, sem ETag ou de calendários não principais continuam somente consulta.
- Releitura anterior igual à revisada, releitura posterior comparando os campos enviados e
  recibo incerto sem reenvio valem como nas demais alterações.

### Editar a série inteira (só texto)

Para alterar **toda** a série recorrente, o Jarvis primeiro precisa mostrar o que existe hoje
no evento-mestre, então são duas etapas revisadas:

1. **Revisar leitura da série** (na ocorrência escolhida de uma consulta confirmada): lê o
   mestre pelo ID da série (`GET`, só leitura) e o guarda **só em memória por cinco minutos**,
   sem histórico, backup nem auditoria de conteúdo. A tela mostra título, descrição, local, o
   horário do mestre e a **regra de repetição em texto, somente leitura**.
2. **Revisar alteração da série (só texto)**, presa a essa leitura: aceita **título, descrição
   e local**. Horários e regra de repetição **não podem ser enviados**: o serviço usa os do mestre
   lido, o adaptador não os põe no PATCH e a releitura posterior falha se o horário ou a regra
   tiverem mudado. Sem nenhum campo alterado, nada é enviado.

- **Versão:** GET anterior igual ao mestre lido e revisado, `If-Match` com a ETag do mestre
  (Google), GET posterior comparando título, texto, local, horário **e regra**; divergência,
  perda de resposta ou erro é recibo **incerto**, sem reenvio. A leitura é descartada ao alterar.
- **Quem pode:** séries suas, com horário, sem participantes, reunião online ou cancelamento,
  com ETag; só na consulta do calendário principal e com conta de leitura/escrita.
- **Limite do provedor:** ocorrências que já tinham sido alteradas à parte podem manter os seus
  próprios valores; como cada provedor trata essas exceções não foi validado com contas reais.
- Histórico/auditoria registram só as ações `series` e `update`, o estado e o ID remoto.

### Criar evento com convidados (fase 15.4)

É o **único caminho que manda e-mail a outras pessoas**, por isso a revisão é reforçada:

- Em **Convidar pessoas (envia e-mail a elas)**, informe de 1 a 20 e-mails, um por linha, e
  **digite de novo quantos são**. Sem o número exato, a revisão nem é preparada. Endereços
  inválidos, repetidos ou o da própria conta são recusados.
- A revisão abre com **"ATENÇÃO — ENVIA CONVITE POR E-MAIL A N PESSOA(S)"** e lista **cada
  endereço**, além do título, horário, local e descrição que eles vão ver.
- Só no **calendário principal** e com conta de leitura e escrita. No Google o evento é criado com
  `sendUpdates=all`; no Outlook, o Graph envia o convite sempre que o evento tem convidados
  (tipo "obrigatório").
- Releitura posterior confere título, horário, local, descrição **e a lista de convidados**;
  divergência, perda de resposta ou erro é recibo **incerto**, sem reenvio, e o convite pode já ter
  saído. Não há cancelar envio pelo Jarvis.
- Depois de criado, o evento tem convidados e fica **somente consulta** por aqui: alterar, excluir
  ou remover convidados continua só no site do provedor (assim nenhuma mudança avisa as pessoas
  sem você ver).
- O histórico registra só a ação `invite`, o estado e o ID remoto; os e-mails não vão ao histórico,
  ao backup nem à auditoria.

### Excluir a série inteira (fase 15.3)

Depois da **leitura da série**, **Revisar exclusão da série inteira** prepara um `DELETE` do
evento-mestre, preso àquela leitura. A revisão avisa em destaque que **todas as ocorrências,
passadas e futuras, somem**. Vale para as mesmas séries que podem ser editadas (suas, com
horário, sem convidados nem reunião, no principal, conta gravável). GET anterior igual ao
mestre lido, `If-Match` com a ETag e GET posterior (`404/410` ou série cancelada no Google);
qualquer divergência é recibo incerto, sem reenvio. Não há desfazer.

### Sincronização incremental do calendário principal (fase 15.3)

**Revisar sincronização do principal (incremental)** usa o período do formulário (até 31 dias)
e é **só leitura** (vale também para contas somente leitura):

- A primeira confirmada faz uma **leitura completa** do período, em até 4 páginas no Google
  (`events.list` com `singleEvents`) ou 20 no Outlook (`calendarView/delta`), no máximo 500
  eventos. Ela termina com um token do provedor (`nextSyncToken` ou `$deltatoken`).
- As seguintes, no **mesmo período e na mesma sessão**, mandam só o token e recebem **só as
  mudanças** (novos, alterados, cancelados/removidos), aplicadas a uma cópia em memória. A tela
  mostra quantos eventos entraram, mudaram e saíram.
- **Nada é persistido:** token e cópia ficam só na memória da sessão, nunca no histórico, no
  backup ou no JavaScript (a prévia omite o token). Reiniciar o app, trocar o período,
  desconectar ou escrever no calendário recomeça com uma leitura completa.
- Token recusado pelo provedor (Google `410`, Outlook `400`) apaga a cópia e avisa; a próxima é
  completa. Limite de páginas ou de eventos atingido devolve resultado **parcial**, sem token.
- Dos links do provedor (`nextLink`/`deltaLink`) o Jarvis guarda **só o valor do token**; a URL
  é sempre montada no próprio host fixo, nunca seguida.
- O resultado vira a consulta da tela (até 50 eventos, 5 minutos), e serve para editar,
  comparar com a agenda local e o resumo do dia, como uma consulta comum. Não há webhook nem
  escrita na agenda local; a leitura automática só existe pelo opt-in abaixo.

### Sincronização em segundo plano, opt-in (fase 15.5)

Em **Sincronização em segundo plano (opcional)**, uma única revisão confirmada arma leituras
automáticas do **calendário principal** daquela conta, sem nova confirmação a cada leitura:

| Escolha | Limite |
| --- | --- |
| Janela | 1 a 14 dias a partir do momento em que você arma (fixa) |
| Intervalo | 15 a 240 minutos |
| Prazo | 1 a 72 horas |
| Teto de leituras | 1 a 48 |

- Cada leitura é a mesma **sincronização incremental só leitura** acima. Nada é escrito no
  provedor nem na agenda local; contas somente leitura também podem armar.
- Armar não lê nada. A primeira leitura acontece no próximo ciclo do core; uma leitura nunca
  roda junto de outra operação de calendário.
- **Só nesta sessão:** a autorização fica na memória. Fechar o app, trocar ou desconectar a conta,
  descartar as revisões, atingir o prazo ou o teto **encerra**. **Qualquer falha** também encerra,
  sem nova tentativa; o painel mostra o motivo e é preciso armar de novo.
- **Parar agora** não pede confirmação (`POST /v1/calendars/background-stop`).
- Leituras automáticas não entram no histórico de operações (`external-calendars.json`), que é
  para efeitos; cada leitura e o encerramento aparecem no registro de execução como automáticas,
  só com as contagens.
- O resultado atualiza a consulta da tela e fica válido até a próxima leitura prevista, então o
  [resumo do dia](PRODUCTIVITY.md#fontes-externas-no-resumo-e-no-foco-fase-152) e a comparação com a
  agenda local usam dados frescos sem você consultar de novo.

### Responder a convites (RSVP)

Em eventos que **você recebeu** como convidado, a consulta mostra "Convite
recebido · sua resposta: sem resposta / aceito / talvez / recusado" e botões para
as outras respostas. É o mesmo ciclo **revisar → preparar aprovação → confirmar**,
selecionando um evento de uma consulta confirmada e ainda válida.

- **Só a sua resposta muda.** Nada de organizador, convidados, e-mails ou contatos é
  lido para a tela nem alterado. No Google, o PATCH reenvia a lista de participantes
  exatamente como foi lida, trocando apenas `responseStatus` da sua própria entrada
  (o provedor exige a lista inteira); no Outlook usa as ações dedicadas
  `accept`, `tentativelyAccept` e `decline`, sem comentário.
- **Avisar o organizador é escolha explícita e começa desligada.** A revisão diz se
  o pedido leva `sendUpdates=all`/`sendResponse=true` (aviso ao organizador) ou
  `none`/`false`. Mesmo sem aviso, o provedor pode mostrar a sua resposta a ele.
- **Quando não aparece:** eventos seus (organizador), cancelados, rascunhos, sem a
  sua entrada de participante, com mais de 200 convidados ou com resposta
  desconhecida. Também não responde se a conta é só de leitura, nem para repetir a
  resposta que já está registrada.
- **Versão e verificação:** como em alterar/excluir, há GET anterior igual ao
  revisado, `If-Match` com a ETag (Google) e GET posterior comparando a nova resposta
  e id/título/horário. Resposta perdida, recusada, divergente ou fora do formato é
  recibo **incerto**, sem reenvio. A fila de consulta é invalidada ao responder.
- **Ocorrências de séries:** a resposta vale para o item exatamente como a consulta o
  listou (uma ocorrência expandida, no Google; o item listado, no Outlook). Não há
  resposta "a todos os eventos da série", nem comentário, nem proposta de novo horário.
- Histórico/auditoria registram só a ação `respond`, o estado e o ID remoto, nunca o
  conteúdo. Versões anteriores do aplicativo podem rejeitar um histórico que já
  contenha `respond`.

### Reconciliação somente leitura com a agenda local

Depois de confirmar uma consulta de eventos externos, **Comparar com a agenda local
(somente leitura)** (`GET /v1/calendars/reconcile`) cruza o snapshot remoto em RAM
com os compromissos agendados (`scheduled`) da [agenda local](LOCAL_AGENDA.md) no
mesmo intervalo, **sem rede, sem escrita em disco e sem sincronização em segundo
plano**:

- **Correspondentes:** título normalizado igual e diferença de horário menor que
  60 s.
- **Conflitos:** mesmo título em horários diferentes (`horario_diferente`) ou mesmo
  horário com títulos diferentes (`titulo_diferente`). **Conflitos nunca são
  sobrescritos automaticamente** em nenhum dos lados.
- **Só no calendário externo:** eventos com horário, futuros e título de 1–200
  caracteres oferecem **Revisar importação para a agenda local**, que apenas
  prepara a revisão padrão da [agenda local](LOCAL_AGENDA.md) (sem executar até
  aprovação e confirmação explícitas). Eventos de dia inteiro ou já passados não
  recebem sugestão automática.
- **Só na agenda local:** quando a conta e o calendário selecionado permitem
  escrita, oferecem **Revisar envio para o calendário externo**, preparando uma
  proposta revisada de evento simples em UTC (duração de 1 hora); compromissos
  recorrentes avisam que o envio cria apenas um evento simples.

Uma tombstone Google (`status=cancelled`, mesmo ID) também confirma exclusão.
O modo somente leitura é imposto pelo Jarvis mesmo se um consentimento anterior
fizer o provedor retornar escopos mais amplos; ele não reduz/revoga esses escopos
na conta. O client secret digitado passa pelo campo protegido/IPC e por RAM,
é limpo do formulário após preparar a revisão e não é retornado na prévia.

Todas as ações seguem **revisar → preparar aprovação → confirmar somente esta
operação**. Conectar/carregar conta não autoriza consultar eventos; consultar não
autoriza escrever. Cada provedor tem sua capability, e configuração de contas usa
capability própria. A prévia sela conta, modo, datas, conteúdo e evento/versão,
expira em até cinco minutos e a aprovação é de uso único. Token de aprovação e
URL/token do core ficam no Rust, não no JavaScript.

## Trabalho, falhas, dados e backup

Um trabalho de calendário por vez por projeto. A API permanece disponível. O
callback fica aberto por até cinco minutos, somente em loopback, com PKCE S256,
state aleatório, Host/caminho exatos e recusa de parâmetros duplicados. Nenhum
código/token é ecoado na resposta do callback ou em logs. O login usa navegador
do sistema, nunca WebView de senha; o proxy nativo abre só hosts/caminhos OAuth fixos.

Chamadas de cofre/token/API usam subprocessos com limite de 25s no pai e watchdog
de 22s no filho, entrada/saída privadas, limites de tamanho, TLS e sem redirects
ou repetição. OAuth espera entre essas etapas; não é um deadline global de 25s
para o login. Cancelar mata o subprocesso atual e impede próximas etapas, mas não
desfaz envios, consentimentos ou gravações já realizados. Um filho órfão após matar
o core termina no watchdog. Fechar o painel descarta prévias/consultas e cancela
trabalho ativo; conexões carregadas ficam em RAM até esquecer/trocar projeto/fechar.

`external-calendars.json` v1 guarda somente até 100 operações: ID, provedor, ação,
estado, data e ID remoto (ou ID/transactionId de tentativa de criação). Até 512 KiB,
validação, temporário único/troca atômica/releitura. A reserva `claimed` é gravada
antes de qualquer operação de cofre/rede; interrupção vira `uncertain` no reinício,
nunca reenvio. ID estável de criação Google e transactionId Outlook reduzem riscos,
mas não são promessa de exatamente uma execução nem mecanismo de retry do Jarvis.

Histórico/IDs entram no backup ZIP em texto simples; tokens/cliente secreto e
eventos consultados não. Auditoria tem resumo genérico e estado, sem conteúdo do
evento, conta ou tokens. **Excluir histórico local** exige confirmação, não desfaz
eventos e pode apagar evidências de incerteza: confira o provedor primeiro. Após
100 registros, revise/exclua histórico para liberar espaço.

Restore é bloqueado durante trabalho/login. Uma tentativa válida de restore
descarta conexões/prévias em RAM; não lê/apaga/restaura o cofre. ZIP antigo sem o
arquivo restaura histórico vazio; versão antiga pode rejeitar esse membro novo.
Nenhum ZIP reativa autorização. Arquivo inválido é preservado e impede ações de
calendário sem derrubar o restante do core.

## Verificação e limites de paridade

Regressões offline usam cofre e provedores sintéticos: dois adaptadores, callback
real somente em loopback, PKCE/state/Host, permissões, consultas, versões, CRUD,
cancelamento, token rotation, partes do cofre, reserva antes de efeito, reinício,
autenticação/projeto e backup sem segredos. Chromium com IPC falso valida UX; isso
não valida login real, permissões da organização, comportamento do ETag Microsoft,
notificações do provedor, cofre nativo ou GUI Tauri. CI compila Rust Linux/Windows.
Não foi criada conta/aplicativo OAuth nem consultada agenda pessoal para testar.

Paridade permanece **parcial** (Fase 3 concluída no código e testes offline):
calendário principal, eventos simples, resposta a convites recebidos, consulta e
escrita revisada de eventos simples próprios em outros calendários editáveis,
edição de uma ocorrência de série e da série inteira (só texto), e reconciliação
somente leitura com importação/envio revisados junto à agenda local. Continuam fora:
listagem de calendários no Google, RSVP/séries em calendários secundários, excluir
ocorrência/série, mudar horários/regra da série, delta/webhooks/serviço em
background, convites criados pelo Jarvis (sem participantes), escrita recorrente ou
all-day e execução por modelos. Contas reais, cofre nativo, comportamento real de
`canEdit`/`accessRole`, `If-Match` do Graph, notificações e GUI nativa precisam de
validação manual no Windows/Linux.

Referências oficiais consultadas:

- [Google OAuth Desktop](https://developers.google.com/identity/protocols/oauth2/native-app)
- [Google ETags/If-Match](https://developers.google.com/workspace/calendar/api/guides/version-resources)
- [Google Events update](https://developers.google.com/workspace/calendar/api/v3/reference/events/update)
- [Microsoft OAuth code/PKCE](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow)
- [Microsoft loopback redirects](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url)
- [Graph calendarView](https://learn.microsoft.com/en-us/graph/api/calendar-list-calendarview?view=graph-rest-1.0)
- [Graph criar evento](https://learn.microsoft.com/en-us/graph/api/user-post-events?view=graph-rest-1.0)

## Alterar ou cancelar uma reunião que você organiza (fase 16.1)

Um evento do calendário principal que **você organiza** e que tem convidados agora pode ser alterado (título,
descrição, local, horário) ou excluído. Como o provedor avisa cada convidado por e-mail, a revisão é reforçada:

- A consulta mostra a lista de convidados só dos eventos que você organiza (nunca de convites de outras pessoas).
- Para revisar, marque que os convidados serão avisados e digite o **número exato** de convidados.
- A revisão começa com **ATENÇÃO — ALTERA (ou CANCELA) A REUNIÃO E AVISA POR E-MAIL N PESSOA(S)** e lista cada
  endereço.
- A lista de convidados nunca muda por aqui: a releitura confere que é a mesma; se mudou, o recibo é incerto.
- Google recebe `sendUpdates=all` só neste caminho; o Outlook avisa os convidados sozinho.
- Fora: séries, reuniões online (Meet/Teams), calendários não principais e eventos com mais de 20 convidados.
- Com ETag, releitura antes e depois e recibo incerto sem nova tentativa.

## Autonomia

Com o grupo Calendários externos ligado em Sistema → Autonomia (desligado por padrão), criar, alterar, convidar e
responder pelo painel acontecem sem o segundo clique, dentro do teto por hora e com registro. Excluir, conectar,
sincronizar e apagar histórico continuam pedindo confirmação. Veja [Autonomia por nível](AUTONOMY.md).
