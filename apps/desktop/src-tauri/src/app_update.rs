use crate::{endpoint, task_proposal, AppState};
use tauri::State;

/// Proxy tipado da atualização revisada do aplicativo: a interface nunca vê a URL nem o token do core.
#[tauri::command]
pub async fn app_update(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        return serde_json::to_value(task_proposal(state, "/v1/app_update/proposals", parameters).await?)
            .map_err(|_| "Proposta inválida.".into());
    }
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "read" => client.client.get(endpoint(&client, "/v1/app_update")?),
        "preview" => client
            .client
            .post(endpoint(&client, "/v1/app_update/preview")?)
            .json(&parameters),
        "discard" => client
            .client
            .post(endpoint(&client, "/v1/app_update/discard")?)
            .json(&parameters),
        _ => return Err("Ação de atualização inválida.".into()),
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
            .unwrap_or("Atualização indisponível.")
            .chars()
            .take(400)
            .collect());
    }
    Ok(payload)
}

/// Catálogo somente leitura dos modelos e de como instalar cada um (não acessa a rede).
#[tauri::command]
pub async fn model_catalog(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let response = client
        .client
        .get(endpoint(&client, "/v1/models/catalog")?)
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.".to_string())?;
    if !response.status().is_success() {
        return Err("Catálogo de modelos indisponível.".into());
    }
    response.json().await.map_err(|_| "Resposta inválida.".to_string())
}
