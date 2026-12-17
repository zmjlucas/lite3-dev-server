//! One private SDK process. Each view pulls the latest binary sample by source.
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    io::{self, BufRead, BufReader, Read, Write},
    process::{ChildStdin, Command, Stdio},
    sync::{Arc, Mutex},
    thread::JoinHandle,
};
use tauri::{ipc::Response, AppHandle, Emitter, Manager, State};

type Samples = Arc<Mutex<HashMap<String, Vec<u8>>>>;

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

fn read_messages(
    stdout: impl Read,
    samples: &Samples,
    mut publish: impl FnMut(&Value),
) -> io::Result<()> {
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
        publish(&msg);
    }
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn publish_media_after_reading_binary_data_and_invalidate_on_clear() {
        let stream = b"{\"media\":\"depth\",\"bytes\":3}\n\x00\n\xff{\"event\":\"state\"}\n{\"media\":\"depth\",\"bytes\":0}\n";
        let samples = Samples::default();
        let mut received = Vec::new();
        read_messages(&stream[..], &samples, |message| {
            let frame = samples.lock().unwrap().get("depth").cloned();
            received.push((message.clone(), frame));
        })
        .unwrap();
        let depth = vec![0, b'\n', 255];
        assert_eq!(received[0].1.as_ref(), Some(&depth));
        assert_eq!(received[1], (json!({"event":"state"}), Some(depth)));
        assert_eq!(received[2].1, None);
    }

    #[test]
    fn reject_an_incomplete_frame_before_publishing_it() {
        let stream = b"{\"media\":\"wide\",\"bytes\":5}\nabc";
        let error = read_messages(&stream[..], &Samples::default(), |_| {
            panic!("received a partial frame");
        })
        .unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::UnexpectedEof);
    }
}
