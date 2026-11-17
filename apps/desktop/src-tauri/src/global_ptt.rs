//! F8 global (segurar para falar), opt-in e só nesta sessão.
//!
//! O atalho só existe enquanto o painel o ativa: nada é registrado ao iniciar, o
//! registro vale até o app fechar e a tecla F8 só é tirada de outros aplicativos
//! enquanto estiver ligado. O Rust só avisa a janela principal que a tecla desceu
//! ou subiu; quem decide gravar, transcrever e revisar é o mesmo fluxo do botão
//! "Segure para falar". Nenhum áudio, texto ou estado passa por aqui.

use tauri::{AppHandle, Emitter};
use tauri_plugin_global_shortcut::{
    Code, GlobalShortcutExt, Shortcut, ShortcutEvent, ShortcutState,
};

const EVENT: &str = "global-ptt";
const WINDOW: &str = "main";

fn key() -> Shortcut {
    Shortcut::new(None, Code::F8)
}

fn phase(state: ShortcutState) -> &'static str {
    match state {
        ShortcutState::Pressed => "down",
        ShortcutState::Released => "up",
    }
}

fn is_push_to_talk(shortcut: &Shortcut) -> bool {
    *shortcut == key()
}

pub fn plugin<R: tauri::Runtime>() -> tauri::plugin::TauriPlugin<R> {
    tauri_plugin_global_shortcut::Builder::new()
        .with_handler(
            |app: &AppHandle<R>, shortcut: &Shortcut, event: ShortcutEvent| {
                if is_push_to_talk(shortcut) {
                    // Ignored when the window is gone: there is nobody to record for.
                    let _ = app.emit_to(WINDOW, EVENT, phase(event.state));
                }
            },
        )
        .build()
}

#[tauri::command]
pub fn global_ptt(app: AppHandle, enabled: bool) -> Result<(), String> {
    let shortcuts = app.global_shortcut();
    let registered = shortcuts.is_registered(key());
    if enabled && !registered {
        shortcuts.register(key()).map_err(|_| {
            "O sistema recusou o F8: outro aplicativo pode estar usando essa tecla.".to_string()
        })?;
    } else if !enabled && registered {
        shortcuts
            .unregister(key())
            .map_err(|_| "Não foi possível liberar o F8.".to_string())?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_f8_without_modifiers_is_push_to_talk() {
        assert!(is_push_to_talk(&Shortcut::new(None, Code::F8)));
        assert!(!is_push_to_talk(&Shortcut::new(None, Code::F9)));
        assert!(!is_push_to_talk(&Shortcut::new(
            Some(tauri_plugin_global_shortcut::Modifiers::CONTROL),
            Code::F8
        )));
    }

    #[test]
    fn key_states_map_to_the_two_events_the_panel_understands() {
        assert_eq!(phase(ShortcutState::Pressed), "down");
        assert_eq!(phase(ShortcutState::Released), "up");
        assert_eq!(EVENT, "global-ptt");
        assert_eq!(WINDOW, "main");
    }
}
