# Plugins (fases 10a–10c): aprovação por hash, execução revisada e conversa

Em **Sistema → Plugins**, você aprova ou revoga plugins: arquivos `.py` que **você mesmo**
coloca na pasta `plugins` da pasta de dados do perfil. **Listar e aprovar nunca executam o
plugin.** Executar um comando é uma ação separada, revisada e confirmada a cada chamada (seção
[Executar um comando](#executar-um-comando)), também pela [conversa](#na-conversa).

## O que existe

- **Catálogo:** lista os `.py` da pasta (até 100, nome `[a-z][a-z0-9_]{0,39}.py`) com estado
  **Não aprovado**, **Aprovado**, **Alterado depois da aprovação**, **Inválido** ou **Arquivo
  ausente**. Outros arquivos e nomes fora do padrão são ignorados e contados.
- **Sem executar:** o Jarvis lê os bytes do arquivo (até **64 KB**, UTF-8, sem NUL, sem link
  simbólico) e interpreta o manifesto com `ast` — nunca importa, compila nem roda o arquivo.
  O código existe só para ser lido por você.
- **Manifesto:** o arquivo precisa definir, no nível do módulo, exatamente um `PLUGIN = {...}`
  **literal** (sem chamadas, nomes, operações ou f-strings):

  ```python
  PLUGIN = {
      "name": "Clima", "version": "1.0", "description": "Consulta o clima.", "author": "Eu",
      "permissions": ["network"],
      "commands": [
          {"name": "clima", "description": "Clima de uma cidade.",
           "parameters": [{"name": "cidade", "type": "str", "required": True, "description": "Nome"}]},
      ],
  }
  ```

  Limites: até 20 comandos, 8 parâmetros por comando, tipos `str`, `int`, `float` e `bool`,
  textos com limite de tamanho. Permissões possíveis: `network`, `write_files`,
  `run_programs` e `native_code`. Manifesto inválido deixa o plugin **Inválido** e ele não
  pode ser aprovado.
- **Aprovar:** abre uma revisão com o **hash SHA-256**, o tamanho, as permissões, os comandos e
  o **código-fonte inteiro**. A confirmação é de uso único e vale 5 minutos. O Jarvis
  reconfere o hash e o manifesto na confirmação: se o arquivo mudou, nada é aprovado.
- **Revogar:** remove só a aprovação; o arquivo fica onde está.

## Executar um comando

Em um plugin **aprovado**, cada comando do manifesto tem um formulário com os parâmetros
declarados. **Revisar execução** mostra o plugin e o hash, o comando, os **argumentos exatos**, as
permissões declaradas e o prazo; só depois da confirmação de uso único o código roda.

- **Argumentos:** só os declarados, com o tipo exato (`str` até 2.000 caracteres sem NUL, `int`,
  `float` finito, `bool`; um booleano não é um inteiro e nada é convertido) e até 8.000
  caracteres no total.
- **O que roda é o que foi conferido:** o Jarvis lê o arquivo **uma vez**, confere o hash com a
  aprovação e envia o **texto do código** ao worker. O worker compila esse texto; o arquivo não
  é lido de novo, então trocá-lo no meio não muda o que executa. Se a aprovação foi revogada ou o
  arquivo, o manifesto ou as permissões mudaram desde a revisão, **nada executa**.
- **Processo isolado:** `python -m jarvis_core.plugin_worker`, sem shell, com **ambiente mínimo**
  (sem credenciais, tokens nem variáveis do Jarvis; só o necessário para o Python e o Windows), numa
  **pasta de trabalho temporária** que também é `cwd`, `TMP`, `TEMP` e `TMPDIR`, e é apagada depois.
  Prazo de **15 s** (o worker tem um cão de guarda próprio de 20 s); ao estourar, a **árvore de
  processos é encerrada**. Em POSIX há limites de CPU, memória, arquivos abertos e tamanho de
  arquivo; no Windows valem o prazo, o encerramento da árvore e o Job Object descrito abaixo.
- **Sandbox em camadas (Fase 12):**
  - **Interpretador isolado:** o worker roda como script com `python -I` (sem `PYTHONPATH`, site do
    usuário nem pasta do script no caminho), não importa o pacote `jarvis_core` e começa sem módulos
    de processo, `ctypes` ou rede carregados; os módulos protegidos que estiverem em cache são retirados.
  - **Audit hook** instalado antes do código do plugin, que nega o que o manifesto não declarou:
    `network` (conexão, bind, envio e resolução de nomes), `write_files` (escrever, apagar, renomear,
    criar e alterar fora da pasta de trabalho), **`read_files`** (novo: ler e listar fora da pasta de
    trabalho e da instalação do Python), `run_programs` (iniciar processos e importar `_posixsubprocess`,
    `_winapi`, `multiprocessing`, `pty`) e `native_code` (`ctypes`, `cffi`). Sempre negados: inspecionar o
    interpretador (`sys._getframe`, `gc.get_objects`/`get_referrers`, `settrace`/`setprofile`), **carregar
    módulos gravados na pasta de trabalho** (extensões nativas não entram) e adicionar outro *audit hook*
    (o do Jarvis nunca sai). A negação aparece como `PermissionError` para o plugin.
  - **Sistema operacional:** limites de CPU, memória (2 GiB), arquivos abertos e tamanho de arquivo em
    POSIX; no **Linux**, sem `network` declarado e com *user namespaces* disponíveis, o worker roda num
    **namespace de rede vazio** (`unshare --net --map-root-user`), então nenhuma conexão sai mesmo que o
    hook fosse contornado; no **Windows**, um **Job Object** encerra o worker ao fechar, limita a um processo
    (sem `run_programs`), limita a memória a 1 GiB e bloqueia área de transferência, área de trabalho,
    átomos globais, janelas de outros processos e configurações do sistema.
  - Cada resultado lista as camadas que estavam ativas (`isolation`).
  - **O que não cobre:** o processo isolado não é máquina virtual nem contêiner (no Windows, a [máquina virtual descartável](#máquina-virtual-descartável-fase-1511) é a opção para isso). Leitura dentro da instalação do Python é
    permitida; com `write_files`, `read_files`, `run_programs` ou `native_code` declarados o plugin ganha
    exatamente esses poderes (`native_code` desliga a proteção de código nativo). Um plugin pode
    gerar e executar código Python no próprio processo, como qualquer `exec` visível na revisão. No Windows
    não há isolamento de rede pelo sistema (só o hook) e o Job Object não foi validado num computador real.
    A aprovação por hash e a revisão do código continuam sendo o primeiro controle.
- **Resultado:** texto, número, booleano, lista ou dicionário, até 8.000 caracteres. É **dado não
  confiável**: aparece só na tela, em **Últimos resultados** (últimos 5, só em memória), nunca vai à
  IA e nunca autoriza nada. Ruído em `print`, `stderr` e no descritor 1 é descartado e não quebra
  o protocolo (o resultado vem numa linha marcada por um segredo aleatório da chamada).
- **Um por vez:** uma execução em andamento bloqueia outra.
- **Recibos:** a execução devolve `dispatched` (o Jarvis não verifica efeitos fora dele) com o
  resultado na tela; erro do plugin é `failed` com o tipo do erro; estourar o prazo ou o processo
  terminar sem devolver resultado é `uncertain` (ele pode ter causado efeitos) e **nunca** é
  repetido; não conseguir iniciar o processo é `failed` sem efeito.

## Máquina virtual descartável (fase 15.11)

No Windows, cada execução pode rodar dentro do **Windows Sandbox**, uma máquina virtual Hyper-V que começa
limpa e é apagada ao fechar. Na tela de Plugins, escolha **Onde rodar → Máquina virtual descartável** antes de
**Revisar execução**; a revisão diz que vai rodar na máquina virtual e a escolha fica selada na aprovação.

| Regra | Valor |
| --- | --- |
| Quando aparece | Só no Windows com `WindowsSandbox.exe` presente (Windows 10/11 Pro, Enterprise ou Education com o recurso **Área Restrita do Windows** ativado; ativar é decisão sua, o app só detecta) |
| Rede | Desligada, a menos que o plugin tenha declarado `network` |
| Dispositivos | Área de transferência, impressora, GPU, microfone e câmera desligados; Protected Client ligado; 2 GB de memória |
| O que ela enxerga | A instalação do Python, **somente leitura**; uma pasta com o worker e o pedido, **somente leitura**; e uma pasta vazia de saída. Nada mais do seu computador |
| Dentro dela | O mesmo worker e o mesmo audit hook do processo isolado; o que o plugin gravar some com a máquina |
| Prazo | 180 s no total, contando a inicialização (costuma levar de 30 s a 1 min). No prazo, a máquina é fechada e o recibo fica incerto |
| Uma por vez | Se o Windows Sandbox já estiver aberto, nada roda; feche-o antes |
| Depois | A janela do Sandbox é fechada e as pastas temporárias são apagadas |

Continua sem garantia absoluta: um plugin com rede declarada pode ter efeitos fora da máquina, e o resultado
segue como dado não confiável. **Ainda não validado no Windows real.**

## Na conversa

- `listar plugins` (também `liste os plugins`, `meus plugins`, `quais plugins tenho`) é uma
  consulta **somente leitura**: mostra cada plugin com o estado e, se aprovado, os nomes dos
  comandos. Não mostra código nem permissões e não executa nada.
- `comandos do plugin <nome>` (também `quais comandos tem o plugin <nome>`, `detalhes do plugin <nome>`)
  é consulta somente leitura para plugins aprovados, listando comandos e nomes/tipos de parâmetros.
- `executar plugin <nome> <comando> chave=valor ...` e variações faladas naturais
  (`executar plugin <nome> comando <cmd> com <param> <valor>`, `usar comando <cmd> do plugin <nome> com <param> igual a <valor>`)
  preparam a **mesma proposta revisada** do painel, somente se o plugin já estiver **aprovado**
  e com hash íntegro, mostrando os argumentos exatos, o hash, as permissões declaradas e o
  aviso de que executa código. Texto com espaços vai entre aspas (`texto="olá mundo"`) na
  forma digitada; na forma falada, cada parâmetro precisa ser nomeado pelo manifesto e
  metacaracteres (`;`, `&&`, `||`, `|`, `` ` ``, `$(`) são recusados. Cada argumento é validado
  pelo tipo do manifesto; repetido, não declarado ou inválido vira esclarecimento, sem efeito.
- **Só confirmar por clique executa:** dizer "sim" ou "confirmo" não confirma; a confirmação é
  o botão do cartão da proposta, de uso único, e ela é revalidada (aprovação, hash, manifesto
  e permissões) no momento de executar. Descartar a proposta da conversa libera a revisão do catálogo.
- Um plano agendado pode citar o comando, mas só como lembrete; nada executa sozinho.

## Segurança e limites

- **A aprovação é por hash:** vale para aquele conteúdo exato. Editar uma vírgula torna o
  plugin **Alterado** e anula a aprovação; é preciso revisar e aprovar de novo.
- **Sandbox, não garantia absoluta:** um plugin aprovado roda com a sua conta, mas dentro das
  camadas acima; os testes `test_plugin_sandbox.py` mostram um plugin malicioso de teste contido
  (leitura e listagem fora da pasta, rede, processos, `ctypes`, `_posixsubprocess`, `fork`, extensão
  nativa copiada para a pasta, inspeção do interpretador, novo hook e memória acima do limite). Aprove
  só o que você leu e entende; plugins que liam arquivos fora da pasta agora precisam declarar
  `read_files`.
- **Nunca baixa nem instala:** o Jarvis não busca plugins na internet nem de outros projetos.
- **Aprovações ficam fora do backup:** `plugin_approvals.json` (até 32 KB, 50 plugins) fica na
  pasta de dados do perfil, **não** nos backups de projeto. Restaurar um backup **não** restaura
  autorizações. Arquivo ilegível ou fora do contrato **nega todos os plugins** e nunca é
  sobrescrito; o painel avisa.
- **Perfil, não projeto:** os plugins pertencem ao perfil de dados, como o modo Desenvolvedor.
  Revisões e aprovações pendentes são descartadas ao trocar de projeto e ao restaurar um backup.
- **Recibos:** `confirmed` só depois de reler o arquivo de aprovações e conferir o resultado; falha
  na gravação ou releitura divergente é `uncertain`, sem repetição automática.
- O core continua iniciando sem plugins, sem rede e sem ler a pasta até você abrir o painel.

## Não validado

Testes em Linux, com **workers reais**: catálogo, manifesto, hash, aprovação, limites, a matriz de
permissões, ambiente mínimo, prazo com encerramento da árvore, ruído na saída e a API. Nenhum
plugin real foi usado. **Windows** (sem os limites de recurso do POSIX, `taskkill`, `ctypes` e
sockets) e a interface Tauri só têm validação de CI.

## Rascunho de plugin (fase 12b)

**Criar rascunho de plugin**, em Sistema → Plugins, gera um arquivo **esqueleto** a partir de um
formulário: nome do arquivo, nome e descrição do plugin, autor, permissões que ele vai declarar e um
comando com até 8 parâmetros (`str`, `int`, `float` ou `bool`, obrigatórios ou não). É **texto de
modelo, sem IA e sem executar nada**.

- **Revisão antes de criar:** mostra o **código-fonte inteiro**, o hash, o tamanho e o caminho. A
  confirmação é de uso único e vale 5 minutos. Ao confirmar, o Jarvis gera o texto de novo, confere
  o hash revisado e grava o arquivo com criação exclusiva: **nunca sobrescreve** um rascunho ou
  plugin com o mesmo nome. Depois relê o arquivo e só então confirma (releitura divergente é `uncertain`,
  sem repetir).
- **Onde fica:** `plugin_drafts`, na pasta de dados do perfil. Essa pasta **não é carregada, aprovada nem
  executada**, não entra no catálogo de plugins e não vai nos backups de projeto. Até 50 rascunhos.
- **O que é gerado:** um módulo Python válido com o `PLUGIN = {...}` literal (idêntico ao revisado,
  conferido com o mesmo leitor `ast` do catálogo) e uma função esqueleto por comando que lança
  `NotImplementedError`. Textos digitados entram só como dados do literal, nunca como código; nomes que
  são palavras reservadas do Python, repetidos ou fora de `[a-z][a-z0-9_]{0,39}` são recusados.
- **Para usar:** você mesmo escreve a lógica, relê o arquivo inteiro e o move para a pasta `plugins`.
  A aprovação por hash e cada execução continuam sendo revisões separadas, como em qualquer plugin. O
  rascunho não dá permissão a nada. Veja também [agentes revisados e aprendizado proposto](REVIEWED_AGENTS.md#3-aprendizado-proposto-e-seleção-revisada-de-plugins-7c)
  para geração revisada de rascunhos de lacunas em `plugin_drafts/` e sugestão determinística ou por IA
  restrita a plugins já aprovados por hash (sem execução automática).
