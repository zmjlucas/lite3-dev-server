use tauri::{
    menu::{
        Menu, MenuEvent, MenuItem, MenuItemKind, PredefinedMenuItem, Submenu, WINDOW_SUBMENU_ID,
    },
    AppHandle, Emitter, Manager, ResourceId, Webview, Wry,
};

const CLOSE_PANEL: &str = "studio-close-panel";
const CLOSE_WINDOW: &str = "studio-close-window";
const QUIT: &str = "studio-quit";

pub fn build(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let menu = Menu::default(app)?;
    // Tauri gives predefined items generated IDs. Compare their default labels
    // without the mnemonic markers that AppKit removes when it builds the menu.
    let close = PredefinedMenuItem::close_window(app, None)?
        .text()?
        .replace('&', "");
    let quit = PredefinedMenuItem::quit(app, None)?
        .text()?
        .replace('&', "");
    for item in menu.items()? {
        let MenuItemKind::Submenu(submenu) = item else {
            continue;
        };
        for (index, entry) in submenu.items()?.into_iter().enumerate() {
            let MenuItemKind::Predefined(item) = entry else {
                continue;
            };
            // Both File and Window use Command-W in the default menu.
            let title = item.text()?.replace('&', "");
            let action = if title == close && submenu.id() == WINDOW_SUBMENU_ID {
                MenuItem::with_id(app, CLOSE_WINDOW, title, true, None::<&str>)?
            } else if title == close {
                MenuItem::with_id(app, CLOSE_PANEL, "Close Panel", true, Some("Cmd+W"))?
            } else if title == quit {
                MenuItem::with_id(app, QUIT, title, true, Some("Cmd+Q"))?
            } else {
                continue;
            };
            submenu.remove(&item)?;
            submenu.insert(&action, index)?;
        }
    }
    Ok(menu)
}

// Replace only View so that Studio keeps its Close Panel and Quit handlers.
#[tauri::command]
pub fn install_view_menu(webview: Webview, rid: ResourceId) -> tauri::Result<()> {
    let view = webview.resources_table().get::<Submenu<Wry>>(rid)?;
    let menu = webview
        .app_handle()
        .menu()
        .ok_or(tauri::Error::UnexpectedMenuKind)?;
    for (index, item) in menu.items()?.into_iter().enumerate() {
        let MenuItemKind::Submenu(submenu) = item else {
            continue;
        };
        if submenu.text()? == "View" {
            menu.insert(view.as_ref(), index)?;
            return menu.remove(&submenu);
        }
    }
    Err(tauri::Error::UnexpectedMenuKind)
}

pub fn handle(app: &AppHandle, event: MenuEvent) {
    // AppKit's predefined Quit can terminate before Studio checks unsaved edits.
    if event.id() == QUIT {
        if let Some(main) = app.get_webview_window("main") {
            let _ = main.set_focus();
            let _ = main.close();
        }
        return;
    }
    let Some(window) = app
        .webview_windows()
        .into_values()
        .find(|window| window.is_focused().unwrap_or(false))
    else {
        return;
    };
    match event.id().as_ref() {
        CLOSE_PANEL => {
            // The main webview owns Dockview, including all detached tabs.
            let _ = app.emit_to("main", CLOSE_PANEL, window.label());
        }
        CLOSE_WINDOW => {
            let _ = window.close();
        }
        _ => {}
    }
}
