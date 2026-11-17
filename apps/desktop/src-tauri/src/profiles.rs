//! Comando Tauri dos perfis: resolve o perfil ativo uma vez por processo e deixa o
//! usuário criar perfis e escolher o da próxima abertura. A sessão em andamento nunca
//! muda de pasta; o core recebe a pasta do perfil ativo na inicialização.

use crate::profile_catalog as catalog;
use std::{env, path::PathBuf, sync::OnceLock};

struct Running {
    id: String,
    root: PathBuf,
    base: PathBuf,
}

static ACTIVE: OnceLock<Result<Running, String>> = OnceLock::new();

fn base() -> Result<PathBuf, String> {
    catalog::base_dir(
        env::var_os("JARVIS_DATA_DIR"),
        env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }),
    )
}

fn running() -> Result<&'static Running, String> {
    ACTIVE
        .get_or_init(|| {
            let base = base()?;
            let (id, root) = catalog::active(&base)?;
            Ok(Running { id, root, base })
        })
        .as_ref()
        .map_err(|error| error.clone())
}

/// Folder the core must use for this whole process, decided before it starts.
pub fn data_root() -> Result<PathBuf, String> {
    running().map(|active| active.root.clone())
}

fn parameter<'a>(parameters: &'a serde_json::Value, key: &str) -> Result<&'a str, String> {
    parameters
        .get(key)
        .and_then(|value| value.as_str())
        .filter(|value| !value.is_empty() && value.len() <= 400)
        .ok_or_else(|| "Parâmetro de perfil ausente ou inválido.".to_string())
}

fn answer(message: &str) -> Result<serde_json::Value, String> {
    let active = running()?;
    let view = catalog::view(&active.base, &active.id)?;
    let restart = view.active.id != view.next.id;
    let mut value = serde_json::to_value(view).map_err(|_| "Perfis indisponíveis.".to_string())?;
    value["restart_required"] = serde_json::json!(restart);
    value["external_core"] = serde_json::json!(env::var_os("JARVIS_CORE_URL").is_some());
    value["message"] = serde_json::json!(message);
    Ok(value)
}

#[tauri::command]
pub fn profiles(
    action: String,
    parameters: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let active = running()?;
    let parameters = parameters.unwrap_or(serde_json::json!({}));
    match action.as_str() {
        "read" => answer(""),
        "create" => {
            let created = catalog::create(&active.base, parameter(&parameters, "name")?)?;
            answer(&format!(
                "Perfil “{}” criado vazio. Ele só será usado depois de escolhido para a próxima abertura.",
                created.name
            ))
        }
        "select" => {
            let chosen = catalog::select(&active.base, parameter(&parameters, "id")?)?;
            answer(&format!(
                "“{}” será usado na próxima abertura. Esta sessão continua no perfil atual.",
                chosen.name
            ))
        }
        _ => Err("Ação de perfil inválida.".into()),
    }
}
