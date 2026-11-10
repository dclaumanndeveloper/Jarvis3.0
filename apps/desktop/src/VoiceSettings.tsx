import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { cancelVoiceTranscription, speakText, transcribeVoice } from "./core";
import { WakeEngineTest } from "./WakeEngineTest";

type Settings = { whisper_cli: string; whisper_model: string; piper_cli: string; piper_model: string; vad_model: string; vad_enabled: boolean };
const empty: Settings = { whisper_cli: "", whisper_model: "", piper_cli: "", piper_model: "", vad_model: "", vad_enabled: false };
const labels = { whisper_cli: "Executável Whisper.cpp (whisper-cli.exe)", whisper_model: "Modelo Whisper (ggml-base.bin)", piper_cli: "Executável Piper (piper.exe)", piper_model: "Voz Piper (.onnx)" };
export function VoiceSettings({ onSaved }: { onSaved: () => Promise<void> }) {
  const [settings, setSettings] = useState<Settings>(empty);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [transcription, setTranscription] = useState("");
  const [audio, setAudio] = useState<File | null>(null);
  const [jobId, setJobId] = useState("");
  async function download(asset: string) {
    setBusy(true);
    setNotice("Baixando e verificando arquivos. Isso pode levar alguns minutos.");
    try {
      const result = await invoke<{ paths: Partial<Settings> }>("download_voice_asset", { asset });
      setSettings(current => ({ ...current, ...result.paths }));
      setNotice("Download verificado. Caminhos preenchidos; clique em Salvar e aplicar para usar.");
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    let active = true;
    invoke<Settings>("voice_preferences", { action: "read", settings: null }).then(value => { if (active) setSettings({ ...empty, ...value }); }).catch(error => { if (active) setNotice(String(error)); });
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
        const id = crypto.randomUUID();
        setTranscription("");
        const bytes = Array.from(new Uint8Array(await audio.arrayBuffer()));
        setJobId(id);
        const text = await transcribeVoice(bytes, id);
        setTranscription(text);
        setNotice(text ? "Transcrição de teste concluída. O texto não foi enviado à conversa." : "VAD não detectou fala. Whisper não foi executado. Voz baixa ou muito curta pode não ser detectada.");
      }
    } catch (error) { setNotice(String(error)); }
    finally { setJobId(""); setBusy(false); }
  }
  return <section className="voice-settings"><h2>Voz local · Whisper.cpp e Piper</h2><p>Informe os caminhos absolutos dos arquivos locais. Salve uma vez para usar nas próximas sessões.</p>
    <p role="note">Segurança: use Whisper.cpp 1.9.5 ou superior. O download da versão 1.9.2 foi retirado por uma vulnerabilidade conhecida. A release 1.9.5 não publicou binário Windows; configure uma compilação corrigida manualmente. Arquivos existentes não são atualizados nem têm sua versão verificada automaticamente.</p>
    <details><summary>Baixar arquivos pelo painel (Windows x64)</summary><p>Os downloads usam internet e ficam no diretório de dados do Jarvis. Os caminhos existentes só mudam quando você salva.</p><div className="row-actions"><button disabled={busy} onClick={() => void download("whisper_model")}>Baixar modelo Whisper base (~148 MB)</button><button disabled={busy} onClick={() => void download("piper")}>Baixar Piper standalone 2023.11.14-2 (~22 MB)</button><button disabled={busy} onClick={() => void download("piper_model")}>Baixar voz pt-BR Faber (~63 MB)</button></div><p>O Piper standalone vem do projeto rhasspy arquivado. Os arquivos são fixados por versão e SHA-256. A versão mantida pelo OHF usa outra distribuição.</p><a href="https://github.com/ggml-org/whisper.cpp/releases/tag/v1.9.5" target="_blank" rel="noreferrer">Whisper.cpp corrigido</a> · <a href="https://github.com/rhasspy/piper" target="_blank" rel="noreferrer">Piper standalone (MIT)</a> · <a href="https://huggingface.co/rhasspy/piper-voices/blob/main/pt/pt_BR/faber/medium/MODEL_CARD" target="_blank" rel="noreferrer">Voz Faber: modelo e licença do dataset (CC0)</a></details>
    {busy && <progress aria-label="Operação de voz em andamento" />}
    <div className="view-grid">{(Object.keys(labels) as (keyof typeof labels)[]).map(key => <label key={key}>{labels[key]}<input value={settings[key]} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, [key]: event.target.value })} /></label>)}</div>
    <details><summary>Detecção de fala · Silero VAD opcional</summary>
      <p>Silero 6.2.3 ONNX, CPU, sem PyTorch. Verifica se há fala antes do Whisper, sem cortar o áudio. Não abre o microfone nem ativa escuta contínua. Pode ignorar fala muito curta ou baixa.</p>
      <p>Requer o ambiente atualizado com o extra vad e WAV PCM16, mono/estéreo, 8 ou 16 kHz, até 5 minutos por trecho. Reuniões também usam esta configuração. Desative o VAD para outros formatos.</p>
      <button disabled={busy} onClick={() => void download("vad_model")}>Baixar modelo Silero VAD 6.2.3 (~2,3 MB)</button>
      <label>Modelo Silero VAD (.onnx, hash fixado)<input value={settings.vad_model} maxLength={4096} disabled={busy} onChange={event => setSettings(current => ({ ...current, vad_model: event.target.value }))} /></label>
      <label className="toggle"><input type="checkbox" checked={settings.vad_enabled} disabled={busy} onChange={event => setSettings(current => ({ ...current, vad_enabled: event.target.checked }))} />Verificar fala com VAD antes de transcrever</label>
      <p>Baixar não ativa o recurso. Marque a opção e salve. Hash e runtime são verificados somente ao transcrever; falhas não acionam Whisper silenciosamente.</p>
      <a href="https://github.com/snakers4/silero-vad/tree/v6.2.3" target="_blank" rel="noreferrer">Modelo e licença MIT</a>
    </details>
    <div className="row-actions"><button disabled={busy} onClick={() => void configure("validate")}>Validar arquivos</button><button disabled={busy} onClick={() => void configure("save")}>Salvar e aplicar</button></div>
    <p>Os testes usam a configuração salva. Instale os executáveis e modelos antes de configurar.</p>
    <button disabled={busy} onClick={() => void test("speech")}>Testar reprodução Piper</button>
    <label>Áudio WAV para testar Whisper<input type="file" accept=".wav,audio/wav" disabled={busy} onChange={event => { setAudio(event.target.files?.[0] ?? null); setTranscription(""); }} /></label>
    <button disabled={busy || !audio} onClick={() => void test("voice")}>Testar transcrição do WAV</button>
    {jobId && <button onClick={() => { setNotice("Cancelamento solicitado…"); void cancelVoiceTranscription(jobId).catch(error => setNotice(String(error))); }}>Cancelar transcrição</button>}
    {transcription && <pre className="note-content">{transcription}</pre>}<p role="status">{notice || (busy ? "Processando localmente…" : "")}</p>
    <WakeEngineTest />
  </section>;
}
