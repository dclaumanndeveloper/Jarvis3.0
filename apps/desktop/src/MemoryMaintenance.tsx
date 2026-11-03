import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Info = { counts: Record<string, number>; excluded: number; conversation_retention: number; frozen: boolean; can_rollback: boolean; snapshot_at: number | null };
export function MemoryMaintenance({ onChanged }: { onChanged: () => Promise<void> }) {
  const [info, setInfo] = useState<Info | null>(null);
  const [proposal, setProposal] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const active = useRef(false);
  async function refresh() {
    try { const next = await invoke<Info>("memory_maintenance", { action: "read" }); if (active.current) setInfo(next); }
    catch { if (active.current) { setInfo(null); setNotice("Não foi possível consultar o índice. Confira o core e atualize."); } }
  }
  useEffect(() => { active.current = true; void refresh(); return () => { active.current = false; }; }, []);
  async function prepare(action: "reindex" | "rollback") {
    if (busy || proposal) return;
    setBusy(true);
    try { const next = await invoke<NoteProposal>("memory_maintenance", { action }); if (active.current) setProposal(next); }
    catch { if (active.current) setNotice("Não foi possível preparar a manutenção."); }
    finally { if (active.current) setBusy(false); }
  }
  async function confirm() {
    if (!proposal || busy) return;
    setBusy(true);
    try { const receipt = await confirmNote(proposal.approval_id); if (active.current) { setProposal(null); setNotice(receipt.message); } await refresh(); if (receipt.state === "confirmed" && active.current) await onChanged(); }
    catch { if (active.current) { setProposal(null); setNotice("A manutenção não foi confirmada. Confira o estado antes de tentar novamente."); } }
    finally { if (active.current) setBusy(false); }
  }
  const blocked = busy || !!proposal;
  return <section className="wide"><h2>Manutenção do índice</h2><p>Reconstrói apenas o índice textual. Não altera notas, tarefas ou conversas originais, nem envia dados a modelos.</p>
    <button disabled={blocked} onClick={() => void refresh()}>Atualizar diagnóstico</button>
    {info && <><p>{Object.entries(info.counts).map(([kind, count]) => `${kind}: ${count}`).join(" · ") || "Índice vazio"} · Exclusões: {info.excluded} · Retenção: {info.conversation_retention}</p>
      <p role="status">{info.frozen ? "Snapshot congelado: alterações recentes dos originais não entram no índice até reindexar." : "Índice acompanha os originais nas consultas."}</p>
      <p>Snapshot anterior: {info.snapshot_at ? new Date(info.snapshot_at * 1000).toLocaleString() : "Ainda não criado"}</p>
      <div className="row-actions"><button disabled={blocked} onClick={() => void prepare("reindex")}>Revisar reindexação</button><button disabled={blocked || !info.can_rollback} onClick={() => void prepare("rollback")}>Revisar restauração do índice anterior</button></div>
      <p>A restauração recupera também retenção e exclusões daquele momento e pode reapresentar trechos antigos. Os originais permanecem intactos. Reindexar substitui o snapshot anterior pelo índice atual.</p>
    </>}
    {proposal && <div className="proposal"><p>{proposal.summary}</p><button disabled={busy} onClick={() => void confirm()}>Confirmar manutenção</button><button disabled={busy} onClick={() => setProposal(null)}>Cancelar</button></div>}<p role="status">{notice}</p>
  </section>;
}
