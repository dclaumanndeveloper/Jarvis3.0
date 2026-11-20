import { useEffect, useMemo, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { layoutGraph, type GraphEdge, type GraphNode } from "./memoryGraphLayout";

type Graph = { nodes: GraphNode[]; edges: GraphEdge[]; groups: number[]; stats: { nodes: number; edges: number; linked: number; isolated: number }; note: string };

const W = 640, H = 420;
const sourceLabel: Record<string, string> = { note: "Nota", task: "Tarefa", conversation: "Conversa", project: "Projeto" };
const label = (source: string) => sourceLabel[source] ?? "Outro";

export function MemoryGraphPanel() {
  const [graph, setGraph] = useState<Graph | null>(null), [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  const mounted = useRef(false);

  async function load() {
    setBusy(true); setNotice("");
    try { const next = await invoke<Graph>("memory_graph"); if (!mounted.current) return; setGraph(next); setSelected(null); }
    catch { if (mounted.current) setNotice("Não foi possível montar o mapa. Confira o core e tente de novo."); }
    finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  const positions = useMemo(() => graph ? layoutGraph(graph.nodes, graph.edges, W, H) : {}, [graph]);
  const byId = useMemo(() => new Map((graph?.nodes ?? []).map(node => [node.id, node])), [graph]);
  const related = useMemo(() => {
    if (!graph || !selected) return [];
    return graph.edges.filter(edge => edge.a === selected || edge.b === selected).map(edge => ({ node: byId.get(edge.a === selected ? edge.b : edge.a)!, terms: edge.terms }));
  }, [graph, selected, byId]);
  const near = new Set([selected, ...related.map(item => item.node?.id)]);
  const ordered = useMemo(() => [...(graph?.nodes ?? [])].sort((a, b) => b.degree - a.degree || a.title.localeCompare(b.title)), [graph]);

  return <section className="wide" aria-labelledby="memory-graph-title">
    <h2 id="memory-graph-title">Mapa de relações da memória</h2>
    <p role="note">{graph?.note ?? "Mostra quais itens da sua memória (notas, tarefas, conversas e o caderno do projeto) falam das mesmas coisas, por palavras em comum. É calculado na hora, só neste computador, e nada é gravado."}</p>
    <div className="row-actions"><button type="button" disabled={busy} onClick={() => void load()}>{graph ? "Atualizar mapa" : "Montar mapa"}</button></div>
    {notice && <p role="status">{notice}</p>}
    {graph && <>
      <p role="status">{graph.stats.nodes} itens, {graph.stats.edges} ligações, {graph.stats.linked} com ligação e {graph.stats.isolated} sem nenhuma.</p>
      {graph.stats.nodes === 0 ? <p>Não há itens na memória para mapear.</p> : <>
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Mapa com ${graph.stats.nodes} itens e ${graph.stats.edges} ligações. Use a lista abaixo para navegar pelo teclado.`} className="memory-graph" style={{ width: "100%", maxHeight: "28rem" }}>
          {graph.edges.map(edge => { const a = positions[edge.a], b = positions[edge.b]; if (!a || !b) return null;
            const lit = selected !== null && (edge.a === selected || edge.b === selected);
            return <line key={`${edge.a}|${edge.b}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="currentColor" strokeWidth={lit ? 2.5 : 1} opacity={selected === null ? 0.35 : lit ? 0.9 : 0.1} />; })}
          {graph.nodes.map(node => { const p = positions[node.id]; if (!p) return null;
            const active = node.id === selected;
            return <g key={node.id} onClick={() => setSelected(active ? null : node.id)} style={{ cursor: "pointer" }} opacity={selected === null || near.has(node.id) ? 1 : 0.25}>
              <circle cx={p.x} cy={p.y} r={active ? 9 : 5 + Math.min(node.degree, 4)} fill={node.source === "note" ? "#6ee7ff" : node.source === "task" ? "#ffd166" : node.source === "conversation" ? "#c792ea" : "#7bd88f"} stroke="currentColor" strokeWidth={active ? 3 : 1} />
              <title>{`${label(node.source)}: ${node.title}`}</title>
            </g>; })}
        </svg>
        <p><small>Cores: nota (azul), tarefa (amarelo), conversa (roxo), projeto (verde). O tamanho cresce com o número de ligações.</small></p>
        <h3>Itens e ligações</h3>
        <ul className="plain-list">{ordered.map(node => <li key={node.id}>
          <button type="button" className={node.id === selected ? "" : "secondary"} aria-pressed={node.id === selected} onClick={() => setSelected(node.id === selected ? null : node.id)}>{label(node.source)}: {node.title} — {node.degree === 0 ? "sem ligações" : `${node.degree} ${node.degree === 1 ? "ligação" : "ligações"}`}</button>
          {node.id === selected && <ul>{related.length === 0 ? <li>Nenhum item se liga a este por palavras em comum.</li> : related.map(item => <li key={item.node.id}>{label(item.node.source)}: {item.node.title} — palavras em comum: {item.terms.join(", ")}</li>)}</ul>}
        </li>)}</ul>
      </>}
    </>}
  </section>;
}
