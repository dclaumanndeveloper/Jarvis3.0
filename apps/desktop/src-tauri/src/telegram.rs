use crate::{endpoint, task_proposal, AppState};
use tauri::State;

#[tauri::command]
pub async fn telegram(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    let project_id = parameters.get("project_id").and_then(|v| v.as_str())
        .filter(|v| !v.is_empty() && v.len() <= 100).ok_or("Projeto de Telegram ausente.")?;
    if action == "propose" {
        return serde_json::to_value(task_proposal(state, "/v1/telegram/proposals", parameters).await?)
            .map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/telegram")?).query(&[("project_id", project_id)]),
        "preview" => client.client.post(endpoint(&client, "/v1/telegram/preview")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/telegram/discard")?).json(&parameters),
        "check" => client.client.post(endpoint(&client, "/v1/telegram/check")?).json(&parameters),
        "auto_stop" => client.client.post(endpoint(&client, "/v1/telegram/auto-stop")?).json(&parameters),
        "messages_clear" => client.client.post(endpoint(&client, "/v1/telegram/messages-clear")?).json(&parameters),
        "group_remove" => client.client.post(endpoint(&client, "/v1/telegram/group-remove")?).json(&parameters),
        _ => return Err("Ação de Telegram inválida.".into()),
    };
    let response = request.bearer_auth(&client.token).send().await
        .map_err(|_| "Resposta ausente; confira o chat antes de repetir.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(payload.get("message").and_then(|v| v.as_str())
            .unwrap_or("Telegram indisponível. Revise conexão e operação.").chars().take(400).collect());
    }
    Ok(payload)
}
