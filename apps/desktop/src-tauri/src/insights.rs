use crate::{endpoint, AppState};
use tauri::State;

/// Padrões do histórico (somente leitura): a interface nunca vê a URL nem o token do core.
#[tauri::command]
pub async fn usage_insights(
    state: State<'_, AppState>,
    days: u32,
    zone: String,
) -> Result<serde_json::Value, String> {
    read_report(state, "/v1/insights", days, zone).await
}

/// Estado funcional, autoconhecimento e reflexão (somente leitura, sob consulta).
#[tauri::command]
pub async fn self_report(
    state: State<'_, AppState>,
    days: u32,
    zone: String,
) -> Result<serde_json::Value, String> {
    read_report(state, "/v1/self", days, zone).await
}

async fn read_report(
    state: State<'_, AppState>,
    path: &str,
    days: u32,
    zone: String,
) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let mut url = endpoint(&client, path)?;
    url.query_pairs_mut()
        .append_pair("days", &days.to_string())
        .append_pair("zone", &zone.chars().take(64).collect::<String>());
    let response = client
        .client
        .get(url)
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
            .unwrap_or("Consulta indisponível.")
            .chars()
            .take(300)
            .collect());
    }
    Ok(payload)
}
