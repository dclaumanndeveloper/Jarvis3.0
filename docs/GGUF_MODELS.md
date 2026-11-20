# Modelos GGUF locais

Em **Sistema → Modelos GGUF locais**, você importa para a pasta de modelos do Jarvis um arquivo `.gguf` que já
tem no computador, **baixa** um de um endereço HTTPS que você informa e apaga os que não quer mais. Cobre duas de
três entregas da linha "instalação de GGUF" do [inventário de paridade](CAPABILITY_PARITY.md): **importação local
e remoção**, e **download revisado**. A terceira, iniciar o servidor, está em [LLAMA_SERVER.md](LLAMA_SERVER.md). Os perfis llama.cpp continuam sendo cadastrados por você em
[Provedores de IA](AI_PROVIDERS.md); este painel não cria nem altera perfis.

## O que existe

- **Importar**: você informa o caminho completo de um `.gguf` (e, opcionalmente, o nome na pasta de modelos). A
  revisão mostra origem, tamanho, cabeçalho, destino, espaço livre e o efeito. Nada é copiado antes da confirmação.
- **Cópia em segundo plano, cancelável**: confirmar inicia uma cópia em partes de 4 MiB para
  `<nome>.gguf.part`, com SHA-256 calculado durante a leitura e andamento visível. **Cancelar** (ou fechar o
  aplicativo) interrompe e apaga o arquivo parcial. Só no fim, com o cabeçalho conferido de novo e o nome ainda
  livre, o arquivo é movido para `<nome>.gguf` e o SHA-256 é anotado em `<nome>.gguf.sha256`.
- **Baixar**: você informa uma URL `https://` (e, opcionalmente, o nome e o **SHA-256 esperado**). A revisão mostra
  servidor, caminho, destino, espaço livre e o efeito; **não faz nenhuma consulta de rede** e **não exibe nem
  registra os parâmetros de consulta** do endereço (podem conter um link assinado). Confirmar inicia o download em
  segundo plano, cancelável, com o mesmo `.part`, SHA-256 e instalação final da importação. Se você informou o
  SHA-256, ele é comparado ao do arquivo baixado e uma diferença descarta tudo; sem ele, o do arquivo baixado é
  apenas registrado.
- **Apagar**: remove o modelo e a anotação; também apaga um resto `.gguf.part` deixado por uma cópia interrompida.
  Não vai para a lixeira e não tem desfazer.
- **Lista**: modelos com tamanho e SHA-256 registrado (só mostrado se a anotação ainda confere com o tamanho do
  arquivo) e os restos de cópia.

## Contrato e limites

| Item | Regra |
| --- | --- |
| Origem | Caminho absoluto de um arquivo comum; link simbólico recusado; arquivo já dentro da pasta de modelos recusado |
| Cabeçalho | `GGUF` + versão **2 ou 3** + contagens de tensores (1 a 1.000.000) e de metadados (1 a 100.000), lidos dos 24 primeiros bytes |
| Tamanho | De 1 MiB a 64 GiB; precisa sobrar **1 GiB** livre depois da cópia |
| Nome | `[A-Za-z0-9][A-Za-z0-9._-]{0,95}.gguf`, sem diferenciar maiúsculas de minúsculas na colisão; nomes reservados do Windows (`con`, `nul`, `com1`…) recusados |
| Revisões | Em RAM, uso único, 5 minutos, até 3 pendentes; um único trabalho de cópia por vez |
| Troca de projeto | Revoga revisões e aprovações pendentes; **não** cancela uma cópia em andamento (a pasta é do perfil, não do projeto) |

Se o arquivo de origem mudar entre a revisão e a confirmação (tamanho, data de modificação ou cabeçalho), a
confirmação falha sem copiar nada. Se um nome igual aparecer no meio do caminho, nada é sobrescrito.

## Regras do download

O tráfego de rede fica em `gguf_download.py` e vale para **cada salto** (o endereço inicial e cada redirecionamento):

- só `https` na porta 443, sem usuário ou senha no endereço, sem endereço IP no lugar do nome e sem `#`;
- o nome é resolvido de novo em cada salto e **todas** as respostas precisam ser públicas; a conexão é fixada ao
  endereço conferido (um servidor que passe a apontar para a rede local é recusado);
- **redirecionamentos**: até **5**, cada um para outro endereço HTTPS que passe nas mesmas regras. Isso existe
  porque o Hugging Face responde com um redirecionamento no mesmo servidor e depois com um **link assinado em um
  servidor de CDN** (`us.aws.cdn.hf.co` na resposta observada); o servidor final aparece no andamento e no recibo;
- só `GET`, sem cookies, `Authorization`, `Referer`, `Range` nem compressão; o servidor vê o IP e o horário. Arquivos
  que exigem login ou aceite de termos (HTTP 401/403) falham com essa explicação: o Jarvis **não** envia credenciais;
- corpo transmitido em partes de 1 MiB, no máximo **64 GiB**, **6 horas** no total, 30 s sem receber nada; o tamanho
  anunciado é conferido contra o limite e o espaço livre **antes** de gravar o primeiro byte; sem tamanho anunciado, o
  espaço livre é reconferido a cada 256 MiB;
- os 24 primeiros bytes precisam ser um cabeçalho GGUF válido: uma página de erro ou um arquivo de outro tipo é
  descartado ao chegar o primeiro bloco;
- o cancelamento interrompe a leitura e remove o `.part`.

## Recibos e falhas

- Confirmar devolve `dispatched` (cópia iniciada), que **não** é resultado confirmado. O recibo final entra na
  auditoria quando a cópia termina: `confirmed` só com tamanho, cabeçalho e anotação de SHA-256 relidos e
  conferidos; `failed` quando nada ficou instalado (inclui o cancelamento); `uncertain` quando a releitura final
  não confere ou o arquivo parcial não pôde ser apagado.
- Erros de disco, de permissão ou de leitura viram uma mensagem curta, sem detalhes do sistema. Não há nova
  tentativa automática.

## Persistência e backup

A pasta `models/` fica no diretório de dados do perfil. **Não entra no backup de projeto** (a lista de caminhos do
backup é fixa e não a inclui): arquivos de vários GiB não devem ser restaurados por engano. O restore não
os recria; reimporte o arquivo. As anotações `.sha256` são JSON pequeno (`{"sha256", "size"}`) e só valem
enquanto o tamanho do modelo bate.

## O que não existe

- **Início do servidor llama.cpp**: é outra capacidade, descrita em [LLAMA_SERVER.md](LLAMA_SERVER.md); este painel
  só cuida dos arquivos.
- Retomar download interrompido, baixar vários arquivos de uma vez, listar repositórios ou escolher quantizações,
  tokens de acesso (modelos "gated" do Hugging Face) e verificação de assinatura do publicador.
- Verificação de procedência, assinatura ou segurança do modelo. Um cabeçalho GGUF válido **não** prova que o
  modelo é seguro, bom ou compatível com a sua versão do llama.cpp, e o Jarvis não carrega nem executa o arquivo.
- Seletor nativo de arquivos (o caminho é digitado), importação de vários arquivos de uma vez, modelos
  fragmentados em partes (`-00001-of-0000N.gguf`) e conversão de formato.

## Evidências

`test_gguf_download.py` cobre o módulo de rede com conexões e DNS falsos: a cadeia do Hugging Face (redirecionamento
relativo → link assinado de CDN), o limite de 5 saltos, redirecionamentos para `http`, usuário/senha, porta, IP ou
nome que passa a apontar para a rede local, falha de DNS, erros HTTP (com a dica de login), compressão, tamanho
anunciado, excesso e falta de bytes, prazo, cancelamento e erro de disco sem serem tratados como falha de rede, e que
todas as conexões são fechadas. Mutações na checagem de endereço público e no limite de saltos são detectadas.
`test_gguf_models.py` usa arquivos GGUF sintéticos pequenos em pasta temporária e cobre o cabeçalho (versões,
contagens, magia errada), nomes e nomes reservados, revisão sem efeito, cópia com SHA-256 e recibo verificado,
uso único, origem inválida/link/dentro da pasta, espaço insuficiente, origem alterada depois da revisão, nome
que surge no caminho, expiração e limite de pendentes, cancelamento no meio da cópia (arquivo parcial removido),
erro de disco, cabeçalho adulterado, fechamento, troca de projeto, remoção (incluindo restos de cópia) a API
HTTP, e o serviço de download (revisão sem rede e sem a consulta do endereço, SHA-256 esperado, corpo que não é GGUF,
erros do provedor e do disco, espaço livre, cancelamento, colisão de nome e uma volta completa pelo downloador real
sobre a cadeia falsa). `apps/desktop/tests/e2e/gguf.spec.mjs` afirma, com IPC simulado, que nada é copiado nem apagado sem
confirmação. **Não validado:** cópia de arquivos de GiB reais, **download real** (nenhum modelo foi baixado nos testes: o
comportamento do Hugging Face foi observado só pelos cabeçalhos de um arquivo público pequeno, e o CDN não foi
alcançável a partir do ambiente de desenvolvimento), certificados TLS reais, Windows (caminhos e `os.replace`), CI e
GUI nativa.
