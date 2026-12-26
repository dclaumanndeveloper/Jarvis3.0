//! One explicitly requested transcription at a time; bounded, cancellable children.
use std::{fs, path::{Path, PathBuf}, process::{Command, Stdio}, sync::Mutex, thread, time::{Duration, Instant}};

static JOB: Mutex<Option<(String, bool)>> = Mutex::new(None);

pub struct JobGuard;
impl Drop for JobGuard {
    fn drop(&mut self) { if let Ok(mut job) = JOB.lock() { *job = None; } }
}
struct Temporary(PathBuf);
impl Drop for Temporary {
    fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
}

pub fn cancel(id: &str) -> Result<(), String> {
    let mut job = JOB.lock().map_err(|_| "Estado de transcrição indisponível.")?;
    if let Some((current, cancelled)) = job.as_mut() {
        if current == id { *cancelled = true; }
    }
    Ok(())
}

pub fn reserve(id: String) -> Result<JobGuard, String> {
    if id.is_empty() || id.len() > 100 { return Err("Identificador de transcrição inválido.".into()); }
    let mut job = JOB.lock().map_err(|_| "Estado de transcrição indisponível.")?;
    if job.is_some() { return Err("Já existe uma transcrição em andamento.".into()); }
    *job = Some((id, false));
    Ok(JobGuard)
}

fn cancelled() -> bool {
    JOB.lock().map(|job| job.as_ref().map(|(_, value)| *value).unwrap_or(true)).unwrap_or(true)
}

fn run_with_kind(mut command: Command, output: &Path, seconds: u64, allow_json_error: bool) -> Result<Vec<u8>, String> {
    if cancelled() { return Err("Transcrição cancelada.".into()); }
    let file = fs::File::create(output).map_err(|_| "Não foi possível preparar saída de voz.")?;
    let mut child = command.stdin(Stdio::null()).stdout(file).stderr(Stdio::null()).spawn()
        .map_err(|_| "Não foi possível iniciar o worker de voz.")?;
    let start = Instant::now();
    loop {
        let reason = if cancelled() { Some("Transcrição cancelada.") }
            else if start.elapsed() >= Duration::from_secs(seconds) { Some("Worker de voz excedeu o tempo limite.") }
            else if fs::metadata(output).map(|m| m.len() > 65536).unwrap_or(true) { Some("Saída do worker excedeu o limite.") }
            else { None };
        if let Some(reason) = reason { let _ = child.kill(); let _ = child.wait(); return Err(reason.into()); }
        match child.try_wait() {
            Ok(Some(status)) => {
                let data = fs::read(output).map_err(|_| "Saída de voz indisponível.")?;
                if data.len() > 65536 { return Err("Saída do worker excedeu o limite.".into()); }
                if !status.success() {
                    if let Ok(value) = serde_json::from_slice::<serde_json::Value>(&data) {
                        if let Some(message) = value.get("error").and_then(|v| v.as_str()) {
                            if allow_json_error {
                                let safe: String = message.chars().filter(|ch| !ch.is_control()).take(240).collect();
                                if !safe.is_empty() { return Err(safe); }
                            } else {
                                return Err("VAD indisponível: confira modelo fixado, extra vad e WAV PCM16 de 8/16 kHz (até 5 min). Desative o VAD para usar somente o motor configurado.".into());
                            }
                        }
                    }
                    return Err("O worker de voz falhou. Revise Sistema → Voz.".into());
                }
                return Ok(data);
            },
            Ok(None) => thread::sleep(Duration::from_millis(50)),
            Err(_) => { let _ = child.kill(); let _ = child.wait(); return Err("Worker de voz interrompido.".into()); },
        }
    }
}

fn run(command: Command, output: &Path, seconds: u64) -> Result<Vec<u8>, String> {
    run_with_kind(command, output, seconds, false)
}

/// Fixed vocabulary hint, never user data. Keep in sync with `STT_PROMPT` in jarvis_core/stt_worker.py.
const STT_PROMPT: &str = "Jarvis, minhas tarefas, minhas notas, agenda, lembrete, reunião, memória.";

pub(crate) fn transcribe_wav_file(settings: &super::voice_settings::VoiceSettings, wav: &Path, work_dir: &Path, tag: &str) -> Result<String, String> {
    let engine = settings.normalized_engine()?.to_string();
    let text = if engine == "whisper_cpp" {
        let (binary, model) = settings.whisper()?;
        let mut command = Command::new(binary);
        command.arg("-m").arg(model).arg("-f").arg(wav).args(["-l", "pt", "--prompt", STT_PROMPT]).arg("-nt");
        let output = run(command, &work_dir.join(format!("transcript-{tag}.txt")), 120)?;
        if cancelled() { return Err("Transcrição cancelada.".into()); }
        String::from_utf8_lossy(&output).trim().to_string()
    } else {
        let (custom_python, model_dir) = if engine == "vosk" { settings.vosk()? } else { settings.faster_whisper()? };
        let (core_python, source) = super::core_launch_paths()?;
        let python = custom_python.unwrap_or(core_python);
        let mut command = Command::new(python);
        command
            .args(["-m", "jarvis_core.stt_worker", "--engine", &engine, "--audio"])
            .arg(wav)
            .arg("--model")
            .arg(model_dir)
            .env("PYTHONPATH", source);
        let data = run_with_kind(command, &work_dir.join(format!("stt-{tag}.json")), 120, true)?;
        if cancelled() { return Err("Transcrição cancelada.".into()); }
        let payload: serde_json::Value = serde_json::from_slice(&data).map_err(|_| "Resposta do motor local de transcrição inválida.")?;
        payload.get("text").and_then(|v| v.as_str()).unwrap_or_default().trim().to_string()
    };
    if text.is_empty() || text.len() > 10_000 {
        return Err("O worker não retornou uma transcrição válida.".into());
    }
    Ok(text)
}

pub fn transcribe(audio: Vec<u8>, _job: JobGuard) -> Result<String, String> {
    if audio.len() < 44 || audio.len() > 25 * 1024 * 1024 || &audio[..4] != b"RIFF" || &audio[8..12] != b"WAVE" {
        return Err("Áudio WAV inválido ou excede 25 MB.".into());
    }
    let settings = super::voice_settings::read()?;
    settings.active_stt_status()?;
    let directory = Temporary(super::create_session_dir().ok_or("Não foi possível preparar áudio temporário.")?);
    let wav = directory.0.join("audio.wav");
    fs::write(&wav, audio).map_err(|_| "Não foi possível preparar áudio local.")?;
    if settings.vad_enabled {
        settings.vad()?;
        let (python, source) = super::core_launch_paths()?;
        let mut command = Command::new(python);
        command.args(["-m", "jarvis_core.vad_worker", "--audio"]).arg(&wav)
            .arg("--model").arg(&settings.vad_model).env("PYTHONPATH", source);
        let data = run(command, &directory.0.join("vad.json"), 30)?;
        if cancelled() { return Err("Transcrição cancelada.".into()); }
        let result: serde_json::Value = serde_json::from_slice(&data).map_err(|_| "Resposta VAD inválida.")?;
        match result.get("speech").and_then(|v| v.as_bool()) {
            Some(false) => return Ok(String::new()),
            Some(true) => (),
            None => return Err("Resposta VAD inválida.".into()),
        }
    }
    transcribe_wav_file(&settings, &wav, &directory.0, "main")
}

/// Fixed place where the model installer puts the pinned owner-voice model; the worker re-checks size and hash.
const OWNER_VOICE_MODEL: &str = "owner_voice_model-pinned-v1/voxceleb_resnet34_LM.onnx";

fn owner_voice_model() -> Result<PathBuf, String> {
    let path = super::voice_settings::assets_directory()?.join(OWNER_VOICE_MODEL);
    // symlink_metadata never follows a link, so a symbolic link is refused like a missing file.
    if fs::symlink_metadata(&path).map(|meta| !meta.is_file()).unwrap_or(true) {
        return Err("Baixe o modelo de voz do dono pelo Instalador de modelos antes de usar.".into());
    }
    Ok(path)
}

/// Voice vectors from short WAV recordings, computed by the pinned local worker. The vectors go straight to
/// the core and never to the interface; every temporary file is removed when this returns.
pub fn owner_voice_embeddings(audios: Vec<Vec<u8>>, expected: usize, _job: JobGuard) -> Result<Vec<Vec<f64>>, String> {
    if audios.len() != expected { return Err("Quantidade de gravações inválida.".into()); }
    let model = owner_voice_model()?;
    let (python, source) = super::core_launch_paths()?;
    let directory = Temporary(super::create_session_dir().ok_or("Não foi possível preparar áudio temporário.")?);
    let mut vectors = Vec::with_capacity(expected);
    for (index, audio) in audios.into_iter().enumerate() {
        if audio.len() < 44 || audio.len() > 1024 * 1024 || &audio[..4] != b"RIFF" || &audio[8..12] != b"WAVE" {
            return Err("Gravação WAV inválida ou acima de 1 MB.".into());
        }
        let wav = directory.0.join(format!("owner-{index}.wav"));
        fs::write(&wav, audio).map_err(|_| "Não foi possível preparar áudio local.")?;
        let mut command = Command::new(&python);
        command.args(["-m", "jarvis_core.owner_voice_embedding", "--audio"]).arg(&wav)
            .arg("--model").arg(&model).arg("--delete-input").env("PYTHONPATH", &source);
        let data = run_with_kind(command, &directory.0.join(format!("owner-{index}.json")), 60, true)?;
        if cancelled() { return Err("Operação cancelada.".into()); }
        let payload: serde_json::Value = serde_json::from_slice(&data).map_err(|_| "Resposta do cálculo de voz inválida.")?;
        let values = payload.get("embedding").and_then(|value| value.as_array()).ok_or("Resposta do cálculo de voz inválida.")?;
        let vector: Vec<f64> = values.iter().filter_map(|value| value.as_f64()).filter(|value| value.is_finite()).collect();
        if values.len() != 256 || vector.len() != 256 { return Err("Resposta do cálculo de voz inválida.".into()); }
        vectors.push(vector);
    }
    Ok(vectors)
}

fn validate_speaker_inputs(audio: &[u8], max_speakers: u8, centroids: &[Vec<f32>]) -> Result<(), String> {
    if audio.len() < 44 || audio.len() > 25 * 1024 * 1024 || &audio[..4] != b"RIFF" || &audio[8..12] != b"WAVE" {
        return Err("Áudio WAV inválido ou excede 25 MB.".into());
    }
    if !(2..=6).contains(&max_speakers) {
        return Err("Máximo de locutores deve ficar entre 2 e 6.".into());
    }
    if centroids.len() > 6 || centroids.iter().any(|c| c.len() != 12 || c.iter().any(|v| !v.is_finite())) {
        return Err("Estado temporário de locutores inválido.".into());
    }
    Ok(())
}

pub fn inspect_speakers(audio: Vec<u8>, max_speakers: u8, _job: JobGuard) -> Result<serde_json::Value, String> {
    validate_speaker_inputs(&audio, max_speakers, &[])?;
    let directory = Temporary(super::create_session_dir().ok_or("Não foi possível preparar áudio temporário.")?);
    let wav = directory.0.join("speakers.wav");
    fs::write(&wav, audio).map_err(|_| "Não foi possível preparar áudio local.")?;
    let (python, source) = super::core_launch_paths()?;
    let mut command = Command::new(python);
    command
        .args(["-m", "jarvis_core.speaker_worker", "--audio"])
        .arg(&wav)
        .arg("--max-speakers")
        .arg(max_speakers.to_string())
        .env("PYTHONPATH", source);
    let data = run_with_kind(command, &directory.0.join("speakers.json"), 60, true)?;
    if cancelled() { return Err("Análise de locutores cancelada.".into()); }
    serde_json::from_slice(&data).map_err(|_| "Resposta inválida ao agrupar locutores.".to_string())
}

pub fn transcribe_labeled(audio: Vec<u8>, max_speakers: u8, centroids: Vec<Vec<f32>>, _job: JobGuard) -> Result<serde_json::Value, String> {
    validate_speaker_inputs(&audio, max_speakers, &centroids)?;
    let settings = super::voice_settings::read()?;
    settings.active_stt_status()?;
    let directory = Temporary(super::create_session_dir().ok_or("Não foi possível preparar áudio temporário.")?);
    let wav = directory.0.join("audio.wav");
    fs::write(&wav, audio).map_err(|_| "Não foi possível preparar áudio local.")?;
    if settings.vad_enabled {
        settings.vad()?;
        let (python, source) = super::core_launch_paths()?;
        let mut command = Command::new(python);
        command.args(["-m", "jarvis_core.vad_worker", "--audio"]).arg(&wav)
            .arg("--model").arg(&settings.vad_model).env("PYTHONPATH", source);
        let data = run(command, &directory.0.join("vad.json"), 30)?;
        if cancelled() { return Err("Transcrição cancelada.".into()); }
        let result: serde_json::Value = serde_json::from_slice(&data).map_err(|_| "Resposta VAD inválida.")?;
        if result.get("speech").and_then(|v| v.as_bool()) == Some(false) {
            return Ok(serde_json::json!({
                "text": "",
                "segments": [],
                "speakers": [],
                "centroids": centroids,
                "disclaimer": "Silêncio detectado pelo VAD; nada foi transcrito ou gravado.",
            }));
        }
    }
    let segments_dir = directory.0.join("segments");
    fs::create_dir_all(&segments_dir).map_err(|_| "Não foi possível preparar segmentos temporários.")?;
    let (python, source) = super::core_launch_paths()?;
    let mut command = Command::new(python);
    command
        .args(["-m", "jarvis_core.speaker_worker", "--audio"])
        .arg(&wav)
        .arg("--max-speakers")
        .arg(max_speakers.to_string())
        .arg("--segments-dir")
        .arg(&segments_dir)
        .env("PYTHONPATH", source);
    let centroids_path = directory.0.join("centroids.json");
    if !centroids.is_empty() {
        let serialized = serde_json::to_vec(&centroids).map_err(|_| "Centroides inválidos.")?;
        fs::write(&centroids_path, serialized).map_err(|_| "Não foi possível preparar centroides temporários.")?;
        command.arg("--centroids-file").arg(&centroids_path);
    }
    let data = run_with_kind(command, &directory.0.join("speakers.json"), 60, true)?;
    if cancelled() { return Err("Transcrição cancelada.".into()); }
    let analysis: serde_json::Value = serde_json::from_slice(&data).map_err(|_| "Resposta inválida ao agrupar locutores.".to_string())?;
    let raw_segments = analysis.get("segments").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    if raw_segments.is_empty() {
        return Ok(serde_json::json!({
            "text": "",
            "segments": [],
            "speakers": [],
            "centroids": analysis.get("centroids").cloned().unwrap_or(serde_json::json!(centroids)),
            "disclaimer": analysis.get("disclaimer").and_then(|v| v.as_str()).unwrap_or("Nenhuma fala segmentada no trecho."),
        }));
    }
    let mut lines: Vec<String> = Vec::new();
    let mut enriched_segments: Vec<serde_json::Value> = Vec::new();
    for (idx, seg) in raw_segments.iter().take(16).enumerate() {
        if cancelled() { return Err("Transcrição cancelada.".into()); }
        let speaker = seg.get("speaker").and_then(|v| v.as_str()).unwrap_or("Locutor 1");
        let wav_name = seg.get("wav_name").and_then(|v| v.as_str()).unwrap_or("");
        if wav_name.is_empty() || wav_name.contains(['/', '\\', '.']) && !wav_name.ends_with(".wav") || wav_name.contains("..") {
            continue;
        }
        let seg_path = segments_dir.join(wav_name);
        if !seg_path.is_file() { continue; }
        let tag = format!("seg-{idx}");
        let segment_text = match transcribe_wav_file(&settings, &seg_path, &directory.0, &tag) {
            Ok(value) => value,
            Err(err) if err.contains("não retornou uma transcrição válida") => continue,
            Err(err) => return Err(err),
        };
        if segment_text.is_empty() { continue; }
        lines.push(format!("[{speaker}] {segment_text}"));
        enriched_segments.push(serde_json::json!({
            "speaker": speaker,
            "start_ms": seg.get("start_ms").and_then(|v| v.as_u64()).unwrap_or(0),
            "end_ms": seg.get("end_ms").and_then(|v| v.as_u64()).unwrap_or(0),
            "text": segment_text,
        }));
    }
    Ok(serde_json::json!({
        "text": lines.join("\n"),
        "segments": enriched_segments,
        "speakers": analysis.get("speakers").cloned().unwrap_or(serde_json::json!([])),
        "centroids": analysis.get("centroids").cloned().unwrap_or(serde_json::json!(centroids)),
        "disclaimer": analysis.get("disclaimer").and_then(|v| v.as_str()).unwrap_or(""),
    }))
}

pub fn inspect_wake(audio: Vec<u8>, model: String, digest: String, _job: JobGuard) -> Result<serde_json::Value, String> {
    if audio.len() < 44 || audio.len() > 25 * 1024 * 1024 {
        return Err("Selecione um WAV de até 25 MB.".into());
    }
    let model_path = PathBuf::from(model);
    if !model_path.is_absolute() || !model_path.is_file() || model_path.as_os_str().len() > 4096
        || digest.len() != 64 || !digest.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err("Informe o caminho absoluto do model.json e seu SHA-256.".into());
    }
    let directory = Temporary(super::create_session_dir().ok_or("Diretório temporário indisponível.")?);
    let wav = directory.0.join("wake-test.wav");
    fs::write(&wav, audio).map_err(|_| "Não foi possível preparar o WAV.")?;
    let (python, source) = super::core_launch_paths()?;
    let mut command = Command::new(python);
    command.args(["-m", "jarvis_core.wake_worker", "--model"]).arg(model_path)
        .arg("--sha256").arg(digest.to_ascii_lowercase()).arg("--wav").arg(wav)
        .arg("--allow-experimental").env("PYTHONPATH", source);
    let output = run(command, &directory.0.join("result.json"), 30)?;
    if cancelled() { return Err("Análise cancelada.".into()); }
    serde_json::from_slice(&output).map_err(|_| "Resposta inválida do motor experimental.".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fixture_process() {
        match std::env::var("JARVIS_TEST_VOICE_CHILD").ok().as_deref() {
            Some("wait") => thread::sleep(Duration::from_secs(20)),
            Some("large") => println!("{}", "x".repeat(100_000)),
            Some("fail") => std::process::exit(3),
            Some("ok") => println!("fixture"),
            _ => (),
        }
    }

    fn fixture(mode: &str) -> Command {
        let mut command = Command::new(std::env::current_exe().unwrap());
        command.args(["--exact", "voice_transcription::tests::fixture_process", "--nocapture"])
            .env("JARVIS_TEST_VOICE_CHILD", mode);
        command
    }

    #[test]
    fn job_limits_cancellation_failures_and_cleanup() {
        let job = reserve("fixture-job".into()).unwrap();
        assert!(reserve("another".into()).is_err());
        cancel("wrong-id").unwrap();
        assert!(!cancelled());
        let directory = Temporary(super::super::create_session_dir().unwrap());
        let output = directory.0.join("output.txt");
        assert!(!run(fixture("ok"), &output, 5).unwrap().is_empty());
        assert!(run(fixture("fail"), &output, 5).unwrap_err().contains("falhou"));
        assert!(run(fixture("large"), &output, 5).unwrap_err().contains("limite"));
        assert!(run(fixture("wait"), &output, 1).unwrap_err().contains("tempo"));
        let cancel_thread = thread::spawn(|| {
            thread::sleep(Duration::from_millis(100));
            cancel("fixture-job").unwrap();
        });
        assert!(run(fixture("wait"), &output, 5).unwrap_err().contains("cancelada"));
        cancel_thread.join().unwrap();
        drop(job);
        let path = directory.0.clone();
        drop(directory);
        assert!(!path.exists());
        assert!(transcribe(vec![], reserve("invalid".into()).unwrap()).is_err());
        assert!(inspect_speakers(vec![0; 44], 1, reserve("invalid-spk".into()).unwrap()).is_err());
        assert!(transcribe_labeled(vec![0; 44], 4, vec![vec![0.0; 3]], reserve("invalid-lbl".into()).unwrap()).is_err());
        assert!(inspect_wake(vec![0; 44], "relative.json".into(), "0".repeat(64), reserve("invalid-wake".into()).unwrap()).is_err());
        assert!(reserve("next".into()).is_ok());
    }
}
