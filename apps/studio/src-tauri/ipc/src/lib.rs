//! Read worker events and publish a frame only after the full payload arrives.
use serde_json::Value;
use std::{
    collections::HashMap,
    io::{self, BufRead, BufReader, Read},
    sync::{Arc, Mutex},
};

pub type Samples = Arc<Mutex<HashMap<String, Vec<u8>>>>;

pub fn read_messages(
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
        assert_eq!(
            received[1],
            (serde_json::json!({"event":"state"}), Some(depth))
        );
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
