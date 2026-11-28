use crate::{endpoint, task_proposal, AppState};
use tauri::State;

#[tauri::command]
pub async fn ai_providers(
    state: State<'_, AppState>,
    action: String,
    parameters: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let project_id = parameters.get("project_id").and_then(|v| v.as_str())
        .filter(|v| !v.is_empty() && v.len() <= 100).ok_or("Projeto de IA ausente.")?;
    if action == "propose" {
        return serde_json::to_value(task_proposal(state, "/v1/ai-providers/proposals", parameters).await?)
            .map_err(|_| "Proposta inválida.".into());
    }
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/ai-providers")?).query(&[("project_id", project_id)]),
        "status" => client.client.get(endpoint(&client, "/v1/ai-providers/job")?).query(&[("project_id", project_id)]),
        "cancel" => client.client.post(endpoint(&client, "/v1/ai-providers/cancel")?).json(&parameters),
        "preview" => client.client.post(endpoint(&client, "/v1/ai-providers/preview")?).json(&parameters),
        "discard" => client.client.post(endpoint(&client, "/v1/ai-providers/discard")?).json(&parameters),
        "suggest_route" => client.client.post(endpoint(&client, "/v1/ai-providers/suggest-route")?).json(&parameters),
        _ => return Err("Operação de IA inválida.".into()),
    };
    let response = request.timeout(std::time::Duration::from_secs(35)).bearer_auth(&client.token).send().await
        .map_err(|_| "Resposta ausente; confira histórico e provedor antes de repetir.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(payload.get("message").and_then(|v| v.as_str())
            .unwrap_or("Operação de IA recusada. Revise configuração e projeto.").chars().take(400).collect());
    }
    Ok(payload)
}
