import { useEffect, useState } from "react";
import { profiles } from "./core";

type Entry = { id: string; name: string; pending_delete?: boolean };
type View = { active: Entry; next: Entry; profiles: Entry[]; restart_required: boolean; external_core: boolean; message: string };

export function Profiles() {
  const [view, setView] = useState<View | null>(null);
  const [name, setName] = useState("");
  const [choice, setChoice] = useState<Entry | null>(null);
  const [exporting, setExporting] = useState<Entry | null>(null), [folder, setFolder] = useState("");
  const [removing, setRemoving] = useState<Entry | null>(null), [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(action: string, parameters: object = {}) {
    setBusy(true); setError("");
    try { setView(await profiles<View>(action, parameters)); return true; }
    catch (failure) { setError(String(failure)); return false; }
    finally { setBusy(false); }
  }
  useEffect(() => { void run("read"); }, []);

  return <section className="profiles" aria-labelledby="profiles-title">
    <h2 id="profiles-title">Perfis — uma pasta de dados por pessoa</h2>
    <p>Cada perfil tem os próprios projetos, notas, tarefas, agenda, memória, histórico e credenciais do cofre. Começa vazio: nada é copiado de outro perfil. A escolha vale só na <strong>próxima abertura</strong>; a sessão atual não muda de pasta. Perfis separam dados na mesma conta do sistema, sem senha nem reconhecimento de quem usa, e não autorizam ações. Preferências de voz e modelos baixados são do computador e ficam compartilhados.</p>
    {error && <p role="alert">{error}</p>}
    {view && <>
      {view.external_core && <p role="note">Este aplicativo está usando um core externo: a escolha de perfil não muda os dados dele.</p>}
      <p>Perfil desta sessão: <strong>{view.active.name}</strong> · próxima abertura: <strong>{view.next.name}</strong></p>
      {view.restart_required && <p role="status">Feche o Jarvis e abra novamente para usar “{view.next.name}”.</p>}
      {view.message && !error && <p role="status">{view.message}</p>}
      <ul className="profile-list">{view.profiles.map(item => <li key={item.id}>
        <span>{item.name}{item.id === view.active.id ? " · em uso" : ""}{item.id === view.next.id ? " · próxima abertura" : ""}{item.pending_delete ? " · em exclusão" : ""}</span>
        <span className="row-actions">{item.id !== view.next.id && !item.pending_delete && <button type="button" className="secondary small" disabled={busy} onClick={() => { setExporting(null); setRemoving(null); setChoice(item); }}>Usar na próxima abertura…</button>}
        <button type="button" className="secondary small" disabled={busy} onClick={() => { setChoice(null); setRemoving(null); setExporting(item); }}>Exportar…</button>
        {item.id !== "main" && item.id !== view.active.id && item.id !== view.next.id && <button type="button" className="secondary small" disabled={busy} onClick={() => { setChoice(null); setExporting(null); setTyped(""); setRemoving(item); }}>{item.pending_delete ? "Concluir exclusão…" : "Excluir…"}</button>}</span>
      </li>)}</ul>
      {choice && <aside className="proposal" aria-label="Confirmar perfil da próxima abertura"><h3>Usar “{choice.name}” na próxima abertura?</h3><p>Nada é apagado nem copiado. Esta sessão continua em “{view.active.name}” até você fechar e abrir o Jarvis.</p>
        <button type="button" disabled={busy} onClick={() => void run("select", { id: choice.id }).then(() => setChoice(null))}>Confirmar escolha</button> <button type="button" className="secondary" disabled={busy} onClick={() => setChoice(null)}>Cancelar</button></aside>}
      {exporting && <aside className="proposal" aria-label="Exportar perfil"><h3>Exportar “{exporting.name}”</h3>
        <p>Gera um ZIP com um backup de cada projeto do perfil e um <code>profile.json</code>, usando o mesmo backup dos projetos. <strong>Os dados ficam sem criptografia</strong> e as credenciais do cofre <strong>não</strong> são incluídas (configure-as de novo ao restaurar). Guarde o arquivo em local protegido. Nada é sobrescrito, e a pasta precisa ficar fora das pastas de dados do Jarvis.{exporting.id === view.active.id ? " Este é o perfil em uso: só o que já foi gravado em disco entra, e o ideal é exportar sem tarefas em andamento." : ""}</p>
        <label>Pasta de destino (caminho absoluto, já existente)<input value={folder} maxLength={300} disabled={busy} onChange={event => setFolder(event.target.value)} placeholder="C:\Users\voce\Documentos\Backups" /></label>
        <button type="button" disabled={busy || !folder.trim()} onClick={() => void run("export", { id: exporting.id, folder: folder.trim() }).then(ok => { if (ok) setExporting(null); })}>Exportar agora</button> <button type="button" className="secondary" disabled={busy} onClick={() => setExporting(null)}>Cancelar</button></aside>}
      {removing && <aside className="proposal" aria-label="Excluir perfil" role="alertdialog"><h3>Excluir “{removing.name}” em definitivo?</h3>
        <p><strong>Isso não pode ser desfeito.</strong> Apaga todos os projetos, notas, tarefas, agenda, memória e histórico deste perfil e as <strong>credenciais dele no cofre do sistema</strong> (chaves de IA, Telegram e calendários). Se o cofre estiver indisponível, nada é apagado. Exporte antes se precisar de uma cópia: o ZIP não leva as credenciais. O perfil em uso, o da próxima abertura e o Principal não podem ser excluídos.{removing.pending_delete ? " A exclusão deste perfil já foi iniciada; confirmar de novo a conclui." : ""}</p>
        <label>Digite o nome exato do perfil para confirmar<input value={typed} maxLength={80} disabled={busy} autoComplete="off" onChange={event => setTyped(event.target.value)} /></label>
        <button type="button" disabled={busy || typed !== removing.name} onClick={() => void run("delete", { id: removing.id, confirm: typed }).then(() => { setRemoving(null); setTyped(""); })}>Excluir definitivamente</button> <button type="button" className="secondary" disabled={busy} onClick={() => { setRemoving(null); setTyped(""); }}>Cancelar</button></aside>}
      <form onSubmit={event => { event.preventDefault(); void run("create", { name }).then(ok => { if (ok) setName(""); }); }}>
        <label>Nome do novo perfil (até 80 caracteres)<input value={name} maxLength={80} disabled={busy} onChange={event => setName(event.target.value)} /></label>
        <button type="submit" disabled={busy || !name.trim()}>Criar perfil vazio</button>
      </form>
    </>}
  </section>;
}
