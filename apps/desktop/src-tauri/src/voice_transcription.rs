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

pub(crate) fn transcribe_wav_file(settings: &super::voice_settings::VoiceSettings, wav: &Path, work_dir: &Path, tag: &str) -> Result<String, String> {
    let engine = settings.normalized_engine()?.to_string();
    let text = if engine == "whisper_cpp" {
        let (binary, model) = settings.whisper()?;
        let mut command = Command::new(binary);
        command.arg("-m").arg(model).arg("-f").arg(wav).arg("-nt");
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
        assert!(inspect_wake(vec![0; 44], "relative.json".into(), "0".repeat(64), reserve("invalid-wake".into()).unwrap()).is_err());
        assert!(reserve("next".into()).is_ok());
    }
}
