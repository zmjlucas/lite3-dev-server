//! One private SDK process. Each view pulls the latest binary sample by source.
use lite3_studio_ipc::{read_messages, Samples};
use serde_json::json;
use std::{
    io::{self, Write},
    process::{ChildStdin, Command, Stdio},
    sync::Mutex,
    thread::JoinHandle,
};
use tauri::{ipc::Response, AppHandle, Emitter, Manager, State};

pub(crate) struct Worker {
    stdin: Mutex<ChildStdin>,
    samples: Samples,
    child: Mutex<Option<JoinHandle<bool>>>,
}

#[tauri::command]
pub fn request(line: String, state: State<'_, Worker>) -> Result<(), String> {
    if line.contains('\n') {
        return Err("Invalid message".to_owned());
    }
    let mut pipe = state.stdin.lock().unwrap();
    writeln!(pipe, "{}", line)
        .and_then(|_| pipe.flush())
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn frame(key: String, state: State<'_, Worker>) -> Response {
    let sample = state
        .samples
        .lock()
        .unwrap()
        .get(&key)
        .cloned()
        .unwrap_or_default();
    Response::new(sample)
}

pub fn start(app: AppHandle) -> io::Result<()> {
    let mut cmd;
    if cfg!(debug_assertions) {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let python = if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        };
        cmd = Command::new(root.join(python));
        cmd.arg("-B")
            .arg("-m")
            .arg("apps.studio.worker.main")
            .current_dir(&root);
    } else {
        let mut worker = std::env::current_exe()?;
        worker.set_file_name(if cfg!(windows) {
            "lite3-worker.exe"
        } else {
            "lite3-worker"
        });
        cmd = Command::new(worker);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
    let samples = Samples::default();
    let stdin = child.stdin.take().unwrap();
    let worker_samples = samples.clone();
    let events = app.clone();
    let child = std::thread::spawn(move || {
        let output = child.stdout.take().unwrap();
        if let Err(error) = read_messages(output, &worker_samples, |msg| {
            let _ = events.emit("studio-event", msg);
        }) {
            eprintln!("SDK worker: {}", error);
            let _ = child.kill();
        }
        let stopped = child.wait().is_ok_and(|status| status.success());
        worker_samples.lock().unwrap().clear();
        let _ = events.emit("studio-event", json!({"event":"exit"}));
        stopped
    });
    app.manage(Worker {
        stdin: Mutex::new(stdin),
        samples,
        child: Mutex::new(Some(child)),
    });
    Ok(())
}

/// The installed application tests the same worker and React panel used by operators.
#[tauri::command]
pub async fn finish_check(
    app: AppHandle,
    state: State<'_, Worker>,
    idle: bool,
    panel: bool,
) -> Result<(), String> {
    let file = crate::check_output().ok_or("No installation check requested")?;
    let worker = state
        .child
        .lock()
        .unwrap()
        .take()
        .ok_or("Worker is unavailable")?;
    let stopped = tauri::async_runtime::spawn_blocking(move || worker.join().unwrap_or(false))
        .await
        .map_err(|error| error.to_string())?;
    let report = json!({"idle": idle, "panel": panel, "worker_stopped": stopped});
    std::fs::write(file, report.to_string()).map_err(|error| error.to_string())?;
    app.exit(if idle && panel && stopped { 0 } else { 1 });
    Ok(())
}
