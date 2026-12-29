use crate::{endpoint, AppState};
use tauri::State;

/// Controles do core em segundo plano. A interface não vê URL nem token.
#[tauri::command]
pub async fn always_on(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let body = parameters.unwrap_or(serde_json::json!({}));
    let request = match action.as_str() {
        "status" => client.client.get(endpoint(&client, "/v1/service/always-on")?),
        "preview" => client.client.post(endpoint(&client, "/v1/service/always-on/preview")?).json(&body),
        "confirm" => client.client.post(endpoint(&client, "/v1/service/always-on/confirm")?).json(&body),
        "stop" => client.client.post(endpoint(&client, "/v1/service/always-on/stop")?).json(&body),
        "scheduler" => client.client.get(endpoint(&client, "/v1/scheduler")?),
        "schedule_briefing" => client.client.post(endpoint(&client, "/v1/scheduler/tasks")?).json(&body),
        "consent" => {
            let project = body.get("project_id").and_then(|v| v.as_str()).unwrap_or("");
            client.client.get(endpoint(&client, "/v1/nvidia-consent")?).query(&[("project_id", project)])
        }
        "consent_preview" => client.client.post(endpoint(&client, "/v1/nvidia-consent/preview")?).json(&body),
        "consent_confirm" => client.client.post(endpoint(&client, "/v1/nvidia-consent/confirm")?).json(&body),
        "standing_chat" => client.client.post(endpoint(&client, "/v1/ai-providers/standing-chat")?).json(&body),
        _ => return Err("Ação de segundo plano inválida.".into()),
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
        return Err(payload
            .get("message")
            .and_then(|v| v.as_str())
            .unwrap_or("Operação recusada.")
            .chars()
            .take(300)
            .collect());
    }
    Ok(payload)
}
