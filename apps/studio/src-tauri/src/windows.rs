use std::sync::atomic::{AtomicU64, Ordering};
use tauri::{
    webview::NewWindowResponse, App, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};

pub fn open(app: &App) -> tauri::Result<()> {
    let host = app.handle().clone();
    let next_id = AtomicU64::new(1);
    let mut main = WebviewWindowBuilder::from_config(app, &app.config().app.windows[0])?;
    if crate::check_output().is_some() {
        main = main.initialization_script("window.lite3InstallCheck = true;");
    }
    let main = main
        .on_new_window(move |url, features| {
            let Some(main) = host.get_webview_window("main") else {
                return NewWindowResponse::Deny;
            };
            if url.path() != "/popout.html"
                || !main.url().is_ok_and(|parent| {
                    parent.scheme() == url.scheme()
                        && parent.host() == url.host()
                        && parent.port() == url.port()
                })
            {
                return NewWindowResponse::Deny;
            }
            let mut kind = String::from("panel");
            let mut title = String::from("Lite3 Studio");
            for (k, v) in url.query_pairs() {
                if k == "kind" && !v.is_empty() {
                    kind = v.into_owned();
                } else if k == "title" && !v.is_empty() {
                    title = v.into_owned();
                }
            }
            let prefix = if kind == "utility" { "utility" } else { "panel" };
            let label = format!("{prefix}-{}", next_id.fetch_add(1, Ordering::Relaxed));
            // WebView2 and WebKit need the opener's native configuration for DOM access.
            let child = WebviewWindowBuilder::new(
                &host,
                &label,
                WebviewUrl::External("about:blank".parse().unwrap()),
            )
            .window_features(features)
            .initialization_script(format!("window.studioWindowLabel = '{label}';"))
            .title(&title)
            .min_inner_size(420.0, 320.0)
            .disable_drag_drop_handler()
            .build();
            match child {
                Ok(window) => NewWindowResponse::Create { window },
                Err(error) => {
                    eprintln!("Cannot open window: {error}");
                    NewWindowResponse::Deny
                }
            }
        })
        .build()?;
    let host = app.handle().clone();
    main.on_window_event(move |event| {
        if matches!(event, WindowEvent::Destroyed) {
            for (label, window) in host.webview_windows() {
                if label.starts_with("panel-") || label.starts_with("utility-") {
                    let _ = window.destroy();
                }
            }
        }
    });
    Ok(())
}

#[tauri::command]
pub fn export_layout(path: String, layout: String) -> Result<(), String> {
    std::fs::write(path, layout).map_err(|error| error.to_string())
}

#[tauri::command]
pub fn import_layout(path: String) -> Result<String, String> {
    std::fs::read_to_string(path).map_err(|error| error.to_string())
}
