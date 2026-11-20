# Calibração do microfone

Em **Sistema → Calibração do microfone**, você mede o **ruído do ambiente** e o **nível da sua voz** (3 segundos
de cada) e o Jarvis diz se o microfone está baixo, alto, estourando, sem sinal ou com ruído demais. Cobre a
"calibração de microfone" do [inventário de paridade](CAPABILITY_PARITY.md) como **diagnóstico**, com uma
diferença deliberada em relação ao 2.0 (abaixo).

## O que faz

1. **Medir o ruído do ambiente**: 3 s, em silêncio.
2. **Medir a minha voz**: 3 s, falando normalmente (liberado depois do passo 1).
3. Mostra uma tabela (nível médio e pico em dBFS, e a parte das amostras no máximo do sinal) e um veredito com
   frases em português sobre cada ponto.

Só acontece **por clique**: abrir o painel não toca no microfone. **Cancelar** interrompe a captura na hora.

## Privacidade

O áudio passa pelo mesmo caminho de captura do app (`captureMicrophone`, 16 kHz mono) e é analisado **na hora, na
memória, só neste computador**. **Nada é gravado, guardado, transcrito ou enviado**, e o core nem participa: só os
números da tabela ficam na tela até você sair do painel ou clicar em **Limpar resultados**. Sem persistência nova,
sem rota nova, sem backup envolvido.

## Como o veredito é decidido

| Medida | Faixas |
| --- | --- |
| Ambiente (nível médio) | abaixo de -60 dBFS silencioso · até -45 moderado · até -30 **ruidoso** (aviso) · acima disso **muito ruidoso** (problema) |
| Voz (nível médio) | abaixo de -40 **muito baixa** (problema) · até -30 **baixa** (aviso) · de -30 a -12 **adequada** · acima de -12 **alta** (aviso) |
| Estouro (clipping) | mais de **0,5%** das amostras no máximo do sinal, na voz ou no ambiente: problema |
| Relação sinal-ruído (voz menos ambiente) | 25 dB ou mais ótima · 15 a 25 boa · 8 a 15 **fraca** (aviso) · abaixo de 8 **ruim** (problema) |
| Sem sinal | pico do ambiente abaixo de -80 dBFS (e voz abaixo de -60): "Nenhum sinal", sem outras conclusões |

O veredito geral é o **pior** dos pontos. Capturas com menos de 1 s são recusadas. A relação sinal-ruído é
**aproximada**: o nível médio da voz inclui as pausas da fala e tende a subestimar. Voz em volume normal costuma
ficar entre cerca de -30 e -12 dBFS.

## Diferença em relação ao 2.0

O 2.0 gravava 2 s com `sounddevice`, calculava o RMS e **recomendava um limiar de VAD** (2× o RMS, entre 0,1 e 0,8)
para você editar em `config.py`. O 3.0 **não tem esse limiar**: o Silero VAD opcional decide por probabilidade
(ver [Voz](VOICE_SETTINGS.md)) e o push-to-talk não usa limiar de nível. Por isso o painel **descreve** os níveis e
sugere o que ajustar (ganho de entrada, distância, ambiente), mas **não aplica nada** e não altera o ganho do sistema
nem nenhuma configuração do Jarvis.

## O que não existe

Medidor de nível ao vivo, escolha do dispositivo de entrada (usa o padrão do sistema), aplicação automática de ganho
ou de limiar, histórico de calibrações, teste de eco/cancelamento e medição por frequência.

## Evidências

`micCalibration.test.mjs` usa sinais sintéticos determinísticos: RMS, pico e dB de um tom conhecido, WAV 16-bit mono
(e recusa de outros formatos), silêncio digital, ambiente silencioso com voz adequada, ambiente ruidoso e muito
ruidoso, voz muito baixa/baixa/alta, estouro, relação sinal-ruído ruim, só ambiente, capturas curtas e
determinismo. `mic-calibration.spec.mjs` afirma que **abrir o painel nunca toca no microfone**, que a permissão
negada é explicada e nada fica rodando, que o **caminho de captura real** (worklet incluído, com o microfone
sintético do Chromium) gera os números e o veredito e libera o passo da voz, e que cancelar não guarda nada.

**Não validado:** microfones reais (ganho, drivers e dispositivos Bluetooth), o aplicativo nativo Tauri e o diálogo
de permissão do sistema, Windows, leitor de tela real, CI.
