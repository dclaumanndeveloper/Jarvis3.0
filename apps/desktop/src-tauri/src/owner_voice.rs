use crate::{endpoint, task_proposal, voice_transcription, AppState};
use tauri::State;

/// Computes voice vectors off the async runtime. One voice job at a time, shared with transcription.
async fn embeddings(audio: Option<Vec<Vec<u8>>>, expected: usize, job_id: Option<String>) -> Result<Vec<Vec<f64>>, String> {
    let audio = audio.ok_or("Envie as gravações.")?;
    let job = voice_transcription::reserve(job_id.ok_or("Identificador da operação ausente.")?)?;
    tauri::async_runtime::spawn_blocking(move || voice_transcription::owner_voice_embeddings(audio, expected, job))
        .await
        .map_err(|_| "Cálculo da voz interrompido.".to_string())?
}

/// Proxy tipado da voz do dono: a interface manda só gravações curtas e nunca vê vetores, URL nem token do core.
/// O cadastro (`enroll_preview`) e a verificação (`verify`) só existem aqui; `preview` genérico não é exposto.
#[tauri::command]
pub async fn owner_voice(
    state: State<'_, AppState>,
    action: String,
    parameters: Option<serde_json::Value>,
    audio: Option<Vec<Vec<u8>>>,
    job_id: Option<String>,
) -> Result<serde_json::Value, String> {
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    if action == "propose" {
        return serde_json::to_value(task_proposal(state, "/v1/owner_voice/proposals", parameters).await?)
            .map_err(|_| "Proposta inválida.".into());
    }
    let (path, body): (&str, Option<serde_json::Value>) = match action.as_str() {
        "read" => ("/v1/owner_voice", None),
        "discard" => ("/v1/owner_voice/discard", Some(serde_json::json!({}))),
        "delete_preview" => ("/v1/owner_voice/preview", Some(serde_json::json!({"action": "delete"}))),
        "enroll_preview" => {
            let consent = parameters.get("consent").and_then(|value| value.as_bool()) == Some(true);
            let vectors = embeddings(audio, 3, job_id).await?;
            ("/v1/owner_voice/preview", Some(serde_json::json!({"action": "enroll", "consent": consent, "embeddings": vectors})))
        }
        "verify" => {
            let mut vectors = embeddings(audio, 1, job_id).await?;
            ("/v1/owner_voice/verify", Some(serde_json::json!({"embedding": vectors.remove(0)})))
        }
        _ => return Err("Ação da voz do dono inválida.".into()),
    };
    let client = state
        .core
        .lock()
        .map_err(|_| "Core indisponível.")?
        .clone()
        .ok_or("Core ausente.")?;
    let request = match body {
        None => client.client.get(endpoint(&client, path)?),
        Some(body) => client.client.post(endpoint(&client, path)?).json(&body),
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
            .unwrap_or("Voz do dono indisponível.")
            .chars()
            .take(400)
            .collect());
    }
    Ok(payload)
}
