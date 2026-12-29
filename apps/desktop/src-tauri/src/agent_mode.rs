use crate::{endpoint, AppState};
use tauri::State;

#[tauri::command]
pub async fn agent_mode(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let body = parameters.unwrap_or(serde_json::json!({}));
    let request = match action.as_str() {
        "status" => client.client.get(endpoint(&client, "/v1/agent-mode")?),
        "settings" => client.client.post(endpoint(&client, "/v1/agent-mode/settings")?).json(&body),
        "pilot_status" => client.client.get(endpoint(&client, "/v1/pilot")?),
        "pilot" => client.client.post(endpoint(&client, "/v1/pilot/action")?).json(&body),
        "pending" => client.client.post(endpoint(&client, "/v1/agent-mode/pending")?).json(&body),
        _ => return Err("Ação do modo agente inválida.".into()),
    };
    let response = request
        .timeout(std::time::Duration::from_secs(70))
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(payload.get("message").and_then(|v| v.as_str()).unwrap_or("Modo agente recusado.").chars().take(300).collect());
    }
    Ok(payload)
}
