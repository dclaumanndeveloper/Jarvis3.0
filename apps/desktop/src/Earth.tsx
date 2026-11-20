import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";
import { Globe, type GlobeContact } from "./Globe";
import { clampZoom, distanceKm, rotate, type View } from "./globeMath";
import { places } from "./places";

type Contact = { id: string; layer: string; label: string; lat: number; lon: number; observed_at: number; detail: string; source: string };
type Layer = { status: string; fetched_at: number; source: string; center: number[] | null; contacts: Contact[]; stale: boolean };
type Source = { name: string; host: string; sends: string; scope: string };
type Picture = { mime: string; base64: string; width: number; height: number; fetched_at: number };
type Status = { sources: Record<string, Source>; layers: Record<string, Layer>; images: Record<string, { fetched_at: number }>; center: number[] | null; busy: boolean; max_contacts: number };
type Review = { request_id: string; payload_hash: string; expires_in: number; preview: { layers: { layer: string; source: string; host: string; url: string; extra_url: string | null; scope: string; sends: string }[]; center: number[] | null; effect: string } };

const names: Record<string, string> = { earthquakes: "Terremotos", satellites: "ISS", flights: "Voos", ships: "Navios", traffic: "Trânsito", cameras: "Câmeras (Finlândia)", cameras_ca: "Câmeras (Califórnia)", cameras_sg: "Câmeras (Singapura)", cameras_uk: "Câmeras (Londres)" };
const order = ["earthquakes", "satellites", "flights", "ships", "traffic", "cameras", "cameras_ca", "cameras_sg", "cameras_uk"];
const regional = ["flights", "ships", "traffic", "cameras", "cameras_ca", "cameras_sg", "cameras_uk"];
const cameraLayers = ["cameras", "cameras_ca", "cameras_sg", "cameras_uk"];

export function Earth() {
  const [status, setStatus] = useState<Status | null>(null);
  const [chosen, setChosen] = useState<Record<string, boolean>>({ earthquakes: true, satellites: true, flights: false, ships: false, traffic: false, cameras: false, cameras_ca: false, cameras_sg: false, cameras_uk: false });
  const [picking, setPicking] = useState(false);
  const [zoom, setZoom] = useState(1), [hidden, setHidden] = useState<Record<string, boolean>>({});
  const [filter, setFilter] = useState(""), [sort, setSort] = useState<"recent" | "name" | "distance">("recent");
  const [pictures, setPictures] = useState<Record<string, Picture>>({});
  const [latitude, setLatitude] = useState("-15.8"), [longitude, setLongitude] = useState("-47.9");
  const [review, setReview] = useState<Review | null>(null), [approval, setApproval] = useState<NoteProposal | null>(null);
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(Date.now);
  const mounted = useRef(false);
  const [view, setView] = useState<View>({ lat: -15, lon: -47 }), [selected, setSelected] = useState<string | null>(null);
  const api = <T,>(action: string, parameters: object = {}) => invoke<T>("geo", { action, parameters });

  async function refresh() {
    try {
      const next = await api<Status>("read"); if (!mounted.current) return;
      setStatus(next);
      const loaded: Record<string, Picture> = {};
      for (const id of Object.keys(next.images ?? {})) loaded[id] = await api<Picture>("image", { camera_id: id });
      if (mounted.current) setPictures(loaded);
    }
    catch { if (mounted.current) setNotice("Não foi possível consultar o estado do Olho de Deus."); }
  }
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); } catch (failure) { if (mounted.current) setNotice(String(failure)); } finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => { mounted.current = true; void refresh(); const timer = setInterval(() => setNow(Date.now()), 1000); return () => { mounted.current = false; clearInterval(timer); }; }, []);

  const layers = order.filter(layer => chosen[layer]);
  const needsCenter = layers.some(layer => regional.includes(layer));
  const point = latitude.trim() !== "" && longitude.trim() !== "" && Number.isFinite(Number(latitude)) && Number.isFinite(Number(longitude)) && Math.abs(Number(latitude)) <= 90 && Math.abs(Number(longitude)) <= 180 ? [Number(latitude), Number(longitude)] as [number, number] : null;
  const rows = (contacts: Contact[]) => {
    const needle = filter.trim().toLocaleLowerCase();
    const kept = needle ? contacts.filter(contact => `${contact.label} ${contact.detail}`.toLocaleLowerCase().includes(needle)) : contacts.slice();
    if (sort === "name") kept.sort((a, b) => a.label.localeCompare(b.label, "pt-BR"));
    else if (sort === "distance" && point) kept.sort((a, b) => distanceKm(a.lat, a.lon, point[0], point[1]) - distanceKm(b.lat, b.lon, point[0], point[1]));
    else kept.sort((a, b) => b.observed_at - a.observed_at);
    return kept;
  };
  const globeContacts: GlobeContact[] = status ? order.filter(layer => !hidden[layer]).flatMap(layer => (status.layers[layer]?.contacts ?? []).map(contact => ({ key: `${layer}:${contact.id}`, layer, id: contact.id, label: contact.label, lat: contact.lat, lon: contact.lon, stale: status.layers[layer].stale }))) : [];
  const chosenContact = globeContacts.find(contact => contact.key === selected) ?? null;
  const expired = !!review && now > deadline;
  const age = (seconds: number) => { const s = Math.max(0, Math.round(now / 1000 - seconds)); return s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`; };

  return <div className="view-grid"><section className="wide earth" aria-labelledby="earth-title">
    <h2 id="earth-title">Olho de Deus — dados públicos, só sob revisão</h2>
    <p>Cada atualização consulta fontes públicas <strong>uma vez</strong>, depois de você revisar os endereços e o que sai do computador. Não há atualização automática, o Jarvis nunca descobre a sua localização, só as coordenadas que você digitar são usadas (enviadas apenas aos voos; navios e trânsito são recortados no seu computador), e os dados ficam só na memória. Os provedores veem o seu endereço IP. Dados recebidos <strong>não são confiáveis</strong> e não autorizam nada. Ausência de um marcador não prova ausência de voo ou terremoto.</p>
    {notice && <p role="status">{notice}</p>}
    {!review && <form onSubmit={event => { event.preventDefault(); void run(async () => { const next = await api<Review>("preview", { action: "refresh", layers, latitude: needsCenter ? Number(latitude) : null, longitude: needsCenter ? Number(longitude) : null }); if (!mounted.current) return; setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); }); }}>
      <fieldset disabled={busy}><legend>Camadas</legend>
        {order.map(layer => <label key={layer} className="toggle"><input type="checkbox" checked={!!chosen[layer]} onChange={event => setChosen({ ...chosen, [layer]: event.target.checked })} /> {names[layer]}{status ? ` — ${status.sources[layer]?.scope ?? ""} (${status.sources[layer]?.name ?? ""})` : ""}</label>)}
        {needsCenter && <><div className="inline-form"><label>Cidade<select value="" onChange={event => { const place = places.find(item => item.name === event.target.value); if (place) { setLatitude(String(place.lat)); setLongitude(String(place.lon)); setView({ lat: place.lat, lon: place.lon }); } }}><option value="">Escolher…</option>{places.map(place => <option key={place.name} value={place.name}>{place.name}</option>)}</select></label><label>Latitude<input value={latitude} inputMode="decimal" onChange={event => setLatitude(event.target.value)} /></label><label>Longitude<input value={longitude} inputMode="decimal" onChange={event => setLongitude(event.target.value)} /></label><button type="button" className="secondary" aria-pressed={picking} onClick={() => setPicking(!picking)}>{picking ? "Parar de escolher no globo" : "Escolher no globo"}</button></div><p role="note"><small>O ponto é só digitado, escolhido da lista ou clicado no globo; o Jarvis nunca descobre a sua localização. Clicar no globo arredonda para 2 casas decimais (cerca de 1 km).</small></p></>}
      </fieldset>
      <button type="submit" disabled={busy || layers.length === 0 || status?.busy}>Revisar consulta</button>
    </form>}
    {review && <aside className="proposal" aria-label="Revisão da consulta"><h3>Confirmar uma consulta</h3>
      <ul>{review.preview.layers.map(item => <li key={item.layer}><strong>{names[item.layer]}</strong> — {item.source}, {item.scope}<br /><code>{item.url}</code>{item.extra_url && <><br /><code>{item.extra_url}</code></>}<br /><small>Envia: {item.sends}</small></li>)}</ul>
      <p>{review.preview.effect}</p>
      <p>{expired ? "Revisão expirada. Descarte e prepare outra." : `Validade aproximada: ${Math.max(0, Math.ceil((deadline - now) / 1000))} segundos.`}</p>
      {!approval && <button disabled={busy || expired || uncertain} onClick={() => void run(async () => { const next = await api<NoteProposal>("propose", { request_id: review.request_id, payload_hash: review.payload_hash }); if (mounted.current) setApproval(next); })}>Preparar confirmação</button>}
      {approval && <><p>{approval.summary}</p><button disabled={busy || expired || uncertain} onClick={() => void run(async () => {
        try { const receipt = await confirmNote(approval.approval_id); if (!mounted.current) return; setNotice(`${receipt.state === "confirmed" ? "Atualizado" : "Não concluído"}: ${receipt.message}`); setReview(null); setApproval(null); await refresh(); }
        catch { if (mounted.current) { setUncertain(true); setNotice("Resposta perdida: a consulta pode ter ocorrido. Atualize a tela antes de repetir; essa confirmação não será reenviada."); } }
      })}>Confirmar consulta</button></>}
      {" "}<button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { await api("discard"); if (mounted.current) { setReview(null); setApproval(null); setUncertain(false); setNotice("Revisão descartada. Nada foi consultado."); } })}>Descartar revisão</button>
    </aside>}
    {(globeContacts.length > 0 || needsCenter) && <section aria-label="Globo"><h3>Globo</h3>
      <Globe contacts={globeContacts} view={view} onView={setView} selected={selected} onSelect={setSelected} center={needsCenter ? point : null} zoom={zoom} onZoom={setZoom} picking={picking && needsCenter} onPick={(lat, lon) => { setLatitude(lat.toFixed(2)); setLongitude(lon.toFixed(2)); setPicking(false); }} />
      <p><span style={{ color: "#ff6b6b" }}>● terremotos</span> · <span style={{ color: "#ffd166" }}>● ISS</span> · <span style={{ color: "#6ee7ff" }}>● voos</span> · <span style={{ color: "#7bd88f" }}>● navios</span> · <span style={{ color: "#c792ea" }}>● trânsito</span> · <span style={{ color: "#ffb86c" }}>● câmeras</span> · pontos esmaecidos são dados antigos. O contorno dos continentes é offline (Natural Earth, domínio público) e é só um desenho de referência.</p>
      {status && Object.keys(status.layers).length > 0 && <fieldset><legend>Mostrar no globo</legend>{order.filter(layer => status.layers[layer]).map(layer => <label key={layer} className="toggle"><input type="checkbox" checked={!hidden[layer]} onChange={event => setHidden({ ...hidden, [layer]: !event.target.checked })} /> {names[layer]}</label>)}<small> Só esconde ou mostra dados já consultados; não faz consulta.</small></fieldset>}
      <div className="inline-form">{[["←", -20, 0], ["→", 20, 0], ["↑", 0, 20], ["↓", 0, -20]].map(([name, dx, dy]) => <button type="button" className="secondary" key={String(name)} aria-label={`Girar ${name}`} onClick={() => setView(rotate(view, Number(dx) * 6, Number(dy) * 6, 360))}>{name}</button>)}<button type="button" className="secondary" aria-label="Aproximar" disabled={zoom >= 6} onClick={() => setZoom(clampZoom(zoom * 1.5))}>+</button><button type="button" className="secondary" aria-label="Afastar" disabled={zoom <= 1} onClick={() => setZoom(clampZoom(zoom / 1.5))}>−</button><button type="button" className="secondary" onClick={() => { setView({ lat: 0, lon: 0 }); setZoom(1); }}>Zerar vista</button></div>
      {chosenContact ? <p role="status"><strong>{chosenContact.label}</strong> ({names[chosenContact.layer]}) · {chosenContact.lat.toFixed(3)}, {chosenContact.lon.toFixed(3)}{chosenContact.stale ? " · dado antigo" : ""} <button type="button" className="secondary" onClick={() => setSelected(null)}>Limpar seleção</button></p> : <p role="note">Clique num ponto ou use <em>Ver no globo</em> na lista para destacar um contato.</p>}
    </section>}
    {status && Object.keys(status.layers).length > 0 && <div className="inline-form" role="group" aria-label="Controles das tabelas"><label>Filtrar<input value={filter} placeholder="nome ou detalhe" onChange={event => setFilter(event.target.value)} /></label><label>Ordem<select value={sort} onChange={event => setSort(event.target.value as "recent" | "name" | "distance")}><option value="recent">Mais recentes</option><option value="name">Nome</option><option value="distance" disabled={!point}>Distância do ponto central</option></select></label></div>}
    {status && order.filter(layer => status.layers[layer]).map(layer => { const item = status.layers[layer]; const shown = rows(item.contacts); return <section key={layer} aria-label={names[layer]}>
      <h3>{names[layer]} — {item.source}</h3>
      <p>{item.contacts.length} contato(s){shown.length !== item.contacts.length ? ` (${shown.length} após o filtro)` : ""}, consultados há {age(item.fetched_at)}{item.stale ? " — dados antigos" : ""}{item.contacts.length >= status.max_contacts ? ` (limitado a ${status.max_contacts})` : ""}.</p>
      <div className="table-scroll"><table><thead><tr><th scope="col">Nome</th><th scope="col">Latitude</th><th scope="col">Longitude</th><th scope="col">Observado há</th><th scope="col">Detalhe</th><th scope="col">Globo</th></tr></thead><tbody>{shown.slice(0, 100).map(contact => <tr key={contact.id} className={item.stale ? "stale" : ""}><th scope="row">{contact.label}</th><td>{contact.lat.toFixed(3)}</td><td>{contact.lon.toFixed(3)}</td><td>{age(contact.observed_at)}</td><td>{contact.detail}</td><td><button type="button" className="secondary" onClick={() => { setSelected(`${layer}:${contact.id}`); setView({ lat: Math.max(-85, Math.min(85, contact.lat)), lon: contact.lon }); }}>Ver no globo</button>{cameraLayers.includes(layer) && !review && <> <button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => { const next = await api<Review>("preview", { action: "image", camera_id: contact.id }); if (!mounted.current) return; setReview(next); setApproval(null); setUncertain(false); setDeadline(Date.now() + next.expires_in * 1000); setNow(Date.now()); })}>Pedir imagem</button></>}</td></tr>)}</tbody></table></div>
      {shown.length > 100 && <p role="note">Mostrando os 100 primeiros.</p>}
      {cameraLayers.includes(layer) && Object.entries(pictures).filter(([id]) => item.contacts.some(contact => contact.id === id)).map(([id, picture]) => <figure key={id}><img alt={`Imagem estática da câmera ${item.contacts.find(contact => contact.id === id)?.label ?? id}, obtida há ${age(picture.fetched_at)}`} src={`data:${picture.mime};base64,${picture.base64}`} width={Math.min(picture.width, 480)} /><figcaption>{item.contacts.find(contact => contact.id === id)?.label ?? id} · {picture.width}×{picture.height} · obtida há {age(picture.fetched_at)}. Imagem de terceiros, só na memória; pode mostrar pessoas ou veículos e ser mais antiga que o cadastro.</figcaption></figure>)}</section>; })}
  </section></div>;
}
