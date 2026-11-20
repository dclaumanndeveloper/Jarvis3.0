# Servidor llama.cpp local

Em **Sistema → Servidor llama.cpp local**, você inicia e para um `llama-server` que **você já instalou**, servindo
um modelo da sua pasta de [Modelos GGUF](GGUF_MODELS.md). É a terceira entrega da linha "instalação de GGUF" do
[inventário de paridade](CAPABILITY_PARITY.md). O servidor continua sendo só um processo em `127.0.0.1`; o Jarvis o
usa por um perfil llama.cpp que **você** cadastra em [Provedores de IA](AI_PROVIDERS.md) (a tela mostra a URL e o
nome do modelo para isso, mas não cria o perfil).

## O que existe

- **Iniciar** é uma operação revisada de uso único. A revisão mostra o **comando exato** (um argumento por linha),
  o programa com tamanho e **SHA-256**, o modelo com tamanho e **SHA-256**, o endereço, as threads, o contexto, as
  camadas na GPU (opcional) e o efeito. Confirmar **recalcula o SHA-256 do programa e confere o modelo, a porta e o
  nome de novo**; qualquer diferença cancela sem iniciar nada.
- **Parar** é um clique, **sem aprovação** (só reduz risco), e entra na auditoria com recibo verificado.
- **Pronto** só quando `GET /v1/models` em loopback lista o nome esperado **e** o processo continua vivo. O recibo de
  início é `dispatched` ao criar o processo e vira `confirmed` somente quando ficar pronto; `failed` se sair cedo
  (com as últimas linhas da saída) ou não ficar pronto em 120 s, caso em que o Jarvis encerra o processo.
- Saída do processo: últimas **200 linhas** em memória (50 na tela), sem gravar log em disco.

## Como o processo é criado

| Item | Regra |
| --- | --- |
| Programa | Caminho absoluto que **você** informa; o nome precisa começar com `llama-server`; no Windows, `.exe`; fora dele, com permissão de execução. Links são resolvidos e o arquivo real é o executado. Até 1 GiB. O Jarvis **não baixa, instala nem procura** o programa |
| Argumentos | Lista fixa, sem shell: `-m <modelo> --host 127.0.0.1 --port N -c N -t N --alias <nome>` e, só se você pedir, `-ngl N`. **Não há campo de argumentos livres** |
| Limites | Porta 1024–65535 (padrão 8080, deve estar livre), threads 1–256, contexto 512–131072, camadas na GPU 0–999 |
| Ambiente | Reduzido: `PATH`, pastas temporárias, `HOME`/`USERPROFILE`, `LANG`, bibliotecas (`LD_LIBRARY_PATH`, `DYLD_LIBRARY_PATH`) e `CUDA/HIP/NVIDIA_VISIBLE_DEVICES`. Chaves de API e demais variáveis do Jarvis **não** são repassadas |
| Processo | Entrada fechada, saída lida pelo Jarvis, pasta de trabalho = pasta de modelos, grupo de processos próprio (Linux/macOS) ou grupo novo sem janela (Windows) |
| Quantidade | **Um** servidor por vez; iniciar outro com um em execução é recusado |

## Parar, cair e fechar

- **Parar**: pede o término ao grupo do processo, espera **5 s** e então o mata; só diz "encerrado" se o processo
  realmente saiu. Se não saiu, o recibo é `uncertain` e a tela manda finalizar pelo sistema.
- **Queda**: se o servidor sair sozinho, o estado vira `failed` com o código e as últimas linhas, e um recibo
  `failed` vai para a auditoria. **Não há reinício nem nova tentativa automática.**
- **Fechar o app** encerra o servidor. **Trocar de projeto** só revoga revisões pendentes (o servidor é do perfil, não
  do projeto) e **descartar revisão não para** um servidor que já roda: use Parar.
- Nada inicia ao abrir o aplicativo nem sozinho em momento algum.

## Servidor de uma sessão anterior (órfão)

Ao iniciar, o Jarvis grava `llama-server.pid.json` na pasta de dados do perfil: `{version, pid, port, model,
binary_sha256, started}` (JSON pequeno, escrita atômica, removido ao parar ou quando o processo termina, **fora do
backup**). Se o core for encerrado à força e o arquivo ficar, na próxima abertura a tela **avisa** que pode haver um
servidor antigo (PID, porta, modelo) quando o processo ainda parece vivo, e um registro de processo morto ou
malformado é descartado em silêncio. O Jarvis **nunca encerra um PID que não iniciou nesta sessão**: você finaliza
pelo sistema operacional, ou usa **Esquecer este aviso**. O PID pode ter sido reutilizado por outro programa, então o
aviso diz "pode haver".

## Riscos que permanecem

- O `llama-server` lê o GGUF em **código nativo**, com as permissões do seu usuário. Um arquivo malicioso poderia
  explorar uma falha de leitura, e o Jarvis **não consegue isolar** o processo de forma portátil. Por isso a revisão
  mostra o SHA-256 do programa e do modelo, e o download aceita um SHA-256 esperado.
- O SHA-256 mostrado prova **qual arquivo é**, não que ele é seguro: a decisão de confiar no binário e no modelo é sua.
- Um modelo muito grande para a memória livre pode travar o computador; a tela não bloqueia isso.

## O que não existe

Várias instâncias ao mesmo tempo, argumentos adicionais livres, autenticação do servidor (`--api-key`), ponte para
outra máquina (sempre loopback), download ou atualização do `llama-server`, escolha automática do binário, reinício
automático, métricas de GPU e a criação automática do perfil llama.cpp.

## Evidências

`test_llama_server.py` tem dois grupos. **Lógica**, com processos falsos (nenhum sinal real): comando exato da revisão,
hash do programa e do modelo, validação do programa (relativo, sem permissão, nome errado, link), do modelo (sem
SHA-256) e dos números (booleanos, limites), porta em uso, segundo servidor, expiração e limite de revisões,
re-verificação na confirmação (programa, modelo e porta alterados), falha ao criar o processo, ambiente reduzido,
pronto só depois da sondagem, atraso, saída precoce, parada auditada, processo que não morre (`uncertain`), fechar e
descartar, órfão (aviso sem encerrar ninguém, registro morto ou malformado) e a API HTTP. **Processo real** (Linux e
macOS): um `llama-server` falso em Python que escuta em loopback e responde `/v1/models`, cobrindo início pronto com
argumentos e ambiente conferidos, queda ao iniciar, nunca ficar pronto, ignorar o término, morrer depois de pronto
(sem reinício) e fechar. Mutações na re-verificação do programa e no encerramento forçado são detectadas.
`apps/desktop/tests/e2e/llama-server.spec.mjs` afirma, com IPC simulado, que nada inicia sem confirmação.

**Não validado:** o llama.cpp real e seus argumentos em cada versão (`--alias`, `-ngl`, `/v1/models`), GPU, modelos
reais, **Windows** (criação do grupo de processos, `GetExitCodeProcess` e término de árvore), uso de memória, CI e GUI
nativa.
