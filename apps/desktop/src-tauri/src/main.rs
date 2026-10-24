use reqwest::{Client, Url};
use serde::{Deserialize, Serialize};
use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::State;

#[derive(Clone)]
struct CoreClient {
    base_url: Url,
    token: String,
    client: Client,
}

struct CoreProcess {
    child: Child,
    session_dir: PathBuf,
}

impl Drop for CoreProcess {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = fs::remove_dir_all(&self.session_dir);
    }
}

struct AppState {
    core: Mutex<Option<CoreClient>>,
    _process: Option<CoreProcess>,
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

#[derive(Serialize, Deserialize)]
struct TurnCreated {
    id: String,
    status: String,
    response: ConversationMessage,
}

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
}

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
        if fs::create_dir(&directory).is_ok() {
            return Some(directory);
        }
    }
    None
}

fn launch_core_from_environment() -> Option<(CoreClient, CoreProcess)> {
    let python = env::var("JARVIS_CORE_PYTHON").ok()?;
    let session_dir = create_session_dir()?;
    let handshake_file = session_dir.join("handshake.json");
    let mut command = Command::new(python);
    command
        .args(["-m", "jarvis_core.server", "--handshake-file"])
        .arg(&handshake_file)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    if let Ok(source) = env::var("JARVIS_CORE_SOURCE") {
        command.env("PYTHONPATH", source);
    }
    let mut child = command.spawn().ok()?;
    for _ in 0..100 {
        if let Ok(contents) = fs::read_to_string(&handshake_file) {
            if let Ok(handshake) = serde_json::from_str::<Handshake>(&contents) {
                let _ = fs::remove_file(&handshake_file);
                if let Some(client) = validate_client(&handshake.url, handshake.token) {
                    return Some((client, CoreProcess { child, session_dir }));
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
    None
}

fn endpoint(client: &CoreClient, path: &str) -> Result<Url, String> {
    client.base_url.join(path).map_err(|_| "Configuração do core local inválida.".into())
}

#[tauri::command]
async fn core_health(state: State<'_, AppState>) -> Result<CoreHealth, String> {
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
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
async fn submit_turn(state: State<'_, AppState>, text: String) -> Result<TurnCreated, String> {
    if text.trim().is_empty() || text.len() > 10_000 {
        return Err("Turno inválido.".into());
    }
    let client = state.core.lock().map_err(|_| "Estado do core indisponível.")?.clone().ok_or("Core local não está configurado.")?;
    let response = client
        .client
        .post(endpoint(&client, "/v1/turns")?)
        .bearer_auth(&client.token)
        .json(&TurnRequest { text: &text })
        .send()
        .await
        .map_err(|_| "Core local indisponível.")?
        .error_for_status()
        .map_err(|_| "Core local recusou a solicitação.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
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

fn main() {
    let launched = core_client_from_environment().map(|client| (client, None)).or_else(|| {
        launch_core_from_environment().map(|(client, process)| (client, Some(process)))
    });
    let (core, process) = launched.map_or((None, None), |(client, process)| (Some(client), process));
    tauri::Builder::default()
        .manage(AppState { core: Mutex::new(core), _process: process })
        .invoke_handler(tauri::generate_handler![core_health, submit_turn, conversation_history])
        .run(tauri::generate_context!())
        .expect("erro ao iniciar a janela Jarvis");
}
