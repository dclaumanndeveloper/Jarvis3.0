# Treinos locais JSON/CSV

Abra **Saúde**. Informe o caminho absoluto de um arquivo local `.json` ou `.csv`
e, opcionalmente, a fonte padrão. **Ver prévia sem importar** valida o arquivo e
mostra novos, repetidos e total. **Revisar importação → Confirmar importação local**
grava apenas após aprovação. SHA-256 é conferido novamente antes da gravação:
se o arquivo mudou, uma nova prévia é exigida. Conflitos são reavaliados contra
o histórico atual, não somente o que existia na prévia.

## Compatibilidade com Jarvis 2.0

O parser JSON/CSV foi portado do código do Jarvis 2.0. Aceita lista JSON ou
objetos com `source`/`sessions`, aliases `fonte`/`treinos`, ou formato nativo
com `schema_version: 1`. CSV UTF-8/BOM usa vírgula, ponto e vírgula ou tabulação;
números CSV podem usar vírgula decimal. Cabeçalhos duplicados são recusados.

Campos obrigatórios: `started_at` (`data_inicio`, `timestamp`) ISO 8601 com
fuso explícito, `activity` (`atividade`, `esporte`) e `duration_minutes`
(`duracao_minutos`) ou `duration_seconds` (`duracao_segundos`).
Opcionais: `distance_km`/`distancia_km` ou `distance_m`/`distancia_metros`,
`heart_rate_max_bpm`/`frequencia_cardiaca_maxima`, `calories_kcal`/`calorias_kcal`,
`stress_score`/`estresse`, `recovery_percent`/`recuperacao_percentual` e
`source`/`fonte` por sessão. Não informe duas unidades do mesmo campo.

Mesmos início, atividade e fonte identificam uma sessão. Repetidos idênticos
são ignorados; valores conflitantes recusam o lote sem substituir medições.
Há limite de 2 MiB e 1.000 sessões, tanto na entrada quanto no histórico.
Não descarta sessões antigas para abrir espaço. Histórico paginado em 50 itens,
ordenado por início mais recente, com fonte, métricas e unidades explícitas.

## Privacidade e limites

O histórico fica em `workouts.json` no projeto ativo e integra seu ZIP de backup,
**sem criptografia**. Não entra na memória da IA, nas conversas ou em serviços
externos. A auditoria registra caminho, fonte, hash e contagens, não as sessões.
Não são diagnósticos médicos, nem estimativas de métricas ausentes.

Arquivos do Jarvis 2.0 podem ser selecionados como entrada; o original nunca é
apagado ou modificado. Não há migração automática de dados de saúde pessoais.
Apple Saúde XML/ZIP, correlações, sono e métricas têm painel e banco próprios;
consulte [Apple Saúde](APPLE_HEALTH.md). Sem testes nesta entrega por solicitação do usuário; somente
compilação, revisão do código e sintaxe Python.
