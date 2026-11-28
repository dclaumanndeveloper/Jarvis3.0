use crate::{endpoint, AppState};
use tauri::State;

/// Proxy tipado do leitor passivo de PDF: a interface nunca vê a URL nem o token do core.
#[tauri::command]
pub async fn pdf_reader(
    state: State<'_, AppState>,
    path: String,
    max_pages: Option<u32>,
) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let body = serde_json::json!({
        "path": path,
        "max_pages": max_pages.unwrap_or(50),
    });
    let response = client
        .client
        .post(endpoint(&client, "/v1/pdf/read")?)
        .bearer_auth(&client.token)
        .json(&body)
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
            .unwrap_or("Leitura de PDF indisponível.")
            .chars()
            .take(400)
            .collect());
    }
    Ok(payload)
}
