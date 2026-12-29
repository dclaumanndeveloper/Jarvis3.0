import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Pending = {
  id: string;
  capability?: string;
  action?: string;
  message?: string;
  approval_id?: string;
};

type Status = {
  enabled: boolean; polling: boolean; paired: boolean; pairing: boolean;
  owner_chat_id_masked: string; handled_count: number; ignored_count: number;
  pairing_code?: string;
  pending_proposals?: Pending[];
  time_zone?: string;
  last_error?: string;
};

export function TelegramChannelPanel({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [code, setCode] = useState("");
  const [zone, setZone] = useState(Intl.DateTimeFormat().resolvedOptions().timeZone);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const next = await invoke<Status>("telegram_channel", { action: "status" });
    setStatus(next);
    if (next.time_zone) setZone(next.time_zone);
  }, []);

  useEffect(() => { void refresh().catch(error => setNotice(String(error))); }, [refresh, projectId]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); setNotice(""); }
    catch (error) { setNotice(String(error)); }
    finally { setBusy(false); await refresh().catch(() => {}); }
  }

  const pending = status?.pending_proposals ?? [];

  return <section>
    <h2>Telegram — conversa com o dono</h2>
    <p>Opt-in. O core escuta o bot por long polling, inclusive em segundo plano. Só mensagens da conta pareada, em chat privado, viram pedido. Encaminhamentos, grupos e outras pessoas são ignorados. Ações de baixo risco podem rodar sozinhas; as demais pedem confirmação neste aplicativo. As respostas voltam ao mesmo chat.</p>
    <p>Estado: {status ? `${status.paired ? "pareado" : "não pareado"} · escuta ${status.polling ? "ligada" : "desligada"} · tratadas ${status.handled_count} · ignoradas ${status.ignored_count}` : "consultando…"}</p>
    {status?.last_error && <p role="status">Último erro do canal: {status.last_error}</p>}
    {code && <p>Envie este código ao bot, numa conversa privada: <strong>{code}</strong> (vale 10 minutos).</p>}
    {notice && <p role="status">{notice}</p>}
    <label>Fuso dos comandos com data<input value={zone} onChange={e => setZone(e.target.value)} /></label>
    <div className="row-actions">
      <button disabled={busy} onClick={() => void run(async () => {
        const next = await invoke<Status>("telegram_channel", { action: "pair" });
        setCode(next.pairing_code ?? "");
      })}>Gerar código de pareamento</button>
      <button className="secondary" disabled={busy || !status?.paired} onClick={() => void run(async () => { await invoke("telegram_channel", { action: "polling", parameters: { enabled: true } }); })}>Ligar escuta</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("telegram_channel", { action: "polling", parameters: { enabled: false } }); })}>Desligar escuta</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("telegram_channel", { action: "zone", parameters: { time_zone: zone.trim() } }); })}>Salvar fuso</button>
      <button className="danger" disabled={busy} onClick={() => void run(async () => { setCode(""); await invoke("telegram_channel", { action: "unpair" }); })}>Desparear</button>
    </div>
    {pending.length > 0 && <div>
      <h3>Pendências deste canal</h3>
      <p>Estas ações pedem confirmação neste aplicativo. Nada é executado só por aparecer aqui.</p>
      <ul>
        {pending.map(item => (
          <li key={item.id}>
            {item.message || "Confirme no aplicativo."} · {item.capability} {item.action}
            {item.approval_id && <button disabled={busy} onClick={() => void run(async () => {
              await invoke("telegram_channel", { action: "confirm", parameters: { approval_id: item.approval_id } });
            })}>Confirmar esta ação</button>}
            <button className="secondary" disabled={busy} onClick={() => void run(async () => {
              await invoke("telegram_channel", { action: "dismiss", parameters: { proposal_id: item.id } });
            })}>Dispensar</button>
          </li>
        ))}
      </ul>
    </div>}
    <p>Antes, conecte o bot em Telegram — envio revisado. O token continua só no cofre.</p>
  </section>;
}
