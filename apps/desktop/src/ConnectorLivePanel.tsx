import { FormEvent, useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Status = {
  connected: Record<string, boolean>;
  connecting: Record<string, boolean>;
  auth_urls: Record<string, string | null>;
  periodic: boolean;
  interval_minutes: number;
  drive_folders: string[];
  notion_pages: string[];
  notion_databases: string[];
  message: string;
};

export function ConnectorLivePanel() {
  const [status, setStatus] = useState<Status | null>(null);
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [notion, setNotion] = useState("");
  const [folders, setFolders] = useState("");
  const [pages, setPages] = useState("");
  const [databases, setDatabases] = useState("");
  const [interval, setIntervalMin] = useState(60);
  const [feeds, setFeeds] = useState("");
  const [outlook, setOutlook] = useState("");
  const [oura, setOura] = useState("");
  const [strava, setStrava] = useState("");
  const [extra, setExtra] = useState<{ connected?: Record<string, boolean>; periodic?: boolean; interval_minutes?: number } | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const next = await invoke<Status>("connector_live", { action: "status" });
    setStatus(next);
    setIntervalMin(next.interval_minutes);
    if (next.message) setNotice(next.message);
    const more = await invoke<{ connected?: Record<string, boolean>; periodic?: boolean; interval_minutes?: number; feed_urls?: string[] }>("connector_live", { action: "periodic_status" });
    setExtra(more);
    if (more.feed_urls?.length) setFeeds(more.feed_urls.join("\n"));
  }, []);

  useEffect(() => { void refresh().catch(error => setNotice(String(error))); }, [refresh]);
  useEffect(() => {
    if (!status?.connecting?.gmail && !status?.connecting?.google_drive) return;
    const timer = setInterval(() => void refresh().catch(() => {}), 2000);
    return () => clearInterval(timer);
  }, [status?.connecting?.gmail, status?.connecting?.google_drive, refresh]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); }
    catch (error) { setNotice(String(error)); }
    finally { setBusy(false); await refresh().catch(() => {}); }
  }

  async function saveTargets(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      await invoke("connector_live", { action: "settings", parameters: {
        drive_folders: folders.split(/[\s,;]+/).filter(Boolean),
        notion_pages: pages.split(/[\s,;]+/).filter(Boolean),
        notion_databases: databases.split(/[\s,;]+/).filter(Boolean),
        interval_minutes: interval,
      }});
    });
  }

  return <section>
    <h2>Sincronização ao vivo — Gmail, Drive e Notion</h2>
    <p>Somente leitura, opt-in. Crie o seu próprio Client ID de app Desktop no Google Cloud (APIs Gmail e Drive, escopos <code>gmail.readonly</code> e <code>drive.readonly</code>) e uma integração interna no Notion. Nenhum Client ID acompanha o Jarvis. Os tokens ficam só no cofre do sistema. O briefing matinal usa o que já foi sincronizado.</p>
    <p>Gmail: {status?.connected?.gmail ? "conectado" : "desconectado"} · Drive: {status?.connected?.google_drive ? "conectado" : "desconectado"} · Notion: {status?.connected?.notion ? "conectado" : "desconectado"} · periódico: {status?.periodic ? "ligado" : "desligado"}</p>
    {notice && <p role="status">{notice}</p>}
    <label>Client ID Google para sincronizar<input value={clientId} onChange={e => setClientId(e.target.value)} autoComplete="off" /></label>
    <label>Segredo (se o app tiver)<input type="password" value={secret} onChange={e => setSecret(e.target.value)} autoComplete="off" /></label>
    <div className="row-actions">
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "connect", parameters: { kind: "gmail", client_id: clientId.trim(), client_secret: secret.trim() } }); setSecret(""); })}>Conectar Gmail</button>
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "connect", parameters: { kind: "google_drive", client_id: clientId.trim(), client_secret: secret.trim() } }); setSecret(""); })}>Conectar Drive</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "sync", parameters: { kind: "gmail" } }); })}>Sincronizar Gmail</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "sync", parameters: { kind: "google_drive" } }); })}>Sincronizar Drive</button>
    </div>
    <label>Token da integração Notion<input type="password" value={notion} onChange={e => setNotion(e.target.value)} autoComplete="off" /></label>
    <div className="row-actions">
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "connect", parameters: { kind: "notion", token: notion.trim() } }); setNotion(""); })}>Conectar Notion</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "sync", parameters: { kind: "notion" } }); })}>Sincronizar Notion</button>
    </div>
    <form onSubmit={event => void saveTargets(event)}>
      <label>Pastas do Drive (IDs)<input value={folders} onChange={e => setFolders(e.target.value)} /></label>
      <label>Páginas Notion (IDs)<input value={pages} onChange={e => setPages(e.target.value)} /></label>
      <label>Bancos Notion (IDs)<input value={databases} onChange={e => setDatabases(e.target.value)} /></label>
      <label>Intervalo periódico (15–1440 min)<input type="number" min={15} max={1440} value={interval} onChange={e => setIntervalMin(Number(e.target.value))} /></label>
      <button disabled={busy} type="submit">Salvar alvos e intervalo</button>
    </form>
    <div className="row-actions">
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "settings", parameters: { periodic: true, interval_minutes: interval } }); })}>Ligar sincronização periódica</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "settings", parameters: { periodic: false, interval_minutes: interval } }); })}>Desligar periódica</button>
      <button className="danger" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "disconnect", parameters: { kind: "gmail" } }); await invoke("connector_live", { action: "disconnect", parameters: { kind: "google_drive" } }); await invoke("connector_live", { action: "disconnect", parameters: { kind: "notion" } }); })}>Desconectar as três</button>
    </div>
    <h3>Outlook, feeds, Oura e Strava</h3>
    <p>Somente leitura e opt-in. Os tokens ficam só no cofre. A sincronização periódica usa o mesmo intervalo e corre um conector por ciclo.</p>
    <p>Outlook: {extra?.connected?.outlook_mail ? "conectado" : "desconectado"} · Feeds: {extra?.connected?.feeds ? "configurados" : "vazios"} · Oura: {extra?.connected?.oura ? "conectado" : "desconectado"} · Strava: {extra?.connected?.strava ? "conectado" : "desconectado"} · periódico extra: {extra?.periodic ? "ligado" : "desligado"}</p>
    <label>Token de leitura do Outlook (Mail.Read)<input type="password" value={outlook} onChange={e => setOutlook(e.target.value)} autoComplete="off" /></label>
    <label>Token Oura<input type="password" value={oura} onChange={e => setOura(e.target.value)} autoComplete="off" /></label>
    <label>Token Strava<input type="password" value={strava} onChange={e => setStrava(e.target.value)} autoComplete="off" /></label>
    <label>Feeds HTTPS (um por linha)<textarea value={feeds} onChange={e => setFeeds(e.target.value)} /></label>
    <div className="row-actions">
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "periodic_connect", parameters: { kind: "outlook_mail", token: outlook.trim() } }); setOutlook(""); })}>Conectar Outlook</button>
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "periodic_connect", parameters: { kind: "oura", token: oura.trim() } }); setOura(""); })}>Conectar Oura</button>
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "periodic_connect", parameters: { kind: "strava", token: strava.trim() } }); setStrava(""); })}>Conectar Strava</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "periodic_settings", parameters: { feed_urls: feeds.split(/\s+/).filter(Boolean), interval_minutes: interval } }); })}>Salvar feeds</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "periodic_sync", parameters: { kind: "feeds" } }); })}>Sincronizar feeds</button>
      <button disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "periodic_settings", parameters: { periodic: true, interval_minutes: interval } }); })}>Ligar periódica extra</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("connector_live", { action: "periodic_settings", parameters: { periodic: false, interval_minutes: interval } }); })}>Desligar periódica extra</button>
    </div>
  </section>;
}
