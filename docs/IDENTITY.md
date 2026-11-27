# Identidade do Jarvis (fase 12c)

Em **Sistema → Identidade do Jarvis**, você escreve e edita como quer descrever o assistente: nome,
tom (neutro, formal, descontraído, direto ou acolhedor), seis **traços de estilo** de 0 a 100
(curioso, preciso, protetor, eficiente, empático, crítico), até 6 **valores**, até 6 **limites** e
um texto **Sobre**.

## O que isso é, e o que não é

- **É uma descrição e um texto de estilo.** Serve para você ler e, se quiser, para **colar no
  início de uma mensagem** (botão *Inserir identidade no início da mensagem*, na conversa com um
  perfil de IA). Você vê e edita o texto, e o envio continua passando pela revisão de sempre.
- **Não é uma mente.** Traços, valores e limites não sentem nada, não aprendem sozinhos, não mudam
  com o uso e não se atualizam em segundo plano. Mudam só quando **você** salva uma alteração.
- **Não concede nada.** Nenhuma permissão, capacidade ou ação depende da identidade. O texto de
  estilo termina dizendo isso. Conteúdo externo, plugins e respostas de modelos continuam sendo dado
  não confiável.
- **Não é enviada sozinha.** Nada vai a um modelo ou à rede sem você inserir o texto e confirmar o
  envio daquela mensagem.

## Como salvar

1. **Revisar alterações** mostra campo a campo o antes e o depois e o texto de estilo resultante. Nada é gravado.
2. **Preparar confirmação** e **Confirmar** (uso único, 5 minutos) gravam o arquivo.
3. O Jarvis relê o arquivo: gravação que não confere é `uncertain`, sem repetir. Se o arquivo mudou
   depois da revisão, nada é gravado.

## Onde fica e limites

- `identity.json` na **pasta de dados do perfil**: é uma configuração do perfil, não de um projeto, então
  **não entra no backup de projeto** e vale em todos os projetos. Até 16 KB.
- Campos exatos e validados: nome até 40 caracteres, itens até 100, Sobre até 400, traços inteiros de
  0 a 100, sem caracteres de controle, sem repetidos; o texto de estilo final tem no máximo 1.500
  caracteres. Arquivo inválido, grande demais ou link simbólico é **ignorado** (vale o padrão) e
  **nunca sobrescrito**: corrija ou apague o arquivo para salvar de novo.
- Trocar de projeto descarta revisões e aprovações pendentes da identidade.

## API

`GET /v1/identity` (estado, padrão, texto de estilo e limites) e `POST /v1/identity/preview`,
`/v1/identity/proposals`, `/v1/identity/discard`, com token do core. Na interface, o acesso passa por um
comando tipado do desktop. Sugestões revisadas de preferências em [agentes revisados](REVIEWED_AGENTS.md#3-aprendizado-proposto-e-seleção-revisada-de-plugins-7c)
delegam ao `IdentityStore` com verificação de `base_sha` e confirmação de uso único.
