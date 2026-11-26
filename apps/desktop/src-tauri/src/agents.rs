use crate::{endpoint, task_proposal, AppState};
use tauri::State;

/// Proxy tipado dos agentes revisados: a interface nunca vê a URL nem o token do core.
#[tauri::command]
pub async fn agents(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        return serde_json::to_value(task_proposal(state, "/v1/agents/proposals", parameters).await?)
            .map_err(|_| "Proposta inválida.".into());
    }
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/agents")?),
        "preview" => client
            .client
            .post(endpoint(&client, "/v1/agents/preview")?)
            .json(&parameters),
        "cancel" => client
            .client
            .post(endpoint(&client, "/v1/agents/cancel")?)
            .json(&parameters),
        "discard" => client
            .client
            .post(endpoint(&client, "/v1/agents/discard")?)
            .json(&parameters),
        _ => return Err("Ação de agentes revisados inválida.".into()),
    };
    let response = request
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response
        .json()
        .await
        .map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(payload
            .get("message")
            .and_then(|v| v.as_str())
            .unwrap_or("Agentes revisados indisponíveis.")
            .chars()
            .take(400)
            .collect());
    }
    Ok(payload)
}
