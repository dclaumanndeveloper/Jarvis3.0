import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

type Status = {
  enabled: boolean; polling: boolean; paired: boolean; pairing: boolean;
  owner_chat_id_masked: string; handled_count: number; ignored_count: number;
  pairing_code?: string;
};

export function TelegramChannelPanel({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [code, setCode] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    setStatus(await invoke<Status>("telegram_channel", { action: "status" }));
  }, []);

  useEffect(() => { void refresh().catch(error => setNotice(String(error))); }, [refresh, projectId]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    try { await work(); setNotice(""); }
    catch (error) { setNotice(String(error)); }
    finally { setBusy(false); await refresh().catch(() => {}); }
  }

  return <section>
    <h2>Telegram — conversa com o dono</h2>
    <p>Opt-in. O core escuta o bot por long polling, inclusive em segundo plano. Só mensagens da conta pareada, em chat privado, viram pedido. Encaminhamentos, grupos e outras pessoas são ignorados. Ações de baixo risco podem rodar sozinhas; as demais pedem confirmação neste aplicativo. As respostas voltam ao mesmo chat.</p>
    <p>Estado: {status ? `${status.paired ? "pareado" : "não pareado"} · escuta ${status.polling ? "ligada" : "desligada"} · tratadas ${status.handled_count} · ignoradas ${status.ignored_count}` : "consultando…"}</p>
    {code && <p>Envie este código ao bot, numa conversa privada: <strong>{code}</strong> (vale 10 minutos).</p>}
    {notice && <p role="status">{notice}</p>}
    <div className="row-actions">
      <button disabled={busy} onClick={() => void run(async () => {
        const next = await invoke<Status>("telegram_channel", { action: "pair" });
        setCode(next.pairing_code ?? "");
      })}>Gerar código de pareamento</button>
      <button className="secondary" disabled={busy || !status?.paired} onClick={() => void run(async () => { await invoke("telegram_channel", { action: "polling", parameters: { enabled: true } }); })}>Ligar escuta</button>
      <button className="secondary" disabled={busy} onClick={() => void run(async () => { await invoke("telegram_channel", { action: "polling", parameters: { enabled: false } }); })}>Desligar escuta</button>
      <button className="danger" disabled={busy} onClick={() => void run(async () => { setCode(""); await invoke("telegram_channel", { action: "unpair" }); })}>Desparear</button>
    </div>
    <p>Antes, conecte o bot em Telegram — envio revisado. O token continua só no cofre.</p>
  </section>;
}
