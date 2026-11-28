# Perfis: uma pasta de dados por pessoa

Em **Sistema → Perfis**, cada perfil tem uma pasta de dados própria: projetos, notas,
tarefas, rotinas, agenda, memória, histórico, preferências do core (como a IA local) e
as credenciais do cofre ligadas a esses projetos. É o equivalente aos perfis manuais
do Jarvis 2.0, com as mesmas regras de segurança: perfis **não autorizam ações**. Desde a Fase
13b um perfil pode ter **senha**, e dá para **trocar de perfil sem fechar o Jarvis**.

## Como funciona

- **Principal** usa exatamente a pasta de sempre (`.jarvis3` no perfil do usuário ou
  `JARVIS_DATA_DIR`). Nada é migrado, copiado ou renomeado.
- **Criar** gera um perfil **vazio**, com identificador aleatório de 16 caracteres
  independente do nome, em `profiles/<id>/` dentro da pasta de dados. Nada é copiado do
  Principal nem de outro perfil. O nome tem de 1 a 80 caracteres, sem caracteres de
  controle, único sem distinguir maiúsculas; “Principal” é reservado. Há no máximo 20.
- **Usar na próxima abertura…** pede uma confirmação e grava a escolha. A sessão em
  andamento não muda; ao abrir, o aplicativo inicia o core já com a pasta desse perfil.
- **Trocar agora…** abre outro perfil na hora (veja [Trocar agora](#trocar-agora)).
- O catálogo `profiles.json` fica na pasta de dados do Principal, guarda só IDs, nomes,
  a escolha da próxima abertura e, se houver senha, um **hash scrypt com sal** (nunca a senha), tem no máximo 64 KB e não entra em
  backup de projeto. Ele só é lido e gravado ao abrir o painel ou ao criar/escolher.

## O que é separado e o que é compartilhado

| Separado por perfil | Compartilhado no computador |
| --- | --- |
| Projetos, notas, tarefas, agenda, memória e histórico | Caminhos do Whisper/Piper/VAD e modelos baixados |
| Configuração da IA local, perfis de IA e cadastro de calendários | Modelos do Ollama e do whisper, instalados no sistema |
| Segredos do cofre (chaves de IA, Telegram, calendários), pois o nome do segredo deriva da pasta do projeto | Pasta `profiles/` e o catálogo, sempre dentro do Principal |

As preferências de voz são caminhos para arquivos que pertencem ao computador; mantê-las
compartilhadas evita baixar centenas de MB de novo a cada perfil.

## Senha

**Definir senha…** protege um perfil (o Principal também). A senha tem de 8 a 256 caracteres e é
pedida para **abrir** o perfil (na abertura do Jarvis ou ao trocar), **exportar** e **excluir**;
trocar ou remover a senha pede a atual.

- **Só o hash fica guardado:** o processo local `jarvis_core.profile_auth` calcula um scrypt
  (N = 32.768, r = 8, p = 1, sal aleatório de 16 bytes) e confere em tempo constante. A senha vai
  para ele só pela entrada padrão, nunca por linha de comando, arquivo, log ou resposta.
- **Tentativas:** depois de 5 senhas erradas para um perfil, ele espera um minuto.
- **Na abertura:** se o perfil escolhido tem senha, o core **não inicia**: nada da pasta é lido até
  você digitar a senha no aviso que aparece no topo (ou escolher outro perfil).
- **Limite honesto:** a senha separa pessoas que usam a mesma conta do sistema dentro do Jarvis. Ela
  **não criptografa** os arquivos, que continuam legíveis para quem usa a conta, e quem edita
  `profiles.json` à mão pode remover a proteção. Para sigilo de verdade, use contas separadas no
  sistema ou criptografia de disco.
- **Esqueceu a senha:** não há recuperação pelo aplicativo. Remover o campo `lock` (ou
  `main_lock`) de `profiles.json` com o Jarvis fechado tira a proteção; os dados não são afetados.

## Trocar agora

**Trocar agora…** (ou **Desbloquear…**, para o perfil escolhido na abertura) troca de identidade
sem fechar o aplicativo:

1. confere a senha do perfil de destino, se ele tiver;
2. **encerra o core** do perfil atual e descarta as revisões e aprovações pendentes dele, inclusive
   as guardadas pelo aplicativo;
3. fecha as janelas extras de painéis, que mostravam dados do perfil anterior;
4. inicia o core com a pasta do novo perfil e recarrega a janela principal.

A escolha da próxima abertura não muda. Se o novo core não iniciar, nenhum perfil fica aberto e o
erro aparece; tente de novo ou troque para outro. Com um core externo (`JARVIS_CORE_URL`) a troca é
recusada, porque não mudaria os dados dele.

## Exportar

**Exportar…** ao lado de um perfil gera um ZIP em uma pasta que você informa (caminho
absoluto de uma pasta já existente, **fora das pastas de dados do Jarvis**, incluindo o
destino dentro de qualquer perfil). O arquivo se chama
`jarvis-perfil-<nome>-<data>.zip`; nada é sobrescrito e um arquivo parcial nunca fica.

- **Conteúdo:** `profile.json` (versão, ID, nome, data, lista de projetos e um aviso) e
  um `projects/<id>.zip` por projeto, produzido pelo **mesmo serviço de backup** dos
  projetos (lista fixa de arquivos, sem links simbólicos). Pode ser restaurado projeto a
  projeto pelo fluxo normal de backup, no perfil de destino que você escolher.
- **Fora do ZIP:** credenciais do cofre (chaves de IA, Telegram, calendários), o catálogo
  `profiles.json`, `.env`, modelos, preferências de voz e logs. Configure as credenciais
  de novo ao restaurar.
- **Sem criptografia:** o arquivo contém dados pessoais legíveis. Guarde em local
  protegido; o painel repete o aviso antes de exportar.
- **Só leitura:** o perfil exportado não é alterado. Exportar o perfil **em uso** leva só o
  que já está gravado em disco; para uma cópia consistente, exporte sem tarefas em andamento
  ou exporte um perfil que não esteja em uso.
- **Limites:** até 100 projetos por perfil; processo isolado com prazo de 115 segundos,
  encerrado ao estourar. Projeto sem pasta é ignorado e contado no resultado; se nenhum
  projeto tiver dados, a exportação é recusada.

## Excluir

**Excluir…** apaga em definitivo o perfil: a pasta de dados e as credenciais dele no cofre
do sistema. **Não pode ser desfeito**; exporte antes se precisar de uma cópia (o ZIP não
leva as credenciais).

- **Quem não pode ser excluído:** o Principal, o perfil em uso nesta sessão e o escolhido
  para a próxima abertura. Escolha outro antes. As recusas acontecem **antes** de qualquer
  acesso ao cofre ou ao disco.
- **Confirmação:** é preciso digitar o **nome exato** do perfil; o aplicativo confere de
  novo antes de agir, não só o painel.
- **Ordem, para nunca apagar dados deixando credenciais para trás:**
  1. limpar os segredos do cofre, confirmando cada remoção lendo de volta;
  2. marcar o perfil como **em exclusão** (ele deixa de poder ser escolhido ou aberto);
  3. remover a pasta `profiles/<id>/` e, só então, a entrada do catálogo.
- **O que é apagado do cofre:** por projeto do perfil, o segredo do Telegram, a chave de cada
  perfil de IA listado em `ai-providers.json` e os grupos de cada provedor de calendário.
  O cofre não lista entradas; os nomes são reconstruídos como o core os cria, a partir
  da pasta do projeto. Segredos de outros perfis e de outros programas nunca são tocados.
- **Falha fechada:** cofre indisponível ou bloqueado, remoção não confirmada, `ai-providers.json`
  ilegível (as chaves não poderiam ser listadas), projeto com link simbólico ou com nome
  inesperado: a exclusão **para antes de apagar qualquer dado**, com uma mensagem sem
  caminhos nem valores. Um perfil sem projetos não precisa do cofre.
- **Interrompida:** se algo parar depois de marcado, o perfil continua **em exclusão**; repetir
  **Concluir exclusão…** termina (a limpeza do cofre é idempotente). A pasta só é removida se for
  exatamente `profiles/<id>` dentro da pasta de dados, **sem seguir links simbólicos**; qualquer
  coisa diferente é recusada.
- **Limites:** a limpeza roda em subprocesso isolado com prazo de 60 segundos (encerrado ao
  estourar), até 200 projetos por perfil. Se a pasta do perfil foi movida depois de criar as
  credenciais, o nome delas (que deriva do caminho) não bate e elas ficam no cofre: apague-as
  pelo gerenciador de credenciais do sistema.

## Falhas e limites

- **Catálogo corrompido, com campo desconhecido, ID inválido, nome repetido, link
  simbólico ou acima do limite:** o aplicativo **não abre o core** e mostra o erro, sem
  escolher outro perfil por conta própria. Corrija ou remova `profiles.json`.
- **Pasta do perfil escolhido ausente:** a abertura também para, sem cair no Principal.
  A escolha de um perfil sem pasta é recusada.
- **Core externo (`JARVIS_CORE_URL`):** o painel avisa que a escolha não muda os dados
  dele, pois ele define a própria pasta.
- Perfis separam dados dentro da mesma conta do sistema: a senha barra o acesso pelo
  Jarvis, mas não é criptografia nem barreira contra outro processo da mesma conta. A identificação facial
  não escolhe perfil.
- Remover a pasta de um perfil à mão **não** apaga os segredos dele no cofre do sistema;
  use **Excluir…**.

## Evidências

Testes Rust do catálogo (nome, limites, catálogo inválido, pasta ausente, links
simbólicos, criação vazia, escolha só para a próxima abertura e a exclusão: recusas,
estado em exclusão, conclusão repetida, compatibilidade com catálogos antigos e link
simbólico), testes Python da limpeza do cofre com cofre falso (nomes de cada família,
nada de outros perfis, idempotência, cofre recusando ou mentindo, listagem impossível)
e testes Python da exportação (conteúdo, ausência de segredos, destino proibido, sem sobrescrita, falha sem
arquivo parcial, perfil só lido, worker) e verificação de compilação do comando. Fase 13b: testes
Rust da proteção no catálogo (só hash válido aceito, Principal e demais perfis, remoção, catálogo
antigo sem o campo, hash editado à mão recusado na abertura, perfil que pode ser aberto agora) e
testes Python do `profile_auth` (sal novo a cada senha, senha errada e variações recusadas, senha
fraca ou com controles, hash adulterado, formato exato do pedido e processo isolado que nunca
devolve a senha). Não foi validada a troca real de pasta com o aplicativo, a troca em execução na
interface nativa nem o cofre do sistema real (Windows Credential Manager, Keychain, Secret
Service): a limpeza só foi exercitada com um cofre em memória.
