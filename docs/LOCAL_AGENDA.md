# Agenda local com revisão

Em **Tarefas → Agenda — compromissos, horários e lembretes**, crie compromissos
únicos ou semanais. A data inicial precisa pertencer aos dias selecionados.
Informe mensagem, data/hora e fuso IANA (ex.: `America/Sao_Paulo`). O navegador
sugere o fuso; ele permanece visível e editável. Horários inexistentes em mudanças
de horário de verão são recusados. Para horários que ocorrem duas vezes, escolha
primeira/segunda ocorrência; a prévia mostra o offset.

O fluxo é **revisar → preparar confirmação → confirmar alteração**. A prévia
mostra mensagem integral, data com offset, fuso e recorrência. O core sela esses
dados em memória por cinco minutos; a proposta usa apenas ID/hash e aprovação
de uso único, guardada no Rust. Editar exige descartar a revisão anterior.
Interpretar um comando não salva nem entrega lembretes.

## Comandos do 2.0

Abra “Comando por texto ou voz já transcrita”. Escreva ou copie o texto revisado
do campo da Conversa após usar a transcrição existente. Não há escuta contínua,
detecção de intenção na conversa geral nem nova captura de áudio. O parser é
determinístico, sem IA. Exemplos:

- `minha agenda` / `listar compromissos` (somente consulta);
- `criar compromisso beber água em 2 minutos` / `criar lembrete beber água daqui a quinze minutos` / `me lembre de ligar em meia hora` (aceita números falados em pt-BR, *meia hora*, *uma hora e meia* e *um quarto de hora*);
- `criar timer 5 minutos` / `criar timer dez minutos` (atalho: vira `criar compromisso Temporizador de N unidade em N unidade`,
  com a mesma revisão e os mesmos limites; ver [utilitários](SYSTEM_UTILITIES.md));
- `criar compromisso revisar agenda toda segunda às 09:00`;
- `criar compromisso revisar agenda todo dia às 09:00` / `dias úteis às 09:00`;
- `criar compromisso reunião para 2030-02-01 às 14:00` ou `lembrete reunião amanhã às nove e meia` (também `ao meio-dia`, `à meia-noite`, `às N horas`);
- `cancelar compromisso reunião`;
- `adiar compromisso reunião em 2 horas`;
- `reagendar compromisso reunião para 2030-02-02 às 15:00`;
- `retomar compromisso revisar agenda` (próxima ocorrência semanal).

Nomes precisam corresponder exatamente e ser únicos; em caso de ambiguidade,
use o ID exibido (ou prefixo único de pelo menos seis caracteres). Nenhum alvo
é escolhido por similaridade. Novos compromissos usam o fuso selecionado;
alterações preservam seu fuso original. Reagendar altera o horário civil da série;
adiar altera somente a próxima entrega, preservando a recorrência. Reagendar uma
série exige uma data compatível com os dias selecionados.

## Entrega e recuperação

A confirmação autoriza **somente um lembrete na caixa de entrada local**, em
Produtividade, por ocorrência. O projeto precisa permanecer aberto no core.
Trocar de projeto ou fechar o aplicativo interrompe a verificação. Não há serviço
de background, comando de sistema ou mensagem externa gerados por esta agenda.
Opcionalmente, você pode ativar em **Sistema → Notificações** a leitura por voz
local via Piper para novos lembretes entregues depois que a opção for ligada
(ou ouvir cada item manualmente em **Produtividade**). Notificações de tarefas são outro recurso.

O loop serial verifica horários aproximadamente a cada meio segundo. Atraso de
até 60 segundos permite entrega; acima disso, ou ao reiniciar com data já vencida,
o compromisso fica **perdido**, sem emissão retroativa. Uma série perdida também
para até revisão explícita. A recorrência preserva horário civil no fuso;
datas em lacunas de horário de verão são puladas sem compensação. O relógio
do computador é a referência.

O core persiste a reserva antes de escrever na caixa. Entrega interrompida,
erro da caixa ou falha ao persistir seu resultado fica **incerta**, sem repetição
automática. Confira caixa e histórico antes de reagendar ou retomar: uma nova
autorização pode gerar novo lembrete. Não há transação entre os dois arquivos
nem garantia de durabilidade após falha de energia. Cancelar/excluir não apaga
itens entregues. Excluir um registro agendado exige cancelar antes, também com
revisão e confirmação.

## Persistência e limites

`agenda.json`, versão 1, pertence ao projeto ativo e participa do backup ZIP.
Mensagens/datas estão em texto claro no arquivo e no backup. A auditoria usa
resumos sem a mensagem e não persiste tokens. Restauração descarta prévias e
aprovações e recupera datas antigas como perdidas, sem novas entregas.
Arquivo inválido é preservado; somente a agenda fica degradada.

Limites: 100 compromissos; 200 caracteres por mensagem; 100 entradas de histórico
por compromisso; arquivo de até 2 MiB; 10 prévias simultâneas válidas por cinco
minutos. Intervalos relativos: positivos, até 366 dias. Exclusão explícita de
registros terminais libera espaço. IDs/revisões impedem sobrescrever alterações
concorrentes. `tzdata` está fixado no lock Python para suportar fusos no Windows.

## Verificação e fronteiras

`test_agenda.py` e `test_agenda_api.py` cobrem prévia sem escrita, confirmação
única, hash/expiração, deduplicação, revisão obsoleta, isolamento, recorrência/DST,
reserva antes do efeito, entrega incerta, reinício, backup, autenticação e
degradação de arquivo inválido. Usam projetos temporários e relógio injetado,
sem contas, modelos, microfone ou dados pessoais. CI Linux/Windows não substitui
validação da GUI nativa.

Nesta entrega foram adicionados 27 casos (20 domínio + 7 API), totalizando
170 testes Python. Verificação local Linux: `scripts/dev.py check --scope core
--tests` e `--scope frontend --tests` passaram; TypeScript/Vite e 14 testes Node.
Ruff completo passou nos três arquivos Python novos. Uma checagem Chromium com
IPC simulado verificou prévia sem efeito, campos bloqueados, confirmação explícita
e ausência de overflow em 1280/390 px. Isso não valida Rust nem a GUI Tauri nativa;
a compilação Rust depende dos jobs Linux/Windows da CI antes de merge.

Esta entrega aproxima agenda/comandos do 2.0, **não completa toda a paridade**.
Google Calendar e Outlook estão na capacidade separada de
[calendários externos](EXTERNAL_CALENDARS.md), com OAuth e confirmações próprias.
Não sincroniza automaticamente com estes compromissos/lembretes locais.
