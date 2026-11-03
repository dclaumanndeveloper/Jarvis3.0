import { useState } from "react";

type Tool = { name: string; description: string; inputSchema: Record<string, unknown> };
export function MCPCallForm({ tools, disabled, onPrepare }: { tools: Tool[]; disabled: boolean; onPrepare: (tool: string, args: Record<string, unknown>) => Promise<void> }) {
  const [tool, setTool] = useState("");
  const [argumentsText, setArgumentsText] = useState("{}");
  const [error, setError] = useState("");
  const definition = tools.find(item => item.name === tool);
  async function prepare() {
    try {
      const args = JSON.parse(argumentsText);
      if (!args || Array.isArray(args) || typeof args !== "object") throw new Error("Use um objeto JSON.");
      setError(""); await onPrepare(tool, args);
    } catch { setError("Argumentos precisam ser um objeto JSON válido. Confira o schema e o aviso retornado pelo core."); }
  }
  return <div className="proposal"><h3>Uma chamada MCP revisada</h3><p>O conteúdo abaixo é sua autorização específica, não uma instrução da IA. O programa e a ferramenta podem modificar arquivos ou usar rede. Não informe credenciais nos argumentos.</p><label>Ferramenta<select disabled={disabled} value={tool} onChange={event => { setTool(event.target.value); setArgumentsText("{}"); setError(""); }}><option value="">Selecione</option>{tools.map(item => <option key={item.name}>{item.name}</option>)}</select></label>
    {definition && <><p>{definition.description}</p><details><summary>Schema que será validado</summary><pre className="note-content">{JSON.stringify(definition.inputSchema, null, 2)}</pre></details></>}
    <label>Argumentos exatos (objeto JSON; até 32 KB)<textarea rows={8} disabled={disabled} maxLength={32000} value={argumentsText} onChange={event => setArgumentsText(event.target.value)} /></label><p>Argumentos e resposta desta chamada ficam apenas na sessão. A auditoria guarda identificador e hash, não os valores. A resposta não é enviada à IA e não comprova o efeito externo.</p>
    <button disabled={disabled || !definition} onClick={() => void prepare()}>Validar e revisar esta chamada</button><p role="status">{error}</p>
  </div>;
}
