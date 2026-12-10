//! Lista fixa de vozes Piper pt-BR que o Jarvis sabe instalar, e a escolha entre elas.
//!
//! A lista é uma tabela no código (id, asset do catálogo, rótulo, arquivo): o front só envia o id,
//! nunca um caminho. Uma voz só conta como instalada se o `.onnx` existe na pasta de recursos do
//! Jarvis, não é link simbólico e tem o `.onnx.json` ao lado. Baixar continua em `download_voice_asset`,
//! com revisão e SHA-256; este módulo não usa a rede.

use crate::voice_settings;
use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};

/// (id, asset do catálogo, rótulo, arquivo do modelo)
const VOICES: [(&str, &str, &str, &str); 4] = [
    ("faber", "piper_model", "Faber · pt-BR, média", "pt_BR-faber-medium.onnx"),
    ("cadu", "piper_model_cadu", "Cadu · pt-BR, média", "pt_BR-cadu-medium.onnx"),
    ("jeff", "piper_model_jeff", "Jeff · pt-BR, média", "pt_BR-jeff-medium.onnx"),
    ("edresson", "piper_model_edresson", "Edresson · pt-BR, baixa qualidade", "pt_BR-edresson-low.onnx"),
];

#[derive(Serialize, Debug, PartialEq)]
pub struct VoiceEntry {
    pub id: &'static str,
    pub asset: &'static str,
    pub label: &'static str,
    pub installed: bool,
    pub selected: bool,
}

fn entry(id: &str) -> Result<&'static (&'static str, &'static str, &'static str, &'static str), String> {
    VOICES.iter().find(|voice| voice.0 == id).ok_or_else(|| "Voz desconhecida.".to_string())
}

fn model_in(root: &Path, voice: &(&str, &str, &str, &str)) -> PathBuf {
    root.join(format!("{}-pinned-v1", voice.1)).join(voice.3)
}

fn is_installed(path: &Path) -> bool {
    let link = |item: &Path| fs::symlink_metadata(item).map(|meta| meta.file_type().is_symlink()).unwrap_or(true);
    path.is_file() && !link(path) && path.with_extension("onnx.json").is_file()
}

fn same_file(left: &str, right: &Path) -> bool {
    let normal = |text: &str| text.replace('\\', "/").to_lowercase();
    !left.is_empty() && normal(left) == normal(&right.to_string_lossy())
}

pub fn list_at(root: &Path, configured: &str) -> Vec<VoiceEntry> {
    VOICES
        .iter()
        .map(|voice| {
            let path = model_in(root, voice);
            VoiceEntry { id: voice.0, asset: voice.1, label: voice.2, installed: is_installed(&path), selected: same_file(configured, &path) }
        })
        .collect()
}

pub fn list() -> Result<Vec<VoiceEntry>, String> {
    Ok(list_at(&voice_settings::assets_directory()?, &voice_settings::read()?.piper_model))
}

/// Caminho do modelo de uma voz instalada, para a pré-escuta; erro se não estiver instalada.
pub fn installed_path(id: &str) -> Result<PathBuf, String> {
    let path = model_in(&voice_settings::assets_directory()?, entry(id)?);
    if is_installed(&path) { Ok(path) } else { Err("Essa voz não está instalada.".into()) }
}

/// Define a voz em uso; só troca o modelo Piper e mantém o resto das preferências.
pub fn select(id: &str) -> Result<(), String> {
    let path = installed_path(id)?;
    let mut settings = voice_settings::read()?;
    settings.piper_model = path.to_string_lossy().into_owned();
    voice_settings::save(&settings)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temporary(name: &str) -> PathBuf {
        let directory = std::env::temp_dir().join(format!("jarvis-piper-voices-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&directory);
        fs::create_dir_all(&directory).unwrap();
        directory
    }

    fn install(root: &Path, id: &str, with_config: bool) -> PathBuf {
        let path = model_in(root, entry(id).unwrap());
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, b"onnx").unwrap();
        if with_config { fs::write(path.with_extension("onnx.json"), b"{}").unwrap(); }
        path
    }

    #[test]
    fn the_table_has_unique_ids_and_assets_and_plain_file_names() {
        for (index, voice) in VOICES.iter().enumerate() {
            assert!(voice.3.starts_with("pt_BR-") && voice.3.ends_with(".onnx") && !voice.3.contains(['/', '\\']));
            assert!(voice.1 == "piper_model" || voice.1.starts_with("piper_model_"));
            for other in &VOICES[index + 1..] { assert_ne!(voice.0, other.0); assert_ne!(voice.1, other.1); }
        }
    }

    #[test]
    fn only_a_complete_install_counts_and_the_configured_voice_is_marked() {
        let root = temporary("list");
        let cadu = install(&root, "cadu", true);
        install(&root, "jeff", false);
        let found = list_at(&root, &cadu.to_string_lossy());
        let state = |id: &str| found.iter().find(|voice| voice.id == id).map(|voice| (voice.installed, voice.selected)).unwrap();
        assert_eq!(state("cadu"), (true, true));
        assert_eq!(state("jeff"), (false, false), "sem o .onnx.json a voz não está instalada");
        assert_eq!(state("faber"), (false, false));
        assert_eq!(state("edresson"), (false, false));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn an_unknown_id_or_a_path_like_id_is_refused() {
        for id in ["", "../faber", "faber/../cadu", "C:\\voz", "FABER"] { assert!(entry(id).is_err(), "{id}"); }
    }

    #[test]
    fn the_selected_comparison_ignores_slash_style_and_case_but_not_empty_values() {
        let path = PathBuf::from("C:/Dados/voice-assets/piper_model-pinned-v1/pt_BR-faber-medium.onnx");
        assert!(same_file("c:\\dados\\voice-assets\\piper_model-pinned-v1\\pt_BR-faber-medium.onnx", &path));
        assert!(!same_file("", &PathBuf::new()));
    }
}
