# Estabilização e regressão dos fluxos críticos

Em 7 de novembro de 2026, o usuário autorizou adicionar/executar testes para
esta fase, substituindo a orientação anterior de entregas sem novos testes.
Não foi alterada a política de aprovação de ações do aplicativo.

## Cobertura adicionada

43 casos unittest novos usam somente projetos temporários, exports Apple XML
sintéticos e adaptadores Ollama/MCP falsos. Os fixtures bloqueiam conexões de
rede; somente os testes da API liberam o loopback 127.0.0.1. O validador MCP
continua sendo executado em subprocesso real, sem recuperação de referências
externas. Nenhum modelo, ferramenta MCP real ou dado pessoal é necessário.

| Área | Casos novos | Contratos verificados |
| --- | ---: | --- |
| Memória semântica | 9 | Opt-in, prévia sem inferência, hash/digest, lote atômico, exclusões, cancelamento e isolamento |
| Assistente de planos | 6 | Seleção explícita, mudança de configuração/vínculo, schema, cancelamento e nenhuma execução/salvamento automático |
| Planos MCP | 5 | Criação de uso único, revisão, reserva durável, recuperação incerta e cancelamento |
| Validador MCP | 4 | Tipos/draft, referências remotas, limite de argumentos e timeout sem exposição de conteúdo |
| Produtividade | 3 | Pausa/retomada após reiniciar, adiamento, resolver/reabrir e isolamento |
| Apple Saúde | 4 | Prévia sem escrita, deduplicação, rollback por cancelamento, rejeição de entidades e ZIP ambíguo |
| Manutenção de memória | 2 | Rollback congelado sem alterar originais e recuperação de falha preservando retenção/exclusões |
| Backup | 5 | Novos bancos/arquivos no roundtrip, cópia de segurança, travessia, links simbólicos e manifesto inválido |
| API HTTP | 5 | Autenticação, confirmação única, revogação, backup bloqueado por job e revalidação de exclusão |

São 143 testes Python no total após esta entrega. Testes de links simbólicos
podem ser pulados em runners que não permitem criá-los; não são contados como
aprovados nesses ambientes. O relatório do unittest informa esse estado.

## Correções demonstradas pelos testes

- Backup: recusar links simbólicos de origem/destino antes de abrir/truncar ZIP,
  impedir saída dentro dos diretórios exportados e tratar manifesto não-objeto
  como erro controlado. A recusa evita exportar dados fora do projeto; não é
  sandbox contra um processo concorrente que altere o filesystem durante a cópia.
- Reindexação: falhas de memória/I/O retornam recibo de falha após a tentativa
  de recuperar o snapshot, em vez de escapar do executor como exceção sem recibo.

## Reproduzir

Com o setup de desenvolvimento pronto:

```sh
python scripts/dev.py check --scope core --tests
```

Os testes também entram no discover já usado pela CI Linux/Windows, sem enfraquecer
o `Agentic gate`. O ruleset `check` foi confirmado Active via API, com PR/check
obrigatórios e sem bypass. O resultado da CI deve ser conferido no PR desta fase.

## Limites

Isso não é E2E da UI Tauri, execução de modelo real, ferramenta MCP real,
export Apple pessoal ou validação de microfone/voz. Não há novo instalador ou
sidecar empacotado. Não declara paridade integral nem cobertura percentual do
produto; testes dos serviços não comprovam comportamento da interface aberta.

A auditoria de dependências e o alerta `glib` ainda pendente estão registrados
em [DEPENDENCY_SECURITY.md](DEPENDENCY_SECURITY.md). CI funcional verde não
significa ausência de vulnerabilidades na cadeia de dependências.
