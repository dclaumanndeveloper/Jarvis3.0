# Olho de Deus (fases 11a–11d): dados públicos, só sob revisão

Na aba **Olho de Deus**, você consulta sete camadas públicas e as vê num **globo** e em tabelas:
**terremotos** (USGS), **ISS** (Where the ISS at?), **voos** (adsb.lol), **navios** (Fintraffic AIS) e
**trânsito** (Fintraffic TMS) e **câmeras** (cadastro das câmeras rodoviárias da Fintraffic e da Caltrans,
distrito 4, região da baía de São Francisco; a imagem é pedida à parte). As demais camadas do 2.0 ainda não existem (veja [paridade](CAPABILITY_PARITY.md)).

## Como funciona

1. Marque as camadas (voos, navios, trânsito e câmeras precisam de um ponto central: digite latitude e longitude, escolha uma cidade da lista ou use **Escolher no globo**) e clique em **Revisar
   consulta**. A revisão mostra, camada por camada, o provedor, o **endereço exato** e **o que sai
   do computador**.
2. **Confirmar** (uso único, 5 minutos) faz uma consulta por camada. Nada é repetido sozinho:
   não há atualização automática nem consulta ao abrir o app ou a aba.
3. Os dados ficam **só na memória** (até 500 contatos por camada), marcados como "antigos" depois
   de 1 hora, e somem ao trocar de projeto, restaurar um backup ou fechar o app.

### Escolher o ponto central

A lista de cidades é fixa e vem embutida no app (nada é consultado). **Escolher no globo** converte o
clique em latitude e longitude **arredondadas a 2 casas decimais** (cerca de 1 km), o que também reduz o
que os voos recebem. O globo mostra uma mira no ponto escolhido, mesmo antes de qualquer consulta.
O Jarvis continua sem descobrir a sua localização. Escolher o ponto nunca envia nada.

## Câmeras: cadastro e imagem estática

**Critério do catálogo:** só câmeras que um órgão público publica de propósito em dados abertos
(Fintraffic, Caltrans, LTA de Singapura, TfL de Londres). Nada de varredura de IPs, diretórios de
câmeras expostas por engano, câmeras privadas ou raspagem de sites sem API. Cada fonte é uma camada com
host fixo e imagens só sob revisão. **Brasil:** nenhuma API oficial aberta de imagens estáticas foi
encontrada (DNIT e Recife publicam contagens e radares, o COR-Rio não expõe imagens); entra quando
houver uma fonte oficial verificada. Singapura entrega as imagens como `application/octet-stream`, aceito
só para esse host, sempre conferido pelos bytes (JPEG/PNG, tamanho e dimensões).

O cadastro (nome, posição, horário) vem como as demais camadas. **Nenhuma imagem é baixada junto.**
Em cada câmera, **Pedir imagem** abre uma revisão própria com o endereço exato
(Fintraffic: `https://weathercam.digitraffic.fi/C0000000.jpg`, montado a partir do identificador `C` + 7
dígitos; Caltrans: `https://cwwp2.dot.ca.gov/data/d4/cctv/image/<a>/<b>.jpg`, montado a partir do
identificador `<a>/<b>` de letras minúsculas, dígitos, `_` e `-`; Singapura (LTA): `https://images.data.gov.sg/api/traffic-images/AAAA/MM/<uuid>.jpg`; Londres (TfL): `https://s3-eu-west-1.amazonaws.com/jamcams.tfl.gov.uk/NNNNN.NNNNN.jpg`, só esse prefixo do bucket compartilhado; sempre de uma câmera da lista e nunca um
endereço digitado ou vindo do provedor). Ao confirmar (uso único):

- uma única imagem, por HTTPS, sem redirecionamento, sem cookies, sem compressão, DNS público;
- JPEG ou PNG de até **2 MiB**, no máximo **4096 px por lado** e **12 milhões de pixels**,
  conferidos pelo cabeçalho no worker e de novo no core; a imagem **não é decodificada, interpretada
  por IA nem executada**, e só é mostrada como figura;
- fica **só na memória** (até 4 imagens; as mais antigas saem) e some ao trocar de projeto, restaurar
  um backup ou fechar o app; o provedor vê seu IP, o horário e qual câmera foi pedida.

A imagem pode mostrar pessoas ou veículos e ser mais antiga que o cadastro. O player web de páginas de
terceiros e o catálogo mundial de câmeras **não** foram migrados.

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
- **Zoom e camadas:** os botões **+** e **−** (ou as teclas `+` e `-` com o globo em foco) aproximam de 1× a 6×;
  **Zerar vista** volta ao padrão. **Mostrar no globo** esconde ou mostra uma camada já consultada,
  sem consulta e sem apagar dados das tabelas.
- **Tabelas:** o filtro procura no nome e no detalhe; a ordem pode ser por mais recentes, nome ou
  distância do ponto central (o ponto digitado, escolhido da lista ou clicado no globo).
- **Sem rede própria:** o globo só desenha dados já consultados sob revisão; girar, selecionar e
  centralizar nunca fazem consulta.

## O que sai do computador

| Camada | Fonte | O que o provedor recebe |
| --- | --- | --- |
| Terremotos | `earthquake.usgs.gov` (feed das últimas 24 h) | O seu endereço IP e o horário |
| ISS | `api.wheretheiss.at` | O seu endereço IP e o horário |
| Voos | `api.adsb.lol`, 250 milhas náuticas ao redor das coordenadas | O IP, o horário e as coordenadas digitadas (5 casas decimais) |
| Navios | `meri.digitraffic.fi` (`/api/ais/v1/locations`, AIS da Finlândia) | O seu endereço IP e o horário; **as coordenadas não saem**: o recorte de 463 km é feito aqui |
| Câmeras (cadastro) | `tie.digitraffic.fi` (`/api/weathercam/v1/stations`) | O seu endereço IP e o horário; **as coordenadas não saem** |
| Câmeras Caltrans (cadastro) | `cwwp2.dot.ca.gov` (`/data/d4/cctv/cctvStatusD04.json`) | O seu endereço IP e o horário; **as coordenadas não saem** |
| Câmeras Singapura (cadastro) | `api.data.gov.sg` (`/v1/transport/traffic-images`) | O seu endereço IP e o horário; **as coordenadas não saem** |
| Câmeras Londres (cadastro) | `api.tfl.gov.uk` (`/Place/Type/JamCam`, aceita gzip, cerca de 1 MB descomprimido) | O seu endereço IP e o horário; **as coordenadas não saem**; a data mostrada é a do cadastro, não a da imagem |
| Câmeras (imagem) | `weathercam.digitraffic.fi`, `cwwp2.dot.ca.gov`, `images.data.gov.sg` ou `s3-eu-west-1.amazonaws.com`, uma imagem por revisão | O IP, o horário e qual câmera |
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
  recusadas e o IP verificado é o usado), TLS padrão, sem redirecionamentos, sem conteúdo comprimido (exceto `gzip` dos dois hosts da Fintraffic, que o exigem, com expansão limitada a 8 MiB),
  tipo `application/json`, até **8 MiB** (já descomprimido) e **15 s** por pedido, num subprocesso com ambiente mínimo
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
- Uma consulta por vez; até 3 revisões pendentes, de 1 a 7 camadas cada; revisões e aprovações pendentes são descartadas ao
  trocar de projeto e ao restaurar um backup. Sem persistência nova.

## Não validado

Testes em Linux com respostas simuladas e um worker real que só exercita a validação (sem rede). A
matemática do globo tem testes Node, e o desenho foi conferido no Chromium com o Tauri simulado (a
especificação e2e `earth.spec.mjs` cobre o canvas, a seleção e a ausência de atualização automática).
A resposta real dos provedores, a cobertura, o desempenho com 500 pontos, a WebView do Tauri e o
Windows não foram observados.

## O que já foi conferido com respostas reais

Em 19/11/2026 foram baixadas uma resposta real de cada fonte (USGS, ISS, adsb.lol, Fintraffic AIS, TMS e
câmeras, Caltrans D4) e uma imagem de cada fornecedor de câmera, e passadas pelos mesmos analisadores
e validações do core: todas as camadas produziram contatos válidos e as duas imagens (1280×720 e
320×260, JPEG) passaram na verificação de cabeçalho. Isso mostrou que a Fintraffic **recusa** (HTTP 406)
pedidos sem `gzip`, e o worker passou a aceitá-lo só para esses dois hosts. **Não** foi exercitado o
worker completo (resolução de DNS própria com IP fixado, que não funciona atrás do proxy do ambiente de
desenvolvimento), a interface nativa nem o Windows.

### Conferir o worker de ponta a ponta no seu computador

`python scripts/earth_smoke.py` mostra o que faria e **não envia nada**. Com `--yes`, usa o mesmo
caminho do app (o worker em subprocesso, com DNS próprio, IP público fixado, TLS e limites) para
fazer **uma consulta por camada** e baixar **uma imagem** de cada fornecedor de câmera, e imprime
quantos contatos vieram, o tempo e as dimensões das imagens. São só pedidos de leitura aos hosts fixos
da tabela acima; os provedores veem o seu IP e o horário, e os dois pontos usados são cidades
públicas fixas (Helsinque e São Francisco), nunca a sua localização. Nada é gravado. Use-o depois de
atualizar o app ou quando um provedor mudar o formato.
