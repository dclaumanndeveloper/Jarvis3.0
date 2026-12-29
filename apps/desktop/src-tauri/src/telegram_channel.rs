use crate::{endpoint, AppState};
use tauri::State;

#[tauri::command]
pub async fn telegram_channel(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let body = parameters.unwrap_or(serde_json::json!({}));
    let request = match action.as_str() {
        "status" => client.client.get(endpoint(&client, "/v1/channels/telegram")?),
        "pair" => client.client.post(endpoint(&client, "/v1/channels/telegram/pair")?).json(&serde_json::json!({"action": "start"})),
        "unpair" => client.client.post(endpoint(&client, "/v1/channels/telegram/pair")?).json(&serde_json::json!({"action": "unpair"})),
        "polling" => client.client.post(endpoint(&client, "/v1/channels/telegram/pair")?).json(&serde_json::json!({"action": "polling", "enabled": body.get("enabled").and_then(|v| v.as_bool()).unwrap_or(false)})),
        "zone" => client.client.post(endpoint(&client, "/v1/channels/telegram/pair")?).json(&serde_json::json!({"action": "zone", "time_zone": body.get("time_zone").and_then(|v| v.as_str()).unwrap_or("")})),
        "dismiss" => client.client.post(endpoint(&client, "/v1/channels/telegram/pair")?).json(&serde_json::json!({"action": "dismiss", "proposal_id": body.get("proposal_id").and_then(|v| v.as_str()).unwrap_or("")})),
        "confirm" => client.client.post(endpoint(&client, "/v1/channels/telegram/pair")?).json(&serde_json::json!({"action": "confirm", "approval_id": body.get("approval_id").and_then(|v| v.as_str()).unwrap_or("")})),
        _ => return Err("Ação do canal Telegram inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await.map_err(|_| "Core local indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(payload.get("message").and_then(|v| v.as_str()).unwrap_or("Canal Telegram indisponível.").chars().take(300).collect());
    }
    Ok(payload)
}
