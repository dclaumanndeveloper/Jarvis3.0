# Monitoramento manual de páginas

Em **Pesquisa → Monitorar páginas**, cadastre URLs HTTPS públicas e compare novas
leituras a uma referência escolhida. Esta fase é **manual**, sem agendamento,
checagem ao iniciar, notificações Windows, monitoramento em segundo plano ou IA.
O alerta de mudança aparece somente no painel após uma verificação autorizada.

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
- Um trabalho de monitoramento por vez. A pesquisa/síntese tem seu próprio
  worker limitado; esta fase não cria um agendador global nem dispara ambos.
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
do usuário. A paridade com o Jarvis 2.0 permanece parcial: sem checagens
agendadas, vigilância autônoma, navegador autenticado ou automação de formulários.
