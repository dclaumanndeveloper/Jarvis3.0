use crate::{endpoint, AppState};
use tauri::State;

/// Histórico único de execução (somente leitura): a interface nunca vê a URL nem o token do core.
#[tauri::command]
pub async fn execution_history(
    state: State<'_, AppState>,
    days: u32,
    zone: String,
    outcome: String,
    origin: String,
    skipped: bool,
) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let mut url = endpoint(&client, "/v1/history")?;
    url.query_pairs_mut()
        .append_pair("days", &days.to_string())
        .append_pair("zone", &zone.chars().take(64).collect::<String>())
        .append_pair("state", &outcome.chars().take(16).collect::<String>())
        .append_pair("origin", &origin.chars().take(16).collect::<String>())
        .append_pair("include_skipped", if skipped { "true" } else { "false" })
        .append_pair("limit", "100");
    read(&client, url).await
}

/// O que `desfazer` ainda pode reverter (somente leitura; desfazer continua uma proposta revisada na Conversa).
#[tauri::command]
pub async fn undo_entries(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let url = endpoint(&client, "/v1/undo")?;
    read(&client, url).await
}

/// Observabilidade do próprio Jarvis (somente leitura): estágios do turno, disjuntores e registro de eventos.
#[tauri::command]
pub async fn observability(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let url = endpoint(&client, "/v1/observability")?;
    read(&client, url).await
}

async fn read(client: &crate::CoreClient, url: reqwest::Url) -> Result<serde_json::Value, String> {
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
