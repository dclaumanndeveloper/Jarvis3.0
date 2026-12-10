use serde::{Deserialize, Serialize};
use std::{env, fs, path::{Path, PathBuf}};

#[derive(Default, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct VoiceSettings {
    pub stt_engine: String,
    pub whisper_cli: String,
    pub whisper_model: String,
    pub vosk_model: String,
    pub vosk_python: String,
    pub faster_whisper_model: String,
    pub faster_whisper_python: String,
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

fn is_symlink_path(path: &Path) -> bool {
    fs::symlink_metadata(path).map(|m| m.file_type().is_symlink()).unwrap_or(false)
}

impl VoiceSettings {
    pub fn normalized_engine(&self) -> Result<&str, String> {
        match self.stt_engine.trim() {
            "" | "whisper_cpp" => Ok("whisper_cpp"),
            "vosk" => Ok("vosk"),
            "faster_whisper" => Ok("faster_whisper"),
            _ => Err("Motor de transcrição inválido. Escolha whisper_cpp, vosk ou faster_whisper.".into()),
        }
    }

    pub fn validate(&self) -> Result<(), String> {
        self.normalized_engine()?;
        for (label, value) in [
            ("Executável Whisper", &self.whisper_cli),
            ("Modelo Whisper", &self.whisper_model),
            ("Python para Vosk", &self.vosk_python),
            ("Python para faster-whisper", &self.faster_whisper_python),
            ("Executável Piper", &self.piper_cli),
            ("Voz Piper", &self.piper_model),
            ("Modelo Silero VAD", &self.vad_model),
        ] {
            if value.is_empty() { continue; }
            let path = Path::new(value);
            if value.len() > 4096 || !path.is_absolute() || is_symlink_path(path) || !path.is_file() {
                return Err(format!("{label}: informe um arquivo existente com caminho absoluto."));
            }
        }
        if !self.vosk_model.is_empty() {
            let path = Path::new(&self.vosk_model);
            if self.vosk_model.len() > 4096 || !path.is_absolute() || is_symlink_path(path) || !path.is_dir() {
                return Err("Pasta do modelo Vosk: informe um diretório existente com caminho absoluto.".into());
            }
        }
        if !self.faster_whisper_model.is_empty() {
            let path = Path::new(&self.faster_whisper_model);
            let model_bin = path.join("model.bin");
            if self.faster_whisper_model.len() > 4096
                || !path.is_absolute()
                || is_symlink_path(path)
                || !path.is_dir()
                || is_symlink_path(&model_bin)
                || !model_bin.is_file()
            {
                return Err("Modelo faster-whisper: informe uma pasta local absoluta contendo model.bin (CTranslate2); nomes do Hugging Face não são aceitos.".into());
            }
        }
        if self.vad_enabled { self.vad()?; }
        Ok(())
    }

    pub fn vad(&self) -> Result<(), String> {
        if !self.vad_enabled { return Ok(()); }
        let path = Path::new(&self.vad_model);
        if self.vad_model.len() > 4096 || !path.is_absolute() || is_symlink_path(path) || !path.is_file() {
            return Err("Configure o modelo Silero VAD pelo painel ou desative o VAD.".into());
        }
        Ok(())
    }

    pub fn whisper(&self) -> Result<(PathBuf, PathBuf), String> {
        pair(&self.whisper_cli, &self.whisper_model, "Whisper")
    }

    pub fn vosk(&self) -> Result<(Option<PathBuf>, PathBuf), String> {
        if self.vosk_model.is_empty() {
            return Err("Configure a pasta do modelo Vosk em Sistema → Voz.".into());
        }
        let model = PathBuf::from(&self.vosk_model);
        if !model.is_absolute() || is_symlink_path(&model) || !model.is_dir() {
            return Err("Pasta do modelo Vosk não encontrada. Revise Sistema → Voz.".into());
        }
        let python = optional_python(&self.vosk_python, "Vosk")?;
        Ok((python, model))
    }

    pub fn faster_whisper(&self) -> Result<(Option<PathBuf>, PathBuf), String> {
        if self.faster_whisper_model.is_empty() {
            return Err("Configure a pasta local do modelo faster-whisper em Sistema → Voz.".into());
        }
        let model = PathBuf::from(&self.faster_whisper_model);
        let model_bin = model.join("model.bin");
        if !model.is_absolute() || is_symlink_path(&model) || !model.is_dir() || is_symlink_path(&model_bin) || !model_bin.is_file() {
            return Err("Pasta local faster-whisper (com model.bin) não encontrada. Revise Sistema → Voz.".into());
        }
        let python = optional_python(&self.faster_whisper_python, "faster-whisper")?;
        Ok((python, model))
    }

    pub fn active_stt_status(&self) -> Result<String, String> {
        match self.normalized_engine()? {
            "whisper_cpp" => {
                self.whisper()?;
                Ok("Motor ativo: Whisper.cpp local pronto. VAD opcional é verificado somente ao transcrever.".into())
            }
            "vosk" => {
                self.vosk()?;
                Ok("Motor ativo: Vosk local configurado (pacote e WAV verificados ao transcrever).".into())
            }
            "faster_whisper" => {
                self.faster_whisper()?;
                Ok("Motor ativo: faster-whisper local configurado (pacote e model.bin offline verificados ao transcrever).".into())
            }
            _ => Err("Motor de transcrição inválido.".into()),
        }
    }

    pub fn piper(&self) -> Result<(PathBuf, PathBuf), String> {
        pair(&self.piper_cli, &self.piper_model, "Piper")
    }

    /// Mesmo executável Piper configurado, com outro modelo (pré-escuta de uma voz instalada).
    pub fn piper_with(&self, model: &Path) -> Result<(PathBuf, PathBuf), String> {
        pair(&self.piper_cli, &model.to_string_lossy(), "Piper")
    }
}

fn optional_python(raw: &str, label: &str) -> Result<Option<PathBuf>, String> {
    if raw.is_empty() { return Ok(None); }
    let python = PathBuf::from(raw);
    if !python.is_absolute() || is_symlink_path(&python) || !python.is_file() {
        return Err(format!("Executável Python para {label} não encontrado. Revise Sistema → Voz."));
    }
    Ok(Some(python))
}

fn pair(binary: &str, model: &str, label: &str) -> Result<(PathBuf, PathBuf), String> {
    if binary.is_empty() || model.is_empty() { return Err(format!("Configure o executável e o modelo {label} em Sistema → Voz.")); }
    let paths = (PathBuf::from(binary), PathBuf::from(model));
    if !paths.0.is_absolute() || is_symlink_path(&paths.0) || !paths.0.is_file() || !paths.1.is_absolute() || is_symlink_path(&paths.1) || !paths.1.is_file() {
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

    #[test]
    fn stt_engines_validate_local_dirs_and_never_fallback() {
        let directory = super::super::create_session_dir().unwrap();
        let whisper_bin = directory.join("whisper.exe");
        let whisper_model = directory.join("ggml.bin");
        fs::write(&whisper_bin, "").unwrap();
        fs::write(&whisper_model, "").unwrap();

        let vosk_dir = directory.join("vosk-pt");
        fs::create_dir_all(&vosk_dir).unwrap();
        let fw_dir = directory.join("fw-small");
        fs::create_dir_all(&fw_dir).unwrap();

        // Unknown engine rejected without modifying state.
        let invalid_engine = VoiceSettings { stt_engine: "cloud_stt".into(), ..Default::default() };
        assert!(invalid_engine.validate().is_err());

        // faster-whisper rejects remote HF model IDs and directories lacking model.bin.
        let hf_id = VoiceSettings { stt_engine: "faster_whisper".into(), faster_whisper_model: "Systran/faster-whisper-small".into(), ..Default::default() };
        assert!(hf_id.validate().is_err());
        let fw_missing_bin = VoiceSettings { stt_engine: "faster_whisper".into(), faster_whisper_model: fw_dir.to_string_lossy().into(), ..Default::default() };
        assert!(fw_missing_bin.validate().is_err());

        fs::write(fw_dir.join("model.bin"), "").unwrap();
        let fw_ready = VoiceSettings { stt_engine: "faster_whisper".into(), faster_whisper_model: fw_dir.to_string_lossy().into(), ..Default::default() };
        assert!(fw_ready.validate().is_ok());
        assert!(fw_ready.active_stt_status().unwrap().contains("faster-whisper"));

        // Selecting vosk without a vosk model must fail instead of falling back to whisper.cpp.
        let vosk_missing_but_whisper_present = VoiceSettings {
            stt_engine: "vosk".into(),
            whisper_cli: whisper_bin.to_string_lossy().into(),
            whisper_model: whisper_model.to_string_lossy().into(),
            ..Default::default()
        };
        assert!(vosk_missing_but_whisper_present.active_stt_status().is_err());

        let vosk_ready = VoiceSettings {
            stt_engine: "vosk".into(),
            vosk_model: vosk_dir.to_string_lossy().into(),
            whisper_cli: whisper_bin.to_string_lossy().into(),
            whisper_model: whisper_model.to_string_lossy().into(),
            ..Default::default()
        };
        assert!(vosk_ready.validate().is_ok());
        assert!(vosk_ready.active_stt_status().unwrap().contains("Vosk"));

        // Legacy JSON without stt_engine defaults to whisper_cpp.
        let legacy: VoiceSettings = serde_json::from_str(r#"{"whisper_cli":"","whisper_model":"","piper_cli":"","piper_model":""}"#).unwrap();
        assert_eq!(legacy.normalized_engine().unwrap(), "whisper_cpp");
        fs::remove_dir_all(directory).unwrap();
    }
}
