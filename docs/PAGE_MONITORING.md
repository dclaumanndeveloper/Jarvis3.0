# Monitoramento de páginas

Em **Pesquisa → Monitorar páginas**, cadastre URLs HTTPS públicas e compare novas
leituras a uma referência escolhida. O fluxo padrão é **manual**. Opcionalmente,
autorize uma programação finita nesta sessão/projeto aberto. Não há serviço com
app fechado, notificações Windows, IA ou retomada de rede ao iniciar. Alertas de
leituras programadas aparecem também na caixa local em Produtividade.

## Programação limitada (opt-in)

Após salvar uma referência e habilitar pesquisa externa, abra **Programação e
alertas na caixa local**: intervalo de 15 a 1440 minutos e quantidade de 1 a 24
leituras. Em **Revisar programação**, confira monitor, URL, limites e riscos,
prepare aprovação e confirme. Essa confirmação única autoriza somente a sequência
finita revisada; não significa autorização geral para ações de páginas. A primeira
leitura ocorre após um intervalo, nunca no cadastro ou na confirmação. A duração
máxima prevista é intervalo × quantidade (até 24 dias mantendo a sessão aberta).

O loop da API seleciona no máximo um worker de monitoramento por vez. Cada envio
consome uma ocorrência e persiste `running`/contador antes de iniciar DNS/HTTP.
Somente a conclusão verificada permite planejar o próximo intervalo. Não dispara
enquanto há prévia ou outro trabalho de monitoramento; se a
contenção ultrapassar 60s após o horário previsto, suspende como `missed`.
O relógio do computador é a referência; mudanças de relógio podem adiar ou perder
uma ocorrência. Não há compensação, burst ou recuperação retroativa.

Erro HTTP/rede, cancelamento ou efeito incerto param a sequência. Não transformam
erro em mudança. Fechar/trocar projeto e reabrir para programações: entradas
`scheduled` viram `stopped`, reservas `running` viram `uncertain`. Mesmo datas
futuras exigem nova revisão/autorização. Restauração (inclusive tentativa válida
que falhe) desarma a sessão; consentimentos do ZIP nunca reativam consultas.
Alterar cadastro/referência, pausar/excluir, ou alterar preferências de pesquisa
invalida a autorização. Retomar monitor não retoma programação. **Parar programação**
preserva referência e alertas. Durante leitura, use **Cancelar verificação**;
depois revise uma nova programação se desejar. Sair do painel descarta RAM e
cancela eventual leitura ativa; não para sequências que estejam apenas aguardando.

Diferenças geram um alerta na **Produtividade → Caixa de entrada**, sem Windows
toast, fala ou mensagens externas. Guarda somente nome local do monitor, data,
hash e orientação para abrir Pesquisa; não copia texto remoto, URL/query ou diff.
O texto completo continua temporário em RAM (5 min); referência nunca muda sozinha.
Uma nova leitura programada pode substituir a comparação temporária anterior,
inclusive de outro monitor. Abra/revise a comparação antes de preparar adoção;
uma prévia bloqueia novos envios. O alerta não é um arquivo do texto/diff original.
Alertas são deduplicados por monitor + hash da referência + hash da leitura, mesmo
após resolver/adiar. Resolver não apaga nem faz nova consulta. Até 100 alertas por
projeto; caixa cheia suspende a programação. **Revisar exclusão dos alertas de
páginas**, seguido de aprovação/confirmar, libera espaço removendo todos eles;
sem desfazer automático. Decisões de resolução antigas permanecem na produtividade:
o mesmo conteúdo, se voltar após exclusão, mantém sua decisão anterior.

`page-monitor-schedules.json`, versão 1, guarda programações, hashes/contador,
horários, estado e até 100 alertas em texto simples; não guarda corpos de páginas.
Até dez programações, arquivo limitado a 256 KiB, validação integral e gravação
temporária única com troca atômica, comparação e releitura. Não há transação
entre esse arquivo, auditoria e referências nem garantia contra falha de energia.
Falha de reserva impede rede; falha ao salvar resultado desarma a sessão e produz
recibo incerto, sem retry. Arquivo inválido é preservado; programação indisponível
não deve derrubar o core, leitura manual ou outras pendências da caixa.
O arquivo participa do ZIP; backups antigos sem ele restauram programação vazia,
versões anteriores do app podem rejeitar o novo membro. Não restaure ZIP novo em
versão antiga. Não é migração de agendamentos do Jarvis 2.0.
Além da validação do arquivo, cada autorização é selada em RAM e atualizada só
após reservas/resultados verificados. Editar contador, intervalo ou prazo no JSON
não amplia o consentimento: suspende a sequência. Estado gravado não é autorização.

## Fluxo de autorização

1. Informe nome e URL, use **Revisar cadastro**, **Preparar aprovação de
   monitoramento** e **Confirmar somente esta operação**. Isso grava apenas o
   cadastro; não acessa a página nem cria uma referência.
2. Para ler, habilite antes o acesso externo em **Pesquisa e síntese**. Volte a
   **Monitorar páginas** e escolha **Verificar mudanças agora**. A prévia mostra
   a URL e explica o GET externo; preparar a aprovação ainda não faz DNS/HTTP.
   Confirme para executar exatamente uma leitura.
3. A primeira leitura fica em RAM. Revise texto, título, data e indicador de
   corte. Só **Revisar adoção como referência** e sua nova confirmação gravam o
   texto no projeto. Nenhum conteúdo externo é adotado automaticamente.
4. Novas verificações são comparadas à referência salva. O resultado mostra
   dados anteriores/atuais, data de consulta e diferenças textuais (`+`/`-`).
   Mesmo após detectar alteração, a referência anterior permanece intacta.
5. Adotar a leitura atual substitui a referência, sem histórico de versões ou
   desfazer automático. Considere criar um backup antes. Descartar a leitura
   temporária preserva a referência salva.

**Pausar** preserva cadastro/referência e impede novas verificações manuais.
**Retomar** apenas libera o botão, não lê o site. Ambas as alterações exigem
revisão/confirmar. **Excluir monitor** exige confirmação e remove cadastro e
referência local; não altera notas, tarefas ou o site. Sem lixeira automática;
recuperação depende de backup. A referência pode ser consultada sem rede pelo
botão **Ver referência salva**.

## O que é comparado

Reutiliza o leitor de [pesquisa web](WEB_RESEARCH.md): HTTPS público/443, DNS
validado e IP fixado, sem proxy ambiente, cookies, login, redirecionamentos,
scripts, imagens, PDF ou recursos embutidos. Corpo até 512 KiB, texto extraído
até 12.000 caracteres, processo filho cancelável e deadline/watchdog de 20s.
O destino pode registrar IP e URL; cancelar não desfaz envio já ocorrido.

O hash compara título, texto extraído, indicador de corte e versão do extrator.
A data de consulta não entra no hash: ler o mesmo texto em outro horário não
gera mudança artificial. Troca de versão do extrator é identificada separadamente
para não sugerir equivalência de cobertura. O diff é feito em linhas de até
100 caracteres e sua prévia é limitada a 16.000 caracteres, com aviso de corte.
Os dois textos extraídos continuam disponíveis para revisão.

**Texto igual não comprova que a página inteira não mudou.** O extrator pode
omitir menus, conteúdo dinâmico e mudanças de layout. Se a leitura for cortada,
mudanças além do trecho não são detectadas. O painel mostra títulos e limites;
não há interpretação semântica ou alegação de fatos verificados. Erros HTTP,
bloqueios e falhas de rede não viram alertas de mudança nem referências vazias.
Conteúdo da página é exibido como texto, nunca HTML executável/instrução para
ferramentas, memória, conversa ou Ollama.

## Limites, persistência e privacidade

- Até dez cadastros por projeto, uma URL canônica por cadastro (inclusive quando
  pausado), nome de 1–100 caracteres e URL pública até 2.048 caracteres.
- Um trabalho de monitoramento por vez, manual ou programado. A pesquisa/síntese
  tem seu próprio worker limitado; não há agendador global de ferramentas.
- Até duas prévias de cinco minutos e dez aprovações pendentes. Leitura candidata
  também dura até cinco minutos; a revisão de adoção não estende sua validade.
  Expiração exige nova verificação/revisão, sem tentativa automática.
- Aprovações ficam seladas em RAM, com hash dos dados, cadastro/referência e
  preferências relevantes. Mudanças nos cadastros, pesquisa, candidato ou estado
  invalidam propostas anteriores. A confirmação tem uso único.
- Sair desta área, trocar projeto, reiniciar ou restaurar backup descarta
  leituras/revisões em RAM. **Cancelar verificação** encerra o processo e preserva
  os dados já salvos. Um envio iniciado pode continuar no destino ou, se o core
  for morto, no filho até seu watchdog: trate o recibo como `uncertain`.
- Não há persistência de todas as verificações nem retomada de leituras. A data
  salva é a da leitura adotada, não uma promessa de última checagem automática.

`page-monitors.json`, versão 1, contém `{version, monitors}`. Cada cadastro tem
ID, nome, URL, estado, revisão, criação e referência opcional. A referência tem
título/texto, SHA-256, data, corte e versão do extrator. Limite de 1 MiB com
leitura limitada e validação integral; gravação temporária com substituição
atômica e rechecagem da versão. Arquivo inválido/symlink é recusado sem reparação
ou sobrescrita silenciosa, degradando somente esta capacidade.

**URLs e referências adotadas ficam em texto simples e entram no ZIP.** Não
cadastre URLs com tokens/segredos nem adote conteúdo sensível sem considerar
essa retenção. Auditoria guarda estado/resumo/domínio, sem texto da página ou
query completa da URL. Cadastros/referências pertencem somente ao projeto atual.
Backups antigos sem o novo arquivo são aceitos e restauram lista vazia; versões
anteriores do app não reconhecem esse membro em ZIPs novos. Atualize antes de
importar. Restore é bloqueado enquanto há verificação ativa e invalida o
consentimento temporário após sucesso. Nenhuma leitura é retomada ao restaurar.

## Recibos e verificação

Cadastro/pausa/retomada/exclusão/adoção só são `confirmed` após gravação verificada.
Falha durante tentativa de gravação é `uncertain`, não promessa de ausência de
efeitos. Verificação retorna `dispatched` ao iniciar e outro recibo ao comparar
o texto; isso não significa que a referência mudou. Clique duplo é bloqueado e
resposta perdida desabilita nova confirmação; confira estado/auditoria antes de
preparar outra operação.

Testes sintéticos cobrem autorização, uso único, URL duplicada/inválida, limites,
hash/expiração, dados alterados, pausa, comparação sem adoção, cancelamento,
falhas, backup e projeto. Chromium com IPC falso cobre o fluxo em desktop/tela
estreita, conteúdo remoto como texto e resultado incerto sem retry. Sites reais,
fidelidade de cada extrator e GUI nativa continuam sujeitos à validação na máquina
do usuário. Testes adicionais de programação usam relógio controlado para
reserva antes da rede, orçamento, reinício/restore, atraso, consentimento alterado,
deduplicação, cancelamento e falhas de gravação. A paridade com o Jarvis 2.0
permanece parcial: sem serviço com app fechado, vigilância irrestrita, navegador
autenticado ou automação de formulários.
