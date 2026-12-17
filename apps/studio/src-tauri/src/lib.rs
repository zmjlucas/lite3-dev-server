#[cfg(target_os = "macos")]
mod menu;
mod sidecar;
mod windows;
use tauri::Manager;

fn check_output() -> Option<std::path::PathBuf> {
    let mut args = std::env::args_os().skip(1);
    if args.next()? == "--smoke-test" {
        return args.next().map(std::path::PathBuf::from);
    }
    None
}

pub fn run() {
    let builder = tauri::Builder::default();
    #[cfg(target_os = "macos")]
    let builder = builder.menu(menu::build).on_menu_event(menu::handle);
    builder
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            sidecar::start(app.handle().clone())?;
            windows::open(app)?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            #[cfg(target_os = "macos")]
            menu::install_view_menu,
            sidecar::request,
            sidecar::frame,
            sidecar::finish_check,
            windows::export_layout,
            windows::import_layout
        ])
        .build(tauri::generate_context!())
        .expect("Could not start Lite3 Studio")
        .run(|app, event| {
            // Route other exit requests through the same close checks.
            if let tauri::RunEvent::ExitRequested {
                api, code: None, ..
            } = event
            {
                if let Some(main) = app.get_webview_window("main") {
                    api.prevent_exit();
                    let _ = main.close();
                }
            }
        });
}
