use tauri::{AppHandle, Manager, PhysicalPosition, WebviewUrl, WebviewWindowBuilder};

/// Views that may open in their own window. "system" (backup, profiles, plugins) stays in the main window.
const VIEWS: &[&str] = &[
    "overview", "conversation", "notes", "tasks", "memory", "meetings", "productivity", "health", "vision",
    "research", "developer", "earth",
];
const MAX_PANELS: usize = 4;

/// The monitors the operating system reports: name, size and position only.
#[tauri::command]
pub fn list_monitors(app: AppHandle) -> Result<serde_json::Value, String> {
    let monitors = app.available_monitors().map_err(|_| "Não foi possível listar as telas.")?;
    let current = app
        .get_webview_window("main")
        .and_then(|window| window.current_monitor().ok().flatten())
        .map(|monitor| *monitor.position());
    Ok(serde_json::json!(monitors
        .iter()
        .enumerate()
        .map(|(index, monitor)| serde_json::json!({
            "index": index,
            "name": monitor.name().cloned().unwrap_or_else(|| format!("Tela {}", index + 1)).chars().take(60).collect::<String>(),
            "width": monitor.size().width,
            "height": monitor.size().height,
            "x": monitor.position().x,
            "y": monitor.position().y,
            "main": Some(*monitor.position()) == current,
        }))
        .collect::<Vec<_>>()))
}

/// Opens one view in its own window, optionally on another monitor. One window per view; at most four.
#[tauri::command]
pub fn open_panel_window(app: AppHandle, view: String, monitor: Option<usize>) -> Result<String, String> {
    if !VIEWS.contains(&view.as_str()) {
        return Err("Este painel não abre em janela separada.".into());
    }
    let label = format!("panel-{view}");
    if let Some(window) = app.get_webview_window(&label) {
        let _ = window.unminimize();
        window.set_focus().map_err(|_| "Não foi possível focar a janela.")?;
        return Ok(label);
    }
    let open = app.webview_windows().keys().filter(|name| name.starts_with("panel-")).count();
    if open >= MAX_PANELS {
        return Err(format!("Já há {MAX_PANELS} janelas de painel abertas; feche uma antes."));
    }
    let title = format!("Jarvis 3 — {view}");
    let window = WebviewWindowBuilder::new(&app, &label, WebviewUrl::App(format!("index.html#panel={view}").into()))
        .title(title)
        .inner_size(760.0, 640.0)
        .min_inner_size(480.0, 400.0)
        .build()
        .map_err(|_| "Não foi possível abrir a janela.")?;
    if let Some(index) = monitor {
        let monitors = app.available_monitors().map_err(|_| "Não foi possível listar as telas.")?;
        let target = monitors.get(index).ok_or("Tela não encontrada.")?;
        let position = target.position();
        window
            .set_position(PhysicalPosition::new(position.x + 40, position.y + 40))
            .map_err(|_| "Não foi possível mover a janela para a tela escolhida.")?;
    }
    Ok(label)
}

const ORB_LABEL: &str = "orb-float";
const ORB_SIZE: f64 = 180.0;

/// Opens the small always-on-top window that only draws the orb. Idempotent: a second call focuses nothing new.
/// The window carries no core token or URL; the main window sends it plain animation snapshots.
#[tauri::command]
pub fn open_orb_window(app: AppHandle) -> Result<String, String> {
    if app.get_webview_window(ORB_LABEL).is_some() {
        return Ok(ORB_LABEL.into());
    }
    let window = WebviewWindowBuilder::new(&app, ORB_LABEL, WebviewUrl::App("index.html#orb".into()))
        .title("Jarvis 3 — orb")
        .inner_size(ORB_SIZE, ORB_SIZE)
        .resizable(false)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .build()
        .map_err(|_| "Não foi possível abrir a orb flutuante.")?;
    // Start near the bottom-right corner of the screen the main window is on; the user can drag it anywhere.
    if let Some(monitor) = app.get_webview_window("main").and_then(|main| main.current_monitor().ok().flatten()) {
        let scale = monitor.scale_factor();
        let side = (ORB_SIZE * scale) as i32;
        let margin = (24.0 * scale) as i32;
        let x = monitor.position().x + monitor.size().width as i32 - side - margin;
        let y = monitor.position().y + monitor.size().height as i32 - side - margin * 3;
        let _ = window.set_position(PhysicalPosition::new(x, y));
    }
    Ok(ORB_LABEL.into())
}

#[tauri::command]
pub fn close_orb_window(app: AppHandle) -> Result<(), String> {
    match app.get_webview_window(ORB_LABEL) {
        Some(window) => window.close().map_err(|_| "Não foi possível fechar a orb flutuante.".to_string()),
        None => Ok(()),
    }
}
