import { useEffect, useRef, useState } from "react";
import { transcribeVoice } from "./core";
import { formatDictationText } from "./voiceDictation";

export function VoiceDictation({
  targetLabel,
  disabled,
  wavFromBlob,
  onInsert,
}: {
  targetLabel: string;
  disabled: boolean;
  wavFromBlob: (blob: Blob) => Promise<number[]>;
  onInsert: (text: string) => void;
}) {
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [spokenPunctuation, setSpokenPunctuation] = useState(true);
  const [preview, setPreview] = useState("");
  const [notice, setNotice] = useState("");
  const recorder = useRef<MediaRecorder | null>(null);
  const intentRef = useRef(0);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      intentRef.current++;
      if (recorder.current && recorder.current.state !== "inactive") {
        recorder.current.stop();
      }
      recorder.current = null;
    };
  }, []);

  async function processWavBytes(bytes: number[]) {
    setBusy(true);
    setNotice("Transcrevendo trecho localmente para ditado…");
    try {
      const raw = await transcribeVoice(bytes);
      if (!mounted.current) return;
      if (!raw.trim()) {
        setNotice("Nenhuma fala detectada para ditado. Tente novamente ou revise o WAV/VAD.");
        return;
      }
      const next = formatDictationText(raw, spokenPunctuation);
      setPreview(current => (current ? `${current}\n${next}` : next).slice(0, 10_000));
      setNotice(`Trecho transcrito para revisão. Confira antes de inserir em ${targetLabel}; nenhum áudio foi salvo.`);
    } catch (error) {
      if (mounted.current) setNotice(`Falha no ditado local: ${String(error)}`);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function startMic() {
    if (disabled || busy || recording) return;
    const intent = ++intentRef.current;
    setRecording(true);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (intent !== intentRef.current || !mounted.current) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      const chunks: Blob[] = [];
      const mr = new MediaRecorder(stream);
      mr.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      mr.onstop = async () => {
        stream.getTracks().forEach(track => track.stop());
        if (mounted.current) setRecording(false);
        try {
          const wavBytes = await wavFromBlob(new Blob(chunks, { type: mr.mimeType }));
          await processWavBytes(wavBytes);
        } catch (error) {
          if (mounted.current) setNotice(`Falha ao preparar áudio do ditado: ${String(error)}`);
        }
      };
      mr.start();
      recorder.current = mr;
    } catch {
      if (intent === intentRef.current && mounted.current) {
        setRecording(false);
        setNotice("Microfone indisponível ou sem permissão para ditado.");
      }
    }
  }

  function stopMic() {
    if (recorder.current) {
      recorder.current.stop();
      recorder.current = null;
    } else {
      intentRef.current++;
      setRecording(false);
    }
  }

  async function onSelectWav(file?: File) {
    if (!file) return;
    if (file.size > 25 * 1024 * 1024) {
      setNotice("WAV para ditado excede 25 MB.");
      return;
    }
    const bytes = Array.from(new Uint8Array(await file.arrayBuffer()));
    await processWavBytes(bytes);
  }

  function insertPreview() {
    if (!preview.trim()) return;
    try {
      onInsert(preview);
      setPreview("");
      setNotice(`Trecho inserido em ${targetLabel} para sua revisão final.`);
    } catch (error) {
      setNotice(String(error));
    }
  }

  const locked = disabled || busy;
  return <div className="proposal">
    <p>Usa o motor STT configurado em Sistema → Voz. O áudio é descartado após transcrever e o texto exige inserção e confirmação explícitas.</p>
    <label className="toggle"><input type="checkbox" checked={spokenPunctuation} disabled={locked || recording} onChange={event => setSpokenPunctuation(event.target.checked)} />Converter pontuação falada (“vírgula”, “ponto final”, “nova linha”)</label>
    <div className="row-actions">
      <button type="button" disabled={locked} onClick={() => void (recording ? stopMic() : startMic())}>{recording ? "Parar ditado" : "Ditar pelo microfone"}</button>
      <label>Ou ditar arquivo WAV<input type="file" accept=".wav,audio/wav" disabled={locked || recording} onChange={event => { void onSelectWav(event.target.files?.[0]); event.target.value = ""; }} /></label>
    </div>
    {preview && <>
      <label>Prévia do ditado (edite se necessário)<textarea value={preview} maxLength={10_000} disabled={locked} onChange={event => setPreview(event.target.value)} /></label>
      <div className="row-actions">
        <button type="button" disabled={locked || !preview.trim()} onClick={insertPreview}>Inserir no rascunho</button>
        <button type="button" className="secondary" disabled={locked} onClick={() => setPreview("")}>Descartar trecho</button>
      </div>
    </>}
    {notice && <p role="status">{notice}</p>}
  </div>;
}
