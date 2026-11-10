use crate::{endpoint, task_proposal, AppState};
use reqwest::Url;
use std::process::{Command, Stdio};
use tauri::State;

#[tauri::command]
pub async fn external_calendars(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    let project_id = parameters.get("project_id").and_then(|v| v.as_str())
        .filter(|v| !v.is_empty() && v.len() <= 100).ok_or("Projeto de calendário ausente.")?;
    if action == "propose" {
        return serde_json::to_value(task_proposal(state, "/v1/calendars/proposals", parameters).await?)
            .map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/calendars")?).query(&[("project_id", project_id)]),
        "preview" => client.client.post(endpoint(&client, "/v1/calendars/preview")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/calendars/discard")?).json(&parameters),
        "open" => client.client.post(endpoint(&client, "/v1/calendars/auth-url")?).json(&parameters),
        _ => return Err("Ação de calendário inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await
        .map_err(|_| "Resposta ausente; confira histórico/provedor antes de repetir.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(payload.get("message").and_then(|v| v.as_str())
            .unwrap_or("Calendário indisponível. Revise conexão e operação.").chars().take(400).collect());
    }
    if action == "open" {
        let url = Url::parse(payload.get("url").and_then(|v| v.as_str()).ok_or("Login ausente.")?)
            .map_err(|_| "Login inválido.")?;
        let provider = parameters.get("provider").and_then(|v| v.as_str()).unwrap_or("");
        let allowed = match provider {
            "google" => url.host_str() == Some("accounts.google.com") && url.path() == "/o/oauth2/v2/auth",
            "outlook" => url.host_str() == Some("login.microsoftonline.com") && url.path() == "/common/oauth2/v2.0/authorize",
            _ => false,
        };
        if !allowed || url.scheme() != "https" || !url.username().is_empty()
            || url.password().is_some() || url.port().is_some() || url.fragment().is_some() {
            return Err("Destino OAuth não permitido.".into());
        }
        let target = url.to_string();
        tauri::async_runtime::spawn_blocking(move || {
            #[cfg(target_os = "windows")]
            let mut command = Command::new("explorer.exe");
            #[cfg(target_os = "macos")]
            let mut command = Command::new("open");
            #[cfg(not(any(target_os = "windows", target_os = "macos")))]
            let mut command = Command::new("xdg-open");
            command.arg(target).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
                .spawn().map(|_| ()).map_err(|_| "Não foi possível abrir o navegador do sistema.")
        }).await.map_err(|_| "Abertura interrompida.")??;
        return Ok(serde_json::json!({"message":"Login aberto no navegador do sistema. Retorne ao Jarvis após autorizar."}));
    }
    Ok(payload)
}
