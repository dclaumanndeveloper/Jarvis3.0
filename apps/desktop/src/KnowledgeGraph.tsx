import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

// Phase 15.9: facts suggested from your notes; each one is kept only after its own review.
type Fact = { id: string; subject: string; relation: string; object: string; note_id: string; quote: string; added_at?: string; note_digest?: string };
type View = { facts: Fact[]; entities: { name: string; facts: number }[]; limit: number };
type Candidates = { candidates: Fact[]; truncated: boolean; notes: number };

export function KnowledgeGraphPanel() {
  const [view, setView] = useState<View | null>(null);
  const [candidates, setCandidates] = useState<Candidates | null>(null);
  const [hidden, setHidden] = useState<string[]>([]);
  const [review, setReview] = useState<{ fact: Fact; proposal: NoteProposal } | null>(null);
  const [focus, setFocus] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; void load(); return () => { mounted.current = false; }; }, []);

  async function load() {
    try { const next = await invoke<View>("knowledge_graph", { action: "read" }); if (mounted.current) setView(next); }
    catch (error) { if (mounted.current) setNotice(String(error)); }
  }
  async function suggest() {
    setBusy(true); setNotice("");
    try { const next = await invoke<Candidates>("knowledge_graph", { action: "candidates" }); if (mounted.current) { setCandidates(next); setHidden([]); } }
    catch (error) { if (mounted.current) setNotice(String(error)); }
    finally { if (mounted.current) setBusy(false); }
  }
  async function propose(fact: Fact) {
    setBusy(true); setNotice("");
    try { const proposal = await invoke<NoteProposal>("knowledge_graph", { action: "propose", parameters: fact }); if (mounted.current) setReview({ fact, proposal }); }
    catch { if (mounted.current) setNotice("A nota mudou ou não dá mais esse fato. Gere as sugestões de novo."); }
    finally { if (mounted.current) setBusy(false); }
  }
  async function confirm() {
    if (!review) return;
    setBusy(true);
    try {
      const receipt = await confirmNote(review.proposal.approval_id);
      if (!mounted.current) return;
      setNotice(receipt.message);
      if (receipt.state === "confirmed") setHidden(items => [...items, review.fact.id]);
      setReview(null); await load();
    } catch { if (mounted.current) { setReview(null); setNotice("A confirmação falhou ou expirou."); } }
    finally { if (mounted.current) setBusy(false); }
  }
  async function remove(fact: Fact) {
    setBusy(true);
    try { const result = await invoke<{ message: string }>("knowledge_graph", { action: "remove", parameters: { fact_id: fact.id } }); if (mounted.current) { setNotice(result.message); await load(); } }
    catch (error) { if (mounted.current) setNotice(String(error)); }
    finally { if (mounted.current) setBusy(false); }
  }

  const facts = view?.facts ?? [];
  const shown = focus ? facts.filter(fact => fact.subject === focus || fact.object === focus) : facts;
  const open = (candidates?.candidates ?? []).filter(item => !hidden.includes(item.id));
  return <section aria-labelledby="knowledge-title">
    <h3 id="knowledge-title">Grafo de conhecimento</h3>
    <p>Fatos sobre pessoas, lugares e organizações tirados das <strong>suas notas</strong> por frases fixas em português ("Ana trabalha na Acme", "Carlos é irmão da Ana", "moro em Curitiba"). Sugerir não guarda nada: cada fato só entra depois da sua revisão e confirmação, e a confirmação relê a nota. Sem modelo e sem rede. As frases fixas deixam passar fatos escritos de outro jeito e podem ler errado uma frase: confira a frase de origem.</p>
    <button disabled={busy || review !== null} onClick={() => void suggest()}>Sugerir fatos das notas</button>
    {candidates && <>
      <h4>Sugestões ({open.length}{candidates.truncated ? ", primeiras 50" : ""} de {candidates.notes} notas)</h4>
      {!open.length && <p>Nenhuma sugestão nova.</p>}
      <ul className="audit">{open.map(item => <li key={item.id}>
        <span><strong>{item.subject}</strong> — {item.relation} — <strong>{item.object}</strong><br /><small>“{item.quote}”</small></span>
        <span className="row-actions"><button disabled={busy || review !== null} onClick={() => void propose(item)}>Revisar</button><button disabled={busy || review !== null} onClick={() => setHidden(items => [...items, item.id])}>Ignorar</button></span>
      </li>)}</ul>
    </>}
    {review && <div className="proposal" role="dialog" aria-label="Revisar fato"><p>{review.proposal.summary}</p><button disabled={busy} onClick={() => void confirm()}>Confirmar</button><button disabled={busy} onClick={() => setReview(null)}>Cancelar</button></div>}
    <h4>Fatos guardados ({facts.length} de {view?.limit ?? 500})</h4>
    {!!view?.entities.length && <label>Mostrar fatos de<select value={focus} onChange={event => setFocus(event.target.value)}><option value="">Todos</option>{view.entities.map(entity => <option key={entity.name} value={entity.name}>{entity.name} ({entity.facts})</option>)}</select></label>}
    {!facts.length && <p>Nenhum fato guardado ainda.</p>}
    <ul className="audit">{shown.map(fact => <li key={fact.id}>
      <span><button onClick={() => setFocus(fact.subject)}>{fact.subject}</button> — {fact.relation} — <button onClick={() => setFocus(fact.object)}>{fact.object}</button><br /><small>“{fact.quote}”</small></span>
      <button disabled={busy} onClick={() => void remove(fact)}>Remover</button>
    </li>)}</ul>
    <p role="status">{notice}</p>
  </section>;
}
