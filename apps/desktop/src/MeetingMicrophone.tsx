import { useEffect, useRef, useState } from "react";
import { captureMicrophone, type CaptureSource } from "./microphoneCapture";
import { captureSegments, storeSegment, discardCapture } from "./meetingCaptureStore";
import { transcribeVoice, transcribeVoiceLabeled } from "./core";

const sourceLabels: Record<CaptureSource, string> = { microphone: "Microfone", system: "Áudio do sistema", both: "Microfone e áudio do sistema" };

export function MeetingMicrophone({
  projectId,
  disabled,
  labelSpeakers = false,
  maxSpeakers = 4,
  onBusy,
  onTranscript,
}: {
  projectId: string;
  disabled: boolean;
  labelSpeakers?: boolean;
  maxSpeakers?: number;
  onBusy: (busy: boolean) => void;
  onTranscript: (text: string) => void;
}) {
  const [recording, setRecording] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [count, setCount] = useState(0);
  const [notice, setNotice] = useState("");
  const [source, setSource] = useState<CaptureSource>("microphone");
  const stopCapture = useRef<(() => Promise<void>) | null>(null);
  const active = useRef(true), cancelled = useRef(false), locked = useRef(false);
  useEffect(() => {
    active.current = true;
    void captureSegments(projectId).then(items => { if (active.current) setCount(items.length); }).catch(error => { if (active.current) setNotice(String(error)); });
    return () => { active.current = false; cancelled.current = true; void stopCapture.current?.(); };
  }, [projectId]);
  useEffect(() => {
    if (!recording) return;
    const start = Date.now();
    const timer = setInterval(() => { setSeconds(Math.floor((Date.now() - start) / 1000)); }, 1000);
    return () => clearInterval(timer);
  }, [recording]);
  async function stop() {
    const stopping = stopCapture.current;
    if (!stopping) return;
    stopCapture.current = null;
    try { await stopping(); }
    catch (error) { if (active.current) setNotice(String(error)); }
    finally { locked.current = false; if (active.current) { setRecording(false); onBusy(false); } }
  }
  async function start() {
    if (locked.current || disabled || count) return;
    locked.current = true; onBusy(true);
    try {
      if ((await captureSegments(projectId)).length) throw new Error("Recupere ou descarte a captura anterior antes de iniciar outra.");
      const session = Date.now().toString(); let index = 0;
      const release = await captureMicrophone(async audio => {
        await storeSegment({ key: `${projectId}:${session}:${String(index++).padStart(6, "0")}`, project: projectId, audio, text: null });
        if (active.current) setCount(index);
      }, error => { if (active.current) { setNotice(`Falha ao preservar áudio: ${String(error)}`); void stop(); } }, source);
      if (!active.current) { await release(); locked.current = false; return; }
      stopCapture.current = release; setSeconds(0); setRecording(true);
      setNotice(`${sourceLabels[source]} ativo. Trechos de 30 segundos são preservados neste computador.`);
    } catch (error) { locked.current = false; if (active.current) { setNotice(String(error)); onBusy(false); } }
  }
  async function transcribe() {
    if (locked.current || disabled) return;
    locked.current = true; cancelled.current = false; setProcessing(true); onBusy(true);
    try {
      const segments = await captureSegments(projectId);
      const texts: string[] = [];
      let centroids: number[][] = [];
      for (let index = 0; index < segments.length; index++) {
        if (cancelled.current || !active.current) break;
        const segment = segments[index];
        if (segment.text === null) {
          if (!segment.audio) throw new Error("Trecho sem áudio para recuperação.");
          const bytes = Array.from(new Uint8Array(segment.audio));
          if (labelSpeakers) {
            const labeled = await transcribeVoiceLabeled(bytes, maxSpeakers, centroids);
            segment.text = labeled.text;
            centroids = labeled.centroids ?? centroids;
          } else {
            segment.text = await transcribeVoice(bytes);
          }
          segment.audio = null;
          await storeSegment(segment);
        }
        texts.push(segment.text);
        if (active.current) { setNotice(`Transcrição: ${index + 1}/${segments.length} trechos.`); onTranscript(texts.join("\n\n")); }
      }
      if (active.current) setNotice(cancelled.current ? "Transcrição pausada; os trechos concluídos foram preservados." : "Revise o texto antes de salvar. O áudio dos trechos transcritos foi apagado; textos temporários permanecem até descarte.");
    } catch (error) { if (active.current) setNotice(`Falha na transcrição; retome dos trechos concluídos. ${String(error)}`); }
    finally { locked.current = false; if (active.current) { setProcessing(false); onBusy(false); } }
  }
  return <section className="wide"><h2>Capturar pelo microfone</h2><p>Áudio temporário é salvo localmente por projeto a cada 30 segundos. Ao sair desta tela a gravação para. Trechos ainda não transcritos ficam disponíveis para recuperação.</p>
    <p role="status">{recording ? `● ${sourceLabels[source].toUpperCase()} ATIVO · ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}` : "Microfone desligado"} · {count} trechos preservados</p>
    <label>Fonte do áudio<select value={source} disabled={recording || processing} onChange={event => setSource(event.target.value as CaptureSource)}><option value="microphone">Microfone</option><option value="system">Áudio do sistema (o que toca no computador)</option><option value="both">Microfone e áudio do sistema</option></select></label>
    {source !== "microphone" && <p role="note">O sistema pede para escolher uma tela: escolha a tela inteira e marque a opção de compartilhar o áudio. A imagem da tela é descartada na hora e nunca é gravada; só o som entra nos trechos. Avise as pessoas da reunião que você está gravando.</p>}
    <div className="row-actions"><button disabled={disabled || recording || processing || count > 0} onClick={() => void start()}>Iniciar gravação</button><button disabled={!recording} onClick={() => void stop()}>Parar gravação</button><button disabled={disabled || recording || processing || !count} onClick={() => void transcribe()}>Transcrever / retomar captura</button>{processing && <button onClick={() => { cancelled.current = true; }}>Cancelar após trecho atual</button>}
    <button className="danger" disabled={disabled || recording || processing || !count} onClick={() => { void discardCapture(projectId).then(() => { setCount(0); setNotice("Áudio e textos temporários desta captura foram apagados. A transcrição no formulário permanece para revisão."); }).catch(error => setNotice(String(error))); }}>Apagar captura temporária</button></div><p role="status">{notice}</p>
  </section>;
}
