//! Tiny JSON-file key/value store for client state (watchlists, alerts, ...).
//! Same file and limits as the Python server, so either one can be used.

use crate::util::*;
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex, OnceLock};

const MAX_KEYS: usize = 500;
const MAX_VALUE_BYTES: usize = 262_144;

pub static DATA_DIR: OnceLock<PathBuf> = OnceLock::new();

pub fn data_dir() -> PathBuf {
    DATA_DIR.get().cloned().unwrap_or_else(|| std::env::temp_dir().join(format!("bloomterm-{}", std::process::id())))
}

static STORE: LazyLock<Mutex<Map<String, Value>>> = LazyLock::new(|| Mutex::new(load(&data_dir().join("prefs.json"))));

fn load(path: &Path) -> Map<String, Value> {
    let Ok(text) = std::fs::read_to_string(path) else { return Map::new() };
    match serde_json::from_str(&text) {
        Ok(Value::Object(m)) => m,
        _ => {
            // keep an unreadable store: the next save would overwrite it
            let _ = std::fs::rename(path, path.with_extension("json.bad"));
            Map::new()
        }
    }
}

/// Write-then-rename: a reader never sees half a file.
/// False when the disk refused.
pub fn write_atomic(path: &Path, text: &str) -> bool {
    let name = path.file_name().unwrap_or_default().to_string_lossy();
    let tmp = path.with_file_name(format!(".{name}.{}.tmp", std::process::id()));
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let done = std::fs::write(&tmp, text).and_then(|_| std::fs::rename(&tmp, path));
    if let Err(e) = &done {
        eprintln!("could not save {name}: {e}");
        let _ = std::fs::remove_file(&tmp);
    }
    done.is_ok()
}

pub fn get(key: &str) -> Value {
    lock(&STORE).get(key).cloned().unwrap_or(Value::Null)
}

/// Ok(false): kept in memory, but not saved to disk.
pub fn set(key: &str, value: Value) -> Res<bool> {
    if key.chars().count() > 40 {
        return Err("key too long (40 chars max)".into());
    }
    if value.to_string().len() > MAX_VALUE_BYTES {
        return Err("value too large (256 KB max)".into());
    }
    let mut s = lock(&STORE);
    if !s.contains_key(key) && s.len() >= MAX_KEYS {
        return Err("too many stored keys".into());
    }
    s.insert(key.into(), value);
    let text = serde_json::to_string_pretty(&*s).unwrap_or_default();
    Ok(write_atomic(&data_dir().join("prefs.json"), &text))
}
