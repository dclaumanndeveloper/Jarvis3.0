# Janelas, atualização assinada e instalador de modelos (Fase 12)

A sandbox de plugins desta fase está em [Plugins](PLUGINS.md#executar-um-comando).

## Janelas múltiplas e várias telas (12a)

A janela principal usa moldura própria: arraste a faixa superior para movê-la e use
os botões para minimizar, maximizar/restaurar, fechar ou alternar tela cheia. A
Conversa abre inicialmente com a esfera visual e a navegação recolhida, que pode
ser expandida pelo botão de menu. O campo de mensagem aparece antes do histórico e
dos controles avançados; o projeto e Parar continuam acessíveis. A esfera indica gravação, reprodução ou processamento apenas
quando o aplicativo informa esses estados; ela não ativa microfone nem integração.
A animação respeita a preferência do sistema por movimento reduzido. As janelas
de painel continuam usando a moldura do sistema operacional. A confirmação de
ações, a seleção de projeto e o botão Parar continuam disponíveis.

Cada vista (menos **Sistema**) tem **Abrir em outra janela** logo abaixo do título: escolha a tela (a lista
vem do sistema operacional, com nome, resolução e qual é a da janela principal) e a vista abre numa janela
própria, posicionada nessa tela. Uma janela por vista, até **4** janelas de painel; pedir de novo traz a
existente para a frente. A janela de painel mostra só aquela vista, sem paleta de navegação, e usa o mesmo core,
os mesmos dados e as mesmas revisões e confirmações de uso único: abrir uma janela não duplica nem executa
nada. Sistema (backup, perfis, plugins, atualização) fica só na janela principal. A permissão Tauri vale
para as janelas `main` e `panel-*`.

## Atualização do aplicativo com assinatura (12b)

Em **Sistema → Atualização do aplicativo**, informe a pasta com três arquivos:

- `update.json`: `{"app": "jarvis3", "version": "0.2.0", "file": "Jarvis3-setup.exe", "size": ..., "sha256": "...", "notes": "..."}`
  (exatamente esses campos; arquivo `.msi` ou `.exe` sem pastas, até 512 MB);
- `update.json.sig`: assinatura **Ed25519** dos bytes exatos do manifesto, em base64;
- o instalador.

O core confere a assinatura com as **chaves públicas fixadas no programa** (`update_keys.json` junto do
código, não nos dados do usuário), que a versão seja **mais nova** que a instalada e que tamanho e SHA-256 do
instalador batam com o manifesto. A revisão mostra versão, chave que assinou, arquivo, tamanho, hash e notas.
Só a confirmação de uso único copia o instalador para `updates/` na pasta do perfil, confere o hash de novo
(arquivos trocados depois da revisão são recusados) e o inicia (`msiexec /i` para `.msi`), com recibo
`dispatched`: se a instalação terminou é com o instalador. **Nada é baixado** e nada é verificado sozinho.
A verificação Ed25519 é código puro (RFC 8032, conferido com os vetores do RFC), sem dependência nova.

**Pendente com você:** o programa ainda **não tem chave fixada** (`update_keys.json` vazio), então toda
atualização é recusada. Gere o par **na sua máquina**, nunca neste repositório:

```sh
python scripts/update_keys.py generate --private "$HOME/jarvis-update.priv.json" --id owner-1
python scripts/update_keys.py install --id owner-1 --public-key COLE_A_PUBLICA
```

A privada fica só no arquivo que você escolheu (modo 0600 quando o sistema permite). Não a copie
para o Git, backup público ou chat. Depois de revisar o diff, publique só a chave pública.

Para uma versão nova:

```sh
python scripts/update_keys.py manifest --folder ./release --version 0.2.0 --installer ./Jarvis3-setup.exe --notes "Notas"
python scripts/update_keys.py sign --private "$HOME/jarvis-update.priv.json" --manifest ./release/update.json
```

Aponte **Sistema → Atualização do aplicativo** para essa pasta. Instalar só funciona no Windows.
A geração da chave e a instalação real não foram feitas nesta VM.

## Instalador de modelos (12c)

Em **Sistema → Instalador de modelos**, uma lista única (`GET /v1/models/catalog`, sem rede) mostra:

- os arquivos de voz com **origem e SHA-256 fixos no código** (whisper.cpp base, Piper e a voz pt-BR, Silero
  VAD), se já estão configurados, e **Revisar download**, que mostra arquivo, servidor e hash esperado antes de
  **Confirmar download**; o arquivo é conferido pelo hash e nunca executado (Windows x64);
- como instalar o resto pelos fluxos revisados que já existem: GGUF (importar arquivo local), Ollama (pull
  revisado em cada painel), Vosk/faster-whisper (caminho manual) e palavra de ativação.

## Orb flutuante

Em **Conversa → ⚙ Voz → Abrir orb flutuante** abre-se uma janela pequena (180×180), transparente, sem moldura e
sempre no topo, que só desenha a orb. Arraste para mover; clique duas vezes (ou o mesmo botão) para fechar.

- **O que ela recebe:** o evento `orb-state` com modo, energia, esforço, ferramentas, contador de erro e batida de
  ativação (`orbWindow.ts`, validado e limitado antes de usar). Nenhum texto, id, token ou URL do core passa por ali.
- **O que ela não faz:** não liga microfone, câmera nem captura, não chama o core e não executa ação. Abrir ou fechar
  não muda configuração nem grava nada. Janela única (`orb-float`); abrir de novo não cria outra.
- **Posição:** nasce perto do canto inferior direito da tela da janela principal; a posição não é guardada.
- **Quando a Conversa não está aberta:** a orb volta para o estado parado (a Conversa é quem calcula o movimento).
- **Permissões:** `orb-float` usa as permissões padrão da janela de painel mais arrastar (`orb-window.json`).
- **Limites:** transparência e "sempre no topo" foram escritos para Windows; macOS exige o recurso
  `macos-private-api` do Tauri e não foi habilitado. Não validado na GUI real (só e2e no navegador e CI).

## O que não foi validado

Testes: `test_plugin_sandbox.py`, `test_app_update.py`, `test_model_catalog.py`, `panelWindow.test.mjs`, `orbWindow.test.mjs`,
`floating-orb.spec.mjs` e `cargo check`. Não validados: janelas e telas reais na GUI Tauri, Job Object, `PrintWindow` e instaladores no
Windows, e downloads reais (Fase 14).
