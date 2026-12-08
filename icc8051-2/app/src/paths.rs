//! Path helpers that behave the same on Windows and Linux.
//!
//! Option files written by the Windows IDE use `\` and drive letters; on Linux the separators
//! are converted and file names are looked up without regard to case when the exact name is
//! missing (Windows file systems are case-insensitive, and Z-Stack relies on that).

use std::path::{Component, Path, PathBuf};

/// Convert a path written for Windows to the host's separators.
pub fn native(p: &str) -> String {
    if cfg!(windows) {
        p.to_string()
    } else {
        p.replace('\\', "/")
    }
}

/// Lexically normalise a path: remove `.` and resolve `..` without touching the file system.
pub fn normalize(p: &Path) -> String {
    let mut out: Vec<String> = Vec::new();
    let mut prefix = String::new();
    let mut rooted = false;
    for c in p.components() {
        match c {
            Component::Prefix(px) => prefix = px.as_os_str().to_string_lossy().into_owned(),
            Component::RootDir => rooted = true,
            Component::CurDir => {}
            Component::ParentDir => {
                if out.pop().is_none() && !rooted {
                    out.push("..".into());
                }
            }
            Component::Normal(s) => out.push(s.to_string_lossy().into_owned()),
        }
    }
    let sep = if cfg!(windows) { "\\" } else { "/" };
    let mut s = prefix;
    if rooted {
        s.push_str(sep);
    }
    s.push_str(&out.join(sep));
    s
}

/// Find a file, falling back to a case-insensitive match of each component (non-Windows).
pub fn find_file(p: &Path) -> Option<PathBuf> {
    if p.is_file() {
        return Some(p.to_path_buf());
    }
    if cfg!(windows) {
        return None;
    }
    let mut cur = PathBuf::new();
    for c in p.components() {
        match c {
            Component::Normal(name) => {
                let direct = cur.join(name);
                if direct.exists() {
                    cur = direct;
                    continue;
                }
                let want = name.to_string_lossy().to_lowercase();
                let dir = if cur.as_os_str().is_empty() { PathBuf::from(".") } else { cur.clone() };
                let mut found = None;
                if let Ok(rd) = std::fs::read_dir(&dir) {
                    for e in rd.flatten() {
                        if e.file_name().to_string_lossy().to_lowercase() == want {
                            found = Some(e.path());
                            break;
                        }
                    }
                }
                cur = found?;
            }
            other => cur.push(other.as_os_str()),
        }
    }
    if cur.is_file() {
        Some(cur)
    } else {
        None
    }
}

/// Escape a string for the IDE protocol (`\` -> `\\`, `"` -> `\"`, newline -> `\n`).
pub fn ide_escape(s: &str) -> String {
    let mut o = String::new();
    for c in s.chars() {
        match c {
            '\\' => o.push_str("\\\\"),
            '"' => o.push_str("\\\""),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            _ => o.push(c),
        }
    }
    o
}
