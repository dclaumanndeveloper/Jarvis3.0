# Tempo de tela

Em **Sistema → Tempo de tela**, o Jarvis registra quanto tempo cada **programa** fica em foco, por dia, **só neste
computador**. É a Fase 1 do [roteiro de paridade](PARITY_ROADMAP.md) e cobre o "tempo de tela" do 2.0 com as regras
do 3.0: ligado por revisão, limitado e apagável.

## O que é anotado e o que nunca é

| Anotado | **Nunca** anotado |
| --- | --- |
| O **nome do programa** em foco (por exemplo `chrome.exe`) e os **segundos** que ficou em foco, somados por dia | Títulos de janela, nomes de arquivos ou páginas, pastas e caminhos, conteúdo, teclas, capturas de tela, e o que você faz dentro do programa |

O nome vem do executável do processo (`QueryFullProcessImageNameW`), reduzido ao nome do arquivo e validado
(`[A-Za-z0-9][A-Za-z0-9._ +()-]{0,63}`); qualquer outra coisa vira `(outros)`. **A API de título de janela nunca é
chamada.** Nada é enviado: o core guarda um arquivo local e não há rede envolvida.

## Como funciona

- **Ligar é revisado e de uso único**: a revisão diz o que é e o que não é anotado, a cada quantos segundos, o limite
  de tempo e onde fica o arquivo. Só depois de confirmar o registro começa. A leitura é testada na hora de ligar: se
  não houver leitor utilizável, o início falha em vez de falhar em silêncio.
- **Dura uma sessão**: para sozinho depois de **12 horas** e **nunca volta sozinho**: não liga ao abrir o aplicativo,
  nem depois de reiniciar, nem depois de trocar de projeto (o registro é do perfil). Os números ficam; o registro, não.
- **Parar é um clique, sem aprovação** (só reduz risco): salva o que foi contado e entra na auditoria com recibo
  verificado (`uncertain` se a gravação não puder ser confirmada).
- **Apagar tudo é revisado**: exige o registro desligado, remove o arquivo e confere que ele sumiu. Não vai para a
  lixeira e não tem desfazer.
- **Ociosidade**: sem teclado ou mouse por mais de **120 s** o tempo **não é contado**, e o programa em foco nem é
  lido nesse período. Sem janela em foco também não conta.
- **Amostragem**: a cada **5 s** credita o tempo decorrido ao programa em foco, com teto de **15 s por leitura**: um
  computador que suspende ou trava não credita horas a um programa. Uma leitura que falha é pulada; **5 falhas
  seguidas** param o registro com um aviso.

## Contrato do arquivo

`screen-time.json` na pasta de dados do **perfil** (não do projeto): `{"version": 1, "days": {"AAAA-MM-DD": {"programa.exe": segundos}}}`.

| Regra | Valor |
| --- | --- |
| Leitura | Estrita: versão 1, só essas chaves, dias válidos, segundos inteiros de 0 a 86.400, nomes válidos; **qualquer desvio** (inclusive link simbólico ou arquivo acima de 512 KiB) é ignorado e **relatado**, nunca sobrescrito em silêncio |
| Arquivo danificado | Ligar fica bloqueado; **apagar** (revisado) recupera |
| Escrita | Atômica (arquivo temporário e troca), a cada 60 s, ao parar e ao encerrar |
| Retenção | **90 dias**; dias mais antigos são removidos na gravação |
| Limite por dia | **200 programas**; os menores se juntam em `(outros)` sem perder segundos |
| Backup | **Fora** do backup de projeto: a lista de caminhos do backup é fixa e não o inclui. A restauração não o recria |

## Só Windows

Há leitor apenas no Windows (`GetForegroundWindow`, `GetWindowThreadProcessId`, `QueryFullProcessImageNameW` e
`GetLastInputInfo`, via `ctypes`). Em outros sistemas a capacidade fica desativada e a tela diz isso.

## O que não existe

Título de janela (por decisão), categorias de programas, metas e alertas de tempo, relatório por semana ou mês além
da tabela dos últimos dias, exportação, sincronização entre computadores e registro com o aplicativo fechado.

## Evidências

`test_screen_time.py` usa relógio e leitores falsos (nenhuma janela real): sanitização de nomes, revisão que não lê
nada, serviço que não amostra ao ser criado, indisponível fora do Windows, revisão de uso único com prazo e limite,
crédito por programa e arquivo só com nomes, ociosidade e janela ausente, falhas isoladas e repetidas, primeira
leitura falhando, parada automática, virada de dia, parada com recibo e gravação incerta, persistência **sem retomada
sozinha**, retenção e limite de programas, relatório, arquivo estrito/danificado/link/grande, apagar (revisado, recusado
ligado, falha incerta) e a API HTTP (401, troca de projeto, parar). Mutações no teto de crédito e na ociosidade são
detectadas. `screen-time.spec.mjs` afirma que nada liga sem confirmação, que parar é um clique e que apagar é revisado.

**Não validado:** o leitor real no **Windows** (as chamadas `ctypes` só rodam lá), o comportamento com várias telas,
sessões remotas e programas empacotados, o aplicativo nativo Tauri, CI.
