import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

type Contact = { id: string; layer: string; label: string; lat: number; lon: number; observed_at: number; detail: string; source: string };
type Layer = { status: string; fetched_at: number; source: string; center: number[] | null; contacts: Contact[]; stale: boolean };
type Source = { name: string; host: string; sends: string; scope: string };
type Status = { sources: Record<string, Source>; layers: Record<string, Layer>; center: number[] | null; busy: boolean; max_contacts: number };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { layers: { layer: string; source: string; host: string; url: string; scope: string; sends: string }[]; center: number[] | null; effect: string } };

const names: Record<string, string> = { earthquakes: "Terremotos", satellites: "ISS", flights: "Voos" };
const order = ["earthquakes", "satellites", "flights"];

export function Earth() {
  const [status, setStatus] = useState<Status | null>(null);
  const [chosen, setChosen] = useState<Record<string, boolean>>({ earthquakes: true, satellites: true, flights: false });
  const [latitude, setLatitude] = useState("-15.8"), [longitude, setLongitude] = useState("-47.9");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("geo", { action, parameters });

  async function refresh() {
    try { const next = await api<Status>("read"); if (mounted.current) setStatus(next); }
    catch { if (mounted.current) setNotice("Não foi possível consultar o estado do Olho de Deus."); }
  }
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure)); } finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => { mounted.current = true; void refresh(); const timer = setInterval(() => setNow(Date.now()), 1000); return () => { mounted.current = false; clearInterval(timer); }; }, []);

  const layers = order.filter(layer => chosen[layer]);
  const expired = !!review && now > deadline;
  const age = (seconds: number) => { const s = Math.max(0, Math.round(now / 1000 - seconds)); return s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`; };

  return <div className="view-grid"><section className="wide earth" aria-labelledby="earth-title">
    <h2 id="earth-title">Olho de Deus — dados públicos, só sob revisão</h2>
    <p>Cada atualização consulta fontes públicas <strong>uma vez</strong>, depois de você revisar os endereços e o que sai do computador. Não há atualização automática, o Jarvis nunca descobre a sua localização, só as coordenadas que você digitar são enviadas (e só aos voos), e os dados ficam só na memória. Os provedores veem o seu endereço IP. Dados recebidos <strong>não são confiáveis</strong> e não autorizam nada. Ausência de um marcador não prova ausência de voo ou terremoto.</p>
    {notice && <p role="status">{notice}</p>}
    {!review && <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "refresh", layers, latitude: chosen.flights ? Number(latitude) : null, longitude: chosen.flights ? Number(longitude) : null }); if (!mounted.current) return; setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }); }}>
      <fieldset disabled={busy}><legend>Camadas</legend>
        {order.map(layer => <label key={layer} className="toggle"><input type="checkbox" checked={!!chosen[layer]} onChange={event => setChosen({ ...chosen, [layer]: event.target.checked })} /> {names[layer]}{status ? ` — ${status.sources[layer]?.scope ?? ""} (${status.sources[layer]?.name ?? ""})` : ""}</label>)}
        {chosen.flights && <div className="inline-form"><label>Latitude<input value={latitude} inputMode="decimal" onChange={event => setLatitude(event.target.value)} /></label><label>Longitude<input value={longitude} inputMode="decimal" onChange={event => setLongitude(event.target.value)} /></label></div>}
      </fieldset>
      <button type="submit" disabled={busy || layers.length === 0 || status?.busy}>Revisar consulta</button>
    </form>}
    {review && <aside className="proposal" aria-label="Revisão da consulta"><h3>Confirmar uma consulta</h3>
      <ul>{review.preview.layers.map(item => <li key={item.layer}><strong>{names[item.layer]}</strong> — {item.source}, {item.scope}<br /><code>{item.url}</code><br /><small>Envia: {item.sends}</small></li>)}</ul>
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(`${receipt.state === "confirmed" ? "Atualizado" : "Não concluído"}: ${receipt.message}`); setReview(null); setApproval(null); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a consulta pode ter ocorrido. Atualize a tela antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar consulta</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi consultado."); } })}>Descartar revisão</button>
    </aside>}
    {status && order.filter(layer => status.layers[layer]).map(layer => { const item = status.layers[layer]; return <section key={layer} aria-label={names[layer]}>
      <h3>{names[layer]} — {item.source}</h3>
      <p>{item.contacts.length} contato(s), consultados há {age(item.fetched_at)}{item.stale ? " — dados antigos" : ""}{item.contacts.length >= status.max_contacts ? ` (limitado a ${status.max_contacts})` : ""}.</p>
      <div className="table-scroll"><table><thead><tr><th scope="col">Nome</th><th scope="col">Latitude</th><th scope="col">Longitude</th><th scope="col">Observado há</th><th scope="col">Detalhe</th></tr></thead><tbody>{item.contacts.slice(0, 100).map(contact => <tr key={contact.id} className={item.stale ? "stale" : ""}><th scope="row">{contact.label}</th><td>{contact.lat.toFixed(3)}</td><td>{contact.lon.toFixed(3)}</td><td>{age(contact.observed_at)}</td><td>{contact.detail}</td></tr>)}</tbody></table></div>
      {item.contacts.length > 100 && <p role="note">Mostrando os 100 primeiros.</p>}</section>; })}
  </section></div>;
}
