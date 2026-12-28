use crate::{endpoint, task_proposal, AppState};
use reqwest::Url;
use std::process::{Command, Stdio};
use tauri::State;

const MAX_FIELD: usize = 200;

/// Só a tela de login do Google, em https, sem porta, usuário nem fragmento.
fn google_login_allowed(url: &Url) -> bool {
    url.scheme() == "https"
        && url.host_str() == Some("accounts.google.com")
        && url.path() == "/o/oauth2/v2/auth"
        && url.username().is_empty()
        && url.password().is_none()
        && url.port().is_none()
        && url.fragment().is_none()
}

/// Campos de texto curtos e simples; o core valida de novo o formato do Client ID.
fn short_text(value: Option<&serde_json::Value>, name: &str, required: bool) -> Result<String, String> {
    let text = value.and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    if (required && text.is_empty()) || text.len() > MAX_FIELD || text.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err(format!("{name} inválido."));
    }
    Ok(text)
}

fn open_in_system_browser(target: String) -> Result<(), String> {
    #[cfg(target_os = "windows")]
    let mut command = Command::new("explorer.exe");
    #[cfg(target_os = "macos")]
    let mut command = Command::new("open");
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    let mut command = Command::new("xdg-open");
    command
        .arg(target)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map(|_| ())
        .map_err(|_| "Não foi possível abrir o navegador do sistema.".to_string())
}

async fn call(state: &State<'_, AppState>, get: bool, path: &str, body: serde_json::Value) -> Result<serde_json::Value, String> {
    let client = state.core.lock().map_err(|_| "Core indisponível.")?.clone().ok_or("Core ausente.")?;
    let request = if get {
        client.client.get(endpoint(&client, path)?)
    } else {
        client.client.post(endpoint(&client, path)?).json(&body)
    };
    let response = request
        .bearer_auth(&client.token)
        .send()
        .await
        .map_err(|_| "Core local indisponível.".to_string())?;
    let success = response.status().is_success();
    let payload: serde_json::Value = response.json().await.map_err(|_| "Resposta inválida.".to_string())?;
    if !success {
        return Err(payload
            .get("message")
            .and_then(|v| v.as_str())
            .unwrap_or("Rascunho no Gmail indisponível.")
            .chars()
            .take(400)
            .collect());
    }
    Ok(payload)
}

/// Proxy tipado do rascunho no Gmail. A interface nunca vê o token do core, o token do Google nem a URL do core.
/// Não existe ação de envio: só conectar, revisar e criar rascunho, desconectar e descartar.
#[tauri::command]
pub async fn gmail_draft(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    match action.as_str() {
        "read" => call(&state, true, "/v1/gmail_draft", serde_json::json!({})).await,
        "propose" => {
            let keys = serde_json::json!({
                "request_id": parameters.get("request_id"),
                "payload_hash": parameters.get("payload_hash"),
            });
            serde_json::to_value(task_proposal(state, "/v1/gmail_draft/proposals", keys).await?)
                .map_err(|_| "Proposta inválida.".into())
        }
        "preview" => {
            let draft = parameters.get("draft").cloned().ok_or("Rascunho ausente.")?;
            call(&state, false, "/v1/gmail_draft/preview", serde_json::json!({"action": "create", "draft": draft})).await
        }
        "discard" => call(&state, false, "/v1/gmail_draft/discard", serde_json::json!({})).await,
        "cancel" => call(&state, false, "/v1/gmail_draft/cancel", serde_json::json!({})).await,
        "restore" => call(&state, false, "/v1/gmail_draft/restore", serde_json::json!({})).await,
        "disconnect" => call(&state, false, "/v1/gmail_draft/disconnect", serde_json::json!({})).await,
        "connect" => {
            // O clique em Conectar é o único caminho que pede gmail.compose ao Google.
            let client_id = short_text(parameters.get("client_id"), "Client ID", true)?;
            let client_secret = short_text(parameters.get("client_secret"), "Segredo do cliente", false)?;
            let connection = serde_json::json!({"client_id": client_id, "client_secret": client_secret});
            call(&state, false, "/v1/gmail_draft/connect", serde_json::json!({"connection": connection})).await?;
            let mut last = "Login não iniciou.".to_string();
            for _ in 0..20 {
                pause().await;
                match call(&state, false, "/v1/gmail_draft/auth-url", serde_json::json!({})).await {
                    Ok(reply) => {
                        let url = Url::parse(reply.get("url").and_then(|v| v.as_str()).ok_or("Login ausente.")?)
                            .map_err(|_| "Login inválido.".to_string())?;
                        if !google_login_allowed(&url) {
                            let _ = call(&state, false, "/v1/gmail_draft/cancel", serde_json::json!({})).await;
                            return Err("Destino OAuth não permitido.".into());
                        }
                        let target = url.to_string();
                        tauri::async_runtime::spawn_blocking(move || open_in_system_browser(target))
                            .await
                            .map_err(|_| "Abertura interrompida.".to_string())??;
                        return Ok(serde_json::json!({"message": "Login aberto no navegador do sistema. Autorize e volte ao Jarvis."}));
                    }
                    Err(message) => last = message,
                }
            }
            let _ = call(&state, false, "/v1/gmail_draft/cancel", serde_json::json!({})).await;
            Err(last)
        }
        _ => Err("Ação de rascunho inválida.".into()),
    }
}

async fn pause() {
    tauri::async_runtime::spawn_blocking(|| std::thread::sleep(std::time::Duration::from_millis(150)))
        .await
        .ok();
}

#[cfg(test)]
mod tests {
    use super::{google_login_allowed, short_text};
    use reqwest::Url;

    #[test]
    fn only_the_google_login_page_may_be_opened() {
        let ok = Url::parse("https://accounts.google.com/o/oauth2/v2/auth?client_id=x").unwrap();
        assert!(google_login_allowed(&ok));
        for bad in [
            "http://accounts.google.com/o/oauth2/v2/auth",
            "https://accounts.google.com.evil.com/o/oauth2/v2/auth",
            "https://accounts.google.com/o/oauth2/v2/auth#x",
            "https://accounts.google.com:444/o/oauth2/v2/auth",
            "https://user@accounts.google.com/o/oauth2/v2/auth",
            "https://accounts.google.com/signin",
        ] {
            assert!(!google_login_allowed(&Url::parse(bad).unwrap()), "{bad}");
        }
    }

    #[test]
    fn short_text_rejects_blanks_spaces_and_long_values() {
        let id = serde_json::json!("123-abc.apps.googleusercontent.com");
        assert!(short_text(Some(&id), "Client ID", true).is_ok());
        assert!(short_text(None, "Client ID", true).is_err());
        assert!(short_text(None, "Segredo", false).unwrap().is_empty());
        assert!(short_text(Some(&serde_json::json!("com espaço")), "Segredo", false).is_err());
        assert!(short_text(Some(&serde_json::json!("a".repeat(201))), "Segredo", false).is_err());
    }
}
