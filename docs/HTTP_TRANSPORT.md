# Encerramento HTTP e recusas de autenticação

O core continua serializado em HTTP loopback, com token efêmero obrigatório.
Esta correção não muda autorização, rotas, limites de entrada, recibos ou CI.

## Causa e correção

A main falhou em `core (windows-2025)` com `WinError 10053` ao esperar um 401
nas rotas da agenda; no PR anterior ocorreu na visão. A recusa podia acontecer
antes de o corpo do POST chegar. O `TCPServer.shutdown_request` padrão faz
`SHUT_WR` e fecha o socket sem consumir bytes ainda em trânsito. Um fechamento
com entrada pendente pode provocar reset TCP e perder a resposta HTTP no Windows.

O servidor agora mantém a recusa imediata, faz half-close de escrita e descarta
bytes opacos antes do close final. Não interpreta JSON nem processa outra
requisição. Limites fixos: **250 ms no total**, **1 MiB**, blocos de até8KiB.
EOF, timeout ou erro de conexão encerram a drenagem; close ocorre em `finally`.
Um cliente lento ou que envia continuamente não estende o prazo por bloco.
Ao exceder os limites o fechamento é forçado; não se promete entregar resposta
a cliente que envia corpo arbitrariamente grande ou retém a conexão indefinidamente.

Não há repetição de requisição, fallback, relaxamento de autenticação, mudança
de status esperado ou exclusão de testes. Permanecem pendentes os timeouts HTTP
ao core no Rust e a proteção geral contra conexões lentas antes do despacho.

## Evidências e regressões

O teste com socket real envia cabeçalhos sem corpo, recebe o 401, envia o corpo
atrasado e verifica fechamento sem executar turno. Antes da correção, no Linux,
falhou com endpoint já desconectado; os testes determinísticos também falharam
porque não existia drenagem. Depois passaram, junto com regressões de:

- envio de corpo atrasado e 32 POSTs não autorizados consecutivos;
- ordem half-close → drenagem → close;
- teto de bytes para cliente que continua enviando;
- prazo total que não é renovado a cada chunk;
- timeout, reset e socket já desconectado, sempre com close.

Usam dados sintéticos, sem modelo, microfone, provedor ou credencial real.
O conjunto roda nas matrizes core Linux/Windows existentes. Reverter a sobrescrita
de `shutdown_request` restaura o comportamento anterior e pode reabrir a corrida;
não existe migração ou mudança de dados persistentes.
