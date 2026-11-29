use crate::{endpoint, AppState};
use tauri::State;

const MAX_REASON_LEN: usize = 280;

/// Valida o formato da avaliação antes de encaminhar ao core local.
fn valid_feedback_payload(payload: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let value = payload.ok_or("Avaliação inválida.")?;
    let object = value.as_object().ok_or("Avaliação inválida.")?;
    if object
        .keys()
        .any(|key| !matches!(key.as_str(), "message_id" | "verdict" | "reason"))
    {
        return Err("Campos de feedback não permitidos.".into());
    }
    let message_id = object
        .get("message_id")
        .and_then(|v| v.as_str())
        .filter(|v| !v.trim().is_empty() && v.len() <= 100)
        .ok_or("Identificador de mensagem inválido.")?;
    let verdict = object
        .get("verdict")
        .and_then(|v| v.as_str())
        .filter(|v| matches!(*v, "up" | "down"))
        .ok_or("Veredito inválido (use 'up' ou 'down').")?;
    let reason = match object.get("reason") {
        None | Some(serde_json::Value::Null) => String::new(),
        Some(serde_json::Value::String(text)) => {
            if text.chars().count() > MAX_REASON_LEN {
                return Err("Motivo excede 280 caracteres.".into());
            }
            text.clone()
        }
        Some(_) => return Err("Motivo de feedback inválido.".into()),
    };
    Ok(serde_json::json!({
        "message_id": message_id,
        "verdict": verdict,
        "reason": reason,
    }))
}

/// Proxy tipado do feedback explícito (👍/👎) por resposta da Conversa.
#[tauri::command]
pub async fn response_feedback(
    state: State<'_, AppState>,
    action: String,
    payload: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "status" => client.client.get(endpoint(&client, "/v1/feedback")?),
        "record" => client
            .client
            .post(endpoint(&client, "/v1/feedback")?)
            .json(&valid_feedback_payload(payload)?),
        _ => return Err("Ação de feedback inválida.".into()),
    };
    let response = request
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.".to_string())?;
    let success = response.status().is_success();
    let body: serde_json::Value = response
        .json()
        .await
        .map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(body
            .get("message")
            .and_then(|v| v.as_str())
            .unwrap_or("Feedback indisponível.")
            .chars()
            .take(300)
            .collect());
    }
    Ok(body)
}

/// Valida os parâmetros opcionais para resumo não destrutivo de sessão longa.
fn valid_summary_payload(payload: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let value = payload.unwrap_or_else(|| serde_json::json!({}));
    let object = value.as_object().ok_or("Parâmetros de resumo inválidos.")?;
    if object
        .keys()
        .any(|key| !matches!(key.as_str(), "token_threshold" | "keep_recent" | "limit" | "max_summary_chars"))
    {
        return Err("Campos de resumo não permitidos.".into());
    }
    Ok(value)
}

/// Gera resumo determinístico de mensagens antigas preservando todo o histórico no SQLite.
#[tauri::command]
pub async fn session_summary(
    state: State<'_, AppState>,
    payload: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let body_payload = valid_summary_payload(payload)?;
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let response = client
        .client
        .post(endpoint(&client, "/v1/conversation/summary")?)
        .json(&body_payload)
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.".to_string())?;
    let success = response.status().is_success();
    let body: serde_json::Value = response
        .json()
        .await
        .map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(body
            .get("message")
            .and_then(|v| v.as_str())
            .unwrap_or("Resumo de sessão indisponível.")
            .chars()
            .take(300)
            .collect());
    }
    Ok(body)
}

#[cfg(test)]
mod tests {
    use super::{valid_feedback_payload, valid_summary_payload};
    use serde_json::json;

    #[test]
    fn validates_verdict_message_id_and_bounded_reason() {
        assert!(valid_feedback_payload(Some(json!({"message_id": "m1", "verdict": "up"}))).is_ok());
        assert!(valid_feedback_payload(Some(json!({"message_id": "m1", "verdict": "down", "reason": "incompleto"}))).is_ok());
        assert!(valid_feedback_payload(Some(json!({"message_id": "m1", "verdict": "other"}))).is_err());
        assert!(valid_feedback_payload(Some(json!({"message_id": "", "verdict": "up"}))).is_err());
        assert!(valid_feedback_payload(Some(json!({"message_id": "m1", "verdict": "up", "extra": 1}))).is_err());
        let long_reason = "x".repeat(281);
        assert!(valid_feedback_payload(Some(json!({"message_id": "m1", "verdict": "down", "reason": long_reason}))).is_err());
    }

    #[test]
    fn validates_session_summary_payload() {
        assert!(valid_summary_payload(None).is_ok());
        assert!(valid_summary_payload(Some(json!({"token_threshold": 512, "keep_recent": 4}))).is_ok());
        assert!(valid_summary_payload(Some(json!({"unknown_key": 1}))).is_err());
    }
}
