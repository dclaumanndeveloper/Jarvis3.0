import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { speakText, transcribeVoice } from "./core";

type Settings = { whisper_cli: string; whisper_model: string; piper_cli: string; piper_model: string };
const empty: Settings = { whisper_cli: "", whisper_model: "", piper_cli: "", piper_model: "" };
const labels = { whisper_cli: "Executável Whisper.cpp (whisper-cli.exe)", whisper_model: "Modelo Whisper (ggml-base.bin)", piper_cli: "Executável Piper (piper.exe)", piper_model: "Voz Piper (.onnx)" };
export function VoiceSettings({ onSaved }: { onSaved: () => Promise<void> }) {
  const [settings, setSettings] = useState<Settings>(empty);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [transcription, setTranscription] = useState("");
  const [audio, setAudio] = useState<File | null>(null);
  useEffect(() => {
    let active = true;
    invoke<Settings>("voice_preferences", { action: "read", settings: null }).then(value => { if (active) setSettings(value); }).catch(error => { if (active) setNotice(String(error)); });
    return () => { active = false; };
  }, []);
  async function configure(action: "save" | "validate") {
    setBusy(true);
    try {
      if (action === "save") {
        setSettings(await invoke<Settings>("voice_preferences", { action, settings }));
        setNotice("Preferências salvas e aplicadas. Os testes abaixo usam os arquivos salvos.");
        await onSaved();
      } else {
        const result = await invoke<{ whisper: string; piper: string }>("voice_preferences", { action, settings });
        setNotice(`${result.whisper} ${result.piper}`);
      }
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  async function test(kind: "voice" | "speech") {
    setBusy(true);
    try {
      if (kind === "speech") { await speakText("Olá. Este é o teste de voz local do Jarvis."); setNotice("Teste de reprodução concluído."); }
      else {
        if (!audio || audio.size > 25 * 1024 * 1024) throw new Error("Selecione um WAV de até 25 MB.");
        setTranscription(await transcribeVoice(Array.from(new Uint8Array(await audio.arrayBuffer()))));
        setNotice("Transcrição de teste concluída. O texto não foi enviado à conversa.");
      }
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  return <section><h2>Voz local · Whisper.cpp e Piper</h2><p>Informe os caminhos absolutos dos arquivos locais. Salve uma vez para usar nas próximas sessões.</p>
    <div className="view-grid">{(Object.keys(labels) as (keyof Settings)[]).map(key => <label key={key}>{labels[key]}<input value={settings[key]} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, [key]: event.target.value })} /></label>)}</div>
    <div className="row-actions"><button disabled={busy} onClick={() => void configure("validate")}>Validar arquivos</button><button disabled={busy} onClick={() => void configure("save")}>Salvar e aplicar</button></div>
    <p>Os testes usam a configuração salva. Instale os executáveis e modelos antes de configurar.</p>
    <button disabled={busy} onClick={() => void test("speech")}>Testar reprodução Piper</button>
    <label>Áudio WAV para testar Whisper<input type="file" accept=".wav,audio/wav" disabled={busy} onChange={event => { setAudio(event.target.files?.[0] ?? null); setTranscription(""); }} /></label>
    <button disabled={busy || !audio} onClick={() => void test("voice")}>Testar transcrição do WAV</button>
    {transcription && <pre className="note-content">{transcription}</pre>}<p role="status">{busy ? "Processando localmente…" : notice}</p>
  </section>;
}
