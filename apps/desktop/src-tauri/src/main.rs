use reqwest::{Client, Url};
use serde::{Deserialize, Serialize};
use std::env;
use std::fs;
use std::io::Write;
use std::collections::HashMap;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::State;
mod voice_settings;
mod piper_voices;
mod voice_transcription;
mod external_calendars;
mod telegram;
mod developer;
mod plugins;
mod geo;
mod autonomy;
mod history;
mod face_identity;
mod gmail_draft;
mod owner_voice;
mod windows;
mod app_update;
mod legacy_import;
mod insights;
mod gguf;
mod llama_server;
mod screen_time;
mod identity;
mod global_ptt;
mod profile_catalog;
mod profile_vault;
mod profiles;
mod ai_providers;
mod agents;
mod proactive;
mod learning;
mod pdf_reader;
mod response_feedback;
mod documents;
mod user_profile;
mod connectors;
mod always_on;
mod telegram_channel;
mod connector_live;
mod agent_mode;

#[tauri::command]
async fn download_voice_asset(asset: String) -> Result<serde_json::Value, String> {
    if !cfg!(all(target_os = "windows", target_arch = "x86_64")) {
        return Err("Downloads automáticos disponíveis para Windows x64 nesta versão.".into());
    }
    if !matches!(asset.as_str(), "vad_model" | "piper" | "whisper_model" | "piper_model" | "piper_model_cadu" | "piper_model_edresson" | "piper_model_jeff" | "owner_voice_model") { return Err("Recurso inválido. Whisper 1.9.2 foi retirado; configure 1.9.5 ou superior manualmente.".into()); }
    let (python, source) = core_launch_paths()?;
    let root = voice_settings::assets_directory()?;
    let output = tauri::async_runtime::spawn_blocking(move || {
        Command::new(python).args(["-m", "jarvis_core.voice_download", "--asset"]).arg(asset).arg("--root").arg(root).env("PYTHONPATH", source).stdin(Stdio::null()).output()
    }).await.map_err(|_| "Download interrompido.")?.map_err(|_| "Não foi possível iniciar o download local.")?;
    let result: serde_json::Value = serde_json::from_slice(&output.stdout).map_err(|_| "O processo de download falhou sem retornar diagnóstico.")?;
    if !output.status.success() { return Err(result.get("error").and_then(|value| value.as_str()).unwrap_or("Falha no download.").into()); }
    Ok(result)
}

#[derive(Clone)]
struct CoreClient {
    base_url: Url,
    token: String,
    client: Client,
}

struct CoreProcess {
    child: Option<Child>,
    session_dir: Option<PathBuf>,
}

impl Drop for CoreProcess {
    fn drop(&mut self) {
        if let Some(child) = self.child.as_mut() {
            let _ = child.kill();
            let _ = child.wait();
        }
        if let Some(session_dir) = self.session_dir.as_ref() {
            let _ = fs::remove_dir_all(session_dir);
        }
    }
}

struct AppState {
    startup_error: Mutex<String>,
    core: Mutex<Option<CoreClient>>,
    note_approvals: Mutex<HashMap<String, NoteApproval>>,
    command_approvals: Mutex<HashMap<String, CommandApproval>>,
    context_approvals: Mutex<HashMap<String, ContextApproval>>,
    memory_approvals: Mutex<HashMap<String, ContextApproval>>,
    process: Mutex<Option<CoreProcess>>,
}

#[derive(Serialize, Deserialize)]
struct Capability {
    name: String,
    state: String,
    detail: String,
}

#[derive(Serialize, Deserialize)]
struct CoreHealth {
    status: String,
    capabilities: Vec<Capability>,
}

#[derive(Serialize)]
struct TurnCreated {
    id: String,
    status: String,
    response: ConversationMessage,
    command: Option<ConversationCommand>,
    routing: Option<String>,
    context_consumed: bool,
    // What the autonomy policy decided (docs/AUTONOMY.md); carries no token.
    autonomy: Option<serde_json::Value>,
    agent: Option<serde_json::Value>,
}

#[derive(Deserialize)]
struct TurnCreatedWire {
    id: String,
    status: String,
    response: ConversationMessage,
    command: Option<ConversationCommandWire>,
    routing: Option<String>,
    context_consumed: Option<bool>,
    autonomy: Option<serde_json::Value>,
    agent: Option<serde_json::Value>,
}
#[derive(Deserialize)]
struct ConversationCommandWire { approval: NoteApprovalWire, preview: serde_json::Value, project_id: String, expires_in: u64 }
#[derive(Serialize)]
struct ConversationCommand { approval: NoteProposal, preview: serde_json::Value, project_id: String, expires_in: u64 }
struct CommandApproval { token: String, project_id: String, expires: Instant }

#[derive(Serialize, Deserialize)]
struct ConversationMessage {
    id: String,
    turn_id: String,
    role: String,
    content: String,
    kind: String,
}

#[derive(Deserialize)]
struct ConversationHistory {
    messages: Vec<ConversationMessage>,
}

#[derive(Serialize)]
struct TurnRequest<'a> {
    text: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    context_id: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    project_id: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    time_zone: Option<&'a str>,
    // "external" when the draft came from outside (docs/AUTONOMY.md); the core then asks first.
    #[serde(skip_serializing_if = "Option::is_none")]
    origin: Option<&'a str>,
}

#[derive(Serialize)]
struct NoteRequest<'a> {
    content: &'a str,
}

#[derive(Deserialize)]
struct NoteProposalWire {
    id: String,
    summary: String,
}

#[derive(Deserialize)]
struct NoteApprovalWire {
    approval_id: String,
    token: String,
    proposal: NoteProposalWire,
}

struct NoteApproval {
    token: String,
}

struct ContextApproval {
    token: String,
}

#[derive(Serialize)]
struct NoteProposal {
    approval_id: String,
    proposal_id: String,
    summary: String,
}

#[derive(Serialize, Deserialize)]
struct NoteReceipt {
    state: String,
    message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    job_id: Option<String>,
}

#[derive(Deserialize, Serialize)]
struct NoteListItem { id: String, preview: String }

#[derive(Deserialize)]
struct NoteList { notes: Vec<NoteListItem> }

#[derive(Deserialize, Serialize)]
struct NoteContent { content: String }

#[derive(Deserialize, Serialize)]
struct TaskItem { id: String, title: String, status: String, due_date: String, phase: String, steps: Vec<TaskStep>, assignee: String }

#[derive(Deserialize, Serialize)]
struct TaskStep { id: String, title: String, done: bool }

#[derive(Deserialize)]
struct TaskList { tasks: Vec<TaskItem> }

#[derive(Deserialize, Serialize)]
struct Productivity { open: u32, completed: u32, overdue: u32, due_today: u32, due_next_7_days: u32 }
#[derive(Deserialize, Serialize)]
struct BackupCreated { path: String }
#[derive(Deserialize, Serialize)]
struct BackupPreview { created_at: Option<String>, files: Vec<String> }
#[derive(Deserialize, Serialize)]
struct BackupRestore { safety_backup: String }
#[derive(Serialize)]
struct VoiceStatus { ready: bool, detail: String }
#[derive(Serialize)]
struct SpeechStatus { ready: bool, detail: String }
#[derive(Deserialize, Serialize)]
struct AuditEntry { kind: String, state: String, message: String, occurred_at: String }
#[derive(Deserialize)]
struct AuditLog { entries: Vec<AuditEntry> }
#[derive(Deserialize, Serialize)]
struct SearchResult { notes: Vec<NoteListItem>, tasks: Vec<TaskItem> }
#[derive(Deserialize, Serialize)]
struct MemoryEntry { id: String, source: String, title: String, excerpt: String }
#[derive(Deserialize)]
struct MemorySearchResult { entries: Vec<MemoryEntry> }
#[derive(Deserialize)]
struct ContextProposalWire { approval_id: String, token: String, entries: Vec<MemoryEntry> }
#[derive(Serialize)]
struct ContextProposal { approval_id: String, entries: Vec<MemoryEntry> }
#[derive(Deserialize, Serialize)]
struct ContextConfirmation { context_id: String, message: String }
#[derive(Deserialize)]
struct MemoryList { entries: Vec<MemoryEntry> }
#[derive(Deserialize, Serialize)]
struct MemorySettings { conversation_retention: u32 }
#[derive(Deserialize)]
struct MemoryExclusionWire { approval_id: String, token: String, entry: MemoryEntry }
#[derive(Serialize)]
struct MemoryExclusionProposal { approval_id: String, entry: MemoryEntry }
#[derive(Deserialize, Serialize)]
struct RoutineItem { id: String, title: String, frequency: String }
#[derive(Deserialize)]
struct RoutineList { routines: Vec<RoutineItem> }
#[derive(Deserialize, Serialize)]
struct AlertItem { id: String, title: String, due_date: String, kind: String }
#[derive(Deserialize)]
struct AlertList { alerts: Vec<AlertItem> }
#[derive(Deserialize, Serialize, Clone)]
struct Project { id: String, name: String }
#[derive(Deserialize, Serialize)]
struct ProjectList { active_id: String, projects: Vec<Project> }

#[derive(Deserialize)]
struct Handshake {
    url: String,
    token: String,
}

fn validate_client(raw_url: &str, token: String) -> Option<CoreClient> {
    let base_url = Url::parse(raw_url).ok()?;
    let hostname = base_url.host_str()?;
    if base_url.scheme() != "http" || !matches!(hostname, "127.0.0.1" | "localhost" | "::1") || token.is_empty() {
        return None;
    }
    let client = Client::builder().redirect(reqwest::redirect::Policy::none()).build().ok()?;
    Some(CoreClient { base_url, token, client })
}

fn core_client_from_environment() -> Option<CoreClient> {
    let raw_url = env::var("JARVIS_CORE_URL").ok()?;
    let token = env::var("JARVIS_CORE_TOKEN").ok()?;
    validate_client(&raw_url, token)
}

fn create_session_dir() -> Option<PathBuf> {
    for attempt in 0..8 {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).ok()?.as_nanos();
        let directory = env::temp_dir().join(format!("jarvis3-{}-{nanos}-{attempt}", std::process::id()));
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        if builder.create(&directory).is_ok() {
            return Some(directory);
        }
    }
    None
}

fn repository_root(start: &std::path::Path) -> Option<PathBuf> {
    start.ancestors().find(|root| root.join("packages/core/src/jarvis_core/server.py").is_file()).map(|root| root.to_path_buf())
}

#[cfg(test)]
mod startup_tests {
    use super::*;

    #[cfg(unix)]
    #[test]
    fn voice_session_directory_is_private_from_creation() {
        use std::os::unix::fs::PermissionsExt;
        let directory = create_session_dir().expect("temporary directory");
        assert_eq!(fs::metadata(&directory).unwrap().permissions().mode() & 0o777, 0o700);
        fs::remove_dir(directory).unwrap();
    }

    #[test]
    fn discovers_checkout_from_nested_desktop_directory() {
        let directory = create_session_dir().expect("temporary directory");
        let source = directory.join("packages/core/src/jarvis_core");
        fs::create_dir_all(&source).unwrap();
        fs::write(source.join("server.py"), "").unwrap();
        let nested = directory.join("apps/desktop/src-tauri/target/debug");
        fs::create_dir_all(&nested).unwrap();
        assert_eq!(repository_root(&nested), Some(directory.clone()));
        fs::remove_dir_all(directory).unwrap();
    }

    #[test]
    fn rejects_directory_without_core_source() {
        let directory = create_session_dir().unwrap();
        assert_eq!(repository_root(&directory), None);
        fs::remove_dir_all(directory).unwrap();
    }
}

fn core_launch_paths() -> Result<(PathBuf, PathBuf), String> {
    let root = env::current_dir().ok().and_then(|path| repository_root(&path))
        .or_else(|| env::current_exe().ok().and_then(|path| repository_root(&path)));
    let source = env::var_os("JARVIS_CORE_SOURCE").map(PathBuf::from)
        .or_else(|| root.as_ref().map(|path| path.join("packages/core/src")))
        .ok_or("Código do core não localizado. Execute o desktop dentro do repositório Jarvis3.0.")?;
    let python = env::var_os("JARVIS_CORE_PYTHON").map(PathBuf::from)
        .or_else(|| root.as_ref().map(|path| path.join(if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" })))
        .ok_or("Python do projeto não localizado.")?;
    if !python.is_absolute() || !python.is_file() {
        return Err("Crie a .venv na raiz do Jarvis3.0 com Python 3.14 antes de iniciar o desktop.".into());
    }
    if !source.is_absolute() || !source.join("jarvis_core/server.py").is_file() {
        return Err("Código do core inválido: verifique packages/core/src.".into());
    }
    Ok((python, source))
}

fn attach_running_core() -> Option<CoreClient> {
    let data_root = profiles::data_root().ok()?;
    let contents = fs::read_to_string(data_root.join("core-attach.json")).ok()?;
    let handshake: Handshake = serde_json::from_str(&contents).ok()?;
    let client = validate_client(&handshake.url, handshake.token.clone())?;
    let health = endpoint(&client, "/v1/health").ok()?;
    let host = health.host_str()?;
    let port = health.port_or_known_default()?;
    let mut stream = std::net::TcpStream::connect((host, port)).ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(2))).ok()?;
    stream.set_write_timeout(Some(Duration::from_secs(2))).ok()?;
    let request = format!("GET /v1/health HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {}\r\nConnection: close\r\n\r\n", handshake.token);
    use std::io::{Read, Write};
    stream.write_all(request.as_bytes()).ok()?;
    let mut response = String::new();
    stream.read_to_string(&mut response).ok()?;
    if response.starts_with("HTTP/1.1 200") || response.starts_with("HTTP/1.0 200") { Some(client) } else { None }
}

fn launch_core_from_environment() -> Result<(CoreClient, CoreProcess), String> {
    if let Some(client) = attach_running_core() {
        return Ok((client, CoreProcess { child: None, session_dir: None }));
    }
    let (python, source) = core_launch_paths()?;
    // The profile is fixed for the whole process; a broken catalog stops the start.
    let data_root = profiles::data_root()?;
    let session_dir = create_session_dir().ok_or("Não foi possível criar a sessão do core.")?;
    let handshake_file = session_dir.join("handshake.json");
    let mut command = Command::new(python);
    command
        .args(["-m", "jarvis_core.server", "--handshake-file"])
        .arg(&handshake_file)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::inherit())
        .env("PYTHONPATH", source)
        .env("JARVIS_DATA_DIR", data_root);
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(_) => { let _ = fs::remove_dir_all(&session_dir); return Err("Não foi possível executar o Python da .venv.".into()); }
    };
    for _ in 0..1200 {
        if let Ok(contents) = fs::read_to_string(&handshake_file) {
            if let Ok(handshake) = serde_json::from_str::<Handshake>(&contents) {
                let _ = fs::remove_file(&handshake_file);
                if let Some(client) = validate_client(&handshake.url, handshake.token) {
                    return Ok((client, CoreProcess { child: Some(child), session_dir: Some(session_dir) }));
                }
            }
            break;
        }
        match child.try_wait() {
            Ok(Some(_)) | Err(_) => break,
            Ok(None) => {}
        }
        thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
    let _ = fs::remove_dir_all(session_dir);
    Err("O core não publicou a conexão em até 60 segundos ou encerrou antes de iniciar. Confira o erro Python no terminal.".into())
}

fn endpoint(client: &CoreClient, path: &str) -> Result<Url, String> {
    client.base_url.join(path).map_err(|_| "Configuração do core local inválida.".into())
}

#[tauri::command]
async fn local_ai_settings(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let path = match action.as_str() { "read" | "save" => "/v1/local-ai/settings", "test" => "/v1/local-ai/test", _ => return Err("Operação inválida.".into()) };
    let request = if action == "read" { client.client.get(endpoint(&client, path)?) } else { client.client.post(endpoint(&client, path)?).json(&parameters.ok_or("Configuração ausente.")?) };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?;
    let status = response.status();
    let value: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.")?;
    if !status.is_success() { return Err(value.get("error").and_then(|item| item.as_str()).unwrap_or("Configuração recusada.").into()); }
    Ok(value)
}

#[tauri::command]
async fn core_health(state: State<'_, AppState>) -> Result<CoreHealth, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or_else(|| state.startup_error.lock().map(|error| error.clone()).unwrap_or_default())?;
    let response = client
        .client
        .get(endpoint(&client, "/v1/health")?)
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.")?
        .error_for_status()
        .map_err(|_| "Core local recusou a solicitação.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

#[tauri::command]
async fn list_projects(state: State<'_, AppState>) -> Result<ProjectList, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.get(endpoint(&client, "/v1/projects")?).bearer_auth(&client.token).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Projetos locais indisponíveis.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

#[tauri::command]
async fn create_project(state: State<'_, AppState>, name: String) -> Result<Project, String> {
    if name.trim().is_empty() || name.len() > 80 { return Err("Nome de projeto inválido.".into()); }
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, "/v1/projects")?).bearer_auth(&client.token).json(&serde_json::json!({"name": name.trim()})).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Não foi possível criar o projeto.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

#[tauri::command]
async fn activate_project(state: State<'_, AppState>, project_id: String) -> Result<Project, String> {
    if project_id.is_empty() || project_id.len() > 100 { return Err("Projeto inválido.".into()); }
    if state.process.lock().map_err(|_| "Estado do core indisponível.")?.is_none() {
        return Err("A troca de projeto requer o core iniciado pelo aplicativo. Reinicie sem JARVIS_CORE_URL.".into());
    }
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, "/v1/projects/activate")?).bearer_auth(&client.token).json(&serde_json::json!({"project_id": project_id})).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Não foi possível selecionar o projeto.")?;
    let project: Project = response.json().await.map_err(|_| "Resposta inválida do core local.")?;
    let Ok((next_client, next_process)) = launch_core_from_environment() else {
        return Err("O projeto foi selecionado, mas o core não reiniciou. Feche e abra o aplicativo novamente.".into());
    };
    let mut process = state.process.lock().map_err(|_| "Estado do core indisponível.")?;
    let old_process = process.replace(next_process);
    *state.core.lock().map_err(|_| "Estado do core indisponível.")? = Some(next_client);
    state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    state.command_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    state.context_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    state.memory_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    drop(old_process);
    Ok(project)
}

#[tauri::command]
async fn submit_turn(state: State<'_, AppState>, text: String, context_id: Option<String>, project_id: Option<String>, time_zone: Option<String>, origin: Option<String>) -> Result<TurnCreated, String> {
    if origin.as_deref().is_some_and(|value| !matches!(value, "user" | "external")) { return Err("Origem do turno inválida.".into()); }
    if text.trim().is_empty() || text.len() > 10_000 || context_id.as_ref().is_some_and(|value| value.len() > 100) {
        return Err("Turno inválido.".into());
    }
    if project_id.as_ref().is_some_and(|value| value.len() > 100) || time_zone.as_ref().is_some_and(|value| value.len() > 100) { return Err("Projeto ou fuso inválido.".into()); }
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client
        .client
        .post(endpoint(&client, "/v1/turns")?)
        .bearer_auth(&client.token)
        .json(&TurnRequest { text: &text, context_id: context_id.as_deref(), project_id: project_id.as_deref(), time_zone: time_zone.as_deref(), origin: origin.as_deref() })
        .send()
        .await
        .map_err(|_| "Core local indisponível.")?
        .error_for_status()
        .map_err(|_| "Core local recusou a solicitação.")?;
    let wire: TurnCreatedWire = response.json().await.map_err(|_| "Resposta inválida do core local.")?;
    let command = if let Some(command) = wire.command {
        if project_id.as_deref() != Some(command.project_id.as_str()) || !(1..=300).contains(&command.expires_in) { return Err("Revisão de outro projeto ou expirada.".into()); }
        let mut approvals = state.command_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?;
        approvals.retain(|_, item| item.expires > Instant::now());
        approvals.insert(command.approval.approval_id.clone(), CommandApproval { token: command.approval.token, project_id: command.project_id.clone(), expires: Instant::now() + Duration::from_secs(command.expires_in) });
        Some(ConversationCommand { approval: NoteProposal { approval_id: command.approval.approval_id, proposal_id: command.approval.proposal.id, summary: command.approval.proposal.summary }, preview: command.preview, project_id: command.project_id, expires_in: command.expires_in })
    } else { None };
    Ok(TurnCreated { id: wire.id, status: wire.status, response: wire.response, command, routing: wire.routing, context_consumed: wire.context_consumed.unwrap_or(true), autonomy: wire.autonomy, agent: wire.agent })
}

#[tauri::command]
async fn conversation_commands(state: State<'_, AppState>, action: String, approval_id: String, project_id: String) -> Result<serde_json::Value, String> {
    if !matches!(action.as_str(), "confirm" | "discard") || approval_id.is_empty() || approval_id.len() > 100 || !approval_id.chars().all(|ch| ch.is_ascii_alphanumeric() || ch == '_' || ch == '-') { return Err("Ação de conversa inválida.".into()); }
    let token = {
        let mut approvals = state.command_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?;
        approvals.retain(|_, item| item.expires > Instant::now());
        let item = approvals.get(&approval_id).filter(|item| item.project_id == project_id).ok_or("Proposta expirada ou de outro projeto. Revise novamente.")?;
        let token = item.token.clone();
        if action == "confirm" { approvals.remove(&approval_id); }
        token
    };
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let path = format!("/v1/conversation-commands/{approval_id}/{action}");
    let response = client.client.post(endpoint(&client, &path)?).bearer_auth(&client.token).json(&serde_json::json!({"token": token, "project_id": project_id})).send().await.map_err(|_| "Resultado indisponível; confira os dados/auditoria antes de repetir.")?;
    let success = response.status().is_success();
    let value: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida; confira os dados antes de repetir.")?;
    if !success { return Err("Proposta indisponível ou resultado incerto. Confira os dados e auditoria; não repita automaticamente.".into()); }
    state.command_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.remove(&approval_id);
    Ok(value)
}

#[tauri::command]
async fn conversation_history(state: State<'_, AppState>) -> Result<Vec<ConversationMessage>, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client
        .client
        .get(endpoint(&client, "/v1/conversation?limit=100")?)
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.")?
        .error_for_status()
        .map_err(|_| "Core local recusou a solicitação.")?;
    Ok(response.json::<ConversationHistory>().await.map_err(|_| "Resposta inválida do core local.")?.messages)
}

#[tauri::command]
async fn propose_note(state: State<'_, AppState>, content: String) -> Result<NoteProposal, String> {
    if content.trim().is_empty() || content.len() > 10_000 {
        return Err("Nota inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, "/v1/note-proposals")?)
        .bearer_auth(&client.token).json(&NoteRequest { content: &content }).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Core local recusou a nota.")?;
    let wire = response.json::<NoteApprovalWire>().await.map_err(|_| "Resposta inválida do core local.")?;
    state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?
        .insert(wire.approval_id.clone(), NoteApproval { token: wire.token });
    Ok(NoteProposal { approval_id: wire.approval_id, proposal_id: wire.proposal.id, summary: wire.proposal.summary })
}

#[tauri::command]
async fn confirm_note(state: State<'_, AppState>, approval_id: String) -> Result<NoteReceipt, String> {
    let token = state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?
        .remove(&approval_id).ok_or("Aprovação ausente ou expirada.")?.token;
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, &format!("/v1/note-proposals/{approval_id}/confirm"))?)
        .bearer_auth(&client.token).json(&serde_json::json!({ "token": token })).send().await
        .map_err(|_| "Core local indisponível.")?;
    if response.status() == reqwest::StatusCode::CONFLICT {
        // docs/AUTONOMY.md: Parar or a group switched off before a released panel run; nothing ran.
        let body: serde_json::Value = response.json().await.unwrap_or_default();
        if body.get("error").and_then(|value| value.as_str()) == Some("autonomy_changed") {
            return Err(AUTONOMY_CHANGED.into());
        }
        return Err("Aprovação recusada pelo core.".into());
    }
    let response = response.error_for_status().map_err(|_| "Aprovação recusada pelo core.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

const AUTONOMY_CHANGED: &str = "A autonomia mudou antes de executar; nada foi feito. Prepare de novo e confirme.";

#[tauri::command]
async fn list_notes(state: State<'_, AppState>) -> Result<Vec<NoteListItem>, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.get(endpoint(&client, "/v1/notes")?).bearer_auth(&client.token).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Notas locais indisponíveis.")?;
    Ok(response.json::<NoteList>().await.map_err(|_| "Resposta inválida do core local.")?.notes)
}

#[tauri::command]
async fn read_note(state: State<'_, AppState>, note_id: String) -> Result<NoteContent, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.get(endpoint(&client, &format!("/v1/notes/{note_id}"))?).bearer_auth(&client.token).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Nota não encontrada.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

#[tauri::command]
async fn propose_note_deletion(state: State<'_, AppState>, note_id: String) -> Result<NoteProposal, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, "/v1/note-deletions")?).bearer_auth(&client.token)
        .json(&serde_json::json!({ "note_id": note_id })).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Não foi possível preparar a exclusão.")?;
    let wire = response.json::<NoteApprovalWire>().await.map_err(|_| "Resposta inválida do core local.")?;
    state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?
        .insert(wire.approval_id.clone(), NoteApproval { token: wire.token });
    Ok(NoteProposal { approval_id: wire.approval_id, proposal_id: wire.proposal.id, summary: wire.proposal.summary })
}

#[tauri::command]
async fn confirm_note_deletion(state: State<'_, AppState>, approval_id: String) -> Result<NoteReceipt, String> {
    let token = state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?
        .remove(&approval_id).ok_or("Aprovação ausente ou expirada.")?.token;
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, &format!("/v1/note-deletions/{approval_id}/confirm"))?)
        .bearer_auth(&client.token).json(&serde_json::json!({ "token": token })).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Aprovação recusada pelo core.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

async fn task_proposal(state: State<'_, AppState>, path: &str, body: serde_json::Value) -> Result<NoteProposal, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, path)?).bearer_auth(&client.token).json(&body).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "O core recusou a tarefa.")?;
    let wire = response.json::<NoteApprovalWire>().await.map_err(|_| "Resposta inválida do core local.")?;
    state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?
        .insert(wire.approval_id.clone(), NoteApproval { token: wire.token });
    Ok(NoteProposal { approval_id: wire.approval_id, proposal_id: wire.proposal.id, summary: wire.proposal.summary })
}

/// Like `task_proposal`, plus what the autonomy policy decided (docs/AUTONOMY.md). The token stays here.
async fn task_proposal_with_autonomy(state: State<'_, AppState>, path: &str, body: serde_json::Value) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, path)?).bearer_auth(&client.token).json(&body).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "O core recusou a tarefa.")?;
    let mut payload = response.json::<serde_json::Value>().await.map_err(|_| "Resposta inválida do core local.")?;
    let autonomy = payload.get_mut("autonomy").map(serde_json::Value::take).filter(|value| value.is_object());
    let wire: NoteApprovalWire = serde_json::from_value(payload).map_err(|_| "Resposta inválida do core local.")?;
    state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?
        .insert(wire.approval_id.clone(), NoteApproval { token: wire.token });
    Ok(serde_json::json!({"approval_id": wire.approval_id, "proposal_id": wire.proposal.id, "summary": wire.proposal.summary, "autonomy": autonomy}))
}

#[tauri::command]
async fn list_tasks(state: State<'_, AppState>) -> Result<Vec<TaskItem>, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.get(endpoint(&client, "/v1/tasks")?).bearer_auth(&client.token).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Tarefas locais indisponíveis.")?;
    Ok(response.json::<TaskList>().await.map_err(|_| "Resposta inválida do core local.")?.tasks)
}

#[tauri::command]
async fn productivity_summary(state: State<'_, AppState>) -> Result<Productivity, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.get(endpoint(&client, "/v1/productivity")?).bearer_auth(&client.token).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Painel indisponível.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}
#[tauri::command]
async fn audit_log(state: State<'_, AppState>) -> Result<Vec<AuditEntry>, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.get(endpoint(&client,"/v1/audit")?).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Auditoria indisponível.")?;
 Ok(response.json::<AuditLog>().await.map_err(|_| "Resposta inválida do core local.")?.entries)
}
#[tauri::command]
async fn search_local(state: State<'_, AppState>, query: String, status: String) -> Result<SearchResult, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let mut url=endpoint(&client,"/v1/search")?; url.query_pairs_mut().append_pair("q",&query).append_pair("status",&status);
 let response=client.client.get(url).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Busca indisponível.")?;
 response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}
#[tauri::command]
async fn search_memory(state: State<'_, AppState>, query: String) -> Result<Vec<MemoryEntry>, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let mut url=endpoint(&client,"/v1/memory/search")?; url.query_pairs_mut().append_pair("q",&query);
 let response=client.client.get(url).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Memória local indisponível.")?;
 Ok(response.json::<MemorySearchResult>().await.map_err(|_| "Resposta inválida do core local.")?.entries)
}
#[tauri::command]
async fn propose_memory_context(state: State<'_, AppState>, entry_ids: Vec<String>) -> Result<ContextProposal, String> {
 if !(1..=8).contains(&entry_ids.len()) || entry_ids.iter().any(|entry| entry.is_empty() || entry.len() > 100) { return Err("Seleção de contexto inválida.".into()); }
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.post(endpoint(&client,"/v1/context-proposals")?).bearer_auth(&client.token).json(&serde_json::json!({"entry_ids":entry_ids})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Contexto não está disponível para IA local.")?;
 let wire=response.json::<ContextProposalWire>().await.map_err(|_| "Resposta inválida do core local.")?;
 state.context_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.insert(wire.approval_id.clone(), ContextApproval { token: wire.token });
 Ok(ContextProposal { approval_id: wire.approval_id, entries: wire.entries })
}
#[tauri::command]
async fn confirm_memory_context(state: State<'_, AppState>, approval_id: String) -> Result<ContextConfirmation, String> {
 let token=state.context_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.remove(&approval_id).ok_or("Aprovação ausente ou expirada.")?.token;
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.post(endpoint(&client,&format!("/v1/context-proposals/{approval_id}/confirm"))?).bearer_auth(&client.token).json(&serde_json::json!({"token":token})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Confirmação de contexto recusada.")?;
 response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}
#[tauri::command]
async fn discard_memory_context(state: State<'_, AppState>, context_id: String) -> Result<(), String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 client.client.post(endpoint(&client,&format!("/v1/contexts/{context_id}/discard"))?).bearer_auth(&client.token).json(&serde_json::json!({})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Contexto não pôde ser descartado.")?;
 Ok(())
}
#[tauri::command]
async fn memory_graph(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.get(endpoint(&client,"/v1/memory/graph")?).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Memória local indisponível.")?;
 response.json::<serde_json::Value>().await.map_err(|_| "Resposta inválida do core local.".to_string())
}
#[tauri::command]
async fn list_memory(state: State<'_, AppState>) -> Result<Vec<MemoryEntry>, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.get(endpoint(&client,"/v1/memory/list")?).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Memória local indisponível.")?;
 Ok(response.json::<MemoryList>().await.map_err(|_| "Resposta inválida do core local.")?.entries)
}
#[tauri::command]
async fn get_memory_settings(state: State<'_, AppState>) -> Result<MemorySettings, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.get(endpoint(&client,"/v1/memory/settings")?).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Memória local indisponível.")?;
 response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}
#[tauri::command]
async fn set_memory_retention(state: State<'_, AppState>, conversation_retention: u32) -> Result<MemorySettings, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.post(endpoint(&client,"/v1/memory/settings")?).bearer_auth(&client.token).json(&serde_json::json!({"conversation_retention":conversation_retention})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Retenção inválida.")?;
 response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}
#[tauri::command]
async fn propose_memory_exclusion(state: State<'_, AppState>, entry_id: String) -> Result<MemoryExclusionProposal, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.post(endpoint(&client,"/v1/memory-exclusion-proposals")?).bearer_auth(&client.token).json(&serde_json::json!({"entry_id":entry_id})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Item de memória inválido.")?;
 let wire=response.json::<MemoryExclusionWire>().await.map_err(|_| "Resposta inválida do core local.")?;
 state.memory_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.insert(wire.approval_id.clone(), ContextApproval { token: wire.token }); Ok(MemoryExclusionProposal{approval_id:wire.approval_id,entry:wire.entry})
}
#[tauri::command]
async fn confirm_memory_exclusion(state: State<'_, AppState>, approval_id: String) -> Result<(), String> {
 let token=state.memory_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.remove(&approval_id).ok_or("Aprovação ausente ou expirada.")?.token;
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 client.client.post(endpoint(&client,&format!("/v1/memory-exclusion-proposals/{approval_id}/confirm"))?).bearer_auth(&client.token).json(&serde_json::json!({"token":token})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Exclusão recusada.")?; Ok(())
}
#[tauri::command]
async fn list_routines(state: State<'_, AppState>) -> Result<Vec<RoutineItem>, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.get(endpoint(&client,"/v1/routines")?).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Rotinas indisponíveis.")?;
 Ok(response.json::<RoutineList>().await.map_err(|_| "Resposta inválida do core local.")?.routines)
}
#[tauri::command]
async fn list_schedules(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
 let client=state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
 client.client.get(endpoint(&client,"/v1/schedules")?).bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "Agendamentos indisponíveis.")?.json().await.map_err(|_| "Resposta inválida.".into())
}
#[tauri::command]
async fn propose_schedule(state: State<'_, AppState>, routine_id: String, start_date: String, enabled: bool) -> Result<NoteProposal, String> {
 task_proposal(state,"/v1/routine-schedules",serde_json::json!({"routine_id":routine_id,"start_date":start_date,"enabled":enabled})).await
}
#[tauri::command]
async fn local_alerts(state: State<'_, AppState>) -> Result<Vec<AlertItem>, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.get(endpoint(&client,"/v1/alerts")?).bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Alertas indisponíveis.")?;
 Ok(response.json::<AlertList>().await.map_err(|_| "Resposta inválida do core local.")?.alerts)
}
async fn routine_proposal(state: State<'_, AppState>, path: &str, body: serde_json::Value) -> Result<NoteProposal,String> { task_proposal(state,path,body).await }
#[tauri::command]
async fn propose_routine(state: State<'_, AppState>, title: String, frequency: String) -> Result<NoteProposal,String> { routine_proposal(state,"/v1/routine-proposals",serde_json::json!({"title":title,"frequency":frequency})).await }
#[tauri::command]
async fn propose_routine_task(state: State<'_, AppState>, routine_id: String, due_date: Option<String>) -> Result<NoteProposal,String> { routine_proposal(state,"/v1/routine-task-proposals",serde_json::json!({"routine_id":routine_id,"due_date":due_date})).await }
async fn confirm_routine(state: State<'_, AppState>, approval_id:String,path:String)->Result<NoteReceipt,String>{confirm_task(state,approval_id,path).await}
#[tauri::command]
async fn confirm_routine_creation(state:State<'_,AppState>,approval_id:String)->Result<NoteReceipt,String>{let path=format!("/v1/routine-proposals/{approval_id}/confirm");confirm_routine(state,approval_id,path).await}
#[tauri::command]
async fn confirm_routine_task(state:State<'_,AppState>,approval_id:String)->Result<NoteReceipt,String>{let path=format!("/v1/routine-task-proposals/{approval_id}/confirm");confirm_routine(state,approval_id,path).await}
#[tauri::command]
async fn create_backup(state: State<'_, AppState>) -> Result<BackupCreated, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.post(endpoint(&client,"/v1/backups")?).bearer_auth(&client.token).json(&serde_json::json!({})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Backup recusado pelo core.")?;
 response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}
fn piper_configuration() -> Result<(PathBuf, PathBuf), String> {
    voice_settings::read()?.piper()
}

#[tauri::command]
fn voice_preferences(action: String, settings: Option<voice_settings::VoiceSettings>) -> Result<serde_json::Value, String> {
    match action.as_str() {
        "read" => serde_json::to_value(voice_settings::read()?).map_err(|_| "Preferências inválidas.".into()),
        "save" => {
            let settings = settings.ok_or("Configuração ausente.")?;
            voice_settings::save(&settings)?;
            serde_json::to_value(settings).map_err(|_| "Preferências inválidas.".into())
        },
        "validate" => {
            let settings = settings.ok_or("Configuração ausente.")?;
            settings.validate()?;
            let stt = settings.active_stt_status().unwrap_or_else(|err| err);
            Ok(serde_json::json!({
                "stt": stt,
                "whisper": settings.whisper().err().unwrap_or("Arquivos Whisper encontrados; teste a transcrição.".into()),
                "piper": settings.piper().err().unwrap_or("Arquivos Piper encontrados; teste a reprodução.".into()),
            }))
        },
        _ => Err("Operação de voz inválida.".into()),
    }
}
#[tauri::command]
fn voice_status() -> VoiceStatus { match voice_settings::read().and_then(|settings| { settings.vad()?; settings.active_stt_status() }) { Ok(detail) => VoiceStatus{ready:true,detail}, Err(detail) => VoiceStatus{ready:false,detail} } }
#[tauri::command]
async fn transcribe_voice(audio: Vec<u8>, job_id: String) -> Result<String, String> {
    let job = voice_transcription::reserve(job_id)?;
    tauri::async_runtime::spawn_blocking(move || voice_transcription::transcribe(audio, job))
        .await.map_err(|_| "Transcrição interrompida.".to_string())?
}
#[tauri::command]
fn cancel_voice_transcription(job_id: String) -> Result<(), String> { voice_transcription::cancel(&job_id) }
#[tauri::command]
async fn inspect_voice_speakers(audio: Vec<u8>, max_speakers: u8, job_id: String) -> Result<serde_json::Value, String> {
    let job = voice_transcription::reserve(job_id)?;
    tauri::async_runtime::spawn_blocking(move || voice_transcription::inspect_speakers(audio, max_speakers, job))
        .await.map_err(|_| "Análise de locutores interrompida.".to_string())?
}
#[tauri::command]
async fn transcribe_voice_labeled(audio: Vec<u8>, max_speakers: u8, centroids: Vec<Vec<f32>>, job_id: String) -> Result<serde_json::Value, String> {
    let job = voice_transcription::reserve(job_id)?;
    tauri::async_runtime::spawn_blocking(move || voice_transcription::transcribe_labeled(audio, max_speakers, centroids, job))
        .await.map_err(|_| "Transcrição com locutores interrompida.".to_string())?
}
#[tauri::command]
fn local_wake_model() -> Result<serde_json::Value, String> {
    const OPTIONAL: &str = "O modelo de wake word é opcional e não vem no repositório. Treine um (docs/WAKE_TRAINING.md) e informe o caminho do model.json manualmente.";
    let root = env::current_dir().ok().and_then(|path| repository_root(&path))
        .or_else(|| env::current_exe().ok().and_then(|path| repository_root(&path)))
        .ok_or(OPTIONAL.to_string())?;
    // Git-ignored folder: only a model the user trained or copied here is found. The hash is never pinned here.
    let model = root.join("models/jarvis-wake-v1/model.json");
    if !model.is_file() { return Err(format!("{OPTIONAL} Nada foi encontrado em models/jarvis-wake-v1/.")); }
    Ok(serde_json::json!({"model": model.to_string_lossy()}))
}
#[tauri::command]
async fn test_wake_engine(audio: Vec<u8>, model: String, sha256: String, job_id: String) -> Result<serde_json::Value, String> {
    let job = voice_transcription::reserve(job_id)?;
    tauri::async_runtime::spawn_blocking(move || voice_transcription::inspect_wake(audio, model, sha256, job))
        .await.map_err(|_| "Análise experimental interrompida.".to_string())?
}
#[tauri::command]
fn speech_status() -> SpeechStatus { match piper_configuration() { Ok(_) => SpeechStatus{ready:true,detail:"Worker Piper local pronto.".into()}, Err(detail) => SpeechStatus{ready:false,detail} } }
#[tauri::command]
fn piper_voices() -> Result<Vec<piper_voices::VoiceEntry>, String> { piper_voices::list() }
#[tauri::command]
fn select_piper_voice(voice: String) -> Result<(), String> { piper_voices::select(&voice) }
#[tauri::command]
fn speak_text(text: String, voice: Option<String>) -> Result<(), String> {
    if text.trim().is_empty() || text.len() > 10_000 { return Err("Texto para fala inválido.".into()); }
    // A voice id (never a path) previews an installed voice without changing the saved one.
    let (binary, model) = match voice {
        Some(id) => voice_settings::read()?.piper_with(&piper_voices::installed_path(&id)?)?,
        None => piper_configuration()?,
    }; let directory = create_session_dir().ok_or("Não foi possível criar diretório temporário de fala.")?; let wav = directory.join("speech.wav");
    let mut worker = Command::new(binary).arg("--model").arg(model).arg("--output_file").arg(&wav).stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().map_err(|_| "Não foi possível iniciar o worker Piper local.")?;
    worker.stdin.take().ok_or("Worker Piper sem entrada.")?.write_all(text.as_bytes()).map_err(|_| "Não foi possível enviar texto ao Piper.")?;
    if !worker.wait().map_err(|_| "Worker Piper interrompido.")?.success() || !wav.is_file() { let _=fs::remove_dir_all(directory); return Err("O worker Piper local falhou ao gerar áudio.".into()); }
    #[cfg(target_os = "windows")]
    { let safe = wav.display().to_string().replace('\'', "''"); let status = Command::new("powershell.exe").args(["-NoProfile", "-Command", &format!("(New-Object Media.SoundPlayer '{}').PlaySync()", safe)]).status().map_err(|_| "Não foi possível reproduzir áudio local.")?; if !status.success() { let _=fs::remove_dir_all(directory); return Err("A reprodução local falhou.".into()); } }
    let _ = fs::remove_dir_all(directory); Ok(())
}
async fn backup_request<T: for<'a> Deserialize<'a>>(state: State<'_, AppState>, path: &str, backup_path: String) -> Result<T, String> {
 let client=state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
 let response=client.client.post(endpoint(&client,path)?).bearer_auth(&client.token).json(&serde_json::json!({"path":backup_path})).send().await.map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Backup inválido ou recusado pelo core.")?;
 response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}
#[tauri::command]
async fn preview_backup(state: State<'_, AppState>, path: String) -> Result<BackupPreview, String> { backup_request(state,"/v1/backups/preview",path).await }
#[tauri::command]
async fn restore_backup(state: State<'_, AppState>, path: String) -> Result<BackupRestore, String> { backup_request(state,"/v1/backups/restore",path).await }

#[tauri::command]
async fn propose_task(state: State<'_, AppState>, title: String, due_date: Option<String>) -> Result<NoteProposal, String> {
    if title.trim().is_empty() || title.len() > 500 { return Err("Tarefa inválida.".into()); }
    task_proposal(state, "/v1/task-proposals", serde_json::json!({ "title": title.trim(), "due_date": due_date.filter(|value| !value.is_empty()) })).await
}

#[tauri::command]
async fn propose_task_progress(state: State<'_, AppState>, parameters: serde_json::Value) -> Result<NoteProposal, String> {
    task_proposal(state, "/v1/task-progress", parameters).await
}

#[tauri::command]
async fn project_notebook(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    client.client.get(endpoint(&client, "/v1/project-notebook")?).bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "Caderno indisponível.")?.json().await.map_err(|_| "Resposta inválida.".into())
}

#[tauri::command]
async fn browser_forms(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    // Phase 15.10: each step is a reviewed proposal; a typed password only crosses loopback to the core's RAM.
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/browser/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/browser")?),
        "preview" => client.client.post(endpoint(&client, "/v1/browser/preview")?).json(&parameters),
        "end" => client.client.post(endpoint(&client, "/v1/browser/end")?).json(&serde_json::json!({})),
        _ => return Err("Ação do navegador inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).filter(|value| !value.is_empty()).unwrap_or("Navegador indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn knowledge_graph(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    // Phase 15.9: reading suggests; each fact is a reviewed proposal confirmed through confirm_note.
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/knowledge-proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/knowledge")?),
        "candidates" => client.client.get(endpoint(&client, "/v1/knowledge/candidates")?),
        "remove" => client.client.post(endpoint(&client, "/v1/knowledge/remove")?).json(&parameters),
        _ => return Err("Ação de grafo inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).filter(|value| !value.is_empty()).unwrap_or("Grafo de conhecimento indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn list_meetings(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    client.client.get(endpoint(&client, "/v1/meetings")?).bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "Reuniões indisponíveis.")?.json().await.map_err(|_| "Resposta inválida.".into())
}

#[tauri::command]
async fn productivity_hub(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/productivity-proposals", parameters.ok_or("Parâmetros ausentes.")?).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    if action == "external" {
        // Phase 15.2: read only and offline in the core (last confirmed calendar query, Telegram already read).
        let zone = parameters.as_ref().and_then(|value| value.get("zone")).and_then(|value| value.as_str()).unwrap_or("UTC");
        if zone.is_empty() || zone.len() > 100 || !zone.chars().all(|c| c.is_ascii_alphanumeric() || "/_+-".contains(c)) { return Err("Fuso inválido.".into()); }
        let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
        let mut url = endpoint(&client, "/v1/productivity/external")?;
        url.query_pairs_mut().append_pair("zone", zone);
        return client.client.get(url).bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "Fontes externas indisponíveis.")?.json().await.map_err(|_| "Resposta inválida.".into());
    }
    if action != "read" { return Err("Ação inválida.".into()); }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    client.client.get(endpoint(&client, "/v1/productivity-hub")?).bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "Produtividade indisponível.")?.json().await.map_err(|_| "Resposta inválida.".into())
}

#[tauri::command]
async fn memory_maintenance(state: State<'_, AppState>, action: String) -> Result<serde_json::Value, String> {
    if action == "reindex" || action == "rollback" {
        let proposal = task_proposal(state, "/v1/memory/maintenance-proposals", serde_json::json!({"action": action})).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    if action != "read" { return Err("Ação inválida.".into()); }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    client.client.get(endpoint(&client, "/v1/memory/maintenance")?).bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "Índice indisponível.")?.json().await.map_err(|_| "Resposta inválida.".into())
}

#[tauri::command]
async fn workouts(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/workout-proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let response = if action == "read" {
        let offset = parameters.get("offset").and_then(|value| value.as_u64()).unwrap_or(0).min(1000);
        client.client.get(endpoint(&client, &format!("/v1/workouts?offset={offset}"))?).bearer_auth(&client.token).send().await
    } else if action == "preview" {
        client.client.post(endpoint(&client, "/v1/workout-preview")?).bearer_auth(&client.token).json(&parameters).send().await
    } else { return Err("Ação inválida.".into()); }.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Histórico ou importação inválidos.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn apple_health(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/apple-health/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let path = match action.as_str() {
        "status" => "/v1/apple-health/status", "history" => "/v1/apple-health/history",
        "detail" => "/v1/apple-health/detail", "preview" => "/v1/apple-health/preview",
        "cancel" => "/v1/apple-health/cancel", "query" => "/v1/apple-health/query",
        _ => return Err("Ação inválida.".into()),
    };
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let mut url = endpoint(&client, path)?;
    if action == "history" {
        let offset = parameters.get("offset").and_then(|value| value.as_u64()).unwrap_or(0);
        let filter = parameters.get("filter").and_then(|value| value.as_str()).unwrap_or("");
        let conflicts = parameters.get("conflicts").and_then(|value| value.as_bool()).unwrap_or(false);
        url.query_pairs_mut().append_pair("offset", &offset.to_string()).append_pair("filter", filter).append_pair("conflicts", if conflicts { "true" } else { "false" });
    } else if action == "detail" {
        let id = parameters.get("id").and_then(|value| value.as_str()).ok_or("Registro ausente.")?;
        url.query_pairs_mut().append_pair("id", id);
    }
    let request = if action == "preview" || action == "cancel" || action == "query" {
        client.client.post(url).json(&parameters)
    } else { client.client.get(url) };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Consulta Apple Saúde indisponível; confira o trabalho em andamento.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn local_mcp(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/mcp/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = if action == "read" { client.client.get(endpoint(&client, "/v1/mcp")?) }
        else if action == "cancel" { client.client.post(endpoint(&client, "/v1/mcp/cancel")?).json(&serde_json::json!({})) }
        else if action == "discard" { client.client.post(endpoint(&client, "/v1/mcp/discard")?).json(&serde_json::json!({})) }
        else if action == "validate" { client.client.post(endpoint(&client, "/v1/mcp/validate")?).json(&parameters) }
        else { return Err("Ação MCP inválida.".into()); };
    request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "MCP indisponível.")?.json().await.map_err(|_| "Resposta MCP inválida.".into())
}

#[tauri::command]
async fn execution_plans(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/plan-proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = if action == "read" { client.client.get(endpoint(&client, "/v1/plans")?) }
        else if action == "discard" { client.client.post(endpoint(&client, "/v1/plans/discard")?).json(&serde_json::json!({})) }
        else { return Err("Ação de plano inválida.".into()); };
    request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.")?.error_for_status().map_err(|_| "Plano indisponível ou inválido.")?.json().await.map_err(|_| "Resposta inválida.".into())
}

#[tauri::command]
async fn plan_assistant(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/plan-assistant/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/plan-assistant")?),
        "preview" => client.client.post(endpoint(&client, "/v1/plan-assistant/preview")?).json(&parameters),
        "suggest_tools" => client.client.post(endpoint(&client, "/v1/plan-assistant/suggest-tools")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/plan-assistant/discard")?).json(&serde_json::json!({})),
        _ => return Err("Ação inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Assistente de planos indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn propose_meeting(state: State<'_, AppState>, parameters: serde_json::Value) -> Result<NoteProposal, String> {
    task_proposal(state, "/v1/meeting-proposals", parameters).await
}

#[tauri::command]
async fn semantic_memory(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/semantic/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/semantic")?),
        "preview" => client.client.post(endpoint(&client, "/v1/semantic/preview")?).json(&parameters),
        "models" => client.client.post(endpoint(&client, "/v1/semantic/models")?).json(&serde_json::json!({})),
        "discard" => client.client.post(endpoint(&client, "/v1/semantic/discard")?).json(&serde_json::json!({})),
        _ => return Err("Ação inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Memória semântica indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn propose_project_notebook(state: State<'_, AppState>, parameters: serde_json::Value) -> Result<NoteProposal, String> {
    task_proposal(state, "/v1/project-notebook-proposals", parameters).await
}

#[tauri::command]
async fn local_agenda(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/agenda/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/agenda")?),
        "preview" => client.client.post(endpoint(&client, "/v1/agenda/preview")?).json(&parameters),
        "parse" => client.client.post(endpoint(&client, "/v1/agenda/parse")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/agenda/discard")?).json(&serde_json::json!({})),
        _ => return Err("Ação inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Agenda indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn local_vision(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    let project_id = parameters.get("project_id").and_then(|value| value.as_str()).filter(|value| !value.is_empty() && value.len() <= 100).ok_or("Projeto visual ausente ou inválido.")?;
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/vision/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/vision")?).query(&[("project_id", project_id)]),
        "preview" => client.client.post(endpoint(&client, "/v1/vision/preview")?).json(&parameters),
        "models" => client.client.post(endpoint(&client, "/v1/vision/models")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/vision/discard")?).json(&parameters),
        "window_capture" => client.client.post(endpoint(&client, "/v1/vision/window-capture")?).json(&serde_json::json!({})),
        _ => return Err("Ação inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Visão indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn propose_task_completion(state: State<'_, AppState>, task_id: String) -> Result<NoteProposal, String> {
    task_proposal(state, "/v1/task-completions", serde_json::json!({ "task_id": task_id })).await
}

#[tauri::command]
async fn web_research(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    let project_id = parameters.get("project_id").and_then(|value| value.as_str()).filter(|value| !value.is_empty() && value.len() <= 100).ok_or("Projeto de pesquisa ausente ou inválido.")?;
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/research/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/research")?).query(&[("project_id", project_id)]),
        "preview" => client.client.post(endpoint(&client, "/v1/research/preview")?).json(&parameters),
        "synthesis_preview" => client.client.post(endpoint(&client, "/v1/research/synthesis-preview")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/research/discard")?).json(&parameters),
        _ => return Err("Ação de pesquisa inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível; confira os dados antes de repetir.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Pesquisa indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn propose_task_deletion(state: State<'_, AppState>, task_id: String) -> Result<NoteProposal, String> { task_proposal(state, "/v1/task-deletions", serde_json::json!({"task_id": task_id})).await }

#[tauri::command]
async fn page_monitors(state: State<'_, AppState>, action: String, parameters: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    let project_id = parameters.get("project_id").and_then(|value| value.as_str()).filter(|value| !value.is_empty() && value.len() <= 100).ok_or("Projeto de monitoramento ausente ou inválido.")?;
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/page-monitors/proposals", parameters).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/page-monitors")?).query(&[("project_id", project_id)]),
        "preview" => client.client.post(endpoint(&client, "/v1/page-monitors/preview")?).json(&parameters),
        "reference" => client.client.post(endpoint(&client, "/v1/page-monitors/reference")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/page-monitors/discard")?).json(&parameters),
        _ => return Err("Ação de monitoramento inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core indisponível; confira o estado antes de repetir.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success { return Err(payload.get("message").and_then(|value| value.as_str()).unwrap_or("Monitoramento indisponível.").chars().take(400).collect()); }
    Ok(payload)
}

#[tauri::command]
async fn propose_task_update(state: State<'_, AppState>, task_id: String, title: String, due_date: Option<String>) -> Result<NoteProposal, String> {
    task_proposal(state, "/v1/task-updates", serde_json::json!({"task_id": task_id, "title": title, "due_date": due_date.filter(|v| !v.is_empty())})).await
}

async fn confirm_task(state: State<'_, AppState>, approval_id: String, path: String) -> Result<NoteReceipt, String> {
    let token = state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.remove(&approval_id)
        .ok_or("Aprovação ausente ou expirada.")?.token;
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client.client.post(endpoint(&client, &path)?).bearer_auth(&client.token).json(&serde_json::json!({ "token": token })).send().await
        .map_err(|_| "Core local indisponível.")?.error_for_status().map_err(|_| "Aprovação recusada pelo core.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

#[tauri::command]
async fn confirm_task_creation(state: State<'_, AppState>, approval_id: String) -> Result<NoteReceipt, String> {
    confirm_task(state, approval_id.clone(), format!("/v1/task-proposals/{approval_id}/confirm")).await
}

#[tauri::command]
async fn confirm_task_completion(state: State<'_, AppState>, approval_id: String) -> Result<NoteReceipt, String> {
    confirm_task(state, approval_id.clone(), format!("/v1/task-completions/{approval_id}/confirm")).await
}

#[tauri::command]
async fn confirm_task_deletion(state: State<'_, AppState>, approval_id: String) -> Result<NoteReceipt, String> { confirm_task(state, approval_id.clone(), format!("/v1/task-deletions/{approval_id}/confirm")).await }

#[tauri::command]
async fn confirm_task_update(state: State<'_, AppState>, approval_id: String) -> Result<NoteReceipt, String> { confirm_task(state, approval_id.clone(), format!("/v1/task-updates/{approval_id}/confirm")).await }

/// Opens a profile now (Phase 13b): checks its password when it has one, stops the running core,
/// clears every pending approval of the previous person and starts the core on the new folder.
/// Also unlocks the profile chosen at opening when it waits for its password.
#[tauri::command]
async fn switch_profile(app: tauri::AppHandle, state: State<'_, AppState>, id: String, password: Option<String>) -> Result<serde_json::Value, String> {
    use tauri::Manager;
    if env::var_os("JARVIS_CORE_URL").is_some() {
        return Err("Com um core externo, a troca de perfil não muda os dados dele.".into());
    }
    if id.is_empty() || id.len() > 40 || password.as_ref().is_some_and(|value| value.chars().count() > 256) {
        return Err("Parâmetro de perfil inválido.".into());
    }
    let (entry, root) = profiles::openable(&id)?;
    let running = state.core.lock().map_err(|_| "Estado do core indisponível.")?.is_some();
    if running && profiles::active_id()? == id {
        return Err("Esse perfil já está em uso.".into());
    }
    let checked = id.clone();
    let secret = password.clone();
    tauri::async_runtime::spawn_blocking(move || profiles::verify_password(&checked, secret.as_deref()))
        .await
        .map_err(|_| "Troca interrompida.".to_string())??;
    // The previous person's core and approvals end before anything of the next one starts.
    let old = state.process.lock().map_err(|_| "Estado do core indisponível.")?.take();
    *state.core.lock().map_err(|_| "Estado do core indisponível.")? = None;
    state.note_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    state.command_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    state.context_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    state.memory_approvals.lock().map_err(|_| "Estado de aprovação indisponível.")?.clear();
    drop(old);
    profiles::set_session_open(false);
    // Phase 16.6: the files of the profile that closed are encrypted again before the next opens.
    let keep = id.clone();
    let closed = tauri::async_runtime::spawn_blocking(move || profiles::close_files(Some(&keep))).await.map_err(|_| "Troca interrompida.".to_string())?;
    profiles::set_active(&id, root)?;
    for (label, window) in app.webview_windows() {
        if label.starts_with("panel-") { let _ = window.close(); }
    }
    let opening = id.clone();
    let opened = tauri::async_runtime::spawn_blocking(move || profiles::open_files(&opening, password.as_deref())).await.map_err(|_| "Troca interrompida.".to_string())?;
    let opened = match opened {
        Ok(note) => note,
        Err(error) => {
            let message = format!("Os arquivos do perfil “{}” não foram abertos: {error}", entry.name);
            *state.startup_error.lock().map_err(|_| "Estado do core indisponível.")? = message.clone();
            return Err(message);
        }
    };
    let notes: String = [closed, opened].into_iter().flatten().map(|note| format!(" {note}")).collect();
    let launched = tauri::async_runtime::spawn_blocking(launch_core_from_environment).await.map_err(|_| "Troca interrompida.".to_string())?;
    match launched {
        Ok((client, process)) => {
            *state.core.lock().map_err(|_| "Estado do core indisponível.")? = Some(client);
            *state.process.lock().map_err(|_| "Estado do core indisponível.")? = Some(process);
            *state.startup_error.lock().map_err(|_| "Estado do core indisponível.")? = String::new();
            profiles::set_session_open(true);
            profiles::answer_now(&format!("Agora você está em “{}”. Pedidos e aprovações do perfil anterior foram descartados.{notes}", entry.name))
        }
        Err(error) => {
            *state.startup_error.lock().map_err(|_| "Estado do core indisponível.")? = error.clone();
            Err(format!("O perfil “{}” foi aberto, mas o core não iniciou: {error}", entry.name))
        }
    }
}

fn main() {
    // A profile with a password keeps the core stopped until it is unlocked in Sistema → Perfis.
    let locked = profiles::startup_lock();
    let automatic = match &locked {
        Ok(Some(name)) => Err(format!("O perfil “{name}” tem senha. Abra Sistema → Perfis e desbloqueie para iniciar.")),
        Ok(None) => launch_core_from_environment(),
        Err(error) => Err(error.clone()),
    };
    profiles::set_session_open(automatic.is_ok());
    let startup_error = automatic.as_ref().err().cloned().unwrap_or_default();
    let launched = automatic.ok().map(|(client, process)| (client, Some(process)))
        .or_else(|| core_client_from_environment().map(|client| (client, None)));
    let (core, process) = launched.map_or((None, None), |(client, process)| (Some(client), process));
    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .plugin(global_ptt::plugin())
        .manage(AppState { startup_error: Mutex::new(startup_error), core: Mutex::new(core), note_approvals: Mutex::new(HashMap::new()), command_approvals: Mutex::new(HashMap::new()), context_approvals: Mutex::new(HashMap::new()), memory_approvals: Mutex::new(HashMap::new()), process: Mutex::new(process) })
.invoke_handler(tauri::generate_handler![autonomy::autonomy, always_on::always_on, telegram_channel::telegram_channel, connector_live::connector_live, agent_mode::agent_mode, gmail_draft::gmail_draft, pdf_reader::pdf_reader, response_feedback::response_feedback, response_feedback::session_summary, documents::documents, user_profile::user_profile, connectors::connectors, memory_graph, knowledge_graph, browser_forms, ai_providers::ai_providers, agents::agents, proactive::proactive, learning::learning, external_calendars::external_calendars, telegram::telegram, developer::developer, plugins::plugins, geo::geo, insights::usage_insights, insights::self_report, history::execution_history, history::undo_entries, history::observability, windows::list_monitors, windows::open_panel_window, windows::open_orb_window, windows::close_orb_window, app_update::app_update, app_update::model_catalog, legacy_import::legacy_import, identity::identity, face_identity::face_identity, owner_voice::owner_voice, gguf::gguf, llama_server::llama_server, screen_time::screen_time, global_ptt::global_ptt, profiles::profiles, switch_profile, page_monitors, web_research, conversation_commands, local_vision, local_agenda, semantic_memory, plan_assistant, execution_plans, local_mcp, apple_health, workouts, memory_maintenance, productivity_hub, list_meetings, propose_meeting, download_voice_asset, voice_preferences, local_ai_settings, project_notebook, propose_project_notebook, propose_task_progress, list_schedules, propose_schedule, core_health, list_projects, create_project, activate_project, submit_turn, conversation_history, propose_note, confirm_note, list_notes, read_note, propose_note_deletion, confirm_note_deletion, list_tasks, productivity_summary, audit_log, search_local, search_memory, propose_memory_context, confirm_memory_context, discard_memory_context, list_memory, get_memory_settings, set_memory_retention, propose_memory_exclusion, confirm_memory_exclusion, list_routines, local_alerts, propose_routine, propose_routine_task, confirm_routine_creation, confirm_routine_task, create_backup, preview_backup, restore_backup, voice_status, transcribe_voice, cancel_voice_transcription, inspect_voice_speakers, transcribe_voice_labeled, local_wake_model, test_wake_engine, speech_status, speak_text, piper_voices, select_piper_voice, propose_task, propose_task_completion, propose_task_deletion, propose_task_update, confirm_task_creation, confirm_task_completion, confirm_task_deletion, confirm_task_update])
        .build(tauri::generate_context!())
        .expect("erro ao iniciar a janela Jarvis")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                use tauri::Manager;
                // The core stops first, then the files of an encrypted profile are sealed.
                if let Some(state) = app.try_state::<AppState>() {
                    if let Ok(mut process) = state.process.lock() { process.take(); }
                }
                if let Some(problem) = profiles::close_files(None) { eprintln!("{problem}"); }
            }
        });
}
