use crate::{endpoint, AppState};
use tauri::State;

/// Padrões do histórico (somente leitura): a interface nunca vê a URL nem o token do core.
#[tauri::command]
pub async fn usage_insights(
    state: State<'_, AppState>,
    days: u32,
    zone: String,
) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let mut url = endpoint(&client, "/v1/insights")?;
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
            .unwrap_or("Padrões indisponíveis.")
            .chars()
            .take(300)
            .collect());
    }
    Ok(payload)
}
