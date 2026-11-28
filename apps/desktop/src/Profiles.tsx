import { useEffect, useState } from "react";
import { profiles, switchProfile } from "./core";

type Entry = { id: string; name: string; pending_delete?: boolean; locked?: boolean; encrypted?: boolean; exposed?: boolean };
type View = { active: Entry; next: Entry; profiles: Entry[]; restart_required: boolean; external_core: boolean; session_open: boolean; message: string };
type Panel = { kind: "choice" | "switch" | "export" | "delete" | "password" | "unprotect" | "encrypt" | "decrypt"; item: Entry } | null;

/** Shown above everything while the profile chosen at opening waits for its password. */
export function ProfileUnlock() {
  const [view, setView] = useState<View | null>(null), [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  useEffect(() => { profiles<View>("read").then(setView).catch(() => {}); }, []);
  if (!view || view.session_open || !view.active.locked || view.external_core) return null;
  return <aside className="proposal" role="alertdialog" aria-label="Desbloquear perfil"><h2>Perfil “{view.active.name}” protegido por senha</h2>
    <p>Nada deste perfil foi aberto ainda. Digite a senha para iniciar, ou escolha outro perfil em Sistema → Perfis.</p>
    {error && <p role="alert">{error}</p>}
    <form onSubmit={event => { event.preventDefault(); setBusy(true); setError(""); switchProfile(view.active.id, secret).then(() => window.location.reload()).catch(failure => { setError(String(failure)); setSecret(""); }).finally(() => setBusy(false)); }}>
      <label>Senha<input type="password" value={secret} maxLength={256} autoComplete="current-password" disabled={busy} onChange={event => setSecret(event.target.value)} /></label>
      <button type="submit" disabled={busy || !secret}>Desbloquear</button>
    </form>
  </aside>;
}

export function Profiles() {
  const [view, setView] = useState<View | null>(null);
  const [name, setName] = useState("");
  const [panel, setPanel] = useState<Panel>(null);
  const [folder, setFolder] = useState(""), [typed, setTyped] = useState("");
  const [secret, setSecret] = useState(""), [fresh, setFresh] = useState(""), [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false), [aware, setAware] = useState(false);
  const [error, setError] = useState("");

  function open(kind: NonNullable<Panel>["kind"], item: Entry) { setPanel({ kind, item }); setAware(false); setTyped(""); setSecret(""); setFresh(""); setRepeat(""); setError(""); }
  function close() { setPanel(null); setSecret(""); setFresh(""); setRepeat(""); setTyped(""); }
  async function run(action: string, parameters: object = {}) {
    setBusy(true); setError("");
    try { setView(await profiles<View>(action, parameters)); return true; }
    catch (failure) { setError(String(failure)); return false; }
    finally { setBusy(false); setSecret(""); }
  }
  async function switchNow(item: Entry) {
    setBusy(true); setError("");
    try { await switchProfile(item.id, secret); window.location.reload(); }
    catch (failure) { setError(String(failure)); setSecret(""); }
    finally { setBusy(false); }
  }
  useEffect(() => { void run("read"); }, []);
  const password = (label = "Senha deste perfil") => panel?.item.locked && <label>{label}<input type="password" value={secret} maxLength={256} autoComplete="current-password" disabled={busy} onChange={event => setSecret(event.target.value)} /></label>;
  const needs = !!panel?.item.locked && !secret;

  return <section className="profiles" aria-labelledby="profiles-title">
    <h2 id="profiles-title">Perfis — uma pasta de dados por pessoa</h2>
    <p>Cada perfil tem os próprios projetos, notas, tarefas, agenda, memória, histórico e credenciais do cofre. Começa vazio: nada é copiado de outro perfil. Você pode escolher o perfil da <strong>próxima abertura</strong> ou <strong>trocar agora</strong>, o que fecha o core deste perfil e descarta os pedidos e aprovações pendentes dele. Um perfil pode ter <strong>senha</strong>: ela é pedida para abrir, trocar, exportar ou excluir esse perfil e só um hash com sal fica guardado. Sozinha, a senha só separa pessoas na mesma conta do sistema; com <strong>Criptografar arquivos…</strong>, os arquivos do perfil ficam criptografados com ela sempre que ele não está aberto. Perfis não autorizam ações. Preferências de voz e modelos baixados são do computador e ficam compartilhados.</p>
    {error && <p role="alert">{error}</p>}
    {view && <>
      {view.external_core && <p role="note">Este aplicativo está usando um core externo: a escolha de perfil não muda os dados dele.</p>}
      <p>Perfil desta sessão: <strong>{view.active.name}</strong>{view.session_open ? "" : " (aguardando a senha)"} · próxima abertura: <strong>{view.next.name}</strong></p>
      {view.restart_required && <p role="status">“{view.next.name}” será usado na próxima abertura; use “Trocar agora” para mudar já.</p>}
      {view.message && !error && <p role="status">{view.message}</p>}
      <ul className="profile-list">{view.profiles.map(item => <li key={item.id}>
        <span>{item.name}{item.locked ? " · com senha" : ""}{item.id === view.active.id ? " · em uso" : ""}{item.id === view.next.id ? " · próxima abertura" : ""}{item.pending_delete ? " · em exclusão" : ""}{item.encrypted ? " · arquivos criptografados" : ""}{item.exposed ? " · aberto sem criptografia (a última sessão não fechou)" : ""}</span>
        <span className="row-actions">
          {(item.id !== view.active.id || !view.session_open) && !item.pending_delete && !view.external_core && <button type="button" className="secondary small" disabled={busy} onClick={() => open("switch", item)}>{item.id === view.active.id ? "Desbloquear…" : "Trocar agora…"}</button>}
          {item.id !== view.next.id && !item.pending_delete && <button type="button" className="secondary small" disabled={busy} onClick={() => open("choice", item)}>Usar na próxima abertura…</button>}
          {!item.pending_delete && <button type="button" className="secondary small" disabled={busy} onClick={() => open("password", item)}>{item.locked ? "Trocar senha…" : "Definir senha…"}</button>}
          {item.locked && !item.pending_delete && !item.encrypted && <button type="button" className="secondary small" disabled={busy} onClick={() => open("unprotect", item)}>Remover senha…</button>}
          {item.locked && !item.pending_delete && !view.external_core && <button type="button" className="secondary small" disabled={busy} onClick={() => open(item.encrypted ? "decrypt" : "encrypt", item)}>{item.encrypted ? "Desativar criptografia…" : "Criptografar arquivos…"}</button>}
          <button type="button" className="secondary small" disabled={busy} onClick={() => open("export", item)}>Exportar…</button>
          {item.id !== "main" && item.id !== view.active.id && item.id !== view.next.id && <button type="button" className="secondary small" disabled={busy} onClick={() => open("delete", item)}>{item.pending_delete ? "Concluir exclusão…" : "Excluir…"}</button>}
        </span>
      </li>)}</ul>
      {panel?.kind === "switch" && <aside className="proposal" aria-label="Trocar de perfil agora"><h3>Abrir “{panel.item.name}” agora?</h3><p>O core de “{view.active.name}” é encerrado e os pedidos, revisões e aprovações pendentes dele são descartados. As janelas extras de painéis são fechadas. Nada é apagado nem copiado, e a escolha da próxima abertura não muda.</p>
        {password()}
        <button type="button" disabled={busy || needs} onClick={() => void switchNow(panel.item)}>Trocar agora</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      {panel?.kind === "choice" && <aside className="proposal" aria-label="Confirmar perfil da próxima abertura"><h3>Usar “{panel.item.name}” na próxima abertura?</h3><p>Nada é apagado nem copiado. Esta sessão continua em “{view.active.name}”.{panel.item.locked ? " A senha dele será pedida ao abrir." : ""}</p>
        <button type="button" disabled={busy} onClick={() => void run("select", { id: panel.item.id }).then(close)}>Confirmar escolha</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      {panel?.kind === "password" && <aside className="proposal" aria-label="Senha do perfil"><h3>{panel.item.locked ? "Trocar a senha" : "Definir uma senha"} de “{panel.item.name}”</h3>
        <p>De 8 a 256 caracteres. Sem ela não há como abrir, trocar para, exportar ou excluir este perfil pelo aplicativo; guarde-a bem. {panel.item.encrypted ? " Os arquivos deste perfil estão criptografados: a nova senha passa a abri-los e a antiga deixa de abrir." : " Sozinha, ela não criptografa os arquivos: quem usa a mesma conta do sistema ainda lê a pasta."}</p>
        {password("Senha atual")}
        <label>Nova senha<input type="password" value={fresh} maxLength={256} autoComplete="new-password" disabled={busy} onChange={event => setFresh(event.target.value)} /></label>
        <label>Repita a nova senha<input type="password" value={repeat} maxLength={256} autoComplete="new-password" disabled={busy} onChange={event => setRepeat(event.target.value)} /></label>
        {repeat && fresh !== repeat && <p role="alert">As duas senhas não são iguais.</p>}
        <button type="button" disabled={busy || needs || fresh.length < 8 || fresh !== repeat} onClick={() => void run("set_password", { id: panel.item.id, password: fresh, current: secret || undefined }).then(ok => { if (ok) close(); })}>Salvar senha</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      {panel?.kind === "unprotect" && <aside className="proposal" aria-label="Remover senha do perfil"><h3>Remover a senha de “{panel.item.name}”?</h3><p>Depois disso o perfil abre sem pedir senha.</p>
        {password("Senha atual")}
        <button type="button" disabled={busy || needs} onClick={() => void run("remove_password", { id: panel.item.id, current: secret }).then(ok => { if (ok) close(); })}>Remover senha</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      {panel?.kind === "encrypt" && <aside className="proposal" aria-label="Criptografar arquivos do perfil" role="alertdialog"><h3>Criptografar os arquivos de “{panel.item.name}”?</h3>
        <p>Enquanto o perfil não estiver aberto, projetos, notas, tarefas, agenda, memória, histórico e configurações dele ficam em um único arquivo criptografado (AES-256-GCM) com uma chave protegida pela senha. Abrir o perfil decifra os arquivos e fechar (trocar de perfil ou sair do Jarvis) criptografa de novo; a cópia aberta só é apagada depois que a criptografada é lida de volta e confere.{panel.item.id === view.active.id && view.session_open ? " Este perfil está em uso: a criptografia acontece quando você trocar de perfil ou fechar o Jarvis." : ""}</p>
        <p><strong>Sem a senha, os dados não voltam:</strong> não há recuperação. Modelos baixados e instaladores de atualização ficam de fora{panel.item.id === "main" ? ", assim como o catálogo de perfis, as pastas dos outros perfis e os arquivos de voz do computador" : ""}. Se o Jarvis fechar sem encerrar (queda de energia, por exemplo), a pasta fica sem criptografia até você abrir e fechar o perfil de novo. Apagar a cópia aberta é uma remoção comum: em SSD ou com backup do sistema, restos podem continuar no disco. Fechar fica mais lento em perfis grandes, e o disco precisa de espaço para até três cópias criptografadas.</p>
        <label><input type="checkbox" checked={aware} disabled={busy} onChange={event => setAware(event.target.checked)} /> Entendo que, se eu esquecer a senha, os dados deste perfil não poderão ser recuperados.</label>
        {password()}
        <button type="button" disabled={busy || needs || !aware} onClick={() => void run("encrypt", { id: panel.item.id, password: secret }).then(ok => { if (ok) close(); })}>Criptografar</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      {panel?.kind === "decrypt" && <aside className="proposal" aria-label="Desativar criptografia do perfil"><h3>Desativar a criptografia de “{panel.item.name}”?</h3><p>Os arquivos são decifrados e voltam para a pasta do perfil sem criptografia, como antes; o arquivo criptografado e a chave são apagados. A senha continua valendo para abrir o perfil pelo Jarvis.</p>
        {password()}
        <button type="button" disabled={busy || needs} onClick={() => void run("decrypt", { id: panel.item.id, password: secret }).then(ok => { if (ok) close(); })}>Desativar criptografia</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      {panel?.kind === "export" && <aside className="proposal" aria-label="Exportar perfil"><h3>Exportar “{panel.item.name}”</h3>
        <p>Gera um ZIP com um backup de cada projeto do perfil e um <code>profile.json</code>, usando o mesmo backup dos projetos. <strong>Os dados ficam sem criptografia</strong> e as credenciais do cofre <strong>não</strong> são incluídas (configure-as de novo ao restaurar). Guarde o arquivo em local protegido. Nada é sobrescrito, e a pasta precisa ficar fora das pastas de dados do Jarvis.{panel.item.id === view.active.id ? " Este é o perfil em uso: só o que já foi gravado em disco entra, e o ideal é exportar sem tarefas em andamento." : ""}</p>
        <label>Pasta de destino (caminho absoluto, já existente)<input value={folder} maxLength={300} disabled={busy} onChange={event => setFolder(event.target.value)} placeholder="C:\Users\voce\Documentos\Backups" /></label>
        {password()}
        <button type="button" disabled={busy || !folder.trim() || needs} onClick={() => void run("export", { id: panel.item.id, folder: folder.trim(), password: secret || undefined }).then(ok => { if (ok) close(); })}>Exportar agora</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      {panel?.kind === "delete" && <aside className="proposal" aria-label="Excluir perfil" role="alertdialog"><h3>Excluir “{panel.item.name}” em definitivo?</h3>
        <p><strong>Isso não pode ser desfeito.</strong> Apaga todos os projetos, notas, tarefas, agenda, memória e histórico deste perfil e as <strong>credenciais dele no cofre do sistema</strong> (chaves de IA, Telegram e calendários). Se o cofre estiver indisponível, nada é apagado. Exporte antes se precisar de uma cópia: o ZIP não leva as credenciais. O perfil em uso, o da próxima abertura e o Principal não podem ser excluídos.{panel.item.pending_delete ? " A exclusão deste perfil já foi iniciada; confirmar de novo a conclui." : ""}</p>
        <label>Digite o nome exato do perfil para confirmar<input value={typed} maxLength={80} disabled={busy} autoComplete="off" onChange={event => setTyped(event.target.value)} /></label>
        {password()}
        <button type="button" disabled={busy || typed !== panel.item.name || needs} onClick={() => void run("delete", { id: panel.item.id, confirm: typed, password: secret || undefined }).then(close)}>Excluir definitivamente</button> <button type="button" className="secondary" disabled={busy} onClick={close}>Cancelar</button></aside>}
      <form onSubmit={event => { event.preventDefault(); void run("create", { name }).then(ok => { if (ok) setName(""); }); }}>
        <label>Nome do novo perfil (até 80 caracteres)<input value={name} maxLength={80} disabled={busy} onChange={event => setName(event.target.value)} /></label>
        <button type="submit" disabled={busy || !name.trim()}>Criar perfil vazio</button>
      </form>
    </>}
  </section>;
}
