# Olho de Deus (fases 11a–11c): dados públicos, só sob revisão

Na aba **Olho de Deus**, você consulta cinco camadas públicas e as vê num **globo** e em tabelas:
**terremotos** (USGS), **ISS** (Where the ISS at?), **voos** (adsb.lol), **navios** (Fintraffic AIS) e
**trânsito** (Fintraffic TMS). Câmeras e as demais camadas do 2.0 ainda não existem (veja
[paridade](CAPABILITY_PARITY.md)).

## Como funciona

1. Marque as camadas (voos, navios e trânsito pedem latitude e longitude que **você** digita) e clique em **Revisar
   consulta**. A revisão mostra, camada por camada, o provedor, o **endereço exato** e **o que sai
   do computador**.
2. **Confirmar** (uso único, 5 minutos) faz uma consulta por camada. Nada é repetido sozinho:
   não há atualização automática nem consulta ao abrir o app ou a aba.
3. Os dados ficam **só na memória** (até 500 contatos por camada), marcados como "antigos" depois
   de 1 hora, e somem ao trocar de projeto, restaurar um backup ou fechar o app.

## O globo

- **Desenho:** projeção ortográfica em canvas, com um contorno dos continentes **embutido e
  offline** (Natural Earth `ne_110m_land`, **domínio público**; a origem e o hash do arquivo de
  origem estão registrados em `earthLand.json`). É só um desenho de referência, não uma fonte
  cartográfica. O contorno é carregado apenas quando um globo é exibido.
- **Como usar:** arraste para girar, ou use as setas do teclado com o globo em foco (ou os botões
  ←, →, ↑, ↓); **Zerar vista** volta ao padrão. Clique num ponto para selecioná-lo; na tabela,
  **Ver no globo** destaca o contato e centraliza a vista nele. Pontos de dados antigos ficam
  esmaecidos; só aparecem os do lado visível da Terra.
- **Acessível:** o globo tem um nome que diz quantos contatos estão visíveis, e **tudo o que ele
  mostra também está nas tabelas**, que são a alternativa por texto e teclado.
- **Sem rede própria:** o globo só desenha dados já consultados sob revisão; girar, selecionar e
  centralizar nunca fazem consulta.

## O que sai do computador

| Camada | Fonte | O que o provedor recebe |
| --- | --- | --- |
| Terremotos | `earthquake.usgs.gov` (feed das últimas 24 h) | O seu endereço IP e o horário |
| ISS | `api.wheretheiss.at` | O seu endereço IP e o horário |
| Voos | `api.adsb.lol`, 250 milhas náuticas ao redor das coordenadas | O IP, o horário e as coordenadas digitadas (5 casas decimais) |
| Navios | `meri.digitraffic.fi` (`/api/ais/v1/locations`, AIS da Finlândia) | O seu endereço IP e o horário; **as coordenadas não saem**: o recorte de 463 km é feito aqui |
| Trânsito | `tie.digitraffic.fi` (`/api/tms/v1/stations` e `.../stations/data`, dois pedidos) | O seu endereço IP e o horário; **as coordenadas não saem**: o recorte de 463 km é feito aqui |

O Jarvis **nunca descobre a sua localização**: só as coordenadas que você digitar são usadas, e só os
voos as recebem. Navios e trânsito baixam o conjunto da Finlândia e o Jarvis descarta, no seu
computador, o que está a mais de 463 km do ponto (nada é gravado). Fora da Finlândia o resultado é
vazio, o que é válido. Navios mostram MMSI (nove dígitos), posição e velocidade; trânsito mostra a
velocidade média de 5 minutos por sentido, só de estações em coleta. Não há cookies, contas nem chaves.

## Segurança e limites

- **URLs fixas:** o worker monta o endereço a partir de uma tabela de hosts; nada da requisição vira
  URL. Outro host, caminho relativo ou redirecionamento é recusado.
- **Rede restrita:** HTTPS na porta 443, DNS **público** (respostas privadas, locais ou mistas são
  recusadas e o IP verificado é o usado), TLS padrão, sem redirecionamentos, sem conteúdo comprimido,
  tipo `application/json`, até **4 MiB** e **15 s** por pedido, num subprocesso com ambiente mínimo
  e prazo próprio (25 s no core, 22 s no worker).
- **Dado não confiável:** cada registro é validado no worker **e de novo no core** (campos exatos,
  números finitos e dentro do intervalo, horários não futuros, texto sem caracteres de controle); um
  registro malformado é descartado sozinho, e uma resposta sem nenhum registro válido é um erro. O
  conteúdo dos provedores nunca autoriza ações, nunca vai à IA e nunca é executado.
- **Falhas:** uma camada que falha mantém os dados anteriores dela e aparece no aviso; se nenhuma
  responder, o recibo é uma falha e nada é substituído. O recibo é `confirmed` só se ao menos uma camada
  trouxe dados válidos.
- **Incompletude:** ADS-B é incompleto. Ausência de marcador não prova ausência de voo ou terremoto.
- Cada camada regional tem até 500 contatos, os mais próximos primeiro; o recorte é feito **antes** do
  limite e conferido de novo no core.
- Uma consulta por vez; até 3 revisões pendentes, de 1 a 5 camadas cada; revisões e aprovações pendentes são descartadas ao
  trocar de projeto e ao restaurar um backup. Sem persistência nova.

## Não validado

Testes em Linux com respostas simuladas e um worker real que só exercita a validação (sem rede). A
matemática do globo tem testes Node, e o desenho foi conferido no Chromium com o Tauri simulado (a
especificação e2e `earth.spec.mjs` cobre o canvas, a seleção e a ausência de atualização automática).
A resposta real dos provedores, a cobertura, o desempenho com 500 pontos, a WebView do Tauri e o
Windows não foram observados.
