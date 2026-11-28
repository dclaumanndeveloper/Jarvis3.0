# Importar do Jarvis 2.0 (Fase 13a)

Em **Sistema → Importar do Jarvis 2.0**, o Jarvis lê os dados do 2.0 e grava o que tem
equivalente no **projeto aberto**, depois de mostrar tudo numa revisão e de uma confirmação de uso
único. A origem **só é lida**: nenhum arquivo dela é criado, alterado ou apagado.

## Origens aceitas

Informe o caminho absoluto de uma destas:

| Origem | Como é reconhecida | O que é conferido |
| --- | --- | --- |
| Pasta de dados do 2.0 (`%APPDATA%\Jarvis2.0` no Windows) | Uma pasta | Só nomes fixos da lista de backup do 2.0; nenhum link simbólico no caminho |
| Backup ZIP do 2.0 | `manifest.json` com `schema_version` 1 | O ZIP tem exatamente os arquivos do manifesto, todos com nomes permitidos; cada arquivo lido tem o tamanho e o SHA-256 do manifesto |
| Perfil exportado pelo 2.0 | Só `profile.json` e `data.zip` | O `data.zip` interno passa pelas mesmas regras do backup |

Caminhos de rede (`\\servidor`), relativos ou com link simbólico são recusados. Ao escolher o
backup do 2.0 em **Restaurar backup**, o 3.0 avisa que o caminho certo é esta importação.

## O que é importado

São lidos só cinco formatos do 2.0, cada um com limite de tamanho e validação própria:

| 2.0 | No 3.0 | Regras |
| --- | --- | --- |
| `memory_db/facts.json` (fatos) | Notas “Fatos importados do Jarvis 2.0”, agrupadas por categoria (até 9.000 caracteres por nota) | Só registros do tipo fato; repetidos (sem distinguir maiúsculas) entram uma vez |
| `projects.json` | Uma nota por projeto: objetivo, onde parou, próximo passo, decisões e referências | Versão 1 e até 100 projetos |
| `meetings.json` | Uma nota por reunião: data, ata, decisões e tarefas citadas | A transcrição **não** entra; versão 1 e até 50 reuniões |
| `agenda.json` | Compromissos da agenda local, só como lembretes | Só os agendados; recorrentes mantêm o horário e ganham a próxima ocorrência; data única que já passou, mensagem acima de 200 caracteres e fuso ou dias inválidos ficam de fora e são contados na revisão |
| `workouts.json` | Histórico de treinos | O mesmo formato do 2.0; repetidos não entram e nenhum treino é substituído |

Tarefas citadas numa reunião ficam só na nota: nenhuma tarefa é criada sozinha.

## O que não é importado, e por quê

A revisão lista o que a origem tem e não entra:

- **Histórico de conversas**: o 3.0 guarda as conversas por projeto e não recria diálogos antigos.
- **Documentos indexados da memória**: importe os arquivos originais pela Memória semântica.
- **Vetores e índices de embeddings**: dependem do modelo do 2.0; o 3.0 recalcula os seus.
- **Memória em pickle** (`*.pkl`): **nunca é aberta**, porque ler um pickle pode executar código.
- **Planos, fluxos, agendamentos e rotinas por evento**: no 2.0 rodavam sozinhos; recrie como
  [rotina de comandos](ROUTINES_AND_HISTORY.md), com cada passo revisado.
- **Caixa de avisos e ajustes de lembretes de projeto**: avisos já entregues e preferências do 2.0.
- **Tempo de tela**: o 2.0 gravava o **título da janela**; o 3.0 guarda só o nome do aplicativo, então
  esses registros não entram.
- **Bancos SQLite** (saúde e dados gerais): não são abertos; reimporte os arquivos originais.
- **Perfis de voz**: são biometria e não são migrados.
- **Estado de cognição, aprendizado e telemetria**: o 3.0 calcula indicadores sob consulta.
- **Cache de calendários**: conecte o calendário de novo; nada da conta é copiado.

## Revisão e confirmação

1. **Ler e revisar** lê a origem e mostra o tipo (pasta, backup ou perfil), a data do backup, as
   contagens, o que já foi importado antes, o que ficou de fora e o que não é importado. Nada é
   gravado nesta etapa.
2. **Preparar confirmação** cria a aprovação de uso único (expira em 5 minutos).
3. **Confirmar e importar** lê a origem **de novo** e compara a impressão digital dos bytes lidos
   com a da revisão. Se algo mudou, nada é gravado. Depois grava, nesta ordem: treinos (de uma vez),
   notas e compromissos.

O recibo é `confirmed` com as contagens. Se a gravação parar no meio, o recibo é `uncertain` e diz o
que já foi gravado; repetir a importação não duplica o que o registro já tem.

## Importar de novo não duplica

`legacy-import.json`, na pasta do projeto, guarda **só hashes** do que foi importado (cada fato,
cada nota de projeto ou reunião e cada compromisso) e um resumo das últimas 50 importações. Ele
entra no backup do projeto, então a proteção contra duplicatas continua depois de restaurar. Treinos
não precisam dele: o histórico já recusa repetidos.

## Evidências

`test_legacy_import.py` usa dados **sintéticos** gravados nos formatos do 2.0
(`tests/legacy_samples.py`): contagens e itens fora da revisão; só os cinco formatos são lidos e o
pickle nunca; roundtrip com a origem byte a byte e com datas de modificação iguais antes e depois;
reimportação sem duplicatas; backup ZIP e perfil exportado iguais à pasta; backup com SHA-256
diferente, arquivo fora do manifesto ou caminho de fuga recusados; origem alterada após a revisão
sem nenhuma gravação; revisão de uso único; caminhos inválidos e links simbólicos; roundtrip
completo pelo backup do 3.0 (importar, fazer backup, restaurar em outra pasta, reimportar sem
duplicar); e o aviso ao restaurar um backup do 2.0. A rota revisada é coberta por
`test_api_reviewed_routes.py`. **Não validado** com dados reais do 2.0 nem no Windows (Fase 14).
