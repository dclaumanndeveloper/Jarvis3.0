# Apple Saúde — importação e consultas locais

Em **Saúde → Apple Saúde — XML/ZIP local**, selecione por caminho absoluto
o `export.xml` ou o ZIP exportado do Apple Saúde. Não há acesso à conta Apple,
ao telefone, à rede ou à IA para ler medições. Nenhum dado pessoal real foi
usado nesta implementação.

## Parser opcional

O parser `defusedxml` 0.7.1 é opcional. Se estiver ausente, **Revisar instalação
do parser → Confirmar** autoriza baixar o pacote do PyPI e instalá-lo no Python
do aplicativo. Essa ação usa rede, mas não envia exportações nem medições.
Instalação pode ser cancelada e tem prazo de 180 segundos. Falha não impede
o core ou o importador JSON/CSV de funcionar. O extra Python `health` declara
a mesma dependência para quem administra o ambiente externamente.

## Prévia e confirmação

**Preparar prévia local** lê todo o export em uma thread, cria um estágio SQLite
temporário privado e mostra contagens por tipo, repetições, itens já presentes
e grupos de treinos conflitantes. Ainda não grava o histórico.

**Revisar gravação da prévia → Confirmar** autoriza somente aquele estágio
validado, identificado por um token efêmero. Alterar o arquivo original não muda
o conteúdo aprovado. Descartar a prévia invalida autorizações antigas. Fechar o
core elimina a autorização, nunca a restaura do disco.

O primeiro recibo é de **despacho**, não de importação concluída. O painel
mostra o resultado final e um recibo separado é encaminhado à auditoria pelo
loop serial do core. Não são registrados XML, medições ou atributos na auditoria.

## Segurança, limites e cancelamento

Parser e consultas foram portados dos módulos de saúde do Jarvis 2.0, sem Qt
ou caminhos globais legados. O banco do projeto é sempre informado explicitamente.
São preservados fingerprint, unidades, fonte, dispositivo e atributos originais.
Reimportações idênticas não duplicam itens. Variantes conflitantes de treinos
são preservadas, sem escolha automática nem soma de variantes.

Limites: 1 GB descompactado, 10.000 entradas ZIP, cinco milhões de elementos,
profundidade 32, atributos de até 65.536 caracteres e grupos de até 10.000
elementos/dois milhões de caracteres de atributos. ZIP deve conter apenas um
`export.xml` primário válido, sem senha. Não extrai caminhos ZIP no sistema.
Entidades e referências externas são proibidas; DTD declarativo Apple é aceito.

**Cancelar após o próximo lote seguro** interrompe leitura/consulta ou desfaz
a transação de gravação antes do commit. Clique após o commit não desfaz dados.
Sair do painel não cancela o trabalho: retorne para acompanhar ou cancelar.
Fechamento normal do core solicita cancelamento. Encerramento abrupto, inclusive
troca de projeto que termine o sidecar, pode deixar estágio `jarvis-health-*`
temporário no sistema e um recibo final pendente. Confira o histórico ao reabrir.
Exclusão de temporários não equivale a apagamento seguro.

## Histórico e consultas

Após concluir, **Consultar histórico** abre páginas de 50 registros, com filtro
de métrica/atividade e opção de somente variantes de treinos conflitantes.
**Ver atributos e metadados originais** mostra o payload local completo do item.

Selecione uma métrica e período de até 366 dias, com datas locais inclusivas.
As consultas rodam em segundo plano e separam fontes/dispositivos/unidades.
Limite de 100.000 amostras relevantes: reduza o período se excedido. Totais
com sobreposição ou intervalos parciais são omitidos. Sono considera união
dos intervalos; tempo InBed não é presumido como tempo dormindo. Métricas
ausentes não são estimadas; não há comparação clínica ou diagnóstico.

## Persistência e privacidade

Banco `health.sqlite3` no projeto ativo, separado de `workouts.json` do JSON/CSV.
Não há mescla automática com esse histórico ou envio para memória/contexto IA.
Banco, estágios e backup ZIP **não têm criptografia**. ZIP inclui o banco de saúde
mas não o estágio temporário. Proteção depende da conta e permissões do sistema.
Criar/restaurar backup fica bloqueado durante um trabalho Apple Saúde; restaurar
backup invalida uma prévia ociosa. Não publique exports ou bancos pessoais.

## Verificação desta entrega

Atualização: a [fase de regressão](REGRESSION_VALIDATION.md) cobre XML/ZIP
sintéticos, deduplicação, rollback e invalidação de prévia. O relato da entrega
original abaixo é histórico; não foi usado export pessoal real.

Somente sintaxe Python, build TypeScript/Vite e revisão de diff. Por solicitação
do usuário, não foram adicionados nem executados testes. A existência de testes
do código original no Jarvis 2.0 não comprova a integração nova. Rust, WebView
Windows e importação real de export Apple não foram verificados aqui.
