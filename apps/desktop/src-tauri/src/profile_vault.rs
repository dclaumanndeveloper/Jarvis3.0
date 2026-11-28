//! Criptografia em repouso da pasta de um perfil (Fase 16.6).
//!
//! Um perfil com senha pode guardar seus arquivos criptografados quando não está aberto:
//!
//! * Uma **chave de dados** aleatória de 256 bits cifra tudo. Ela fica em
//!   `<pasta>/.jarvis-vault/key.json`, embrulhada (AES-256-GCM) por uma chave derivada da senha
//!   com PBKDF2-HMAC-SHA256 (600.000 iterações, sal de 16 bytes). Trocar a senha só reembrulha a
//!   chave; os dados não são cifrados de novo.
//! * Fechar o perfil (trocar de perfil ou sair do Jarvis) empacota a pasta inteira em
//!   `data.bin`: cabeçalho com sal novo, uma subchave por gravação (HKDF-SHA256) e blocos de 1 MiB
//!   em AES-256-GCM com contador e marca de último bloco no nonce, o que barra troca, corte e
//!   alteração de blocos. O arquivo novo é **decifrado e conferido** (SHA-256 do conteúdo) antes
//!   de substituir o anterior, que fica como `data.bin.prev`; só então a cópia aberta é apagada.
//! * Abrir o perfil decifra em uma pasta temporária e só depois move os arquivos para o lugar,
//!   marcando a pasta com `.jarvis-unsealed`. Essa marca diz que a cópia aberta é a verdadeira:
//!   se o Jarvis cair, a próxima abertura usa a cópia aberta (que ficou sem criptografia até lá).
//!   Sem a marca, o cofre manda e qualquer resto sem criptografia é descartado.
//!
//! Ficam sempre fora (sem criptografia): o próprio cofre, modelos baixados (`models/`),
//! instaladores de atualização (`updates/`) e, no Principal, o catálogo de perfis, as outras
//! pastas de perfil e as preferências e arquivos de voz, que são do computador. Links
//! simbólicos dentro da pasta fazem a criptografia ser recusada.
//!
//! Apagar a cópia aberta é uma remoção comum: em SSD ou com backup do sistema, restos podem
//! continuar no disco. Sem a senha, nada volta: não há recuperação.

use ring::aead::{Aad, LessSafeKey, Nonce, UnboundKey, AES_256_GCM};
use ring::digest::{self, SHA256};
use ring::hkdf::{self, HKDF_SHA256};
use ring::pbkdf2::{self, PBKDF2_HMAC_SHA256};
use ring::rand::{SecureRandom, SystemRandom};
use serde::{Deserialize, Serialize};
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, BufWriter, Read, Write};
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};

pub const VAULT: &str = ".jarvis-vault";
pub const MARKER: &str = ".jarvis-unsealed";
const STAGING: &str = ".jarvis-unseal-staging";
const KEY_FILE: &str = "key.json";
const KEY_NEXT: &str = "key.json.next";
const DATA: &str = "data.bin";
const DATA_NEW: &str = "data.bin.new";
const DATA_PREV: &str = "data.bin.prev";
const DATA_DAMAGED: &str = "data.bin.damaged";
const MAGIC: &[u8; 8] = b"JRVSVLT1";
const KEY_AAD: &[u8] = b"jarvis-profile-key-v1";
const DATA_INFO: &[u8] = b"jarvis-profile-data-v1";
pub const ITERATIONS: u32 = 600_000;
#[cfg(not(test))]
const MIN_ITERATIONS: u32 = 100_000;
#[cfg(test)]
const MIN_ITERATIONS: u32 = 1;
const MAX_ITERATIONS: u32 = 10_000_000;
const CHUNK: usize = 1 << 20;
const MAX_PATH: usize = 4096;
const MAX_KEY_FILE: u64 = 4096;
/// Top-level names never packed, in every profile.
const ALWAYS_PLAIN: [&str; 5] = [VAULT, MARKER, STAGING, "models", "updates"];

fn fail(message: &str) -> String {
    message.to_string()
}

/// Top-level names that stay outside the vault. The Principal's folder also holds the profile
/// catalog, the other profiles and the voice files of the computer.
pub fn stays_plain(name: &str, main: bool) -> bool {
    let lower = name.to_ascii_lowercase();
    ALWAYS_PLAIN.iter().any(|item| lower == *item)
        || (main
            && (lower == "profiles"
                || lower.starts_with("profiles.json")
                || lower.starts_with("voice-settings")
                || lower == "voice-assets"))
}

/// The data key of one profile, wiped when dropped.
pub struct DataKey([u8; 32]);

impl Drop for DataKey {
    fn drop(&mut self) {
        self.0.fill(0);
        std::sync::atomic::compiler_fence(std::sync::atomic::Ordering::SeqCst);
    }
}

fn random(bytes: &mut [u8]) -> Result<(), String> {
    SystemRandom::new()
        .fill(bytes)
        .map_err(|_| fail("Gerador aleatório do sistema indisponível; nada foi alterado."))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn unhex(text: &str, size: usize) -> Result<Vec<u8>, String> {
    if text.len() != size * 2 || !text.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err(fail("Chave do perfil inválida."));
    }
    (0..size)
        .map(|index| u8::from_str_radix(&text[index * 2..index * 2 + 2], 16))
        .collect::<Result<_, _>>()
        .map_err(|_| fail("Chave do perfil inválida."))
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct KeyFile {
    version: u32,
    kdf: String,
    iterations: u32,
    salt: String,
    nonce: String,
    wrapped: String,
}

fn password_key(password: &str, salt: &[u8], iterations: u32) -> Result<LessSafeKey, String> {
    let rounds = NonZeroU32::new(iterations).ok_or_else(|| fail("Chave do perfil inválida."))?;
    let mut derived = [0u8; 32];
    pbkdf2::derive(PBKDF2_HMAC_SHA256, rounds, salt, password.as_bytes(), &mut derived);
    let key = UnboundKey::new(&AES_256_GCM, &derived).map_err(|_| fail("Chave do perfil inválida."));
    derived.fill(0);
    Ok(LessSafeKey::new(key?))
}

fn wrap(key: &DataKey, password: &str, iterations: u32) -> Result<Vec<u8>, String> {
    let mut salt = [0u8; 16];
    let mut nonce = [0u8; 12];
    random(&mut salt)?;
    random(&mut nonce)?;
    let mut sealed = key.0.to_vec();
    password_key(password, &salt, iterations)?
        .seal_in_place_append_tag(Nonce::assume_unique_for_key(nonce), Aad::from(KEY_AAD), &mut sealed)
        .map_err(|_| fail("Não foi possível proteger a chave do perfil."))?;
    let file = KeyFile {
        version: 1,
        kdf: "pbkdf2-hmac-sha256".into(),
        iterations,
        salt: hex(&salt),
        nonce: hex(&nonce),
        wrapped: hex(&sealed),
    };
    serde_json::to_vec_pretty(&file).map_err(|_| fail("Não foi possível proteger a chave do perfil."))
}

/// `Ok(None)` means a wrong password; `Err` a damaged or foreign key file.
fn unwrap_file(path: &Path, password: &str) -> Result<Option<DataKey>, String> {
    let meta = fs::symlink_metadata(path).map_err(|_| fail("Chave do perfil ausente."))?;
    if !meta.is_file() || meta.file_type().is_symlink() || meta.len() > MAX_KEY_FILE {
        return Err(fail("Chave do perfil inválida."));
    }
    let bytes = fs::read(path).map_err(|_| fail("Não foi possível ler a chave do perfil."))?;
    let file: KeyFile =
        serde_json::from_slice(&bytes).map_err(|_| fail("Chave do perfil inválida."))?;
    if file.version != 1
        || file.kdf != "pbkdf2-hmac-sha256"
        || !(MIN_ITERATIONS..=MAX_ITERATIONS).contains(&file.iterations)
    {
        return Err(fail("Chave do perfil inválida."));
    }
    let salt = unhex(&file.salt, 16)?;
    let nonce: [u8; 12] = unhex(&file.nonce, 12)?
        .try_into()
        .map_err(|_| fail("Chave do perfil inválida."))?;
    let mut sealed = unhex(&file.wrapped, 48)?;
    let key = password_key(password, &salt, file.iterations)?;
    let Ok(plain) =
        key.open_in_place(Nonce::assume_unique_for_key(nonce), Aad::from(KEY_AAD), &mut sealed)
    else {
        return Ok(None);
    };
    let mut data = [0u8; 32];
    data.copy_from_slice(plain);
    sealed.fill(0);
    Ok(Some(DataKey(data)))
}

fn write_atomically(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let temporary = path.with_extension("tmp");
    let result = (|| -> io::Result<()> {
        let mut file = File::create(&temporary)?;
        file.write_all(bytes)?;
        file.sync_all()?;
        fs::rename(&temporary, path)
    })();
    result.map_err(|_| {
        let _ = fs::remove_file(&temporary);
        fail("Não foi possível gravar a chave do perfil.")
    })
}

fn vault_dir(root: &Path) -> PathBuf {
    root.join(VAULT)
}

/// True once the profile has a data key (encryption is on, whether it is open or closed).
pub fn is_encrypted(root: &Path) -> bool {
    let vault = vault_dir(root);
    fs::symlink_metadata(vault.join(KEY_FILE)).is_ok()
        || fs::symlink_metadata(vault.join(KEY_NEXT)).is_ok()
}

/// True while the plain copy in the folder is the real one (open session or crashed session).
pub fn is_unsealed(root: &Path) -> bool {
    fs::symlink_metadata(root.join(MARKER)).is_ok()
}

fn mark_unsealed(root: &Path) -> Result<(), String> {
    OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .open(root.join(MARKER))
        .and_then(|file| file.sync_all())
        .map_err(|_| fail("Não foi possível marcar a pasta do perfil como aberta."))
}

/// Turns encryption on: the folder is marked open first, then the wrapped key is written.
/// Nothing is encrypted yet; `seal` does that when the profile closes.
pub fn create_key(root: &Path, password: &str, iterations: u32) -> Result<DataKey, String> {
    if is_encrypted(root) {
        return Err(fail("Os arquivos desse perfil já estão criptografados."));
    }
    let vault = vault_dir(root);
    match fs::symlink_metadata(&vault) {
        Ok(meta) if meta.is_dir() && !meta.file_type().is_symlink() => {}
        Ok(_) => return Err(fail("Pasta do cofre inválida; nada foi alterado.")),
        Err(_) => fs::create_dir(&vault)
            .map_err(|_| fail("Não foi possível criar a pasta do cofre."))?,
    }
    mark_unsealed(root)?;
    let mut data = [0u8; 32];
    random(&mut data)?;
    let key = DataKey(data);
    write_atomically(&vault.join(KEY_FILE), &wrap(&key, password, iterations)?)?;
    Ok(key)
}

/// Unwraps the data key. A half-finished password change (`key.json.next`) is completed here.
pub fn unlock(root: &Path, password: &str) -> Result<DataKey, String> {
    let vault = vault_dir(root);
    let current = vault.join(KEY_FILE);
    let next = vault.join(KEY_NEXT);
    if fs::symlink_metadata(&current).is_ok() {
        if let Some(key) = unwrap_file(&current, password)? {
            let _ = fs::remove_file(&next);
            return Ok(key);
        }
    }
    if fs::symlink_metadata(&next).is_ok() {
        if let Some(key) = unwrap_file(&next, password)? {
            fs::rename(&next, &current)
                .map_err(|_| fail("Não foi possível concluir a troca de senha do cofre."))?;
            return Ok(key);
        }
    }
    Err(fail("A senha não abre a chave dos arquivos do perfil."))
}

/// First half of a password change: the key wrapped by the new password goes to `key.json.next`.
pub fn rewrap_next(root: &Path, key: &DataKey, password: &str, iterations: u32) -> Result<(), String> {
    write_atomically(&vault_dir(root).join(KEY_NEXT), &wrap(key, password, iterations)?)
}

/// Second half, after the catalog holds the new password hash.
pub fn promote_next(root: &Path) -> Result<(), String> {
    let vault = vault_dir(root);
    fs::rename(vault.join(KEY_NEXT), vault.join(KEY_FILE))
        .map_err(|_| fail("Não foi possível concluir a troca de senha do cofre; ela termina na próxima abertura."))
}

fn data_key(key: &DataKey, salt: &[u8]) -> Result<LessSafeKey, String> {
    let prk = hkdf::Salt::new(HKDF_SHA256, salt).extract(&key.0);
    let info = [DATA_INFO];
    let okm = prk
        .expand(&info, &AES_256_GCM)
        .map_err(|_| fail("Chave do perfil inválida."))?;
    Ok(LessSafeKey::new(UnboundKey::from(okm)))
}

fn chunk_nonce(counter: u64, last: bool) -> Nonce {
    let mut nonce = [0u8; 12];
    nonce[3..11].copy_from_slice(&counter.to_be_bytes());
    nonce[11] = u8::from(last);
    Nonce::assume_unique_for_key(nonce)
}

/// Encrypting writer: `[flag u8][length u32][ciphertext + tag]` per block of up to 1 MiB.
struct SealWriter<W: Write> {
    out: W,
    key: LessSafeKey,
    header: [u8; 40],
    counter: u64,
    buffer: Vec<u8>,
    hash: digest::Context,
}

impl<W: Write> SealWriter<W> {
    fn new(mut out: W, key: &DataKey) -> Result<Self, String> {
        let mut header = [0u8; 40];
        header[..8].copy_from_slice(MAGIC);
        random(&mut header[8..])?;
        out.write_all(&header).map_err(|_| fail("Não foi possível gravar o cofre do perfil."))?;
        Ok(SealWriter {
            out,
            key: data_key(key, &header[8..])?,
            header,
            counter: 0,
            buffer: Vec::with_capacity(CHUNK + 16),
            hash: digest::Context::new(&SHA256),
        })
    }

    fn emit(&mut self, mut block: Vec<u8>, last: bool) -> io::Result<()> {
        let nonce = chunk_nonce(self.counter, last);
        self.key
            .seal_in_place_append_tag(nonce, Aad::from(&self.header), &mut block)
            .map_err(|_| io::Error::other("seal"))?;
        self.out.write_all(&[u8::from(last)])?;
        self.out.write_all(&(block.len() as u32).to_le_bytes())?;
        self.out.write_all(&block)?;
        self.counter = self.counter.checked_add(1).ok_or_else(|| io::Error::other("counter"))?;
        Ok(())
    }

    fn finish(mut self) -> io::Result<(W, digest::Digest)> {
        let rest = std::mem::take(&mut self.buffer);
        self.emit(rest, true)?;
        self.out.flush()?;
        Ok((self.out, self.hash.finish()))
    }
}

impl<W: Write> Write for SealWriter<W> {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.hash.update(data);
        self.buffer.extend_from_slice(data);
        while self.buffer.len() > CHUNK {
            let rest = self.buffer.split_off(CHUNK);
            let block = std::mem::replace(&mut self.buffer, rest);
            self.emit(block, false)?;
        }
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Decrypting reader: fails on any changed, reordered, missing or extra block.
struct OpenReader<R: Read> {
    input: R,
    key: LessSafeKey,
    header: [u8; 40],
    counter: u64,
    plain: Vec<u8>,
    position: usize,
    done: bool,
}

fn damaged() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "vault")
}

impl<R: Read> OpenReader<R> {
    fn new(mut input: R, key: &DataKey) -> io::Result<Self> {
        let mut header = [0u8; 40];
        input.read_exact(&mut header).map_err(|_| damaged())?;
        if &header[..8] != MAGIC {
            return Err(damaged());
        }
        let key = data_key(key, &header[8..]).map_err(|_| damaged())?;
        Ok(OpenReader { input, key, header, counter: 0, plain: Vec::new(), position: 0, done: false })
    }

    fn next_block(&mut self) -> io::Result<()> {
        let mut flag = [0u8; 1];
        self.input.read_exact(&mut flag).map_err(|_| damaged())?;
        let mut length = [0u8; 4];
        self.input.read_exact(&mut length).map_err(|_| damaged())?;
        let length = u32::from_le_bytes(length) as usize;
        if flag[0] > 1 || !(16..=CHUNK + 16).contains(&length) {
            return Err(damaged());
        }
        let mut block = vec![0u8; length];
        self.input.read_exact(&mut block).map_err(|_| damaged())?;
        let last = flag[0] == 1;
        let plain = self
            .key
            .open_in_place(chunk_nonce(self.counter, last), Aad::from(&self.header), &mut block)
            .map_err(|_| damaged())?
            .len();
        block.truncate(plain);
        self.counter = self.counter.checked_add(1).ok_or_else(damaged)?;
        self.plain = block;
        self.position = 0;
        if last {
            let mut extra = [0u8; 1];
            if self.input.read(&mut extra)? != 0 {
                return Err(damaged());
            }
            self.done = true;
        }
        Ok(())
    }
}

impl<R: Read> Read for OpenReader<R> {
    fn read(&mut self, out: &mut [u8]) -> io::Result<usize> {
        while self.position == self.plain.len() {
            if self.done {
                return Ok(0);
            }
            self.next_block()?;
        }
        let count = out.len().min(self.plain.len() - self.position);
        out[..count].copy_from_slice(&self.plain[self.position..self.position + count]);
        self.position += count;
        Ok(count)
    }
}

/// What a pack wrote: number of files and their total size.
#[derive(Debug, Default, PartialEq)]
pub struct Packed {
    pub files: u64,
    pub bytes: u64,
}

fn component(name: &std::ffi::OsStr) -> Result<&str, String> {
    let text = name
        .to_str()
        .ok_or_else(|| fail("Há um arquivo com nome ilegível na pasta do perfil; nada foi criptografado."))?;
    if text.is_empty() || text.contains(['/', '\\', ':', '\0']) {
        return Err(fail("Há um arquivo com nome inválido na pasta do perfil; nada foi criptografado."));
    }
    Ok(text)
}

fn sorted_entries(folder: &Path) -> Result<Vec<fs::DirEntry>, String> {
    let mut entries = fs::read_dir(folder)
        .and_then(|items| items.collect::<io::Result<Vec<_>>>())
        .map_err(|_| fail("Não foi possível ler a pasta do perfil; nada foi criptografado."))?;
    entries.sort_by_key(|entry| entry.file_name());
    Ok(entries)
}

fn write_entry(out: &mut impl Write, kind: u8, path: &str) -> io::Result<()> {
    out.write_all(&[kind])?;
    out.write_all(&(path.len() as u16).to_le_bytes())?;
    out.write_all(path.as_bytes())
}

fn pack_folder(folder: &Path, prefix: &str, main: bool, out: &mut impl Write, packed: &mut Packed) -> Result<(), String> {
    let written = |_| fail("Não foi possível gravar o cofre do perfil.");
    for entry in sorted_entries(folder)? {
        let name = entry.file_name();
        let name = component(&name)?;
        if prefix.is_empty() && stays_plain(name, main) {
            continue;
        }
        let relative = if prefix.is_empty() { name.to_string() } else { format!("{prefix}/{name}") };
        if relative.len() > MAX_PATH {
            return Err(fail("Há um caminho longo demais na pasta do perfil; nada foi criptografado."));
        }
        let path = entry.path();
        let meta = fs::symlink_metadata(&path)
            .map_err(|_| fail("Não foi possível ler a pasta do perfil; nada foi criptografado."))?;
        let kind = meta.file_type();
        if kind.is_symlink() {
            return Err(fail("A pasta do perfil tem um link simbólico; a criptografia foi recusada e nada mudou."));
        } else if kind.is_dir() {
            write_entry(out, 1, &relative).map_err(written)?;
            pack_folder(&path, &relative, main, out, packed)?;
        } else if kind.is_file() {
            let size = meta.len();
            write_entry(out, 2, &relative).map_err(written)?;
            out.write_all(&size.to_le_bytes()).map_err(written)?;
            let file = File::open(&path).map_err(|_| {
                fail("Um arquivo do perfil está em uso ou sem permissão; nada foi criptografado.")
            })?;
            let copied = io::copy(&mut file.take(size), out).map_err(written)?;
            if copied != size {
                return Err(fail("Um arquivo do perfil mudou durante a criptografia; nada foi apagado."));
            }
            packed.files += 1;
            packed.bytes += size;
        } else {
            return Err(fail("A pasta do perfil tem um item especial; a criptografia foi recusada."));
        }
    }
    Ok(())
}

fn safe_relative(path: &str, main: bool) -> bool {
    if path.is_empty() || path.len() > MAX_PATH || path.contains(['\\', ':', '\0']) {
        return false;
    }
    let mut parts = path.split('/');
    let top = parts.next().unwrap_or("");
    !stays_plain(top, main)
        && path.split('/').all(|part| !part.is_empty() && part != "." && part != "..")
}

fn broken() -> String {
    fail("O cofre do perfil está danificado ou foi alterado; nada foi aberto.")
}

fn unpack(input: &mut impl Read, dest: &Path, main: bool) -> Result<Packed, String> {
    let mut packed = Packed::default();
    loop {
        let mut kind = [0u8; 1];
        input.read_exact(&mut kind).map_err(|_| broken())?;
        if kind[0] == 0 {
            let mut extra = [0u8; 1];
            if input.read(&mut extra).map_err(|_| broken())? != 0 {
                return Err(broken());
            }
            return Ok(packed);
        }
        let mut length = [0u8; 2];
        input.read_exact(&mut length).map_err(|_| broken())?;
        let mut name = vec![0u8; u16::from_le_bytes(length) as usize];
        input.read_exact(&mut name).map_err(|_| broken())?;
        let relative = String::from_utf8(name).map_err(|_| broken())?;
        if !safe_relative(&relative, main) {
            return Err(broken());
        }
        let target = dest.join(&relative);
        match kind[0] {
            1 => fs::create_dir(&target).map_err(|_| broken())?,
            2 => {
                let mut size = [0u8; 8];
                input.read_exact(&mut size).map_err(|_| broken())?;
                let size = u64::from_le_bytes(size);
                let mut file = OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .open(&target)
                    .map_err(|_| fail("Não foi possível escrever os arquivos do perfil; nada foi aberto."))?;
                let copied = io::copy(&mut input.take(size), &mut file).map_err(|_| broken())?;
                if copied != size {
                    return Err(broken());
                }
                packed.files += 1;
                packed.bytes += size;
            }
            _ => return Err(broken()),
        }
    }
}

fn top_level_plain(root: &Path, main: bool) -> Result<Vec<PathBuf>, String> {
    let mut found = Vec::new();
    for entry in sorted_entries(root)? {
        let name = entry.file_name();
        if !name.to_str().is_some_and(|name| stays_plain(name, main)) {
            found.push(entry.path());
        }
    }
    Ok(found)
}

fn remove(path: &Path) -> bool {
    match fs::symlink_metadata(path) {
        Ok(meta) if meta.is_dir() && !meta.file_type().is_symlink() => fs::remove_dir_all(path).is_ok(),
        Ok(_) => fs::remove_file(path).is_ok(),
        Err(_) => true,
    }
}

/// Result of closing a profile.
#[derive(Debug, PartialEq)]
pub struct Sealed {
    pub packed: Packed,
    /// Top-level items that could not be removed (left without encryption).
    pub leftovers: usize,
}

fn hash_of(path: &Path, key: &DataKey) -> io::Result<digest::Digest> {
    let mut reader = OpenReader::new(BufReader::new(File::open(path)?), key)?;
    let mut hash = digest::Context::new(&SHA256);
    let mut buffer = vec![0u8; 256 * 1024];
    loop {
        let count = reader.read(&mut buffer)?;
        if count == 0 {
            return Ok(hash.finish());
        }
        hash.update(&buffer[..count]);
    }
}

/// Closes an open profile: packs, verifies by decrypting, commits, then removes the plain copy.
/// Until the marker is removed, the plain copy stays the real one, so a failure loses nothing.
pub fn seal(root: &Path, main: bool, key: &DataKey) -> Result<Sealed, String> {
    if !is_encrypted(root) {
        return Err(fail("Esse perfil não tem criptografia ativada."));
    }
    if !is_unsealed(root) {
        return Ok(Sealed { packed: Packed::default(), leftovers: 0 });
    }
    let vault = vault_dir(root);
    let new = vault.join(DATA_NEW);
    let written = (|| -> Result<(Packed, digest::Digest), String> {
        let file = File::create(&new).map_err(|_| fail("Não foi possível gravar o cofre do perfil."))?;
        let mut writer = SealWriter::new(BufWriter::new(file), key)?;
        let mut packed = Packed::default();
        pack_folder(root, "", main, &mut writer, &mut packed)?;
        writer.write_all(&[0]).map_err(|_| fail("Não foi possível gravar o cofre do perfil."))?;
        let (out, hash) = writer.finish().map_err(|_| fail("Não foi possível gravar o cofre do perfil."))?;
        out.into_inner()
            .map_err(|_| fail("Não foi possível gravar o cofre do perfil."))?
            .sync_all()
            .map_err(|_| fail("Não foi possível gravar o cofre do perfil."))?;
        Ok((packed, hash))
    })();
    let (packed, hash) = match written {
        Ok(value) => value,
        Err(error) => {
            let _ = fs::remove_file(&new);
            return Err(error);
        }
    };
    let checked = hash_of(&new, key).ok();
    if checked.as_ref().map(|value| value.as_ref()) != Some(hash.as_ref()) {
        let _ = fs::remove_file(&new);
        return Err(fail("A cópia criptografada não conferiu ao ser lida de volta; os arquivos continuam abertos e nada foi apagado."));
    }
    let current = vault.join(DATA);
    if fs::symlink_metadata(&current).is_ok() {
        fs::rename(&current, vault.join(DATA_PREV))
            .map_err(|_| fail("Não foi possível guardar a cópia criptografada anterior; nada foi apagado."))?;
    }
    fs::rename(&new, &current)
        .map_err(|_| fail("Não foi possível gravar o cofre do perfil; nada foi apagado."))?;
    fs::remove_file(root.join(MARKER))
        .map_err(|_| fail("Cofre gravado, mas a pasta continua marcada como aberta; nada foi apagado."))?;
    let leftovers = top_level_plain(root, main)?
        .iter()
        .filter(|path| !remove(path))
        .count();
    Ok(Sealed { packed, leftovers })
}

/// Result of opening a profile.
#[derive(Debug, PartialEq)]
pub struct Unsealed {
    /// The previous session never closed: its plain copy was used as it was.
    pub resumed: bool,
    /// The newest copy was damaged and the previous one was opened instead.
    pub used_previous: bool,
    /// Plain leftovers of an interrupted close that were discarded.
    pub discarded: usize,
    pub files: u64,
}

fn unpack_file(path: &Path, staging: &Path, main: bool, key: &DataKey) -> Result<Packed, String> {
    let file = File::open(path).map_err(|_| fail("Não foi possível ler o cofre do perfil."))?;
    let mut reader = OpenReader::new(BufReader::new(file), key)
        .map_err(|_| fail("O cofre do perfil está danificado ou foi alterado; nada foi aberto."))?;
    unpack(&mut reader, staging, main)
}

fn fresh_staging(root: &Path) -> Result<PathBuf, String> {
    let staging = root.join(STAGING);
    if !remove(&staging) {
        return Err(fail("Não foi possível limpar a pasta temporária do perfil."));
    }
    fs::create_dir(&staging).map_err(|_| fail("Não foi possível criar a pasta temporária do perfil."))?;
    Ok(staging)
}

/// Opens a closed profile: decrypts into a temporary folder and moves the files into place.
pub fn unseal(root: &Path, main: bool, key: &DataKey) -> Result<Unsealed, String> {
    if !is_encrypted(root) {
        return Err(fail("Esse perfil não tem criptografia ativada."));
    }
    if is_unsealed(root) {
        return Ok(Unsealed { resumed: true, used_previous: false, discarded: 0, files: 0 });
    }
    let vault = vault_dir(root);
    let current = vault.join(DATA);
    let previous = vault.join(DATA_PREV);
    if fs::symlink_metadata(&current).is_err() && fs::symlink_metadata(&previous).is_err() {
        return Err(fail("O perfil está criptografado, mas o cofre não tem dados; nada foi alterado."));
    }
    let mut staging = fresh_staging(root)?;
    let mut used_previous = false;
    let packed = match unpack_file(&current, &staging, main, key) {
        Ok(packed) => packed,
        Err(error) => {
            if fs::symlink_metadata(&previous).is_err() {
                let _ = remove(&staging);
                return Err(error);
            }
            staging = fresh_staging(root)?;
            match unpack_file(&previous, &staging, main, key) {
                Ok(packed) => {
                    used_previous = true;
                    if fs::symlink_metadata(&current).is_ok() {
                        let _ = fs::rename(&current, vault.join(DATA_DAMAGED));
                    }
                    packed
                }
                Err(_) => {
                    let _ = remove(&staging);
                    return Err(error);
                }
            }
        }
    };
    let mut discarded = 0;
    for stale in top_level_plain(root, main)? {
        if remove(&stale) {
            discarded += 1;
        } else {
            let _ = remove(&staging);
            return Err(fail("Restos de uma sessão anterior não puderam ser removidos; nada foi aberto."));
        }
    }
    for entry in sorted_entries(&staging)? {
        fs::rename(entry.path(), root.join(entry.file_name()))
            .map_err(|_| fail("Não foi possível colocar os arquivos do perfil no lugar; abra de novo para repetir."))?;
    }
    let _ = fs::remove_dir(&staging);
    mark_unsealed(root)?;
    Ok(Unsealed { resumed: false, used_previous, discarded, files: packed.files })
}

/// Turns encryption off for an open profile: the key goes first, then the rest of the vault.
pub fn disable(root: &Path) -> Result<(), String> {
    if !is_unsealed(root) {
        return Err(fail("Abra os arquivos do perfil antes de desativar a criptografia."));
    }
    let vault = vault_dir(root);
    for name in [KEY_FILE, KEY_NEXT] {
        let path = vault.join(name);
        if fs::symlink_metadata(&path).is_ok() && fs::remove_file(&path).is_err() {
            return Err(fail("Não foi possível remover a chave do perfil; nada mais foi alterado."));
        }
    }
    let _ = remove(&vault);
    let _ = fs::remove_file(root.join(MARKER));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const FAST: u32 = 1_000;

    fn temp(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "jarvis-vault-{label}-{}",
            crate::profile_catalog::new_id()
        ));
        fs::create_dir_all(&path).unwrap();
        path
    }

    fn sample(root: &Path) {
        fs::create_dir_all(root.join("projects/abc/notes")).unwrap();
        fs::write(root.join("projects.json"), b"{\"projects\": []}").unwrap();
        fs::write(root.join("projects/abc/notes/n1.md"), "nota secreta da reunião").unwrap();
        fs::write(root.join("projects/abc/empty.txt"), b"").unwrap();
        let big: Vec<u8> = (0..(3 * CHUNK + 123)).map(|index| (index % 251) as u8).collect();
        fs::write(root.join("projects/abc/audio.bin"), big).unwrap();
        fs::create_dir_all(root.join("models")).unwrap();
        fs::write(root.join("models/model.gguf"), b"public model").unwrap();
    }

    fn snapshot(root: &Path, main: bool) -> Vec<(String, Vec<u8>)> {
        fn walk(folder: &Path, prefix: &str, main: bool, out: &mut Vec<(String, Vec<u8>)>) {
            for entry in sorted_entries(folder).unwrap() {
                let name = entry.file_name().into_string().unwrap();
                if prefix.is_empty() && stays_plain(&name, main) {
                    continue;
                }
                let relative = if prefix.is_empty() { name } else { format!("{prefix}/{name}") };
                if entry.path().is_dir() {
                    out.push((relative.clone() + "/", Vec::new()));
                    walk(&entry.path(), &relative, main, out);
                } else {
                    out.push((relative, fs::read(entry.path()).unwrap()));
                }
            }
        }
        let mut out = Vec::new();
        walk(root, "", main, &mut out);
        out
    }

    fn encrypted(label: &str) -> (PathBuf, Vec<(String, Vec<u8>)>, DataKey) {
        let root = temp(label);
        sample(&root);
        let before = snapshot(&root, false);
        let key = create_key(&root, "senha-forte-1", FAST).unwrap();
        let sealed = seal(&root, false, &key).unwrap();
        assert_eq!(sealed.leftovers, 0);
        assert_eq!(sealed.packed.files, 4);
        (root, before, key)
    }

    #[test]
    fn closing_leaves_only_the_vault_and_plain_downloads_and_opening_restores_every_byte() {
        let (root, before, key) = encrypted("roundtrip");
        assert!(snapshot(&root, false).is_empty(), "no personal file stays in the clear");
        assert_eq!(fs::read(root.join("models/model.gguf")).unwrap(), b"public model");
        let raw = fs::read(root.join(VAULT).join(DATA)).unwrap();
        assert!(!raw.windows(13).any(|window| window == b"nota secreta "));
        drop(key);
        let key = unlock(&root, "senha-forte-1").unwrap();
        let opened = unseal(&root, false, &key).unwrap();
        assert!(!opened.resumed && !opened.used_previous);
        assert_eq!(snapshot(&root, false), before);
        assert!(is_unsealed(&root));
        assert!(!root.join(STAGING).exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_wrong_password_opens_nothing() {
        let (root, _, _) = encrypted("wrong");
        assert!(unlock(&root, "outra-senha").is_err());
        assert!(snapshot(&root, false).is_empty());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn any_change_to_the_vault_is_refused_and_nothing_is_written() {
        let (root, _, key) = encrypted("tamper");
        let path = root.join(VAULT).join(DATA);
        let original = fs::read(&path).unwrap();
        for position in [10, 60, original.len() / 2, original.len() - 3] {
            let mut changed = original.clone();
            changed[position] ^= 1;
            fs::write(&path, &changed).unwrap();
            assert!(unseal(&root, false, &key).is_err(), "flip at {position}");
            assert!(snapshot(&root, false).is_empty());
            assert!(!is_unsealed(&root));
        }
        fs::write(&path, &original[..original.len() - 40]).unwrap();
        assert!(unseal(&root, false, &key).is_err(), "a cut file is refused");
        let mut longer = original.clone();
        longer.extend_from_slice(b"extra");
        fs::write(&path, &longer).unwrap();
        assert!(unseal(&root, false, &key).is_err(), "appended data is refused");
        fs::write(&path, &original).unwrap();
        assert!(unseal(&root, false, &key).is_ok());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_damaged_newest_copy_falls_back_to_the_previous_one_and_keeps_the_damaged_file() {
        let (root, before, key) = encrypted("previous");
        unseal(&root, false, &key).unwrap();
        fs::write(root.join("projects.json"), b"changed").unwrap();
        seal(&root, false, &key).unwrap();
        let path = root.join(VAULT).join(DATA);
        let mut bytes = fs::read(&path).unwrap();
        bytes[50] ^= 1;
        fs::write(&path, bytes).unwrap();
        let opened = unseal(&root, false, &key).unwrap();
        assert!(opened.used_previous);
        assert_eq!(snapshot(&root, false), before);
        assert!(root.join(VAULT).join(DATA_DAMAGED).exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_crashed_session_keeps_its_open_copy_and_a_cut_close_discards_only_stale_plain_files() {
        let (root, _, key) = encrypted("crash");
        unseal(&root, false, &key).unwrap();
        fs::write(root.join("projects.json"), b"new work").unwrap();
        // Crash: the marker stays, so the open copy is the real one.
        let again = unseal(&root, false, &key).unwrap();
        assert!(again.resumed);
        assert_eq!(fs::read(root.join("projects.json")).unwrap(), b"new work");
        seal(&root, false, &key).unwrap();
        // A close cut after the marker went away: stale plain files are discarded on opening.
        fs::write(root.join("stale.txt"), b"old plain copy").unwrap();
        let opened = unseal(&root, false, &key).unwrap();
        assert_eq!(opened.discarded, 1);
        assert!(!root.join("stale.txt").exists());
        assert_eq!(fs::read(root.join("projects.json")).unwrap(), b"new work");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_failed_check_before_commit_keeps_the_open_copy() {
        let root = temp("symlink");
        sample(&root);
        let key = create_key(&root, "senha-forte-1", FAST).unwrap();
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink("/etc/hostname", root.join("projects/abc/link")).unwrap();
            assert!(seal(&root, false, &key).unwrap_err().contains("link simbólico"));
            assert!(is_unsealed(&root));
            assert!(root.join("projects/abc/notes/n1.md").exists());
            assert!(!root.join(VAULT).join(DATA_NEW).exists());
            fs::remove_file(root.join("projects/abc/link")).unwrap();
        }
        assert!(seal(&root, false, &key).is_ok());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn crafted_archives_cannot_write_outside_or_over_the_plain_folders() {
        for path in ["../fora", "a/../../b", "/abs", "a\\b", "c:x", "", "a//b", ".jarvis-vault/key.json", "models/x", "a/./b"] {
            assert!(!safe_relative(path, false), "{path}");
        }
        assert!(!safe_relative("profiles/x", true));
        assert!(!safe_relative("voice-settings.json", true));
        assert!(safe_relative("profiles/x", false));
        assert!(safe_relative("projects/abc/n.md", true));
        let dest = temp("crafted");
        let mut archive = Vec::new();
        write_entry(&mut archive, 2, "../escape").unwrap();
        archive.extend_from_slice(&3u64.to_le_bytes());
        archive.extend_from_slice(b"bad");
        archive.push(0);
        assert!(unpack(&mut archive.as_slice(), &dest, false).is_err());
        assert!(!dest.parent().unwrap().join("escape").exists());
        fs::remove_dir_all(dest).unwrap();
    }

    #[test]
    fn the_principal_keeps_the_catalog_other_profiles_and_voice_files_in_place() {
        let root = temp("main");
        sample(&root);
        fs::write(root.join("profiles.json"), b"{}").unwrap();
        fs::create_dir_all(root.join("profiles/other")).unwrap();
        fs::write(root.join("profiles/other/x"), b"other person").unwrap();
        fs::write(root.join("voice-settings.json"), b"{}").unwrap();
        let before = snapshot(&root, true);
        let key = create_key(&root, "senha-forte-1", FAST).unwrap();
        seal(&root, true, &key).unwrap();
        assert!(snapshot(&root, true).is_empty());
        assert_eq!(fs::read(root.join("profiles/other/x")).unwrap(), b"other person");
        assert!(root.join("profiles.json").exists() && root.join("voice-settings.json").exists());
        unseal(&root, true, &key).unwrap();
        assert_eq!(snapshot(&root, true), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn changing_the_password_rewraps_the_key_and_survives_a_cut_in_the_middle() {
        let (root, before, key) = encrypted("rewrap");
        rewrap_next(&root, &key, "senha-nova-22", FAST).unwrap();
        // Cut before promotion: the new password still opens (and completes the change).
        let opened = unlock(&root, "senha-nova-22").unwrap();
        assert!(unlock(&root, "senha-forte-1").is_err(), "the old password no longer opens");
        unseal(&root, false, &opened).unwrap();
        assert_eq!(snapshot(&root, false), before);
        rewrap_next(&root, &opened, "terceira-333", FAST).unwrap();
        promote_next(&root).unwrap();
        assert!(unlock(&root, "terceira-333").is_ok());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn turning_encryption_off_leaves_the_plain_folder_exactly_as_it_was() {
        let (root, before, key) = encrypted("disable");
        assert!(disable(&root).is_err(), "a closed profile is opened first");
        unseal(&root, false, &key).unwrap();
        disable(&root).unwrap();
        assert!(!is_encrypted(&root) && !is_unsealed(&root));
        assert!(!root.join(VAULT).exists());
        assert_eq!(snapshot(&root, false), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn key_files_with_a_weak_or_unknown_setting_are_refused() {
        let (root, _, _) = encrypted("keyfile");
        let path = root.join(VAULT).join(KEY_FILE);
        let text = fs::read_to_string(&path).unwrap();
        fs::write(&path, text.replace("pbkdf2-hmac-sha256", "md5")).unwrap();
        assert!(unlock(&root, "senha-forte-1").is_err());
        fs::write(&path, text.replace("\"version\": 1", "\"version\": 2")).unwrap();
        assert!(unlock(&root, "senha-forte-1").is_err());
        fs::write(&path, &text).unwrap();
        assert!(unlock(&root, "senha-forte-1").is_ok());
        assert_eq!(ITERATIONS, 600_000);
        fs::remove_dir_all(root).unwrap();
    }
}
