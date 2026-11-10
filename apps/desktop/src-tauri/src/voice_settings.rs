use serde::{Deserialize, Serialize};
use std::{env, fs, path::{Path, PathBuf}};

#[derive(Default, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct VoiceSettings {
    pub whisper_cli: String,
    pub whisper_model: String,
    pub piper_cli: String,
    pub piper_model: String,
    pub vad_enabled: bool,
    pub vad_model: String,
}

fn settings_path() -> Result<PathBuf, String> {
    let root = if let Some(value) = env::var_os("JARVIS_DATA_DIR").filter(|value| !value.is_empty()) {
        PathBuf::from(value)
    } else {
        let home = env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).ok_or("Diretório do usuário indisponível.")?;
        PathBuf::from(home).join(".jarvis3")
    };
    if !root.is_absolute() { return Err("Diretório de dados deve ser absoluto.".into()); }
    Ok(root.join("voice-settings.json"))
}

pub fn assets_directory() -> Result<PathBuf, String> {
    Ok(settings_path()?.parent().ok_or("Diretório de voz indisponível.")?.join("voice-assets"))
}

pub fn read() -> Result<VoiceSettings, String> {
    read_at(&settings_path()?)
}

fn read_at(path: &Path) -> Result<VoiceSettings, String> {
    if path.exists() {
        let bytes = fs::read(path).map_err(|_| "Não foi possível ler as preferências de voz.")?;
        return serde_json::from_slice(&bytes).map_err(|_| "Preferências de voz inválidas. Revise e salve novamente em Sistema → Voz.".into());
    }
    Ok(VoiceSettings {
        whisper_cli: env::var("JARVIS_WHISPER_CLI").unwrap_or_default(),
        whisper_model: env::var("JARVIS_WHISPER_MODEL").unwrap_or_default(),
        piper_cli: env::var("JARVIS_PIPER_CLI").unwrap_or_default(),
        piper_model: env::var("JARVIS_PIPER_MODEL").unwrap_or_default(),
        ..Default::default()
    })
}

impl VoiceSettings {
    pub fn validate(&self) -> Result<(), String> {
        for (label, value) in [("Executável Whisper", &self.whisper_cli), ("Modelo Whisper", &self.whisper_model), ("Executável Piper", &self.piper_cli), ("Voz Piper", &self.piper_model), ("Modelo Silero VAD", &self.vad_model)] {
            if value.is_empty() { continue; }
            if value.len() > 4096 || !Path::new(value).is_absolute() || !Path::new(value).is_file() {
                return Err(format!("{label}: informe um arquivo existente com caminho absoluto."));
            }
        }
        if self.vad_enabled { self.vad()?; }
        Ok(())
    }

    pub fn vad(&self) -> Result<(), String> {
        if !self.vad_enabled { return Ok(()); }
        if self.vad_model.len() > 4096 || !Path::new(&self.vad_model).is_absolute() || !Path::new(&self.vad_model).is_file() {
            return Err("Configure o modelo Silero VAD pelo painel ou desative o VAD.".into());
        }
        Ok(())
    }

    pub fn whisper(&self) -> Result<(PathBuf, PathBuf), String> {
        pair(&self.whisper_cli, &self.whisper_model, "Whisper")
    }

    pub fn piper(&self) -> Result<(PathBuf, PathBuf), String> {
        pair(&self.piper_cli, &self.piper_model, "Piper")
    }
}

fn pair(binary: &str, model: &str, label: &str) -> Result<(PathBuf, PathBuf), String> {
    if binary.is_empty() || model.is_empty() { return Err(format!("Configure o executável e o modelo {label} em Sistema → Voz.")); }
    let paths = (PathBuf::from(binary), PathBuf::from(model));
    if !paths.0.is_absolute() || !paths.0.is_file() || !paths.1.is_absolute() || !paths.1.is_file() {
        return Err(format!("Executável ou modelo {label} não encontrado. Revise Sistema → Voz."));
    }
    Ok(paths)
}

pub fn save(settings: &VoiceSettings) -> Result<(), String> {
    save_at(&settings_path()?, settings)
}

fn save_at(path: &Path, settings: &VoiceSettings) -> Result<(), String> {
    settings.validate()?;
    fs::create_dir_all(path.parent().ok_or("Diretório inválido.")?).map_err(|_| "Não foi possível preparar o diretório de voz.")?;
    let temporary = path.with_extension("tmp");
    let bytes = serde_json::to_vec_pretty(settings).map_err(|_| "Preferências inválidas.")?;
    fs::write(&temporary, bytes).map_err(|_| "Não foi possível gravar as preferências de voz.")?;
    fs::rename(&temporary, path).map_err(|_| "Não foi possível salvar as preferências de voz.".into())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn empty_settings_are_optional_but_not_ready() {
        let settings = VoiceSettings::default();
        assert!(settings.validate().is_ok());
        assert!(settings.whisper().is_err());
        assert!(settings.piper().is_err());
        assert!(!settings.vad_enabled);
        assert!(settings.vad().is_ok());
    }

    #[test]
    fn legacy_settings_keep_vad_disabled_and_opt_in_requires_model() {
        let legacy: VoiceSettings = serde_json::from_str(r#"{"whisper_cli":"","whisper_model":"","piper_cli":"","piper_model":""}"#).unwrap();
        assert!(!legacy.vad_enabled);
        assert!(legacy.vad_model.is_empty());
        let enabled = VoiceSettings { vad_enabled: true, ..legacy };
        assert!(enabled.validate().is_err());
    }

    #[test]
    fn malformed_saved_settings_are_reported_without_overwrite() {
        let directory = super::super::create_session_dir().unwrap();
        let path = directory.join("voice-settings.json");
        fs::write(&path, "invalid json").unwrap();
        assert!(read_at(&path).is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), "invalid json");
        fs::remove_dir_all(directory).unwrap();
    }

    #[test]
    fn persistence_and_rejection_preserve_saved_settings() {
        let directory = super::super::create_session_dir().unwrap();
        let binary = directory.join("whisper.exe");
        let model = directory.join("model.bin");
        fs::write(&binary, "").unwrap(); fs::write(&model, "").unwrap();
        let settings = VoiceSettings { whisper_cli: binary.to_string_lossy().into(), whisper_model: model.to_string_lossy().into(), ..Default::default() };
        let path = directory.join("voice-settings.json");
        save_at(&path, &settings).unwrap();
        assert!(read_at(&path).unwrap().whisper().is_ok());
        let invalid = VoiceSettings { whisper_cli: "relative.exe".into(), ..settings };
        assert!(save_at(&path, &invalid).is_err());
        assert!(read_at(&path).unwrap().whisper().is_ok());
        fs::remove_file(model).unwrap();
        assert!(read_at(&path).unwrap().whisper().is_err());
        fs::remove_dir_all(directory).unwrap();
    }
}
