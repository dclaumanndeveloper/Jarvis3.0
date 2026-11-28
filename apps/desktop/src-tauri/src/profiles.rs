//! Comando Tauri dos perfis: resolve o perfil ativo ao abrir e deixa o usuário criar perfis,
//! escolher o da próxima abertura, proteger um perfil com senha e trocar de perfil sem fechar
//! o aplicativo (Fase 13b). O core sempre roda com a pasta de um único perfil; a troca encerra
//! o core atual antes de iniciar o do outro perfil.

use crate::profile_catalog as catalog;
use crate::profile_vault as vault;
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
/// Data key of the open encrypted profile, kept only while its session runs (Phase 16.6).
static SESSION_KEY: Mutex<Option<(String, vault::DataKey)>> = Mutex::new(None);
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
    if !view.active.locked && vault::is_encrypted(&active.root) {
        return Err(lost_lock());
    }
    Ok(view.active.locked.then_some(view.active.name))
}

fn lost_lock() -> String {
    "Os arquivos deste perfil estão criptografados, mas o catálogo perdeu a senha dele. Restaure profiles.json; sem a senha, os dados não abrem.".into()
}

fn is_open_session(active: &Running, id: &str) -> bool {
    active.id == id && SESSION_OPEN.load(Ordering::SeqCst)
}

fn keep_key(id: &str, key: vault::DataKey) -> Result<(), String> {
    *SESSION_KEY.lock().map_err(|_| "Perfis indisponíveis.".to_string())? = Some((id.to_string(), key));
    Ok(())
}

fn forget_key(id: &str) {
    if let Ok(mut guard) = SESSION_KEY.lock() {
        if guard.as_ref().is_some_and(|(owner, _)| owner == id) {
            *guard = None;
        }
    }
}

/// Decrypts the files of an encrypted profile before its core starts (Phase 16.6).
/// Returns a note for the person, or `None` when the profile is not encrypted.
pub fn open_files(id: &str, password: Option<&str>) -> Result<Option<String>, String> {
    let active = running()?;
    let root = catalog::root_for(&active.base, id);
    if !vault::is_encrypted(&root) {
        return Ok(None);
    }
    let secret = password.ok_or("Digite a senha do perfil.")?;
    let key = vault::unlock(&root, secret)?;
    let opened = vault::unseal(&root, id == catalog::MAIN, &key)?;
    keep_key(id, key)?;
    Ok(Some(if opened.resumed {
        "A sessão anterior deste perfil não foi fechada direito: os arquivos ficaram sem criptografia desde então e serão criptografados de novo ao fechar.".into()
    } else if opened.used_previous {
        "A cópia criptografada mais recente estava danificada; abri a anterior, e alterações da última sessão podem faltar. O arquivo danificado ficou guardado no cofre.".into()
    } else if opened.discarded > 0 {
        "Arquivos decifrados. Restos sem criptografia de um fechamento interrompido foram descartados.".into()
    } else {
        "Arquivos do perfil decifrados para esta sessão.".into()
    }))
}

/// Encrypts the files of the profile whose session ends; the caller has already stopped its
/// core. `except` keeps the key of the profile that is about to open again.
pub fn close_files(except: Option<&str>) -> Option<String> {
    let mut guard = SESSION_KEY.lock().ok()?;
    if guard.as_ref().is_some_and(|(id, _)| Some(id.as_str()) == except) {
        return None;
    }
    let (id, key) = guard.take()?;
    drop(guard);
    let root = catalog::root_for(&running().ok()?.base, &id);
    match vault::seal(&root, id == catalog::MAIN, &key) {
        Ok(sealed) if sealed.leftovers == 0 => None,
        Ok(sealed) => Some(format!(
            "Os arquivos do perfil anterior foram criptografados, mas {} item(ns) não puderam ser apagados e continuam sem criptografia na pasta; eles são descartados na próxima abertura do perfil.",
            sealed.leftovers
        )),
        Err(error) => Some(format!(
            "Os arquivos do perfil anterior continuam sem criptografia: {error} Eles serão criptografados quando esse perfil for aberto e fechado de novo."
        )),
    }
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
    let state = |id: &str| {
        let root = catalog::root_for(&active.base, id);
        let encrypted = vault::is_encrypted(&root);
        let exposed = encrypted && vault::is_unsealed(&root) && !is_open_session(&active, id);
        (encrypted, exposed)
    };
    for slot in ["active", "next"] {
        if let Some(id) = value[slot]["id"].as_str().map(str::to_string) {
            let (encrypted, exposed) = state(&id);
            value[slot]["encrypted"] = serde_json::json!(encrypted);
            value[slot]["exposed"] = serde_json::json!(exposed);
        }
    }
    if let Some(items) = value["profiles"].as_array_mut() {
        for item in items {
            if let Some(id) = item["id"].as_str().map(str::to_string) {
                let (encrypted, exposed) = state(&id);
                item["encrypted"] = serde_json::json!(encrypted);
                item["exposed"] = serde_json::json!(exposed);
            }
        }
    }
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
        if vault::is_encrypted(&catalog::root_for(&active.base, id)) {
            return Err(lost_lock());
        }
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
            let (target, root) = catalog::openable(&active.base, &id)?;
            let encrypted = vault::is_encrypted(&root);
            let folder = root.clone();
            let lock = tauri::async_runtime::spawn_blocking(move || {
                verify_password(&id, current.as_deref())?;
                if encrypted {
                    // The data key is wrapped again by the new password before the catalog changes.
                    let key = vault::unlock(&folder, current.as_deref().unwrap_or_default())?;
                    vault::rewrap_next(&folder, &key, &new, vault::ITERATIONS)?;
                }
                hash_password(&new).map(|lock| (id, lock))
            })
            .await
            .map_err(|_| "Operação interrompida.".to_string())??;
            catalog::set_lock(&active.base, &lock.0, Some(lock.1))?;
            if encrypted {
                vault::promote_next(&root)?;
            }
            answer(&format!(
                "Senha definida para “{}”. Ela será pedida para abrir, trocar, exportar ou excluir esse perfil. O catálogo guarda só um hash com sal, não a senha.",
                target.name
            ))
        }
        "remove_password" => {
            let id = parameter(&parameters, "id")?.to_string();
            let current = password(&parameters, "current")?.to_string();
            let (target, root) = catalog::openable(&active.base, &id)?;
            if vault::is_encrypted(&root) {
                return Err("Os arquivos desse perfil estão criptografados com a senha. Desative a criptografia antes de remover a senha.".into());
            }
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
            if vault::is_encrypted(&root) && !vault::is_unsealed(&root) {
                return Err("Os arquivos desse perfil estão criptografados e fechados. Abra o perfil (Trocar agora) para exportar.".into());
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
            let folder = catalog::root_for(&active.base, &id);
            tauri::async_runtime::spawn_blocking(move || {
                verify_password(&checked, secret.as_deref())?;
                // The vault cleanup needs the project list, so an encrypted profile opens first.
                if vault::is_encrypted(&folder) {
                    let key = vault::unlock(&folder, secret.as_deref().unwrap_or_default())?;
                    vault::unseal(&folder, false, &key)?;
                }
                Ok::<(), String>(())
            })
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
        "encrypt" => {
            if env::var_os("JARVIS_CORE_URL").is_some() {
                return Err("Com um core externo, a criptografia do perfil não protege os dados dele.".into());
            }
            let id = parameter(&parameters, "id")?.to_string();
            let secret = password(&parameters, "password")?.to_string();
            let (target, root) = catalog::openable(&active.base, &id)?;
            if catalog::lock_of(&active.base, &id)?.is_none() {
                return Err("Defina uma senha para o perfil antes de criptografar os arquivos.".into());
            }
            if vault::is_encrypted(&root) {
                return Err("Os arquivos desse perfil já estão criptografados.".into());
            }
            let open_now = is_open_session(&active, &id);
            let main = id == catalog::MAIN;
            let sealed = tauri::async_runtime::spawn_blocking(move || {
                verify_password(&id, Some(&secret))?;
                let key = vault::create_key(&root, &secret, vault::ITERATIONS)?;
                if open_now {
                    keep_key(&id, key)?;
                    return Ok(None);
                }
                match vault::seal(&root, main, &key) {
                    Ok(sealed) => Ok(Some(sealed)),
                    Err(error) => {
                        let _ = vault::disable(&root);
                        Err(format!("{error} A criptografia foi desfeita e a pasta ficou como estava."))
                    }
                }
            })
            .await
            .map_err(|_| "Operação interrompida.".to_string())??;
            answer(&match sealed {
                None => format!(
                    "Criptografia ativada para “{}”. Os arquivos serão criptografados quando você trocar de perfil ou fechar o Jarvis; até lá a pasta continua aberta. Sem a senha, os dados não voltam.",
                    target.name
                ),
                Some(sealed) => format!(
                    "Arquivos de “{}” criptografados ({} arquivo(s)){}. Eles são decifrados ao abrir o perfil com a senha; sem ela, os dados não voltam.",
                    target.name,
                    sealed.packed.files,
                    if sealed.leftovers > 0 { format!("; {} item(ns) não puderam ser apagados e continuam sem criptografia", sealed.leftovers) } else { String::new() }
                ),
            })
        }
        "decrypt" => {
            let id = parameter(&parameters, "id")?.to_string();
            let secret = password(&parameters, "password")?.to_string();
            let (target, root) = catalog::openable(&active.base, &id)?;
            if !vault::is_encrypted(&root) {
                return Err("Os arquivos desse perfil não estão criptografados.".into());
            }
            let open_now = is_open_session(&active, &id);
            let main = id == catalog::MAIN;
            let owner = id.clone();
            tauri::async_runtime::spawn_blocking(move || {
                verify_password(&id, Some(&secret))?;
                let key = vault::unlock(&root, &secret)?;
                if !open_now {
                    vault::unseal(&root, main, &key)?;
                }
                vault::disable(&root)
            })
            .await
            .map_err(|_| "Operação interrompida.".to_string())??;
            forget_key(&owner);
            answer(&format!(
                "Criptografia desativada para “{}”: os arquivos voltaram para a pasta do perfil sem criptografia, como antes.",
                target.name
            ))
        }
        _ => Err("Ação de perfil inválida.".into()),
    }
}
