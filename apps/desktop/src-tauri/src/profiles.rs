//! Comando Tauri dos perfis: resolve o perfil ativo ao abrir e deixa o usuário criar perfis,
//! escolher o da próxima abertura, proteger um perfil com senha e trocar de perfil sem fechar
//! o aplicativo (Fase 13b). O core sempre roda com a pasta de um único perfil; a troca encerra
//! o core atual antes de iniciar o do outro perfil.

use crate::profile_catalog as catalog;
use std::{
    collections::HashMap,
    env,
    io::{Read, Write},
    path::PathBuf,
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    thread,
    time::{Duration, Instant},
};

#[derive(Clone)]
struct Running {
    id: String,
    root: PathBuf,
    base: PathBuf,
}

static ACTIVE: Mutex<Option<Result<Running, String>>> = Mutex::new(None);
/// True once a core runs for the active profile (false while a protected profile waits).
static SESSION_OPEN: AtomicBool = AtomicBool::new(false);
static FAILURES: Mutex<Option<HashMap<String, (u32, Instant)>>> = Mutex::new(None);
const MAX_FAILURES: u32 = 5;
const LOCKOUT: Duration = Duration::from_secs(60);

fn base() -> Result<PathBuf, String> {
    catalog::base_dir(
        env::var_os("JARVIS_DATA_DIR"),
        env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }),
    )
}

fn running() -> Result<Running, String> {
    let mut active = ACTIVE.lock().map_err(|_| "Perfis indisponíveis.".to_string())?;
    active
        .get_or_insert_with(|| {
            let base = base()?;
            let (id, root) = catalog::active(&base)?;
            Ok(Running { id, root, base })
        })
        .clone()
}

/// Folder the core must use now, decided before it starts.
pub fn data_root() -> Result<PathBuf, String> {
    running().map(|active| active.root)
}

/// Name of the profile chosen at opening when it has a password: the core waits for it.
pub fn startup_lock() -> Result<Option<String>, String> {
    let active = running()?;
    let view = catalog::view(&active.base, &active.id)?;
    Ok(view.active.locked.then_some(view.active.name))
}

pub fn set_session_open(open: bool) {
    SESSION_OPEN.store(open, Ordering::SeqCst);
}

/// Folder and catalog entry of a profile that can be opened right now.
pub fn openable(id: &str) -> Result<(catalog::Entry, PathBuf), String> {
    let active = running()?;
    catalog::openable(&active.base, id)
}

/// From here on the process belongs to ``id``; the caller has already stopped the old core.
pub fn set_active(id: &str, root: PathBuf) -> Result<(), String> {
    let base = running()?.base;
    *ACTIVE.lock().map_err(|_| "Perfis indisponíveis.".to_string())? = Some(Ok(Running {
        id: id.to_string(),
        root,
        base,
    }));
    Ok(())
}

pub fn active_id() -> Result<String, String> {
    running().map(|active| active.id)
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
    value["session_open"] = serde_json::json!(SESSION_OPEN.load(Ordering::SeqCst));
    Ok(value)
}

pub fn answer_now(message: &str) -> Result<serde_json::Value, String> {
    answer(message)
}

fn password<'a>(parameters: &'a serde_json::Value, key: &str) -> Result<&'a str, String> {
    parameters
        .get(key)
        .and_then(|value| value.as_str())
        .filter(|value| !value.is_empty() && value.chars().count() <= 256)
        .ok_or_else(|| "Digite a senha do perfil.".to_string())
}

/// Hash of a new password, made by ``jarvis_core.profile_auth``; the password goes on stdin only.
fn hash_password(secret: &str) -> Result<catalog::Lock, String> {
    let result = run_worker(
        "jarvis_core.profile_auth",
        &serde_json::json!({"op": "hash", "password": secret}),
        30,
    )?;
    if result.get("ok").and_then(|ok| ok.as_bool()) != Some(true) {
        return Err(failure(&result));
    }
    let lock: catalog::Lock = serde_json::from_value(result["lock"].clone())
        .map_err(|_| "Proteção do perfil inválida.".to_string())?;
    if !lock.valid() {
        return Err("Proteção do perfil inválida.".into());
    }
    Ok(lock)
}

/// Checks the password of a protected profile; after five wrong tries it waits a minute.
/// A profile without a password needs none.
pub fn verify_password(id: &str, secret: Option<&str>) -> Result<(), String> {
    let active = running()?;
    let Some(lock) = catalog::lock_of(&active.base, id)? else {
        return Ok(());
    };
    {
        let mut failures = FAILURES.lock().map_err(|_| "Perfis indisponíveis.".to_string())?;
        let table = failures.get_or_insert_with(HashMap::new);
        if let Some((count, since)) = table.get(id) {
            if *count >= MAX_FAILURES && since.elapsed() < LOCKOUT {
                return Err("Senha errada muitas vezes. Espere um minuto e tente de novo.".into());
            }
        }
    }
    let secret = secret.ok_or("Digite a senha do perfil.")?;
    let result = run_worker(
        "jarvis_core.profile_auth",
        &serde_json::json!({"op": "verify", "password": secret, "lock": lock}),
        30,
    )?;
    if result.get("ok").and_then(|ok| ok.as_bool()) != Some(true) {
        return Err(failure(&result));
    }
    let matched = result.get("match").and_then(|value| value.as_bool()) == Some(true);
    let mut failures = FAILURES.lock().map_err(|_| "Perfis indisponíveis.".to_string())?;
    let table = failures.get_or_insert_with(HashMap::new);
    if matched {
        table.remove(id);
        return Ok(());
    }
    let entry = table.entry(id.to_string()).or_insert((0, Instant::now()));
    if entry.1.elapsed() >= LOCKOUT {
        *entry = (0, Instant::now());
    }
    entry.0 += 1;
    entry.1 = Instant::now();
    Err("Senha incorreta.".into())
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
        "set_password" => {
            let id = parameter(&parameters, "id")?.to_string();
            let new = password(&parameters, "password")?.to_string();
            let current = parameters.get("current").and_then(|value| value.as_str()).map(str::to_string);
            let (target, _) = catalog::openable(&active.base, &id)?;
            let lock = tauri::async_runtime::spawn_blocking(move || {
                verify_password(&id, current.as_deref())?;
                hash_password(&new).map(|lock| (id, lock))
            })
            .await
            .map_err(|_| "Operação interrompida.".to_string())??;
            catalog::set_lock(&active.base, &lock.0, Some(lock.1))?;
            answer(&format!(
                "Senha definida para “{}”. Ela será pedida para abrir, trocar, exportar ou excluir esse perfil. O catálogo guarda só um hash com sal, não a senha.",
                target.name
            ))
        }
        "remove_password" => {
            let id = parameter(&parameters, "id")?.to_string();
            let current = password(&parameters, "current")?.to_string();
            let (target, _) = catalog::openable(&active.base, &id)?;
            let checked = id.clone();
            tauri::async_runtime::spawn_blocking(move || verify_password(&checked, Some(&current)))
                .await
                .map_err(|_| "Operação interrompida.".to_string())??;
            catalog::set_lock(&active.base, &id, None)?;
            answer(&format!("A senha de “{}” foi removida.", target.name))
        }
        "export" => {
            let id = parameter(&parameters, "id")?.to_string();
            let folder = parameter(&parameters, "folder")?.to_string();
            let secret = parameters.get("password").and_then(|value| value.as_str()).map(str::to_string);
            let checked = id.clone();
            tauri::async_runtime::spawn_blocking(move || verify_password(&checked, secret.as_deref()))
                .await
                .map_err(|_| "Operação interrompida.".to_string())??;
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
            let secret = parameters.get("password").and_then(|value| value.as_str()).map(str::to_string);
            let checked = id.clone();
            tauri::async_runtime::spawn_blocking(move || verify_password(&checked, secret.as_deref()))
                .await
                .map_err(|_| "Operação interrompida.".to_string())??;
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
