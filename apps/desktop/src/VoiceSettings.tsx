import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { cancelVoiceTranscription, inspectVoiceSpeakers, speakText, transcribeVoice, type SpeakerInspectionResult } from "./core";
import { OwnerVoicePanel } from "./OwnerVoice";
import { WakeEngineTest } from "./WakeEngineTest";

type SttEngine = "whisper_cpp" | "vosk" | "faster_whisper";
type Settings = {
  stt_engine: SttEngine | "";
  whisper_cli: string;
  whisper_model: string;
  vosk_model: string;
  vosk_python: string;
  faster_whisper_model: string;
  faster_whisper_python: string;
  piper_cli: string;
  piper_model: string;
  vad_model: string;
  vad_enabled: boolean;
};
const empty: Settings = {
  stt_engine: "whisper_cpp",
  whisper_cli: "",
  whisper_model: "",
  vosk_model: "",
  vosk_python: "",
  faster_whisper_model: "",
  faster_whisper_python: "",
  piper_cli: "",
  piper_model: "",
  vad_model: "",
  vad_enabled: false,
};
const piperLabels = { piper_cli: "Executável Piper (piper.exe)", piper_model: "Voz Piper (.onnx)" };
export function VoiceSettings({ onSaved }: { onSaved: () => Promise<void> }) {
  const [settings, setSettings] = useState<Settings>(empty);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [transcription, setTranscription] = useState("");
  const [speakerAnalysis, setSpeakerAnalysis] = useState<SpeakerInspectionResult | null>(null);
  const [audio, setAudio] = useState<File | null>(null);
  const [jobId, setJobId] = useState("");
  const activeEngine: SttEngine = settings.stt_engine === "vosk" || settings.stt_engine === "faster_whisper" ? settings.stt_engine : "whisper_cpp";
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
    invoke<Settings>("voice_preferences", { action: "read", settings: null }).then(value => {
      if (active) setSettings({ ...empty, ...value, stt_engine: value.stt_engine || "whisper_cpp" });
    }).catch(error => { if (active) setNotice(String(error)); });
    return () => { active = false; };
  }, []);
  async function configure(action: "save" | "validate") {
    setBusy(true);
    try {
      const payload = { ...settings, stt_engine: activeEngine };
      if (action === "save") {
        const saved = await invoke<Settings>("voice_preferences", { action, settings: payload });
        setSettings({ ...empty, ...saved, stt_engine: saved.stt_engine || "whisper_cpp" });
        setNotice("Preferências salvas e aplicadas. Os testes abaixo usam os arquivos salvos.");
        await onSaved();
      } else {
        const result = await invoke<{ stt?: string; whisper: string; piper: string }>("voice_preferences", { action, settings: payload });
        setNotice(`${result.stt ?? result.whisper} ${result.piper}`);
      }
    } catch (error) { setNotice(String(error)); }
    finally { setBusy(false); }
  }
  async function test(kind: "voice" | "speech" | "speakers") {
    setBusy(true);
    try {
      if (kind === "speech") { await speakText("Olá. Este é o teste de voz local do Jarvis."); setNotice("Teste de reprodução concluído."); }
      else if (kind === "speakers") {
        if (!audio || audio.size > 25 * 1024 * 1024) throw new Error("Selecione um WAV de até 25 MB.");
        const id = crypto.randomUUID();
        setSpeakerAnalysis(null);
        const bytes = Array.from(new Uint8Array(await audio.arrayBuffer()));
        setJobId(id);
        const result = await inspectVoiceSpeakers(bytes, 4, id);
        setSpeakerAnalysis(result);
        setNotice(result.segments.length ? `Agrupamento acústico local concluído: ${result.speakers.length} locutor(es) em ${result.segments.length} trecho(s).` : "Nenhuma fala segmentada no WAV.");
      }
      else {
        if (!audio || audio.size > 25 * 1024 * 1024) throw new Error("Selecione um WAV de até 25 MB.");
        const id = crypto.randomUUID();
        setTranscription("");
        const bytes = Array.from(new Uint8Array(await audio.arrayBuffer()));
        setJobId(id);
        const text = await transcribeVoice(bytes, id);
        setTranscription(text);
        setNotice(text ? "Transcrição de teste concluída. O texto não foi enviado à conversa." : "VAD não detectou fala. O motor configurado não foi executado. Voz baixa ou muito curta pode não ser detectada.");
      }
    } catch (error) { setNotice(String(error)); }
    finally { setJobId(""); setBusy(false); }
  }
  return <section className="voice-settings"><h2>Voz local · Whisper.cpp, Vosk, faster-whisper e Piper</h2><p>Escolha o motor local de transcrição e informe os caminhos absolutos dos arquivos e pastas locais. Cada motor usa o mesmo fluxo e não faz fallback silencioso em caso de erro.</p>
    <p role="note">Segurança: em Whisper.cpp, use 1.9.5 ou superior (1.9.2 foi retirado por vulnerabilidade conhecida). Para Vosk e faster-whisper, use apenas pastas de modelo locais já baixadas (`local_files_only=True`); nomes remotos do Hugging Face são recusados.</p>
    <details><summary>Baixar arquivos pelo painel (Windows x64)</summary><p>Os downloads usam internet e ficam no diretório de dados do Jarvis. Os caminhos existentes só mudam quando você salva.</p><div className="row-actions"><button disabled={busy} onClick={() => void download("whisper_model")}>Baixar modelo Whisper base (~148 MB)</button><button disabled={busy} onClick={() => void download("piper")}>Baixar Piper standalone 2023.11.14-2 (~22 MB)</button><button disabled={busy} onClick={() => void download("piper_model")}>Baixar voz pt-BR Faber (~63 MB)</button></div><p>O Piper standalone vem do projeto rhasspy arquivado. Os arquivos são fixados por versão e SHA-256. A versão mantida pelo OHF usa outra distribuição.</p><a href="https://github.com/ggml-org/whisper.cpp/releases/tag/v1.9.5" target="_blank" rel="noreferrer">Whisper.cpp corrigido</a> · <a href="https://github.com/rhasspy/piper" target="_blank" rel="noreferrer">Piper standalone (MIT)</a> · <a href="https://huggingface.co/rhasspy/piper-voices/blob/main/pt/pt_BR/faber/medium/MODEL_CARD" target="_blank" rel="noreferrer">Voz Faber: modelo e licença do dataset (CC0)</a></details>
    {busy && <progress aria-label="Operação de voz em andamento" />}
    <label>Motor de transcrição local (STT)<select aria-label="Motor de transcrição local (STT)" value={activeEngine} disabled={busy} onChange={event => setSettings({ ...settings, stt_engine: event.target.value as SttEngine })}>
      <option value="whisper_cpp">Whisper.cpp local (executável + ggml .bin)</option>
      <option value="vosk">Vosk local offline (pasta Kaldi/Vosk)</option>
      <option value="faster_whisper">faster-whisper local offline (pasta CTranslate2 com model.bin)</option>
    </select></label>
    <div className="view-grid">
      {activeEngine === "whisper_cpp" && <>
        <label>Executável Whisper.cpp (whisper-cli.exe)<input value={settings.whisper_cli} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, whisper_cli: event.target.value })} /></label>
        <label>Modelo Whisper (ggml-base.bin)<input value={settings.whisper_model} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, whisper_model: event.target.value })} /></label>
      </>}
      {activeEngine === "vosk" && <>
        <label>Pasta do modelo Vosk (caminho absoluto)<input value={settings.vosk_model} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, vosk_model: event.target.value })} /></label>
        <label>Python com vosk instalado (opcional; vazio usa .venv)<input value={settings.vosk_python} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, vosk_python: event.target.value })} /></label>
      </>}
      {activeEngine === "faster_whisper" && <>
        <label>Pasta do modelo faster-whisper (com model.bin)<input value={settings.faster_whisper_model} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, faster_whisper_model: event.target.value })} /></label>
        <label>Python com faster-whisper instalado (opcional; vazio usa .venv)<input value={settings.faster_whisper_python} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, faster_whisper_python: event.target.value })} /></label>
      </>}
      {(Object.keys(piperLabels) as (keyof typeof piperLabels)[]).map(key => <label key={key}>{piperLabels[key]}<input value={settings[key]} maxLength={4096} disabled={busy} onChange={event => setSettings({ ...settings, [key]: event.target.value })} /></label>)}
    </div>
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
    <label>Áudio WAV para testar o motor de transcrição ativo<input type="file" accept=".wav,audio/wav" disabled={busy} onChange={event => { setAudio(event.target.files?.[0] ?? null); setTranscription(""); setSpeakerAnalysis(null); }} /></label>
    <div className="row-actions"><button disabled={busy || !audio} onClick={() => void test("voice")}>Testar transcrição do WAV</button><button className="secondary" disabled={busy || !audio} onClick={() => void test("speakers")}>Analisar rótulos de locutor no WAV (local)</button></div>
    {jobId && <button onClick={() => { setNotice("Cancelamento solicitado…"); void cancelVoiceTranscription(jobId).catch(error => setNotice(String(error))); }}>Cancelar transcrição</button>}
    {transcription && <pre className="note-content">{transcription}</pre>}
    {speakerAnalysis && <div className="proposal"><p>{speakerAnalysis.disclaimer}</p><ul className="compact-list">{speakerAnalysis.segments.map((seg, i) => <li key={`${seg.speaker}-${i}`}><strong>{seg.speaker}</strong> · {(seg.start_ms / 1000).toFixed(1)}s–{(seg.end_ms / 1000).toFixed(1)}s</li>)}</ul></div>}<p role="status">{notice || (busy ? "Processando localmente…" : "")}</p>
    <WakeEngineTest />
    <OwnerVoicePanel />
  </section>;
}
