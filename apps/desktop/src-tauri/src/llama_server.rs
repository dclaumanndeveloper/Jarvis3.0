use crate::{endpoint, task_proposal, AppState};
use tauri::State;

/// Proxy tipado do servidor llama.cpp: a interface nunca vê a URL nem o token do core.
#[tauri::command]
pub async fn llama_server(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        return serde_json::to_value(task_proposal(state, "/v1/llama_server/proposals", parameters).await?)
            .map_err(|_| "Proposta inválida.".into());
    }
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/llama_server")?),
        "preview" => client
            .client
            .post(endpoint(&client, "/v1/llama_server/preview")?)
            .json(&parameters),
        "discard" => client
            .client
            .post(endpoint(&client, "/v1/llama_server/discard")?)
            .json(&parameters),
        "stop" => client
            .client
            .post(endpoint(&client, "/v1/llama_server/stop")?)
            .json(&parameters),
        "forget" => client
            .client
            .post(endpoint(&client, "/v1/llama_server/forget")?)
            .json(&parameters),
        _ => return Err("Ação do servidor llama.cpp inválida.".into()),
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
            .unwrap_or("Servidor llama.cpp indisponível.")
            .chars()
            .take(400)
            .collect());
    }
    Ok(payload)
}
