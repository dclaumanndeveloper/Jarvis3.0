# Roteiro: adicionar uma capacidade nova

Use este roteiro (também para agentes) antes de editar. Ele descreve o padrão usado por Olho de
Deus, Plugins, Identidade e Modo Desenvolvedor. Leia antes o [AGENTS.md](../AGENTS.md), a
[arquitetura](ARCHITECTURE.md) e o [inventário de paridade](CAPABILITY_PARITY.md). Se for migrar algo
do 2.0, o código de lá é referência, não autorização para importar seu acoplamento.

## 1. Decida o contrato antes do código

- **Há efeito persistente ou externo?** Então precisa de **proposta → revisão → confirmação de uso único →
  executor → recibo → auditoria**. Leitura pura, sob consulta, pode ser uma rota `GET`. Capacidade nova
  entra no **nível 3** da [autonomia](AUTONOMY.md) (sempre confirma) até o usuário pedir outro nível.
- **De onde vêm os dados?** Modelo, conversa, documento, página e plugin são **dado não confiável**: nunca
  autorização. Só a política de autonomia do core executa sem clique, e nunca a partir de texto de fora;
  nada roda ao iniciar, nada faz polling sem pedido explícito.
- **Há persistência nova?** Escreva o contrato (formato, limites, compatibilidade, backup) e use escrita
  atômica com releitura. Prefira RAM quando o dado puder ser descartado.
- **Há rede?** Hosts fixos, HTTPS, sem redirecionamento, tamanho e prazo limitados, e a revisão mostra o
  endereço exato e o que sai do computador.
- **Sobrevive à troca de projeto ou ao restore de backup?** Em geral, não: descarte revisões e aprovações.

## 2. Núcleo Python (`packages/core/src/jarvis_core/`)

1. Módulo da capacidade com um executor chamável `__call__(proposal) -> ExecutionReceipt`. Para escrita:
   `prepare(action, payload)` sela a revisão em RAM (`request_id`, `payload_hash`, TTL de 5 min, no máximo
   3 pendentes), mais `action`, `summary`, `discard`, `reset` e `close`.
2. Recibos: `CONFIRMED` só com `state_verified=True`; `FAILED` com `execution_skipped` quando nada rodou;
   interrupção é `UNCERTAIN` e **nunca** é repetida.
3. `server.py`: crie o objeto, publique o `CapabilityStatus` (nunca iniciando serviços) e chame
   `runtime.register_executor("nome", objeto)`; passe-o ao `LocalApiServer`.
4. `local_api.py`: argumento do construtor (com o nome da capacidade) e atributo `_<nome>`; `close()`. Se a
   capacidade segue o formato **status + preview/proposals/discard** (como `geo`, `identity`, `plugins` e
   `developer`), **não copie blocos de rota**: adicione uma entrada em
   `packages/core/src/jarvis_core/api_reviewed.py` (mensagens e ação padrão) e o código comum serve
   `GET /v1/<nome>`, `POST /v1/<nome>/preview|proposals|discard` e o reset/cancelamento das aprovações ao
   trocar de projeto. Capacidades com regras próprias (outros códigos de status, parâmetros extras) mantêm
   um bloco de rota próprio. O teste `test_api_reviewed_routes.py` fixa o formato comum.
5. Entradas validadas com campos exatos e tipos estritos (`True` não é `1`), limites de tamanho e texto
   sem caracteres de controle. Saídas para a tela só com rótulos seguros, nunca texto cru de terceiros.

## 3. Desktop

- `apps/desktop/src-tauri/src/<nome>.rs`: **um proxy tipado** por capacidade (copie `geo.rs` ou
  `identity.rs`); registre `mod` e o comando em `generate_handler!` no `main.rs`. O JavaScript nunca vê o
  token nem a URL do core e nenhuma variável `VITE_*` os carrega.
- `apps/desktop/src/<Nome>.tsx`: revisão visível antes de confirmar, aviso de expiração, tratamento de
  confirmação perdida (marcar como incerta, sem reenviar) e detalhes avançados recolhíveis. Monte-o em
  `App.tsx`.

## 4. Testes (sem modelo, rede ou hardware reais)

- Unidade do módulo: sucesso, entrada inválida, limite, expiração, descarte, uso único e arquivo alterado
  depois da revisão. Falha e incerteza devem ter caso próprio.
- API: `200`/`422`/`401`, aprovação de uso único e invalidação ao trocar de projeto
  (`test_identity_api.py` é um bom modelo).
- Interface: um teste em `apps/desktop/tests/e2e/` com IPC simulado, afirmando que **nada é executado sem
  confirmação**.
- Use os dublês em `regression_helpers` e a rede bloqueada por padrão (`OfflineCase`).

## 5. Documentação e inventário

- Um guia em `docs/<NOME>.md` com o que existe, o que **não** existe e os limites reais.
- Uma linha no [inventário de paridade](CAPABILITY_PARITY.md) com estado honesto (**Parcial** ou **Não migrada**).
- Link no README (o índice precisa listar o documento novo: há um teste de contrato).
- Persistência nova: descreva compatibilidade, backup e recuperação.

## 6. Verificar antes de publicar

```bash
python scripts/dev.py doctor
python scripts/dev.py check --scope core --tests   # lint F,B no core + lint completo nos arquivos novos
cd apps/desktop && npx tsc --noEmit && npm test    # e a build do Vite
```

Relate exatamente o que rodou e o que **não** foi validado (CI, Windows, modelos e hardware reais, GUI
nativa). `compileall` não é execução funcional, o TypeScript não valida o Rust e `cargo check` não valida a GUI.
Para evitar publicar um commit que o gate recusaria, instale o hook opcional: `python scripts/dev.py hooks`.
