# Voz do dono (verificação local, opcional, por consentimento)

**Estado: parcial.** Existe o armazenamento e a comparação (`packages/core/src/jarvis_core/owner_voice.py`,
capacidade `owner_voice`, nível 3: cadastrar e apagar sempre pedem confirmação). **Ainda não existe** o
passo que transforma áudio em vetor de voz: ele depende de um modelo local que **não foi baixado** e só
será baixado com autorização do usuário. Também não há rota, tela, Rust nem botão. Sem isso, nada grava
nem compara a voz de ninguém.

Isto é **biometria de voz**, diferente dos rótulos `Locutor 1`, `Locutor 2`… de
[VOICE_SETTINGS](VOICE_SETTINGS.md#rótulos-locais-de-locutor-heurística-acústica-sem-biometria), que
continuam sendo só agrupamento acústico da sessão, sem identificar ninguém.

## Salvaguardas (aplicadas no código)

- **Só local.** Sem nuvem e sem envio. O arquivo `owner-voice.json` fica na pasta de dados do perfil, com
  permissão 0600 onde o sistema permite, **fora do backup ZIP do projeto**, e some junto com o perfil.
- **Consentimento antes de tudo.** Cadastrar exige marcar o texto de consentimento, **três amostras**
  parecidas entre si (similaridade mínima 0,60) e uma revisão com confirmação de uso único. Há **um único
  dono**; um segundo cadastro só depois de apagar o primeiro.
- **Sem áudio.** O arquivo guarda só as datas, o nome do modelo e o vetor médio (256 números).
- **Só quando você pede.** Verificar compara um vetor com o cadastro e responde "parece a sua voz" ou não
  (limite 0,50, **fixo e não calibrado**). Nada é guardado: sem resultado salvo, sem histórico, sem auditoria
  de quem falou. No máximo 20 verificações por minuto.
- **Fácil de apagar.** Apagar é revisado e confirmado e também remove um arquivo inválido.
- **Não libera nada.** O resultado não autoriza ação alguma, não filtra a escuta contínua e nenhuma outra
  parte do Jarvis o usa. Só texto digitado ou falado pelo usuário na Conversa conta como pedido.
- **É heurística.** Ruído, resfriado e microfone mudam o resultado; uma gravação da sua voz pode passar; o
  limite não foi calibrado com a sua voz.

## Contrato do arquivo

JSON `{"version": 1, "model": "wespeaker-resnet34", "owner": {...}}`, até 16 KB, com `owner` contendo
exatamente `id` (16 caracteres), `created_at`, `consent_at` (ISO 8601) e `embedding` (256 números finitos).
Arquivo inválido, de outro modelo ou link simbólico é ignorado (nada é comparado) e pode ser apagado pela
revisão de "apagar". Trocar de modelo exige apagar e cadastrar de novo.

## O que vem depois (não está feito)

1. Baixar o modelo escolhido, **WeSpeaker ResNet34 em ONNX**, pelo mesmo caminho do Silero (botão
   explícito, endereço e hash fixos, tamanho e hash conferidos antes de carregar). **Antes do download** é
   preciso mostrar ao usuário tamanho, hash e licença exatos, inclusive a dos pesos treinados no VoxCeleb, e
   obter a autorização dele.
2. Calcular o vetor a partir do áudio no worker local, com testes que não dependam do modelo real.
3. Rota, proxy tipado no Rust e tela com cadastro de três frases, verificação sob pedido e apagar.
4. Opcional e em entrega à parte: ignorar outras vozes na escuta contínua. **Não** está decidido; um erro
   aí descartaria comandos legítimos do dono.

## O que não foi validado

Só testes sintéticos com vetores gerados por semente (`test_owner_voice.py`). Nenhum modelo, microfone, voz
real, Windows ou GUI foi usado. A qualidade da verificação em português do Brasil é desconhecida.
