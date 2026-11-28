import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { confirmNote, type NoteProposal } from "./core";

// Phase 15.10: one site, one reviewed step at a time; passwords are typed per step and never kept.
type Field = { name: string; type: string; label: string; value: string; options: string[]; checked: boolean };
type Form = { index: number; method: string; action: string; fields: Field[]; unsupported: string };
type Session = { host: string; url: string; title: string; text: string; status: number; forms: Form[]; steps: number; max_steps: number; cookies: number; expires_in: number };
type Preview = { kind: "open" | "submit"; url?: string; action?: string; method?: string; host: string; effect: string; fields?: { name: string; label: string; value: string }[]; warnings?: string[] };
type Sealed = { request_id: string; payload_hash: string; preview: Preview };

export function BrowserFormsPanel() {
  const [session, setSession] = useState<Session | null>(null);
  const [url, setUrl] = useState("");
  const [values, setValues] = useState<Record<number, Record<string, string | boolean>>>({});
  const [review, setReview] = useState<{ sealed: Sealed; proposal: NoteProposal } | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; void load(); return () => { mounted.current = false; }; }, []);

  async function load() {
    try { const next = await invoke<{ session: Session | null }>("browser_forms", { action: "read" }); if (mounted.current) setSession(next.session); }
    catch (error) { if (mounted.current) setNotice(String(error)); }
  }
  async function prepare(parameters: Record<string, unknown>) {
    setBusy(true); setNotice("");
    try {
      const sealed = await invoke<Sealed>("browser_forms", { action: "preview", parameters });
      const proposal = await invoke<NoteProposal>("browser_forms", { action: "propose", parameters: { request_id: sealed.request_id, payload_hash: sealed.payload_hash } });
      if (mounted.current) setReview({ sealed, proposal });
    } catch (error) { if (mounted.current) setNotice(String(error)); }
    finally {
      // A typed password leaves this screen as soon as it has been handed to the review.
      if (mounted.current) { setBusy(false); setValues(current => Object.fromEntries(Object.entries(current).map(([key, form]) => [key, Object.fromEntries(Object.entries(form).filter(([name]) => !isPassword(Number(key), name)))]))); }
    }
  }
  function isPassword(form: number, name: string) { return session?.forms[form]?.fields.some(field => field.name === name && field.type === "password") ?? false; }
  async function confirm() {
    if (!review) return;
    setBusy(true);
    try { const receipt = await confirmNote(review.proposal.approval_id); if (mounted.current) { setNotice(receipt.message); setReview(null); setValues({}); await load(); } }
    catch { if (mounted.current) { setReview(null); setNotice("A confirmação falhou ou expirou. Nada foi repetido."); } }
    finally { if (mounted.current) setBusy(false); }
  }
  async function end() {
    setBusy(true);
    try { const result = await invoke<{ message: string }>("browser_forms", { action: "end" }); if (mounted.current) { setNotice(result.message); setSession(null); setReview(null); setValues({}); } }
    catch (error) { if (mounted.current) setNotice(String(error)); }
    finally { if (mounted.current) setBusy(false); }
  }
  function set(form: number, name: string, value: string | boolean) { setValues(current => ({ ...current, [form]: { ...(current[form] ?? {}), [name]: value } })); }

  const locked = busy || review !== null;
  return <section aria-labelledby="browser-title">
    <h3 id="browser-title">Navegador passo a passo</h3>
    <p>Para entrar num site e preencher formulários com você no controle: um site por sessão, e <strong>cada passo</strong> (abrir uma página, enviar um formulário) é revisado e confirmado. Senhas são digitadas para um passo só, ficam apenas na memória até ele rodar e <strong>nunca são guardadas</strong>. Cookies ficam só nesta sessão. Formulários de cartão, conta bancária, documento ou envio de arquivo são recusados: preencha esses no seu navegador. JavaScript não é executado, então sites que dependem dele podem não funcionar.</p>
    <div className="row-actions"><label>Endereço HTTPS<input value={url} disabled={locked} maxLength={2048} onChange={event => setUrl(event.target.value)} placeholder="https://" /></label><button disabled={locked || !url.trim()} onClick={() => void prepare({ action: "open", url: url.trim() })}>Revisar abertura</button>{session && <button disabled={busy} onClick={() => void end()}>Encerrar sessão</button>}</div>
    {review && <div className="proposal" role="dialog" aria-label="Revisar passo do navegador">
      {review.sealed.preview.warnings?.map(item => <p key={item}><strong>ATENÇÃO — {item}</strong></p>)}
      {review.sealed.preview.kind === "open" ? <p>Abrir <code>{review.sealed.preview.url}</code></p> : <><p>Enviar ({review.sealed.preview.method}) para <code>{review.sealed.preview.action}</code></p><ul>{review.sealed.preview.fields?.map(item => <li key={item.name}>{item.label || item.name}: {item.value}</li>)}</ul></>}
      <p>{review.sealed.preview.effect}</p>
      <button disabled={busy} onClick={() => void confirm()}>Confirmar este passo</button><button disabled={busy} onClick={() => setReview(null)}>Cancelar</button>
    </div>}
    {session && <>
      <p role="status">● SESSÃO EM {session.host.toUpperCase()} · passo {session.steps} de {session.max_steps} · {session.cookies} cookie(s) só na memória · termina sozinha em {Math.ceil(session.expires_in / 60)} min sem uso</p>
      <h4>{session.title} <small>(HTTP {session.status})</small></h4>
      <p><code>{session.url}</code></p>
      <details><summary>Texto da página</summary><p>{session.text || "Sem texto extraível."}</p></details>
      {session.forms.map(form => <fieldset key={form.index} disabled={locked}><legend>Formulário {form.index + 1} · {form.method} para {form.action || "endereço inválido"}</legend>
        {form.unsupported ? <p>Não pode ser enviado daqui: {form.unsupported}.</p> : <>
          {form.fields.filter(field => field.type !== "hidden" && field.type !== "submit" && field.type !== "image").map(field => {
            const current = values[form.index]?.[field.name];
            const label = field.label || field.name;
            if (field.type === "checkbox") return <label key={field.name}><input type="checkbox" checked={current === undefined ? field.checked : current === true} onChange={event => set(form.index, field.name, event.target.checked)} /> {label}</label>;
            if (field.type === "select") return <label key={field.name}>{label}<select value={typeof current === "string" ? current : field.value} onChange={event => set(form.index, field.name, event.target.value)}>{field.options.map(option => <option key={option} value={option}>{option || "(vazio)"}</option>)}</select></label>;
            if (field.type === "radio") return <label key={`${field.name}-${field.value}`}><input type="radio" name={`${form.index}-${field.name}`} checked={current === field.value} onChange={() => set(form.index, field.name, field.value)} /> {label} ({field.value})</label>;
            if (field.type === "textarea") return <label key={field.name}>{label}<textarea maxLength={2000} value={typeof current === "string" ? current : field.value} onChange={event => set(form.index, field.name, event.target.value)} /></label>;
            return <label key={field.name}>{label}<input type={field.type === "password" ? "password" : "text"} autoComplete="off" maxLength={2000} value={typeof current === "string" ? current : field.type === "password" ? "" : field.value} onChange={event => set(form.index, field.name, event.target.value)} /></label>;
          })}
          {form.fields.some(field => field.type === "hidden") && <p><small>Campos ocultos da página também vão, e aparecem na revisão.</small></p>}
          <button onClick={() => void prepare({ action: "submit", form: form.index, values: Object.fromEntries(Object.entries(values[form.index] ?? {}).filter(([name]) => form.fields.some(field => field.name === name && field.type === "checkbox") || values[form.index]![name] !== "")) })}>Revisar envio</button>
        </>}
      </fieldset>)}
    </>}
    <p role="status">{notice}</p>
  </section>;
}
