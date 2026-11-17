//! Comando Tauri dos perfis: resolve o perfil ativo uma vez por processo e deixa o
//! usuário criar perfis e escolher o da próxima abertura. A sessão em andamento nunca
//! muda de pasta; o core recebe a pasta do perfil ativo na inicialização.

use crate::profile_catalog as catalog;
use std::{
    env,
    io::{Read, Write},
    path::PathBuf,
    process::{Command, Stdio},
    sync::OnceLock,
    thread,
    time::{Duration, Instant},
};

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

/// One bounded worker process: request on stdin, one small JSON line on stdout, killed
/// at the deadline. Nothing from the request is placed on a command line.
fn run_worker(
    module: &str,
    request: &serde_json::Value,
    seconds: u64,
) -> Result<serde_json::Value, String> {
    let (python, source) = crate::core_launch_paths()?;
    let mut child = Command::new(python)
        .args(["-m", module])
        .env("PYTHONPATH", source)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "Não foi possível iniciar o processo local do perfil.".to_string())?;
    let bytes = serde_json::to_vec(request).map_err(|_| "Pedido inválido.".to_string())?;
    let mut stdin = child.stdin.take().ok_or("Processo local sem entrada.")?;
    if stdin.write_all(&bytes).is_err() {
        let _ = child.kill();
        let _ = child.wait();
        return Err("Não foi possível enviar o pedido ao processo local.".into());
    }
    drop(stdin);
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) if started.elapsed() < Duration::from_secs(seconds) => {
                thread::sleep(Duration::from_millis(100))
            }
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("A operação excedeu o prazo e foi encerrada; confira a pasta de destino antes de repetir.".into());
            }
        }
    }
    let mut output = String::new();
    child
        .stdout
        .take()
        .ok_or("Processo local sem saída.")?
        .take(65536)
        .read_to_string(&mut output)
        .map_err(|_| "Resposta ilegível do processo local.".to_string())?;
    serde_json::from_str(&output).map_err(|_| "Resposta inválida do processo local.".to_string())
}

fn failure(value: &serde_json::Value) -> String {
    value
        .get("error")
        .and_then(|error| error.as_str())
        .filter(|error| error.len() <= 300)
        .unwrap_or("A operação falhou.")
        .to_string()
}

#[tauri::command]
pub async fn profiles(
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
        "export" => {
            let id = parameter(&parameters, "id")?.to_string();
            let folder = parameter(&parameters, "folder")?.to_string();
            let name = catalog::view(&active.base, &active.id)?
                .profiles
                .into_iter()
                .find(|entry| entry.id == id)
                .map(|entry| entry.name)
                .ok_or("Perfil inexistente.")?;
            let root = catalog::root_for(&active.base, &id);
            if id != catalog::MAIN && !root.is_dir() {
                return Err("A pasta desse perfil não foi encontrada.".into());
            }
            let request = serde_json::json!({
                "root": root.to_string_lossy(),
                "folder": folder,
                "id": id,
                "name": name,
                "forbidden": [active.base.to_string_lossy()],
            });
            let result = tauri::async_runtime::spawn_blocking(move || {
                run_worker("jarvis_core.profile_export", &request, 115)
            })
            .await
            .map_err(|_| "Exportação interrompida.".to_string())??;
            if result.get("ok").and_then(|ok| ok.as_bool()) != Some(true) {
                return Err(failure(&result));
            }
            let file = result
                .get("file")
                .and_then(|value| value.as_str())
                .unwrap_or("arquivo");
            let count = result
                .get("projects")
                .and_then(|value| value.as_u64())
                .unwrap_or(0);
            let skipped = result
                .get("skipped")
                .and_then(|value| value.as_u64())
                .unwrap_or(0);
            answer(&format!(
                "Exportado {count} projeto(s) de “{name}” para {file} na pasta escolhida{}. O arquivo contém dados pessoais sem criptografia e não inclui credenciais do cofre; guarde-o em local protegido.",
                if skipped > 0 { format!(" ({skipped} sem pasta, ignorado(s))") } else { String::new() }
            ))
        }
        "delete" => {
            let id = parameter(&parameters, "id")?.to_string();
            let confirm = parameter(&parameters, "confirm")?.to_string();
            // Refusals and the typed-name check come first: nothing is touched until they pass.
            let target = catalog::check_deletable(&active.base, &id, &active.id)?;
            if confirm != target.name {
                return Err("Digite o nome exato do perfil para confirmar a exclusão.".into());
            }
            let request = serde_json::json!({
                "base": active.base.to_string_lossy(),
                "id": id,
            });
            // Secrets first. If the vault cannot be cleaned, nothing else is removed.
            let purge = tauri::async_runtime::spawn_blocking(move || {
                run_worker("jarvis_core.profile_purge", &request, 60)
            })
            .await
            .map_err(|_| "Exclusão interrompida.".to_string())??;
            if purge.get("ok").and_then(|ok| ok.as_bool()) != Some(true) {
                return Err(failure(&purge));
            }
            let secrets = purge
                .get("secrets")
                .and_then(|value| value.as_u64())
                .unwrap_or(0);
            catalog::begin_delete(&active.base, &id, &active.id)?;
            catalog::finish_delete(&active.base, &id)?;
            answer(&format!(
                "Perfil “{}” excluído: {secrets} segredo(s) removido(s) do cofre e a pasta de dados apagada.",
                target.name
            ))
        }
        _ => Err("Ação de perfil inválida.".into()),
    }
}
