use crate::{endpoint, AppState};
use tauri::State;

#[tauri::command]
pub async fn connector_live(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let body = parameters.unwrap_or(serde_json::json!({}));
    let request = match action.as_str() {
        "status" => client.client.get(endpoint(&client, "/v1/connectors/live")?),
        "connect" => client.client.post(endpoint(&client, "/v1/connectors/live/connect")?).json(&body),
        "sync" => client.client.post(endpoint(&client, "/v1/connectors/live/sync")?).json(&body),
        "settings" => client.client.post(endpoint(&client, "/v1/connectors/live/settings")?).json(&body),
        "disconnect" => client.client.post(endpoint(&client, "/v1/connectors/live/disconnect")?).json(&body),
        "auth_url" => client.client.post(endpoint(&client, "/v1/connectors/live/auth-url")?).json(&body),
        "periodic_status" => client.client.get(endpoint(&client, "/v1/connectors/periodic")?),
        "periodic_settings" => client.client.post(endpoint(&client, "/v1/connectors/periodic/settings")?).json(&body),
        "periodic_connect" => client.client.post(endpoint(&client, "/v1/connectors/periodic/connect")?).json(&body),
        "periodic_sync" => client.client.post(endpoint(&client, "/v1/connectors/periodic/sync")?).json(&body),
        _ => return Err("Ação de sincronização inválida.".into()),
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
        return Err(payload.get("message").and_then(|v| v.as_str()).unwrap_or("Sincronização indisponível.").chars().take(300).collect());
    }
    Ok(payload)
}
