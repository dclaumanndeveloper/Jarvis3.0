# Navegador passo a passo (fase 15.10)

Em **Pesquisa → Navegador passo a passo** você entra num site e preenche formulários com o Jarvis, sem perder o
controle: **um site por sessão** e **cada passo revisado e confirmado**. É a parte de "navegador com login e
formulários" do [roteiro de paridade](PARITY_ROADMAP.md).

## Como funciona

1. Digite um endereço HTTPS e clique em **Revisar abertura**. A revisão mostra o endereço; só ao confirmar a
   página é baixada. O texto e os formulários aparecem na tela (o HTML do site nunca é desenhado).
2. Preencha um formulário e clique em **Revisar envio**. A revisão lista **todos** os campos que vão: os que você
   preencheu, os **ocultos** que vêm da página, as caixas marcadas e o botão. Senhas aparecem como
   `•••••• (N caracteres; não é guardada)`.
3. Confirme. O formulário vai ao site, a resposta vira a página atual e qualquer revisão anterior deixa de valer.

## Regras

| Regra | Valor |
| --- | --- |
| Sites | Só HTTPS público na porta 443 (o mesmo filtro da [pesquisa web](WEB_RESEARCH.md)): DNS conferido e fixado, sem IP, rede local ou proxy |
| Sessão | Um site (host) por vez; outro site exige encerrar a sessão. Até 30 passos. Termina sozinha após 15 min sem uso e ao trocar de projeto |
| Envio | Só para o mesmo host da sessão, por GET ou POST de formulário comum (`application/x-www-form-urlencoded`) |
| Redirecionamentos | Até 5, só no mesmo host e sempre como GET. Ir para outro site para a sessão no ponto; um 307/308 após envio (reenviar o formulário) também para |
| Campos | Exatamente os do formulário: campos desconhecidos ou ocultos alterados são recusados; opções de lista e de rádio precisam existir |
| Recusados | Formulários com cartão, código de segurança, validade, conta bancária, CPF/RG/CNH/passaporte ou envio de arquivo: preencha esses no seu navegador |
| Aceite | Caixa de termos, consentimento, privacidade ou newsletter marcada aparece como **ATENÇÃO — MARCA ACEITE OU CONSENTIMENTO** |
| Senha | Digitada para um passo; fica só na memória do core até ele rodar e é descartada. Nunca vai para a revisão, o journal, a auditoria, o backup nem o disco, e nunca é preenchida sozinha |
| Cookies | Só na memória, só desta sessão e só para o host dela; encerrar apaga tudo |
| Resposta | Só texto (HTML ou texto puro, até 512 KiB, sem compressão). Downloads são recusados. JavaScript não roda |
| Falha | Se a rede cai depois do envio, o recibo é **incerto**: confira no site; o Jarvis não repete o envio |

A proposta guardada no journal tem só um identificador e um HMAC com chave sorteada a cada execução; o resumo
mostra os campos com a senha mascarada.

## Limites honestos

- Sites que montam a página ou o login com JavaScript, usam captcha, login por outro domínio (SSO) ou passkey
  não funcionam aqui.
- O Jarvis não sabe o que o site faz com o envio (entrar, salvar, inscrever, comprar): a revisão avisa que não dá
  para desfazer daqui.
- Ainda não foi validado com sites reais (Fase 15); veja [VALIDATION.md](VALIDATION.md).
