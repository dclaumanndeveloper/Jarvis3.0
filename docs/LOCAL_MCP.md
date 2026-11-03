# MCP local — configuração e descoberta

Abra **Sistema → MCP local — catálogo de ferramentas**. Este lote implementa
configuração persistente e descoberta de metadados `stdio`. [Chamadas de ferramentas](MCP_CALLS.md)
têm fluxo separado com validação e confirmação individual. Metadados não entram
no prompt da IA nem autorizam ações.

## Configurar sem terminal

Cadastre um objeto JSON de até 20 servidores, com nomes identificadores:

```json
{
  "meu_servidor": {
    "command": "C:\\Python\\python.exe",
    "args": ["C:\\servidores\\server.py"],
    "env_names": []
  }
}
```

Use um executável local absoluto e argumentos como lista; não uma linha shell,
`.cmd`, `.bat`, `.ps1` ou `.sh`. Para JS, use `node.exe` e o script nos argumentos.
O painel não baixa servidores nem executa `npx`/instaladores implicitamente.
Limites: configuração de 32 KB, 100 argumentos de até 1.000 caracteres e 20
nomes de ambiente por servidor. Cadastro não instala ou inicia programas.

Marque habilitar e use **Revisar salvamento MCP → Confirmar**. O padrão é
desabilitado por projeto. Salvar invalida o catálogo anterior e não inicia
processos. Argumentos não devem conter senhas ou tokens. `env_names` apenas
nomeia variáveis cujos valores o servidor pode herdar do ambiente do core;
esta etapa não cria cofre nem grava valores de credenciais.

## Descobrir ferramentas

Selecione um servidor **salvo** e confira o processo mostrado. Edições ainda
não salvas no editor não alteram esse processo. **Revisar início e descoberta
de ferramentas → Confirmar** autoriza iniciar aquele executável e consultar
`initialize`/`tools/list` via JSON-RPC em stdio. Não chama `tools/call`.

O cliente foi portado do Jarvis 2.0, com identidade Jarvis3.0, diretório do
projeto e encerramento sem dependência `psutil`. Usa o protocolo 2024-11-05;
servidores sem suporte a essa versão são recusados. Limites: 1 MiB por mensagem,
1.000 ferramentas/100 páginas, 20 segundos por requisição e cancelamento global
solicitado aos 60 segundos. Não repete automaticamente chamadas.

Configuração e hash SHA-256 do executável (até 256 MiB) são conferidos antes
do início e antes de salvar o catálogo. O hash não certifica scripts, módulos
ou dependências do programa. Catálogo de até 1 MiB por servidor contém nomes,
descrições de até 1.000 caracteres e schemas. Referências externas em schemas
são recusadas; schemas são metadados, não validação/autorização para executar.
O arquivo completo tem limite de 2 MiB. A UI pagina ferramentas em grupos de 50.

## Segurança e cancelamento

**Não há sandbox.** O servidor roda com as permissões da sua conta e pode
modificar arquivos, iniciar filhos ou usar rede mesmo em `initialize`/`tools/list`.
Use somente programas confiáveis. O processo recebe ambiente reduzido e os
nomes de variáveis explicitamente permitidos; isso não impede leitura de
arquivos e credenciais aos quais sua conta já tem acesso.

O recibo inicial é de despacho. Conclusão, falha ou encerramento incerto são
encaminhados à auditoria, sem reutilizar resposta tardia após timeout.
**Cancelar descoberta** solicita interrupção e encerramento. POSIX usa grupo
de processos; Windows tenta `taskkill /T /F` e encerramento do processo direto.
É uma tentativa de limpeza, não contenção de programas maliciosos. Encerramento
abrupto do core/troca de projeto pode deixar processos descendentes; confira
o sistema antes de repetir uma descoberta cujo encerramento ficou incerto.
Sair do painel não cancela um trabalho autorizado.

Configuração e catálogo ficam em `mcp.json` no projeto e integram o backup
sem criptografia. Criar/restaurar backup fica bloqueado durante descoberta.
Restaurar dados não inicia processos nem restaura autorizações de execução.

## Paridade e verificação

Chamadas individuais com validação de argumentos e vínculo de schema/configuração
estão descritas no [guia de chamadas](MCP_CALLS.md). [Planos manuais por etapa](EXECUTION_PLANS.md)
também estão disponíveis. Integração autônoma com agentes do 2.0 permanece
pendente. Isto não anuncia MCP completo.

Sem testes adicionados/executados conforme solicitação do usuário. Checagens:
build TypeScript/Vite, sintaxe Python e diff. Não executou servidor MCP real,
compilação Rust ou validação no Windows neste ambiente.
