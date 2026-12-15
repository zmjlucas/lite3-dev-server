mod sidecar;
mod windows;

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
        .run(tauri::generate_context!())
        .expect("Could not start Lite3 Studio");
}
