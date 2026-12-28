import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { cancelVoiceTranscription } from "./core";

type Result = { experimental: boolean; events_executed: number; candidate_windows: { window_start_seconds: number; score: number }[] };

export function WakeEngineTest() {
  const [model, setModel] = useState("");
  const [sha256, setSha256] = useState("");
  const [audio, setAudio] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [notice, setNotice] = useState("");
  const active = useRef(true), locked = useRef(false), job = useRef(""), cancelled = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      if (job.current) void cancelVoiceTranscription(job.current).catch(() => {});
    };
  }, []);
  async function useBundled() {
    if (locked.current) return;
    locked.current = true; cancelled.current = false; setBusy(true); setResult(null);
    try {
      const value = await invoke<{ model: string }>("local_wake_model");
      if (active.current && !cancelled.current) {
        setModel(value.model); setSha256("");
        setNotice("Modelo local encontrado. Copie o valor de model_json_sha256 do report.json para o campo de hash. Nenhum áudio analisado e nenhum microfone aberto.");
      }
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { locked.current = false; if (active.current) setBusy(false); }
  }
  async function test() {
    if (locked.current || !audio) return;
    locked.current = true; cancelled.current = false; setBusy(true); setResult(null); setNotice("Analisando localmente…");
    try {
      if (audio.size > 25 * 1024 * 1024 || !/^[a-f0-9]{64}$/i.test(sha256.trim())) throw new Error("Use WAV até 25 MB e SHA-256 com 64 caracteres hexadecimais.");
      const bytes = Array.from(new Uint8Array(await audio.arrayBuffer()));
      if (!active.current || cancelled.current) return;
      job.current = crypto.randomUUID();
      const value = await invoke<Result>("test_wake_engine", { audio: bytes, model: model.trim(), sha256: sha256.trim(), jobId: job.current });
      if (active.current) { setResult(value); setNotice("Análise experimental concluída. Nenhuma ação foi executada."); }
    } catch (error) { if (active.current) setNotice(String(error)); }
    finally { job.current = ""; locked.current = false; if (active.current) setBusy(false); }
  }
  return <details><summary>Jarvis Wake v1 · motor próprio experimental</summary>
    <p>Classificador local de “Olá, Jarvis”. Pesos treinados separadamente, sem modelo de voz pré-treinado. Ainda não validado para uso real; não identifica pessoas nem substitui Whisper/Piper.</p>
    <p>Este teste não abre microfone, não inicia escuta contínua e não envia mensagens. Os escores não são probabilidades calibradas. Caminhos e áudio não são salvos neste painel.</p>
    <button disabled={busy} onClick={() => void useBundled()}>Procurar o modelo opcional em models/jarvis-wake-v1</button>
    <label>Caminho absoluto do model.json<input maxLength={4096} value={model} disabled={busy} onChange={event => { setModel(event.target.value); setResult(null); }} /></label>
    <label>SHA-256 do model.json (report.json)<input maxLength={64} value={sha256} disabled={busy} onChange={event => { setSha256(event.target.value); setResult(null); }} /></label>
    <label>WAV para testar o motor próprio (mono, 16 kHz, PCM16, até 5 min)<input type="file" accept=".wav,audio/wav" disabled={busy} onChange={event => { setAudio(event.target.files?.[0] ?? null); setResult(null); }} /></label>
    <div className="row-actions"><button disabled={busy || !audio || !model.trim() || !/^[a-f0-9]{64}$/i.test(sha256.trim())} onClick={() => void test()}>Analisar WAV com modelo experimental</button>
    {busy && <button onClick={() => { cancelled.current = true; setNotice("Cancelamento solicitado…"); if (job.current) void cancelVoiceTranscription(job.current).catch(error => { if (active.current) setNotice(String(error)); }); }}>Cancelar análise experimental</button>}</div>
    {result && <div><p>Janelas candidatas: {result.candidate_windows.length}. Isso não comprova reconhecimento correto da frase.</p><ul>{result.candidate_windows.map(item => <li key={item.window_start_seconds}>Janela em {item.window_start_seconds.toFixed(2)} s · escore {item.score.toFixed(3)}</li>)}</ul></div>}
    <p role="status">{notice}</p>
  </details>;
}
