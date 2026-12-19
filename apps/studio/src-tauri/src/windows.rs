use std::{
    collections::HashMap,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex,
    },
};
use tauri::{
    webview::NewWindowResponse, App, LogicalPosition, Manager, Position, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, WindowEvent,
};

const SIDE_GAP: f64 = 14.0;
const EDGE_MARGIN: f64 = 16.0;
const TOPBAR_CLEARANCE: f64 = 72.0;
const CASCADE_STEP_X: f64 = 34.0;
const CASCADE_STEP_Y: f64 = 30.0;
const TITLEBAR_ESTIMATE: f64 = 28.0;
const DRAG_SAVE_THRESHOLD: f64 = 12.0;

#[derive(Clone, Copy, Debug, PartialEq)]
struct Rect {
    x: f64,
    y: f64,
    w: f64,
    h: f64,
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Placement {
    x: f64,
    y: f64,
    w: f64,
    h: f64,
}

#[derive(Clone, Copy, Debug)]
struct SavedPlacement {
    x: f64,
    y: f64,
    monitor: Rect,
}

fn rect_contains_point(rect: Rect, x: f64, y: f64) -> bool {
    x >= rect.x && x <= rect.x + rect.w && y >= rect.y && y <= rect.y + rect.h
}

fn clamp_placement(x: f64, y: f64, w: f64, h: f64, work: Rect) -> Placement {
    let max_w = (work.w - EDGE_MARGIN * 2.0).max(320.0);
    let max_h = (work.h - EDGE_MARGIN * 2.0 - TITLEBAR_ESTIMATE).max(260.0);
    let w = w.min(max_w);
    let h = h.min(max_h);
    let outer_h = h + TITLEBAR_ESTIMATE;
    let min_x = work.x + EDGE_MARGIN;
    let max_x = (work.x + work.w - w - EDGE_MARGIN).max(min_x);
    let min_y = work.y + EDGE_MARGIN;
    let max_y = (work.y + work.h - outer_h - EDGE_MARGIN).max(min_y);
    Placement {
        x: x.clamp(min_x, max_x).round(),
        y: y.clamp(min_y, max_y).round(),
        w: w.round(),
        h: h.round(),
    }
}

/// Deduce the best screen position for a utility window in logical coordinates:
/// 1. Restore the user's manually dragged position if still on the same monitor.
/// 2. If there is unobstructed room beside the main window (right first, then left),
///    dock beside it so the live robot workspace stays completely clear.
/// 3. Otherwise, place at the optical center of the main window's workspace below
///    the TopBar so E-STOP and status chrome remain visible.
/// 4. Cascade away from any already-open utility windows so titlebars never stack.
fn deduce_utility_placement(
    main: Rect,
    work: Rect,
    req_w: f64,
    req_h: f64,
    existing: &[(f64, f64)],
    saved: Option<SavedPlacement>,
) -> Placement {
    let clamped = clamp_placement(0.0, 0.0, req_w, req_h, work);
    let (w, h) = (clamped.w, clamped.h);
    let outer_h = h + TITLEBAR_ESTIMATE;

    if let Some(prev) = saved {
        let same_monitor = (prev.monitor.x - work.x).abs() < 2.0
            && (prev.monitor.y - work.y).abs() < 2.0
            && (prev.monitor.w - work.w).abs() < 2.0
            && (prev.monitor.h - work.h).abs() < 2.0;
        if same_monitor && rect_contains_point(work, prev.x + w * 0.5, prev.y + outer_h * 0.5) {
            return clamp_placement(prev.x, prev.y, w, h, work);
        }
    }

    let right_space = (work.x + work.w) - (main.x + main.w);
    let left_space = main.x - work.x;

    let (mut x, mut y) = if right_space >= w + SIDE_GAP + EDGE_MARGIN {
        (main.x + main.w + SIDE_GAP, main.y)
    } else if left_space >= w + SIDE_GAP + EDGE_MARGIN {
        (main.x - w - SIDE_GAP, main.y)
    } else {
        // Optical center over the visible portion of the main workspace,
        // keeping TopBar & E-STOP unobstructed when possible.
        let vis_left = main.x.max(work.x);
        let vis_right = (main.x + main.w).min(work.x + work.w);
        let vis_w = (vis_right - vis_left).max(w);
        let workspace_top = main.y.max(work.y) + TOPBAR_CLEARANCE;
        let vis_bottom = (main.y + main.h).min(work.y + work.h);
        let workspace_h = (vis_bottom - workspace_top).max(outer_h);
        let cx = vis_left + (vis_w - w) * 0.5;
        let cy = if workspace_h >= outer_h {
            workspace_top + (workspace_h - outer_h) * 0.38
        } else {
            main.y.max(work.y) + ((vis_bottom - main.y.max(work.y)) - outer_h) * 0.42
        };
        (cx, cy)
    };

    // Cascade cleanly if another utility window already occupies the same origin.
    let max_x = (work.x + work.w - w - EDGE_MARGIN).max(work.x + EDGE_MARGIN);
    let max_y = (work.y + work.h - outer_h - EDGE_MARGIN).max(work.y + EDGE_MARGIN);
    let top_y = (main.y.max(work.y) + TOPBAR_CLEARANCE).min(max_y);
    for _ in 0..8 {
        let candidate = clamp_placement(x, y, w, h, work);
        let collides = existing
            .iter()
            .any(|(ex, ey)| (ex - candidate.x).abs() < 32.0 && (ey - candidate.y).abs() < 26.0);
        if !collides {
            return candidate;
        }
        let next_x = candidate.x + CASCADE_STEP_X;
        let next_y = candidate.y + CASCADE_STEP_Y;
        x = if next_x <= max_x {
            next_x
        } else {
            (candidate.x - CASCADE_STEP_X * 2.0).max(work.x + EDGE_MARGIN)
        };
        y = if next_y <= max_y { next_y } else { top_y };
    }

    clamp_placement(x, y, w, h, work)
}

fn compute_native_placement(
    host: &tauri::AppHandle,
    main: &WebviewWindow,
    req_w: f64,
    req_h: f64,
    saved: Option<SavedPlacement>,
) -> Option<(Placement, Rect)> {
    let scale = main.scale_factor().ok().filter(|s| *s > 0.0).unwrap_or(1.0);
    let pos = main.outer_position().ok()?;
    let size = main.outer_size().ok()?;
    let main_rect = Rect {
        x: pos.x as f64 / scale,
        y: pos.y as f64 / scale,
        w: size.width as f64 / scale,
        h: size.height as f64 / scale,
    };
    let monitor = main.current_monitor().ok().flatten()?;
    let m_scale = monitor.scale_factor();
    let m_scale = if m_scale > 0.0 { m_scale } else { scale };
    let area = monitor.work_area();
    let work_rect = Rect {
        x: area.position.x as f64 / m_scale,
        y: area.position.y as f64 / m_scale,
        w: area.size.width as f64 / m_scale,
        h: area.size.height as f64 / m_scale,
    };

    let mut existing = Vec::new();
    for (label, win) in host.webview_windows() {
        if !label.starts_with("utility-") {
            continue;
        }
        if let Ok(p) = win.outer_position() {
            let s = win
                .scale_factor()
                .ok()
                .filter(|v| *v > 0.0)
                .unwrap_or(m_scale);
            existing.push((p.x as f64 / s, p.y as f64 / s));
        }
    }

    let placement = deduce_utility_placement(main_rect, work_rect, req_w, req_h, &existing, saved);
    Some((placement, work_rect))
}

pub fn open(app: &App) -> tauri::Result<()> {
    let host = app.handle().clone();
    let next_id = AtomicU64::new(1);
    let saved_positions: Arc<Mutex<HashMap<String, SavedPlacement>>> =
        Arc::new(Mutex::new(HashMap::new()));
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
            let mut role = String::new();
            let mut title = String::from("Lite3 Studio");
            let mut req_w: Option<f64> = None;
            let mut req_h: Option<f64> = None;
            for (k, v) in url.query_pairs() {
                if k == "kind" && !v.is_empty() {
                    kind = v.into_owned();
                } else if k == "role" && !v.is_empty() {
                    role = v.into_owned();
                } else if k == "title" && !v.is_empty() {
                    title = v.into_owned();
                } else if k == "w" {
                    req_w = v.parse::<f64>().ok().filter(|n| *n >= 320.0);
                } else if k == "h" {
                    req_h = v.parse::<f64>().ok().filter(|n| *n >= 260.0);
                }
            }
            let is_utility = kind == "utility";
            let prefix = if is_utility { "utility" } else { "panel" };
            let label = format!("{prefix}-{}", next_id.fetch_add(1, Ordering::Relaxed));

            let saved = if is_utility && !role.is_empty() {
                saved_positions
                    .lock()
                    .ok()
                    .and_then(|map| map.get(&role).copied())
            } else {
                None
            };
            let deduced = if is_utility {
                compute_native_placement(
                    &host,
                    &main,
                    req_w.unwrap_or(500.0),
                    req_h.unwrap_or(580.0),
                    saved,
                )
            } else {
                None
            };

            // WebView2 and WebKit need the opener's native configuration for DOM access.
            let mut builder = WebviewWindowBuilder::new(
                &host,
                &label,
                WebviewUrl::External("about:blank".parse().unwrap()),
            )
            .window_features(features)
            .initialization_script(format!("window.studioWindowLabel = '{label}';"))
            .title(&title)
            .min_inner_size(420.0, 320.0)
            .disable_drag_drop_handler();

            if let Some((placement, _)) = deduced {
                builder = builder
                    .inner_size(placement.w, placement.h)
                    .position(placement.x, placement.y);
            }

            match builder.build() {
                Ok(window) => {
                    if let Some((placement, work_rect)) = deduced {
                        // Explicitly apply logical position after build so platform
                        // window_features defaults cannot pull the window off-center.
                        let _ = window.set_position(Position::Logical(LogicalPosition::new(
                            placement.x,
                            placement.y,
                        )));
                        if !role.is_empty() {
                            let store = Arc::clone(&saved_positions);
                            let role_key = role.clone();
                            let win_for_scale = window.clone();
                            let initial_x = placement.x;
                            let initial_y = placement.y;
                            window.on_window_event(move |event| {
                                if let WindowEvent::Moved(phys) = event {
                                    let scale = win_for_scale
                                        .scale_factor()
                                        .ok()
                                        .filter(|s| *s > 0.0)
                                        .unwrap_or(1.0);
                                    let lx = phys.x as f64 / scale;
                                    let ly = phys.y as f64 / scale;
                                    let moved = (lx - initial_x).abs() > DRAG_SAVE_THRESHOLD
                                        || (ly - initial_y).abs() > DRAG_SAVE_THRESHOLD;
                                    if !moved {
                                        return;
                                    }
                                    if let Ok(mut map) = store.lock() {
                                        map.insert(
                                            role_key.clone(),
                                            SavedPlacement {
                                                x: lx,
                                                y: ly,
                                                monitor: work_rect,
                                            },
                                        );
                                    }
                                }
                            });
                        }
                    }
                    NewWindowResponse::Create { window }
                }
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn centers_optically_below_topbar_on_laptop_screen() {
        let work = Rect {
            x: 0.0,
            y: 38.0,
            w: 1470.0,
            h: 854.0,
        };
        let main = Rect {
            x: 55.0,
            y: 38.0,
            w: 1360.0,
            h: 854.0,
        };
        let p = deduce_utility_placement(main, work, 460.0, 560.0, &[], None);
        assert_eq!(p.w, 460.0);
        assert_eq!(p.h, 560.0);
        // Horizontally centered over main window
        assert_eq!(p.x, 505.0);
        // Below TopBar and fully inside work area
        assert!(p.y >= main.y + TOPBAR_CLEARANCE);
        assert!(p.y + p.h + TITLEBAR_ESTIMATE <= work.y + work.h - EDGE_MARGIN + 1.0);
    }

    #[test]
    fn docks_beside_main_window_on_wide_display() {
        let work = Rect {
            x: 0.0,
            y: 25.0,
            w: 2560.0,
            h: 1380.0,
        };
        let main = Rect {
            x: 100.0,
            y: 80.0,
            w: 1360.0,
            h: 900.0,
        };
        let p = deduce_utility_placement(main, work, 520.0, 600.0, &[], None);
        assert_eq!(p.x, main.x + main.w + SIDE_GAP);
        assert_eq!(p.y, main.y);
    }

    #[test]
    fn docks_left_when_only_left_side_has_room() {
        let work = Rect {
            x: 0.0,
            y: 25.0,
            w: 2560.0,
            h: 1380.0,
        };
        let main = Rect {
            x: 1120.0,
            y: 80.0,
            w: 1360.0,
            h: 900.0,
        };
        let p = deduce_utility_placement(main, work, 520.0, 600.0, &[], None);
        assert_eq!(p.x, main.x - 520.0 - SIDE_GAP);
        assert_eq!(p.y, main.y);
    }

    #[test]
    fn cascades_when_another_utility_window_occupies_origin() {
        let work = Rect {
            x: 0.0,
            y: 38.0,
            w: 1470.0,
            h: 854.0,
        };
        let main = Rect {
            x: 55.0,
            y: 38.0,
            w: 1360.0,
            h: 854.0,
        };
        let first = deduce_utility_placement(main, work, 520.0, 600.0, &[], None);
        let second =
            deduce_utility_placement(main, work, 520.0, 600.0, &[(first.x, first.y)], None);
        assert!((second.x - first.x).abs() >= 22.0 || (second.y - first.y).abs() >= 22.0);
        assert!(second.y + second.h + TITLEBAR_ESTIMATE <= work.y + work.h - EDGE_MARGIN + 1.0);
    }

    #[test]
    fn cascades_tall_window_near_center_without_jumping_far_left() {
        let work = Rect {
            x: 0.0,
            y: 38.0,
            w: 1470.0,
            h: 854.0,
        };
        let main = Rect {
            x: 203.0,
            y: 38.0,
            w: 1360.0,
            h: 854.0,
        };
        let conn = deduce_utility_placement(main, work, 520.0, 600.0, &[], None);
        let deploy = deduce_utility_placement(main, work, 560.0, 640.0, &[(conn.x, conn.y)], None);
        let x = deploy.x;
        assert!(x >= 450.0, "expected deploy near center, got {x}");
        assert!((deploy.x - conn.x).abs() >= 32.0 || (deploy.y - conn.y).abs() >= 26.0);
        assert!(deploy.y + deploy.h + TITLEBAR_ESTIMATE <= work.y + work.h - EDGE_MARGIN + 1.0);
    }

    #[test]
    fn restores_user_dragged_position_on_same_monitor() {
        let work = Rect {
            x: 0.0,
            y: 38.0,
            w: 1470.0,
            h: 854.0,
        };
        let main = Rect {
            x: 55.0,
            y: 38.0,
            w: 1360.0,
            h: 854.0,
        };
        let saved = SavedPlacement {
            x: 820.0,
            y: 140.0,
            monitor: work,
        };
        let p = deduce_utility_placement(main, work, 460.0, 560.0, &[], Some(saved));
        assert_eq!(p.x, 820.0);
        assert_eq!(p.y, 140.0);
    }
}
