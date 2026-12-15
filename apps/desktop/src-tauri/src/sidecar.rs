//! One private SDK process. Each view pulls the latest binary sample by source.
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    io::{self, BufRead, BufReader, Read, Write},
    process::{ChildStdin, Command, Stdio},
    sync::{Arc, Mutex},
};
use tauri::{AppHandle, Emitter, Manager, State, ipc::Response};

type Samples = Arc<Mutex<HashMap<String, Vec<u8>>>>;

pub(crate) struct Worker {
    stdin: Mutex<ChildStdin>,
    samples: Samples,
}

#[tauri::command]
pub fn request(line: String, state: State<'_, Worker>) -> Result<(), String> {
    if line.contains('\n') {
        return Err("Invalid message".to_owned());
    }
    let mut pipe = state.stdin.lock().unwrap();
    writeln!(pipe, "{}", line).and_then(|_| pipe.flush()).map_err(|e| e.to_string())
}

#[tauri::command]
pub fn frame(key: String, state: State<'_, Worker>) -> Response {
    let sample = state.samples.lock().unwrap().get(&key).cloned().unwrap_or_default();
    Response::new(sample)
}

fn read_messages(app: &AppHandle, stdout: impl Read, samples: &Samples) -> io::Result<()> {
    let mut input = BufReader::new(stdout);
    let mut line = String::new();
    loop {
        line.clear();
        if input.read_line(&mut line)? == 0 {
            return Ok(());
        }
        let msg: Value = serde_json::from_str(&line)?;
        if let Some(key) = msg["media"].as_str() {
            let count = msg["bytes"].as_u64().unwrap_or(0);
            let mut bytes = vec![0; count as usize];
            input.read_exact(&mut bytes)?;
            let mut store = samples.lock().unwrap();
            if bytes.is_empty() {
                store.remove(key);
            } else {
                store.insert(key.to_owned(), bytes);
            }
        }
        let _ = app.emit("studio-event", &msg);
    }
}

pub fn start(app: AppHandle) -> io::Result<()> {
    let mut cmd;
    if cfg!(debug_assertions) {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let python = if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" };
        cmd = Command::new(root.join(python));
        cmd.arg("-B").arg("-m").arg("apps.desktop.backend.main").current_dir(&root);
    } else {
        let mut worker = std::env::current_exe()?;
        worker.set_file_name(if cfg!(windows) { "lite3-worker.exe" } else { "lite3-worker" });
        cmd = Command::new(worker);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
    let samples = Samples::default();
    app.manage(Worker {
        stdin: Mutex::new(child.stdin.take().unwrap()),
        samples: samples.clone(),
    });
    std::thread::spawn(move || {
        if let Err(error) = read_messages(&app, child.stdout.take().unwrap(), &samples) {
            eprintln!("SDK worker: {}", error);
            let _ = child.kill();
        }
        let _ = child.wait();
        samples.lock().unwrap().clear();
        let _ = app.emit("studio-event", json!({"event":"exit"}));
    });
    Ok(())
}
