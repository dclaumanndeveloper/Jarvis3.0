# Plugins (fase 10a): catálogo e aprovação por hash

Em **Sistema → Plugins**, você aprova ou revoga plugins: arquivos `.py` que **você mesmo**
coloca na pasta `plugins` da pasta de dados do perfil. Esta etapa **não executa plugins**.
A execução (comandos revisados a cada chamada) é a etapa seguinte e está em
[paridade](CAPABILITY_PARITY.md) como pendente.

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

## Segurança e limites

- **A aprovação é por hash:** vale para aquele conteúdo exato. Editar uma vírgula torna o
  plugin **Alterado** e anula a aprovação; é preciso revisar e aprovar de novo.
- **Sem sandbox:** um plugin aprovado, quando for executável, rodará **com as permissões da sua
  conta**. As permissões declaradas serão um limite de melhor esforço, não uma garantia contra
  código malicioso. Aprove só o que você leu e entende.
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

Testes sintéticos em Linux (catálogo, manifesto, hash, aprovação, limites e API). Nenhum plugin
real foi usado, e Windows e a interface Tauri só têm validação de CI.
