use crate::{endpoint, task_proposal, AppState};
use tauri::State;

fn valid_action(action: &str) -> Result<(), String> {
    if matches!(action, "status" | "preview" | "propose" | "discard") {
        Ok(())
    } else {
        Err("Ação de documentos inválida.".into())
    }
}

/// Proxy tipado da memória de documentos: leitura de pastas e alterações passam por revisão e confirmação.
#[tauri::command]
pub async fn documents(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    valid_action(&action)?;
    let body = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        let proposal = task_proposal(state, "/v1/documents/proposals", body).await?;
        return serde_json::to_value(proposal).map_err(|_| "Proposta inválida.".into());
    }
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "status" => client.client.get(endpoint(&client, "/v1/documents")?),
        "preview" => client.client.post(endpoint(&client, "/v1/documents/preview")?).json(&body),
        "discard" => client.client.post(endpoint(&client, "/v1/documents/discard")?).json(&body),
        _ => return Err("Ação de documentos inválida.".into()),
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
            .unwrap_or("Índice de documentos indisponível.")
            .chars()
            .take(300)
            .collect());
    }
    Ok(payload)
}

#[cfg(test)]
mod tests {
    use super::valid_action;

    #[test]
    fn allows_only_expected_document_actions() {
        for ok in ["status", "preview", "propose", "discard"] {
            assert!(valid_action(ok).is_ok());
        }
        assert!(valid_action("execute").is_err());
        assert!(valid_action("").is_err());
    }
}
