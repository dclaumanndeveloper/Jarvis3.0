use reqwest::{Client, Url};
use serde::{Deserialize, Serialize};
use std::env;
use tauri::State;
use tokio::sync::Mutex;

struct CoreClient {
    base_url: Url,
    token: String,
    client: Client,
}

struct AppState(Mutex<Option<CoreClient>>);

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
}

#[derive(Serialize)]
struct TurnRequest<'a> {
    text: &'a str,
}

fn core_client_from_environment() -> Option<CoreClient> {
    let raw_url = env::var("JARVIS_CORE_URL").ok()?;
    let token = env::var("JARVIS_CORE_TOKEN").ok()?;
    let base_url = Url::parse(&raw_url).ok()?;
    let hostname = base_url.host_str()?;
    if base_url.scheme() != "http" || !matches!(hostname, "127.0.0.1" | "localhost" | "::1") || token.is_empty() {
        return None;
    }
    let client = Client::builder().redirect(reqwest::redirect::Policy::none()).build().ok()?;
    Some(CoreClient { base_url, token, client })
}

fn endpoint(client: &CoreClient, path: &str) -> Result<Url, String> {
    client.base_url.join(path).map_err(|_| "Configuração do core local inválida.".into())
}

#[tauri::command]
async fn core_health(state: State<'_, AppState>) -> Result<CoreHealth, String> {
    let state = state.0.lock().await;
    let client = state.as_ref().ok_or("Core local não está configurado.")?;
    let response = client
        .client
        .get(endpoint(client, "/v1/health")?)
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
    let state = state.0.lock().await;
    let client = state.as_ref().ok_or("Core local não está configurado.")?;
    let response = client
        .client
        .post(endpoint(client, "/v1/turns")?)
        .bearer_auth(&client.token)
        .json(&TurnRequest { text: &text })
        .send()
        .await
        .map_err(|_| "Core local indisponível.")?
        .error_for_status()
        .map_err(|_| "Core local recusou a solicitação.")?;
    response.json().await.map_err(|_| "Resposta inválida do core local.".into())
}

fn main() {
    tauri::Builder::default()
        .manage(AppState(Mutex::new(core_client_from_environment())))
        .invoke_handler(tauri::generate_handler![core_health, submit_turn])
        .run(tauri::generate_context!())
        .expect("erro ao iniciar a janela Jarvis");
}
