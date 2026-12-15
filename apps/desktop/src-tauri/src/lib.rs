mod sidecar;
mod windows;
use tauri::Manager;

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            sidecar::start(app.handle().clone())?;
            windows::open(app)?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            sidecar::request,
            sidecar::frame,
            windows::export_layout,
            windows::import_layout
        ])
        .build(tauri::generate_context!())
        .expect("Could not start Lite3 Studio")
        .run(|app, event| {
            // The application menu and Command-Q also need the editor close guard.
            if let tauri::RunEvent::ExitRequested { api, code: None, .. } = event {
                if let Some(main) = app.get_webview_window("main") {
                    api.prevent_exit();
                    let _ = main.close();
                }
            }
        });
}
