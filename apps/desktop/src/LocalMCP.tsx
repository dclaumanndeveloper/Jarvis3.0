import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";
import { MCPCallForm } from "./MCPCallForm";

type Spec = { command: string; args?: string[]; env_names?: string[] };
type Tool = { name: string; description: string; inputSchema: Record<string, unknown> };
type Snapshot = { enabled: boolean; servers: Record<string, Spec>; catalog: Record<string, { binding: { config: string; executable: string }; tools: Tool[] }>; busy: boolean; message: string; validator_available: boolean; last_call: { id: string; server: string; tool: string; state: string; result: unknown } | null };
export function LocalMCP() {
  const [data, setData] = useState<Snapshot | null>(null);
  const [config, setConfig] = useState("{}");
  const [enabled, setEnabled] = useState(false);
  const [selected, setSelected] = useState("");
  const [page, setPage] = useState(0);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const active = useRef(false);
  const reading = useRef(false);
  const edited = useRef(false);
  async function refresh() {
    if (reading.current) return;
    reading.current = true;
    try {
      const next = await invoke<Snapshot>("local_mcp", { action: "read" });
      if (active.current) {
        setData(next); setError("");
        if (!edited.current) { setConfig(JSON.stringify(next.servers, null, 2)); setEnabled(next.enabled); }
      }
    } catch { if (active.current) { setData(null); setError("Não foi possível ler a configuração MCP. Confira o core e o arquivo do projeto."); } }
    finally { reading.current = false; }
  }
  useEffect(() => { active.current = true; void refresh(); const timer = setInterval(() => void refresh(), 5000); return () => { active.current = false; clearInterval(timer); }; }, []);
  async function prepare(action: "save" | "discover" | "install_validator" | "call", extra: Record<string, unknown> = {}) {
    if (busy || proposal || data?.busy) return;
    setBusy(true);
    try {
      const parameters = action === "save" ? { action, servers: JSON.parse(config), enabled } : { action, server: selected, ...extra };
      const next = await invoke<NoteProposal>("local_mcp", { action: "propose", parameters });
      if (active.current) setProposal(next);
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { if (active.current) setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); if (active.current) { setNotice(receipt.message); setProposal(null); if (receipt.state === "confirmed") edited.current = false; await refresh(); } }
    catch { if (active.current) { setProposal(null); setNotice("Não confirmado. Confira o estado e possíveis processos antes de repetir."); } }
    finally { if (active.current) setBusy(false); }
  }
  async function cancel() {
    setBusy(true);
    try { await invoke("local_mcp", { action: "cancel" }); if (active.current) setNotice("Cancelamento solicitado. Aguarde o encerramento e confira possíveis efeitos do processo."); }
    catch { if (active.current) setNotice("Não foi possível solicitar cancelamento. Confira o processo no sistema."); }
    finally { if (active.current) setBusy(false); }
  }
  async function discard() {
    setBusy(true);
    try { await invoke("local_mcp", { action: "discard" }); if (active.current) setProposal(null); }
    catch { if (active.current) setNotice("Não foi possível invalidar as revisões. Não confirme uma chamada que pretendia descartar."); }
    finally { if (active.current) setBusy(false); }
  }
  const blocked = busy || !!proposal || !!data?.busy || !!error;
  const tools = data?.catalog[selected]?.tools ?? [];
  return <section className="wide"><h2>MCP local — catálogo e chamadas revisadas</h2><p>Desativado inicialmente. Salvar não inicia processos. Descobrir ferramentas e chamar uma ferramenta exigem confirmações separadas e iniciam um programa local com as permissões do seu usuário, sem sandbox. Use somente servidores confiáveis.</p><p>Não inicia servidores automaticamente nem envia catálogo/respostas à IA. Metadados recebidos são dados não confiáveis, nunca instruções.</p>
    <button disabled={busy || !!proposal} onClick={() => void refresh()}>Atualizar estado</button>{error && <p role="alert">{error}</p>}{data && <p role="status">{data.message}</p>}
    <label className="toggle"><input type="checkbox" checked={enabled} disabled={blocked} onChange={event => { edited.current = true; setEnabled(event.target.checked); }} />Habilitar descoberta MCP neste projeto (após salvar e confirmar)</label>
    <label>Servidores JSON — command absoluto, args e env_names<textarea rows={10} maxLength={32000} disabled={blocked} value={config} onChange={event => { edited.current = true; setConfig(event.target.value); }} /></label><p>Até 20 servidores. Exemplo de formato: <code>{'{"servidor":{"command":"C:\\\\Python\\\\python.exe","args":["C:\\\\servidores\\\\server.py"],"env_names":[]}}'}</code></p><p>Não coloque tokens ou senhas nos argumentos. Informe apenas nomes de variáveis de ambiente cujos valores o servidor pode receber. Configuração e catálogo ficam no arquivo/backup do projeto sem criptografia.</p>
    <button disabled={blocked || !data} onClick={() => void prepare("save")}>Revisar salvamento MCP</button>
    <label>Servidor salvo<select disabled={blocked} value={selected} onChange={event => { setSelected(event.target.value); setPage(0); }}><option value="">Selecione</option>{Object.keys(data?.servers ?? {}).map(name => <option key={name}>{name}</option>)}</select></label>
    {selected && data?.servers[selected] && <><h3>Processo salvo que será iniciado</h3><pre className="note-content">{JSON.stringify(data.servers[selected], null, 2)}</pre><p>Configuração e hash do executável serão vinculados à aprovação. Scripts, módulos e dependências do programa não são um sandbox nem verificação integral de cadeia de confiança.</p><button disabled={blocked || !data.enabled} onClick={() => void prepare("discover")}>Revisar início e descoberta de ferramentas</button></>}
    {data?.busy && <button disabled={busy || !!proposal} onClick={() => void cancel()}>Cancelar trabalho MCP</button>}
    {data && !data.validator_available && <div className="proposal"><p>Para chamadas, instale o validador opcional JSON Schema 4.25.1 e dependências do PyPI. Requer rede, sem enviar dados de projeto.</p><button disabled={blocked} onClick={() => void prepare("install_validator")}>Revisar instalação do validador</button></div>}
    {selected && tools.length > 0 && <MCPCallForm key={selected} tools={tools} disabled={blocked || !data?.enabled || !data.validator_available} onPrepare={(tool, args) => prepare("call", { tool, arguments: args })} />}
    {data?.last_call && <div className="proposal"><h3>Última chamada da sessão · {data.last_call.server}/{data.last_call.tool}</h3><p>{data.last_call.state === "running" ? "Em andamento" : data.last_call.state === "responded" ? "Resposta recebida; efeitos externos não verificados" : "Resultado incerto; confira possíveis efeitos antes de repetir"}</p>{data.last_call.result !== null && <details><summary>Resposta recebida (dados não confiáveis)</summary><pre className="note-content">{JSON.stringify(data.last_call.result, null, 2)}</pre></details>}</div>}
    {tools.length > 0 && <><h3>Catálogo recebido · {tools.length} ferramentas</h3><p>Exibindo {page * 50 + 1}–{Math.min((page + 1) * 50, tools.length)}. Schemas recebidos não autorizam execução.</p><ul className="audit">{tools.slice(page * 50, (page + 1) * 50).map(tool => <li key={tool.name}><strong>{tool.name}</strong><span>{tool.description}</span><details><summary>Schema de entrada recebido</summary><pre className="note-content">{JSON.stringify(tool.inputSchema, null, 2)}</pre></details></li>)}</ul><div className="row-actions"><button disabled={page === 0} onClick={() => setPage(value => value - 1)}>Anterior</button><button disabled={(page + 1) * 50 >= tools.length} onClick={() => setPage(value => value + 1)}>Próxima</button></div></>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><p>Confira a configuração, processo e argumentos acima. Um servidor local pode modificar arquivos e usar rede mesmo durante a descoberta.</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => void discard()}>Descartar proposta</button></div>}<p role="status">{notice}</p>
  </section>;
}
