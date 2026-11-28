//! Catálogo de perfis: pastas de dados separadas, escolhidas à mão e válidas só na
//! próxima abertura. Sem Tauri nem rede, para que os contratos sejam testáveis.
//!
//! O perfil Principal usa exatamente a pasta de sempre (nada é migrado ou copiado).
//! Os demais ficam em `<base>/profiles/<id>/`, com ID aleatório independente do nome.
//! O catálogo `<base>/profiles.json` guarda só nomes e a seleção da próxima abertura;
//! não contém segredos. Perfis não autorizam ações nem trocam de identidade sozinhos.
//! Um perfil pode ter senha (Fase 13b): o catálogo guarda só o hash scrypt com sal, calculado
//! e conferido por `jarvis_core.profile_auth`; a senha nunca é gravada.

use serde::{Deserialize, Serialize};
use std::collections::hash_map::RandomState;
use std::ffi::OsString;
use std::fs;
use std::hash::{BuildHasher, Hasher};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub const MAIN: &str = "main";
pub const MAIN_NAME: &str = "Principal";
const MAX_PROFILES: usize = 20;
const MAX_NAME: usize = 80;
const MAX_FILE: u64 = 64 * 1024;

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Profile {
    pub id: String,
    pub name: String,
    /// Set once a deletion has started: the profile can no longer be chosen or opened,
    /// and repeating the deletion finishes it.
    #[serde(default, skip_serializing_if = "is_false")]
    pub pending_delete: bool,
    /// Salted scrypt hash of the profile password; absent when the profile has none.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock: Option<Lock>,
}

/// What `jarvis_core.profile_auth` returns for a password: never the password itself.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Lock {
    pub alg: String,
    pub n: u32,
    pub r: u32,
    pub p: u32,
    pub salt: String,
    pub hash: String,
}

fn base64_of(value: &str, bytes: usize) -> bool {
    let length = bytes.div_ceil(3) * 4;
    value.len() == length
        && value.bytes().enumerate().all(|(index, byte)| {
            byte.is_ascii_alphanumeric()
                || byte == b'+'
                || byte == b'/'
                || (byte == b'=' && index >= length - 2)
        })
}

impl Lock {
    pub fn valid(&self) -> bool {
        self.alg == "scrypt"
            && (16_384..=1_048_576).contains(&self.n)
            && self.n.is_power_of_two()
            && self.r == 8
            && self.p == 1
            && base64_of(&self.salt, 16)
            && base64_of(&self.hash, 32)
    }
}

fn is_false(value: &bool) -> bool {
    !*value
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Catalog {
    pub version: u32,
    pub profiles: Vec<Profile>,
    pub next: String,
    /// Password of the Principal profile, which has no entry in `profiles`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub main_lock: Option<Lock>,
}

impl Default for Catalog {
    fn default() -> Self {
        Catalog {
            version: 1,
            profiles: Vec::new(),
            next: MAIN.to_string(),
            main_lock: None,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Entry {
    pub id: String,
    pub name: String,
    pub pending_delete: bool,
    pub locked: bool,
}

#[derive(Debug, Serialize)]
pub struct View {
    pub active: Entry,
    pub next: Entry,
    pub profiles: Vec<Entry>,
}

/// Same rule the core and the voice settings already used: an explicit absolute
/// `JARVIS_DATA_DIR` wins, otherwise `.jarvis3` in the user's home.
pub fn base_dir(data_dir: Option<OsString>, home: Option<OsString>) -> Result<PathBuf, String> {
    let root = match data_dir.filter(|value| !value.is_empty()) {
        Some(value) => PathBuf::from(value),
        None => PathBuf::from(home.ok_or("Diretório do usuário indisponível.")?).join(".jarvis3"),
    };
    if !root.is_absolute() {
        return Err("Diretório de dados deve ser absoluto.".into());
    }
    Ok(root)
}

pub fn catalog_path(base: &Path) -> PathBuf {
    base.join("profiles.json")
}

pub fn root_for(base: &Path, id: &str) -> PathBuf {
    if id == MAIN {
        base.to_path_buf()
    } else {
        base.join("profiles").join(id)
    }
}

fn valid_id(id: &str) -> bool {
    id.len() == 16
        && id
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

pub fn clean_name(raw: &str) -> Result<String, String> {
    let name = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    let count = name.chars().count();
    if count == 0 || count > MAX_NAME || name.chars().any(|c| c.is_control()) {
        return Err(
            "O nome do perfil deve ter de 1 a 80 caracteres, sem caracteres de controle.".into(),
        );
    }
    if name.to_lowercase() == MAIN_NAME.to_lowercase() {
        return Err("Esse nome é reservado ao perfil Principal.".into());
    }
    Ok(name)
}

fn validate(catalog: &Catalog) -> Result<(), String> {
    let invalid = || {
        "Catálogo de perfis inválido; nada foi alterado. Corrija ou remova profiles.json."
            .to_string()
    };
    if catalog.version != 1 || catalog.profiles.len() > MAX_PROFILES {
        return Err(invalid());
    }
    if catalog
        .main_lock
        .iter()
        .chain(catalog.profiles.iter().filter_map(|profile| profile.lock.as_ref()))
        .any(|lock| !lock.valid())
    {
        return Err(invalid());
    }
    let mut names: Vec<String> = Vec::new();
    for (index, profile) in catalog.profiles.iter().enumerate() {
        let name = clean_name(&profile.name).map_err(|_| invalid())?;
        let folded = name.to_lowercase();
        if !valid_id(&profile.id)
            || name != profile.name
            || names.contains(&folded)
            || catalog.profiles[..index]
                .iter()
                .any(|other| other.id == profile.id)
        {
            return Err(invalid());
        }
        names.push(folded);
    }
    if catalog.next != MAIN
        && !catalog
            .profiles
            .iter()
            .any(|profile| profile.id == catalog.next && !profile.pending_delete)
    {
        return Err(invalid());
    }
    Ok(())
}

pub fn load(base: &Path) -> Result<Catalog, String> {
    let path = catalog_path(base);
    let meta = match fs::symlink_metadata(&path) {
        Ok(meta) => meta,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Catalog::default()),
        Err(_) => return Err("Não foi possível ler o catálogo de perfis.".into()),
    };
    if meta.file_type().is_symlink() || !meta.is_file() || meta.len() > MAX_FILE {
        return Err("Catálogo de perfis inválido; nada foi alterado.".into());
    }
    let bytes =
        fs::read(&path).map_err(|_| "Não foi possível ler o catálogo de perfis.".to_string())?;
    let catalog: Catalog = serde_json::from_slice(&bytes).map_err(|_| {
        "Catálogo de perfis inválido; nada foi alterado. Corrija ou remova profiles.json."
            .to_string()
    })?;
    validate(&catalog)?;
    Ok(catalog)
}

pub fn save(base: &Path, catalog: &Catalog) -> Result<(), String> {
    validate(catalog)?;
    fs::create_dir_all(base).map_err(|_| "Não foi possível criar a pasta de dados.".to_string())?;
    let path = catalog_path(base);
    let temporary = path.with_extension("json.tmp");
    if fs::symlink_metadata(&temporary)
        .map(|meta| meta.file_type().is_symlink())
        .unwrap_or(false)
    {
        return Err("Arquivo temporário de perfis inválido.".into());
    }
    let bytes = serde_json::to_vec_pretty(catalog).map_err(|_| "Catálogo inválido.".to_string())?;
    fs::write(&temporary, bytes)
        .map_err(|_| "Não foi possível gravar o catálogo de perfis.".to_string())?;
    fs::rename(&temporary, &path)
        .map_err(|_| "Não foi possível gravar o catálogo de perfis.".to_string())
}

pub fn new_id() -> String {
    let mut hasher = RandomState::new().build_hasher();
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|elapsed| elapsed.as_nanos())
        .unwrap_or(0);
    hasher.write_u128(nanos);
    hasher.write_u32(std::process::id());
    format!("{:016x}", hasher.finish())
}

/// The profile this process runs as. A missing folder for the chosen profile stops
/// the start instead of silently falling back to another person's data.
pub fn active(base: &Path) -> Result<(String, PathBuf), String> {
    let catalog = load(base)?;
    let root = root_for(base, &catalog.next);
    if catalog.next != MAIN {
        match fs::symlink_metadata(&root) {
            Ok(meta) if meta.is_dir() && !meta.file_type().is_symlink() => {}
            _ => return Err("A pasta do perfil escolhido não foi encontrada; nenhum outro perfil foi usado. Restaure a pasta ou escolha outro perfil removendo profiles.json.".into()),
        }
    }
    Ok((catalog.next, root))
}

fn to_entry(profile: &Profile) -> Entry {
    Entry {
        id: profile.id.clone(),
        name: profile.name.clone(),
        pending_delete: profile.pending_delete,
        locked: profile.lock.is_some(),
    }
}

fn main_entry(catalog: &Catalog) -> Entry {
    Entry {
        id: MAIN.into(),
        name: MAIN_NAME.into(),
        pending_delete: false,
        locked: catalog.main_lock.is_some(),
    }
}

fn entry(catalog: &Catalog, id: &str) -> Entry {
    if id == MAIN {
        return main_entry(catalog);
    }
    catalog
        .profiles
        .iter()
        .find(|profile| profile.id == id)
        .map(to_entry)
        .unwrap_or(Entry {
            id: id.into(),
            name: "Perfil desconhecido".into(),
            pending_delete: false,
            locked: false,
        })
}

/// The password hash of a profile, if it has one.
pub fn lock_of(base: &Path, id: &str) -> Result<Option<Lock>, String> {
    let catalog = load(base)?;
    if id == MAIN {
        return Ok(catalog.main_lock);
    }
    catalog
        .profiles
        .into_iter()
        .find(|profile| profile.id == id)
        .map(|profile| profile.lock)
        .ok_or_else(|| "Perfil inexistente.".to_string())
}

/// Sets or removes a profile password hash. The caller checks the current password first.
pub fn set_lock(base: &Path, id: &str, lock: Option<Lock>) -> Result<Entry, String> {
    if lock.as_ref().is_some_and(|value| !value.valid()) {
        return Err("Proteção do perfil inválida.".into());
    }
    let mut catalog = load(base)?;
    if id == MAIN {
        catalog.main_lock = lock;
    } else {
        let profile = catalog
            .profiles
            .iter_mut()
            .find(|profile| profile.id == id && !profile.pending_delete)
            .ok_or_else(|| "Perfil inexistente ou em exclusão.".to_string())?;
        profile.lock = lock;
    }
    save(base, &catalog)?;
    Ok(entry(&catalog, id))
}

/// Folder of a profile that can be opened now: listed, not being deleted, folder present.
pub fn openable(base: &Path, id: &str) -> Result<(Entry, PathBuf), String> {
    let catalog = load(base)?;
    if id != MAIN
        && !catalog
            .profiles
            .iter()
            .any(|profile| profile.id == id && !profile.pending_delete)
    {
        return Err("Perfil inexistente ou em exclusão.".into());
    }
    let root = root_for(base, id);
    if id != MAIN {
        match fs::symlink_metadata(&root) {
            Ok(meta) if meta.is_dir() && !meta.file_type().is_symlink() => {}
            _ => return Err("A pasta desse perfil não foi encontrada.".into()),
        }
    }
    Ok((entry(&catalog, id), root))
}

pub fn view(base: &Path, active_id: &str) -> Result<View, String> {
    let catalog = load(base)?;
    let mut profiles = vec![main_entry(&catalog)];
    profiles.extend(catalog.profiles.iter().map(to_entry));
    Ok(View {
        active: entry(&catalog, active_id),
        next: entry(&catalog, &catalog.next),
        profiles,
    })
}

/// Creates an empty profile folder; nothing is copied from another profile.
pub fn create(base: &Path, raw_name: &str) -> Result<Entry, String> {
    let name = clean_name(raw_name)?;
    let mut catalog = load(base)?;
    if catalog.profiles.len() >= MAX_PROFILES {
        return Err("Limite de 20 perfis atingido.".into());
    }
    if catalog
        .profiles
        .iter()
        .any(|profile| profile.name.to_lowercase() == name.to_lowercase())
    {
        return Err("Já existe um perfil com esse nome.".into());
    }
    let mut id = new_id();
    for _ in 0..8 {
        if !catalog.profiles.iter().any(|profile| profile.id == id) && !root_for(base, &id).exists()
        {
            break;
        }
        id = new_id();
    }
    if catalog.profiles.iter().any(|profile| profile.id == id) || root_for(base, &id).exists() {
        return Err("Não foi possível gerar um identificador de perfil livre.".into());
    }
    let folder = root_for(base, &id);
    let parent = base.join("profiles");
    if fs::symlink_metadata(&parent)
        .map(|meta| meta.file_type().is_symlink())
        .unwrap_or(false)
    {
        return Err("Pasta de perfis inválida.".into());
    }
    fs::create_dir_all(&folder)
        .map_err(|_| "Não foi possível criar a pasta do perfil.".to_string())?;
    catalog.profiles.push(Profile {
        id: id.clone(),
        name: name.clone(),
        pending_delete: false,
        lock: None,
    });
    if let Err(error) = save(base, &catalog) {
        let _ = fs::remove_dir(&folder); // empty folder only; never touches data
        return Err(error);
    }
    Ok(Entry {
        id,
        name,
        pending_delete: false,
        locked: false,
    })
}

/// Chooses the profile for the NEXT start. The running session keeps its own.
pub fn select(base: &Path, id: &str) -> Result<Entry, String> {
    let mut catalog = load(base)?;
    if id != MAIN && !catalog.profiles.iter().any(|profile| profile.id == id) {
        return Err("Perfil inexistente.".into());
    }
    if catalog
        .profiles
        .iter()
        .any(|profile| profile.id == id && profile.pending_delete)
    {
        return Err("Esse perfil está em exclusão e não pode ser escolhido.".into());
    }
    if id != MAIN {
        let root = root_for(base, id);
        match fs::symlink_metadata(&root) {
            Ok(meta) if meta.is_dir() && !meta.file_type().is_symlink() => {}
            _ => {
                return Err(
                    "A pasta desse perfil não foi encontrada; ele não pode ser escolhido.".into(),
                )
            }
        }
    }
    catalog.next = id.to_string();
    save(base, &catalog)?;
    Ok(entry(&catalog, id))
}

/// Refusals that need no side effect: the Principal, the profile this process runs as and
/// the one chosen for the next start can never be deleted. Run before touching the vault.
pub fn check_deletable(base: &Path, id: &str, active_id: &str) -> Result<Entry, String> {
    let catalog = load(base)?;
    if id == MAIN {
        return Err("O perfil Principal não pode ser excluído.".into());
    }
    if id == active_id {
        return Err(
            "O perfil em uso não pode ser excluído. Feche o Jarvis e abra outro perfil primeiro."
                .into(),
        );
    }
    if id == catalog.next {
        return Err(
            "Esse perfil está escolhido para a próxima abertura. Escolha outro antes de excluir."
                .into(),
        );
    }
    catalog
        .profiles
        .iter()
        .find(|profile| profile.id == id)
        .map(to_entry)
        .ok_or_else(|| "Perfil inexistente.".to_string())
}

/// Starts a deletion: from here on the profile can no longer be chosen. Repeating is fine.
pub fn begin_delete(base: &Path, id: &str, active_id: &str) -> Result<Entry, String> {
    check_deletable(base, id, active_id)?;
    let mut catalog = load(base)?;
    let profile = catalog
        .profiles
        .iter_mut()
        .find(|profile| profile.id == id)
        .ok_or_else(|| "Perfil inexistente.".to_string())?;
    profile.pending_delete = true;
    let chosen = to_entry(profile);
    save(base, &catalog)?;
    Ok(chosen)
}

/// Removes the folder (only the exact `<base>/profiles/<id>`, never through a link) and
/// then the catalog entry. Only runs for a profile whose deletion already started.
pub fn finish_delete(base: &Path, id: &str) -> Result<(), String> {
    let mut catalog = load(base)?;
    let position = catalog
        .profiles
        .iter()
        .position(|profile| profile.id == id && profile.pending_delete)
        .ok_or_else(|| "A exclusão desse perfil não foi iniciada.".to_string())?;
    if !valid_id(id) {
        return Err("Identificador de perfil inválido.".into());
    }
    let folder = root_for(base, id);
    if folder != base.join("profiles").join(id) {
        return Err("Pasta de perfil inesperada; nada foi apagado.".into());
    }
    match fs::symlink_metadata(&folder) {
        Ok(meta) if meta.is_dir() && !meta.file_type().is_symlink() => {
            fs::remove_dir_all(&folder).map_err(|_| {
                "Não foi possível remover todos os arquivos do perfil; repita Excluir para concluir.".to_string()
            })?;
            if folder.exists() {
                return Err("Restaram arquivos do perfil; repita Excluir para concluir.".into());
            }
        }
        Ok(_) => return Err("A pasta do perfil não é uma pasta comum; nada foi apagado.".into()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(_) => {
            return Err("Não foi possível conferir a pasta do perfil; nada foi apagado.".into())
        }
    }
    catalog.profiles.remove(position);
    save(base, &catalog)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!("jarvis-profiles-{label}-{}", new_id()));
        fs::create_dir_all(&path).unwrap();
        path
    }

    #[test]
    fn base_dir_follows_the_existing_rule() {
        let home = Some(OsString::from(if cfg!(windows) {
            "C:\\Users\\a"
        } else {
            "/home/a"
        }));
        let absolute = if cfg!(windows) { "C:\\dados" } else { "/dados" };
        assert_eq!(
            base_dir(Some(OsString::from(absolute)), home.clone()).unwrap(),
            PathBuf::from(absolute)
        );
        assert!(base_dir(None, home.clone()).unwrap().ends_with(".jarvis3"));
        assert!(base_dir(Some(OsString::new()), home.clone())
            .unwrap()
            .ends_with(".jarvis3"));
        assert!(base_dir(Some(OsString::from("relativo")), home).is_err());
        assert!(base_dir(None, None).is_err());
    }

    #[test]
    fn names_are_trimmed_bounded_unique_and_never_reserved() {
        assert_eq!(clean_name("  Ana   Maria ").unwrap(), "Ana Maria");
        assert!(clean_name("").is_err() && clean_name("   ").is_err());
        assert!(clean_name(&"x".repeat(81)).is_err());
        assert!(clean_name(&"x".repeat(80)).is_ok());
        assert!(clean_name("a\u{0}b").is_err() && clean_name("a\u{7}b").is_err());
        assert!(clean_name("principal").is_err() && clean_name("PRINCIPAL").is_err());
    }

    #[test]
    fn a_missing_catalog_means_the_main_profile_with_the_old_folder() {
        let base = temp("main");
        assert_eq!(load(&base).unwrap(), Catalog::default());
        let (id, root) = active(&base).unwrap();
        assert_eq!((id.as_str(), root), (MAIN, base.clone()));
        assert!(
            !catalog_path(&base).exists(),
            "reading must not create files"
        );
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn create_starts_empty_and_is_only_selected_for_the_next_start() {
        let base = temp("create");
        fs::write(base.join("voice-settings.json"), "{}").unwrap();
        let created = create(&base, "  Ana ").unwrap();
        assert_eq!(created.name, "Ana");
        assert!(valid_id(&created.id));
        let folder = root_for(&base, &created.id);
        assert!(folder.is_dir());
        assert_eq!(
            fs::read_dir(&folder).unwrap().count(),
            0,
            "nothing is copied from Principal"
        );
        assert_eq!(load(&base).unwrap().next, MAIN, "creating does not select");
        assert_eq!(active(&base).unwrap().0, MAIN);
        select(&base, &created.id).unwrap();
        let (id, root) = active(&base).unwrap();
        assert_eq!((id, root), (created.id.clone(), folder));
        assert!(
            base.join("voice-settings.json").exists(),
            "Principal data untouched"
        );
        let view = view(&base, MAIN).unwrap();
        assert_eq!(
            (view.active.name.as_str(), view.next.name.as_str()),
            ("Principal", "Ana")
        );
        assert_eq!(view.profiles.len(), 2);
        select(&base, MAIN).unwrap();
        assert_eq!(active(&base).unwrap().1, base);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn duplicates_limits_and_unknown_ids_are_refused_without_changes() {
        let base = temp("limits");
        create(&base, "Ana").unwrap();
        assert!(create(&base, "ana").is_err());
        assert!(create(&base, "Principal").is_err());
        assert!(select(&base, "0123456789abcdef").is_err());
        assert!(select(&base, "../etc").is_err());
        for index in 0..(MAX_PROFILES - 1) {
            create(&base, &format!("Pessoa {index}")).unwrap();
        }
        assert_eq!(load(&base).unwrap().profiles.len(), MAX_PROFILES);
        assert!(create(&base, "Excedente").is_err());
        assert_eq!(
            fs::read_dir(base.join("profiles")).unwrap().count(),
            MAX_PROFILES
        );
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_corrupt_catalog_or_missing_folder_stops_instead_of_picking_another_profile() {
        let base = temp("corrupt");
        for bad in [
            "not json",
            "{\"version\":2,\"profiles\":[],\"next\":\"main\"}",
            "{\"version\":1,\"profiles\":[],\"next\":\"0123456789abcdef\"}",
            "{\"version\":1,\"profiles\":[],\"next\":\"main\",\"extra\":1}",
            "{\"version\":1,\"profiles\":[{\"id\":\"../../etc/passwd\",\"name\":\"X\"}],\"next\":\"main\"}",
            "{\"version\":1,\"profiles\":[{\"id\":\"0123456789abcdef\",\"name\":\"  X \"}],\"next\":\"main\"}",
            "{\"version\":1,\"profiles\":[{\"id\":\"0123456789abcdef\",\"name\":\"A\"},{\"id\":\"0123456789abcdef\",\"name\":\"B\"}],\"next\":\"main\"}",
            "{\"version\":1,\"profiles\":[{\"id\":\"0123456789abcdef\",\"name\":\"A\"},{\"id\":\"fedcba9876543210\",\"name\":\"a\"}],\"next\":\"main\"}",
        ] {
            fs::write(catalog_path(&base), bad).unwrap();
            assert!(load(&base).is_err(), "{bad}");
            assert!(active(&base).is_err(), "{bad}");
            assert!(create(&base, "Novo").is_err(), "{bad}");
        }
        fs::write(catalog_path(&base), vec![b' '; (MAX_FILE + 1) as usize]).unwrap();
        assert!(load(&base).is_err());
        fs::remove_file(catalog_path(&base)).unwrap();
        let created = create(&base, "Ana").unwrap();
        select(&base, &created.id).unwrap();
        fs::remove_dir_all(root_for(&base, &created.id)).unwrap();
        assert!(active(&base)
            .unwrap_err()
            .contains("nenhum outro perfil foi usado"));
        assert!(select(&base, &created.id).is_err());
        fs::remove_dir_all(base).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn symlinked_catalogs_and_folders_are_refused() {
        let base = temp("symlink");
        let outside = temp("outside");
        fs::write(
            outside.join("real.json"),
            "{\"version\":1,\"profiles\":[],\"next\":\"main\"}",
        )
        .unwrap();
        std::os::unix::fs::symlink(outside.join("real.json"), catalog_path(&base)).unwrap();
        assert!(load(&base).is_err());
        fs::remove_file(catalog_path(&base)).unwrap();
        let created = create(&base, "Ana").unwrap();
        select(&base, &created.id).unwrap();
        let folder = root_for(&base, &created.id);
        fs::remove_dir(&folder).unwrap();
        std::os::unix::fs::symlink(&outside, &folder).unwrap();
        assert!(active(&base).is_err());
        fs::remove_dir_all(base).unwrap();
        fs::remove_dir_all(outside).unwrap();
    }

    #[test]
    fn deletion_refuses_the_main_the_running_and_the_next_profile() {
        let base = temp("delete-refuse");
        let ana = create(&base, "Ana").unwrap();
        let bia = create(&base, "Bia").unwrap();
        assert!(begin_delete(&base, MAIN, &ana.id)
            .unwrap_err()
            .contains("Principal"));
        assert!(begin_delete(&base, &ana.id, &ana.id)
            .unwrap_err()
            .contains("em uso"));
        select(&base, &bia.id).unwrap();
        assert!(begin_delete(&base, &bia.id, MAIN)
            .unwrap_err()
            .contains("próxima abertura"));
        assert!(begin_delete(&base, "0123456789abcdef", MAIN).is_err());
        assert!(begin_delete(&base, "../x", MAIN).is_err());
        assert_eq!(load(&base).unwrap().profiles.len(), 2);
        assert!(load(&base)
            .unwrap()
            .profiles
            .iter()
            .all(|profile| !profile.pending_delete));
        assert!(root_for(&base, &ana.id).is_dir() && root_for(&base, &bia.id).is_dir());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_pending_profile_cannot_be_chosen_or_opened_and_repeating_finishes_it() {
        let base = temp("delete-flow");
        let ana = create(&base, "Ana").unwrap();
        let keep = create(&base, "Bia").unwrap();
        let folder = root_for(&base, &ana.id);
        fs::create_dir_all(folder.join("projects/personal/notes")).unwrap();
        fs::write(folder.join("projects/personal/notes/n.txt"), "x").unwrap();
        fs::write(root_for(&base, &keep.id).join("dados.txt"), "fica").unwrap();
        fs::write(base.join("principal.txt"), "fica").unwrap();
        let started = begin_delete(&base, &ana.id, MAIN).unwrap();
        assert!(started.pending_delete);
        assert!(folder.exists(), "starting never removes data");
        assert!(select(&base, &ana.id).unwrap_err().contains("em exclusão"));
        assert!(view(&base, MAIN)
            .unwrap()
            .profiles
            .iter()
            .any(|entry| entry.id == ana.id && entry.pending_delete));
        assert!(
            begin_delete(&base, &ana.id, MAIN).is_ok(),
            "repeating is allowed"
        );
        finish_delete(&base, &ana.id).unwrap();
        assert!(!folder.exists());
        assert_eq!(load(&base).unwrap().profiles.len(), 1);
        assert_eq!(
            fs::read_to_string(root_for(&base, &keep.id).join("dados.txt")).unwrap(),
            "fica"
        );
        assert_eq!(
            fs::read_to_string(base.join("principal.txt")).unwrap(),
            "fica"
        );
        assert!(
            finish_delete(&base, &ana.id).is_err(),
            "nothing left to finish"
        );
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn finishing_requires_a_started_deletion_and_survives_an_already_missing_folder() {
        let base = temp("delete-finish");
        let ana = create(&base, "Ana").unwrap();
        assert!(finish_delete(&base, &ana.id)
            .unwrap_err()
            .contains("não foi iniciada"));
        assert!(root_for(&base, &ana.id).exists());
        begin_delete(&base, &ana.id, MAIN).unwrap();
        fs::remove_dir_all(root_for(&base, &ana.id)).unwrap(); // crashed after removing the folder
        finish_delete(&base, &ana.id).unwrap();
        assert!(load(&base).unwrap().profiles.is_empty());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_pending_profile_cannot_be_the_next_one_and_old_catalogs_still_load() {
        let base = temp("delete-compat");
        fs::write(
            catalog_path(&base),
            "{\"version\":1,\"profiles\":[{\"id\":\"0123456789abcdef\",\"name\":\"Ana\"}],\"next\":\"0123456789abcdef\"}",
        )
        .unwrap();
        assert!(
            !load(&base).unwrap().profiles[0].pending_delete,
            "files without the field keep working"
        );
        fs::write(
            catalog_path(&base),
            "{\"version\":1,\"profiles\":[{\"id\":\"0123456789abcdef\",\"name\":\"Ana\",\"pending_delete\":true}],\"next\":\"0123456789abcdef\"}",
        )
        .unwrap();
        assert!(load(&base).is_err());
        assert!(active(&base).is_err());
        fs::remove_dir_all(base).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn finishing_never_follows_a_link_out_of_the_profiles_folder() {
        let base = temp("delete-link");
        let outside = temp("delete-outside");
        fs::write(outside.join("precioso.txt"), "nao apagar").unwrap();
        let ana = create(&base, "Ana").unwrap();
        begin_delete(&base, &ana.id, MAIN).unwrap();
        let folder = root_for(&base, &ana.id);
        fs::remove_dir(&folder).unwrap();
        std::os::unix::fs::symlink(&outside, &folder).unwrap();
        assert!(finish_delete(&base, &ana.id).is_err());
        assert!(outside.join("precioso.txt").exists());
        assert_eq!(
            load(&base).unwrap().profiles.len(),
            1,
            "entry kept so it can be retried"
        );
        fs::remove_file(&folder).unwrap();
        fs::remove_dir_all(base).unwrap();
        fs::remove_dir_all(outside).unwrap();
    }

    #[test]
    fn ids_are_sixteen_lowercase_hex_characters_and_not_repeated() {
        let ids: Vec<String> = (0..50).map(|_| new_id()).collect();
        assert!(ids.iter().all(|id| valid_id(id)));
        let mut sorted = ids.clone();
        sorted.sort();
        sorted.dedup();
        assert_eq!(sorted.len(), ids.len());
    }

    fn sample_lock() -> Lock {
        Lock {
            alg: "scrypt".into(),
            n: 32_768,
            r: 8,
            p: 1,
            salt: "AAAAAAAAAAAAAAAAAAAAAA==".into(),
            hash: "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=".into(),
        }
    }

    #[test]
    fn a_password_is_kept_only_as_a_valid_hash_and_old_catalogs_still_load() {
        let base = temp("locks");
        let ana = create(&base, "Ana").unwrap();
        assert!(!ana.locked);
        let locked = set_lock(&base, &ana.id, Some(sample_lock())).unwrap();
        assert!(locked.locked);
        assert_eq!(lock_of(&base, &ana.id).unwrap(), Some(sample_lock()));
        assert!(set_lock(&base, MAIN, Some(sample_lock())).unwrap().locked);
        let view = view(&base, MAIN).unwrap();
        assert!(view.active.locked && view.profiles.iter().all(|entry| entry.locked));
        let text = fs::read_to_string(catalog_path(&base)).unwrap();
        assert!(text.contains("\"main_lock\"") && text.contains("\"scrypt\""));
        for bad in [
            Lock { alg: "md5".into(), ..sample_lock() },
            Lock { n: 1024, ..sample_lock() },
            Lock { n: 40_000, ..sample_lock() },
            Lock { r: 1, ..sample_lock() },
            Lock { salt: "curto".into(), ..sample_lock() },
            Lock { hash: "!".repeat(44), ..sample_lock() },
        ] {
            assert!(set_lock(&base, &ana.id, Some(bad)).is_err());
        }
        assert!(!set_lock(&base, &ana.id, None).unwrap().locked);
        assert_eq!(lock_of(&base, &ana.id).unwrap(), None);
        assert!(!fs::read_to_string(catalog_path(&base)).unwrap().contains("\"lock\""));
        // A hand-edited lock that is not a valid hash stops the start, like any broken catalog.
        fs::write(
            catalog_path(&base),
            "{\"version\":1,\"profiles\":[],\"next\":\"main\",\"main_lock\":{\"alg\":\"scrypt\",\"n\":32768,\"r\":8,\"p\":1,\"salt\":\"x\",\"hash\":\"y\"}}",
        )
        .unwrap();
        assert!(load(&base).is_err());
        fs::write(catalog_path(&base), "{\"version\":1,\"profiles\":[],\"next\":\"main\"}").unwrap();
        assert_eq!(lock_of(&base, MAIN).unwrap(), None);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn only_listed_profiles_with_a_folder_can_be_opened_now() {
        let base = temp("openable");
        let ana = create(&base, "Ana").unwrap();
        assert_eq!(openable(&base, &ana.id).unwrap().1, root_for(&base, &ana.id));
        assert_eq!(openable(&base, MAIN).unwrap().1, base);
        assert!(openable(&base, "0123456789abcdef").is_err());
        fs::remove_dir(root_for(&base, &ana.id)).unwrap();
        assert!(openable(&base, &ana.id).is_err());
        fs::remove_dir_all(base).unwrap();
    }
}
