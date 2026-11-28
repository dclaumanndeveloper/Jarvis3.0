use crate::{endpoint, AppState};
use tauri::State;

const MAX_SETTINGS_BYTES: usize = 2048;

/// Only the shape the core accepts may travel; the core still checks every value.
fn valid_settings(settings: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let value = settings.ok_or("Configuração de autonomia inválida.")?;
    let object = value.as_object().ok_or("Configuração de autonomia inválida.")?;
    if object.is_empty()
        || object.keys().any(|key| !matches!(key.as_str(), "enabled" | "groups" | "caps"))
        || value.to_string().len() > MAX_SETTINGS_BYTES
    {
        return Err("Configuração de autonomia inválida.".into());
    }
    Ok(value)
}

/// Only known rate-limit config shape may travel; the core revalidates ranges.
fn valid_rate_limits(settings: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let value = settings.ok_or("Configuração de rate limits inválida.")?;
    let object = value.as_object().ok_or("Configuração de rate limits inválida.")?;
    if object.is_empty()
        || object
            .keys()
            .any(|key| !matches!(key.as_str(), "defaults" | "overrides" | "origins"))
        || value.to_string().len() > MAX_SETTINGS_BYTES
    {
        return Err("Configuração de rate limits inválida.".into());
    }
    Ok(value)
}

/// Autonomia por nível (docs/AUTONOMY.md): ler, parar na hora ou mudar a configuração.
/// A interface nunca vê a URL nem o token do core; a política é decidida no core.
#[tauri::command]
pub async fn autonomy(
    state: State<'_, AppState>,
    action: String,
    settings: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let request = match action.as_str() {
        "status" => client.client.get(endpoint(&client, "/v1/autonomy")?),
        "stop" => client
            .client
            .post(endpoint(&client, "/v1/autonomy/stop")?)
            .json(&serde_json::json!({})),
        "settings" => client
            .client
            .post(endpoint(&client, "/v1/autonomy/settings")?)
            .json(&valid_settings(settings)?),
        "rate_limits" => client.client.get(endpoint(&client, "/v1/rate-limits")?),
        "rate_limits_settings" => client
            .client
            .post(endpoint(&client, "/v1/rate-limits/settings")?)
            .json(&valid_rate_limits(settings)?),
        _ => return Err("Ação de autonomia inválida.".into()),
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
            .unwrap_or("Autonomia indisponível.")
            .chars()
            .take(300)
            .collect());
    }
    Ok(payload)
}

#[cfg(test)]
mod tests {
    use super::{valid_rate_limits, valid_settings};
    use serde_json::json;

    #[test]
    fn rate_limits_keep_only_defaults_and_overrides() {
        assert!(valid_rate_limits(Some(json!({"defaults": {"per_minute": 5, "per_hour": 20}}))).is_ok());
        assert!(valid_rate_limits(Some(json!({"origins": {"external": {"per_minute": 2, "per_hour": 6}}}))).is_ok());
        assert!(valid_rate_limits(Some(json!({"unknown": 1}))).is_err());
        assert!(valid_rate_limits(None).is_err());
    }

    #[test]
    fn settings_keep_only_known_fields_and_size() {
        assert!(valid_settings(Some(json!({"groups": {"telegram": true}}))).is_ok());
        assert!(valid_settings(Some(json!({"enabled": false, "caps": {"local": 5}}))).is_ok());
        assert!(valid_settings(None).is_err());
        assert!(valid_settings(Some(json!([]))).is_err());
        assert!(valid_settings(Some(json!({}))).is_err());
        assert!(valid_settings(Some(json!({"token": "x"}))).is_err());
        let mut groups = serde_json::Map::new();
        groups.insert("x".repeat(3000), json!(true));
        assert!(valid_settings(Some(json!({ "groups": groups }))).is_err());
    }
}
