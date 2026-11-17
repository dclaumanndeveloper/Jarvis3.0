# Perfis: uma pasta de dados por pessoa

Em **Sistema → Perfis**, cada perfil tem uma pasta de dados própria: projetos, notas,
tarefas, rotinas, agenda, memória, histórico, preferências do core (como a IA local) e
as credenciais do cofre ligadas a esses projetos. É o equivalente aos perfis manuais
do Jarvis 2.0, com as mesmas regras de segurança: a escolha vale **só na próxima
abertura** e perfis **não autorizam ações** nem identificam quem está usando.

## Como funciona

- **Principal** usa exatamente a pasta de sempre (`.jarvis3` no perfil do usuário ou
  `JARVIS_DATA_DIR`). Nada é migrado, copiado ou renomeado.
- **Criar** gera um perfil **vazio**, com identificador aleatório de 16 caracteres
  independente do nome, em `profiles/<id>/` dentro da pasta de dados. Nada é copiado do
  Principal nem de outro perfil. O nome tem de 1 a 80 caracteres, sem caracteres de
  controle, único sem distinguir maiúsculas; “Principal” é reservado. Há no máximo 20.
- **Usar na próxima abertura…** pede uma confirmação e grava a escolha. A sessão em
  andamento não muda de pasta, de serviços nem de credenciais; feche e abra o Jarvis.
  Ao abrir, o aplicativo resolve o perfil uma vez e inicia o core já com a pasta dele.
- O catálogo `profiles.json` fica na pasta de dados do Principal, guarda só IDs, nomes e
  a escolha da próxima abertura, não tem segredos, tem no máximo 64 KB e não entra em
  backup de projeto. Ele só é lido e gravado ao abrir o painel ou ao criar/escolher.

## O que é separado e o que é compartilhado

| Separado por perfil | Compartilhado no computador |
| --- | --- |
| Projetos, notas, tarefas, agenda, memória e histórico | Caminhos do Whisper/Piper/VAD e modelos baixados |
| Configuração da IA local, perfis de IA e cadastro de calendários | Modelos do Ollama e do whisper, instalados no sistema |
| Segredos do cofre (chaves de IA, Telegram, calendários), pois o nome do segredo deriva da pasta do projeto | Pasta `profiles/` e o catálogo, sempre dentro do Principal |

As preferências de voz são caminhos para arquivos que pertencem ao computador; mantê-las
compartilhadas evita baixar centenas de MB de novo a cada perfil.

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

## Falhas e limites

- **Catálogo corrompido, com campo desconhecido, ID inválido, nome repetido, link
  simbólico ou acima do limite:** o aplicativo **não abre o core** e mostra o erro, sem
  escolher outro perfil por conta própria. Corrija ou remova `profiles.json`.
- **Pasta do perfil escolhido ausente:** a abertura também para, sem cair no Principal.
  A escolha de um perfil sem pasta é recusada.
- **Core externo (`JARVIS_CORE_URL`):** o painel avisa que a escolha não muda os dados
  dele, pois ele define a própria pasta.
- Perfis separam dados dentro da mesma conta do sistema: não há senha, reconhecimento
  de pessoa nem barreira contra outro processo da mesma conta. A identificação facial
  não escolhe perfil.
- Excluir perfis ainda não está disponível. Remover a pasta à mão não apaga os segredos
  do cofre do sistema.

## Evidências

Testes Rust do catálogo (nome, limites, catálogo inválido, pasta ausente, links
simbólicos, criação vazia e escolha só para a próxima abertura), testes Python da
exportação (conteúdo, ausência de segredos, destino proibido, sem sobrescrita, falha sem
arquivo parcial, perfil só lido, worker) e verificação de compilação do comando. Não foi validada a troca real de pasta com o aplicativo nem o
cofre do sistema.
