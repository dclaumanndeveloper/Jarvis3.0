# Visão local: um quadro revisado

O painel **Visão** oferece uma alternativa à captura e análise de imagens do
`VisionService` do Jarvis 2.0. Visão contínua com limite de tempo, gestos, captura
automática da janela ativa e identificação facial local por consentimento ficam em
[visão avançada](ADVANCED_VISION.md) (Fase 10). No 3.0 não há fallback silencioso
da câmera para a tela: escolha explicitamente a origem.

## Configurar sem variáveis de ambiente

1. Em **Visão → Configurar modelo visual deste projeto**, informe o endereço
   HTTP loopback do Ollama e um modelo visual local. A sugestão `gemma4` vem dos
   exemplos oficiais do Ollama; não é recomendação de tamanho para todo hardware.
2. Revise e confirme as preferências. Habilitar não abre câmera, consulta o
   modelo, baixa pesos nem inicia inferência. O core inicia sem câmera/modelo/rede.
3. “Listar modelos instalados” consulta somente metadados do endereço salvo.
   Se faltar o modelo, “Revisar download do modelo salvo” prepara outra aprovação.
   A confirmação solicita `/api/pull` ao Ollama e verifica presença/digest e suporte
   a imagens. O download pode usar internet/disco e depende da origem, licença,
   memória e versão do Ollama. Não baixa o próprio Ollama nem escolhe substitutos.

As preferências são independentes do modelo de conversa, pertencem ao projeto
e começam desabilitadas. `vision_settings` permite configurar/baixar com aprovação;
`vision` só aceita análise habilitada. “Pronta” indica configuração habilitada,
não teste do hardware: modelo/digest/capacidade são verificados ao revisar e enviar.
Uma falha observada degrada a capacidade; nova prévia válida recupera o estado.

## Escolher, revisar e confirmar

- Arquivo: PNG/JPEG até 10 MiB, 20 megapixels e 8.192 pixels por lado. O painel
  verifica cabeçalhos antes de decodificar e reencoda um quadro em PNG, removendo
  metadados; transparência recebe fundo branco. Imagens animadas não são enviadas
  como animação. A origem original nunca vira caminho de arquivo no core.
- Câmera: somente botão explícito e permissão do WebView. Obtém um quadro, sem
  áudio, e libera todas as trilhas após captura, erro ou cancelamento. Se a
  permissão resolver depois de sair do painel, as trilhas são fechadas sem amostrar.
- Tela/janela: usa o seletor explícito do WebView (`getDisplayMedia`), também sem
  áudio. Não seleciona automaticamente monitor/janela nem faz captura periódica.

O quadro é reduzido até 768 × 768 pixels e 512 KiB. Isso pode perder detalhes
importantes, inclusive texto pequeno. O PNG convertido fica visível para revisão.
O core verifica dimensões, CRC, ordem dos blocos, formato RGB/RGBA 8-bit e tamanho
descomprimido; recusa APNG/metadados não permitidos, arquivos truncados e bombas
de descompressão. Blocos de cor/resolução são removidos antes do hash/envio.

Digite a pergunta (até 2.000 caracteres) e clique em “Revisar quadro e envio local”.
A prévia consulta `/api/tags` e `/api/show`, mas ainda não envia a imagem ao modelo.
Confira quadro canônico, pergunta, origem, destino, nome/digest e SHA-256.
“Preparar confirmação desta análise” cria uma aprovação única; só “Confirmar
somente esta ação” despacha a inferência. Alterações exigem descartar/revisar de
novo. Não inclui conversas, memória, notas, saúde ou arquivos não selecionados.

## Trabalho, resultado e cancelamento

Há somente um trabalho por projeto, no máximo duas prévias de imagem por cinco
minutos e fila de auditoria limitada por backpressure. A API continua disponível
enquanto a inferência/download usa thread. O cliente usa timeout de socket de
90 segundos para análise, 600 para download e 5 para cada consulta de metadados;
não há garantia de prazo absoluto de execução do processo Ollama.

O executor consome a prévia, revalida preferências e identidade antes/depois da
inferência e não repete solicitações automaticamente. Mudança de modelo/configuração
descarta o resultado. Configuração e restauração são bloqueadas enquanto há um
trabalho; cancele e aguarde seu encerramento antes de restaurar.

`dispatched` significa apenas iniciado. O recibo final confirma que o Ollama
retornou texto ou verificou o modelo baixado, **não a verdade da descrição**.
Erro/cancelamento depois de tentar enviar pode ser `uncertain`, pois o serviço
pode ter processado dados. O resultado é texto não confiável, renderizado sem
HTML e sem acesso a ferramentas, comandos ou autorização para agir. O prompt
pede incertezas e proíbe identificação de pessoas e deduções sensíveis, mas não
é garantia de comportamento do modelo. Não use a saída como identificação,
diagnóstico ou prova de fatos.

“Limpar imagem, revisão e resultado” cancela publicação e descarta dados em RAM.
Sair do painel/trocar projeto também solicita limpeza; comandos carregam ID do
projeto para que callbacks atrasados não afetem outro workspace. Se a limpeza não
chegar ao core, prévias expiram em até cinco minutos. Pedido de permissão aberto
pode precisar ser fechado no próprio WebView. Cancelar **não garante parar** uma
inferência/download já aceito pelo Ollama; ele pode continuar até terminar ou
expirar. Confira o estado antes de repetir. Não há retomada automática ao reiniciar.

## Privacidade, backup e compatibilidade

O Jarvis não grava imagens, perguntas ou resultados visuais no workspace,
SQLite, índice de memória ou auditoria. Só `vision.json` (preferências, versão
1, com validador estrito) entra no ZIP. Imagens/resultados
ficam em RAM; o navegador, sistema operacional e Ollama são fronteiras separadas,
podendo manter buffers/logs/cache. Memória não é apagada criptograficamente.

O cliente só chama HTTP loopback sem proxy/redirect e recusa nomes cloud e
metadados `remote_host`/`remote_model`. Isto pressupõe um Ollama ou `llama.cpp`
local confiável: um serviço modificado que oculta encaminhamento externo está fora
da garantia. Além da configuração padrão em `vision.json` (exigida como chave de
ativação opt-in), o painel aceita **perfis locais** do projeto (`ollama` e
`llama_cpp` em loopback via `/v1/chat/completions` multimodal com `image_url`), e
**recusa perfis em nuvem** (`openai`, `nvidia`) enquanto o consentimento NVIDIA
de visão estiver desligado. Com o consentimento ligado, o quadro revisado pode
ir a `https://integrate.api.nvidia.com/v1/chat/completions` com o modelo
`google/gemma-3-12b-it`, da família Gemma 3 documentada com imagem e mais de 140
idiomas. O pedido usa papel `user`, texto e `image_url` em PNG, sem mensagem
`system`, porque essa API Gemma aceita só `user` e `assistant`. A resposta útil
é `content`; `reasoning_content`, se vier, não substitui a descrição.
`nvidia/nemotron-nano-12b-v2-vl` não estava no catálogo hospedado consultado e é
recusado. Sem fallback para o modelo local. Não há envio direto da imagem à
internet pelo Jarvis.

Arquivo inválido/symlink é preservado e degrada só visão. Restauração descarta
prévias/aprovações/resultados, não retoma inferência e não restaura pesos do Ollama.
Para reverter o código, preserve `vision.json`; versões anteriores não o incluem
no ZIP. Não há dependência OpenCV/Pillow nova nem migração dos dados do 2.0.

Captura depende do WebView/OS e suas permissões: `getDisplayMedia` pode não estar
disponível em algumas instalações Tauri/WebKit/WebView2. Nesses casos o painel
informa a falha e permite arquivo selecionado, sem abrir outra fonte. Compilar
Tauri não comprova captura ou disponibilidade de modelo.

## Verificação

26 casos Python novos (18 domínio/adaptador/PNG + 8 API) e oito testes Node de
captura usam imagens sintéticas, modelos e mídias falsos, sem câmera, tela,
modelos reais ou dados pessoais. Cobrem consentimento, confirmação única,
expiração/hash, digest/configuração, cancelamento, recusas cloud, limites,
liberação de trilhas, isolamento, backup e inicialização degradada.

A suíte total tem 196 testes Python e 22 Node. Chromium com IPC simulado verificou
opt-in, recusa de câmera sem fallback, ausência de inferência antes da confirmação,
um envio explícito e layout em 1280/390 px sem overflow. Um PNG do canvas real foi
aceito pelo validador Python. Rust e sistemas Linux/Windows são verificados pela
CI; câmera/tela e modelo reais/GUI Tauri nativa continuam sem validação de hardware.

Referências oficiais consultadas:
[visão](https://docs.ollama.com/capabilities/vision),
[chat](https://docs.ollama.com/api/chat),
[metadados](https://docs.ollama.com/api-reference/show-model-details).
