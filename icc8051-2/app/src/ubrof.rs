//! Object file (.r51, UBROF) output.
//!
//! The native UBROF writer is not finished yet (see MECHANICS.md, "Object file"). Until it is,
//! the object file is produced from the generated assembler source with the IAR assembler
//! (a8051) when it is installed next to this program or in the standard IAR folder: the result
//! is the same object the assembler makes from our .s51, which links with xlink. Where no
//! assembler is found (Linux), no object file can be written and an error is reported.

use std::path::{Path, PathBuf};

fn find_assembler() -> Option<PathBuf> {
    let mut cands = Vec::new();
    if let Ok(p) = std::env::var("ICC8051_A8051") {
        cands.push(PathBuf::from(p));
    }
    // The IAR assembler may have been renamed (a8051_.exe) when the tools are replaced by
    // portable ones, like icc8051_.exe; look for both names.
    let names = ["a8051.exe", "a8051_.exe", "a8051", "a8051_"];
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            dirs.push(dir.to_path_buf());
        }
    }
    dirs.push(PathBuf::from(r"C:\Program Files (x86)\IAR Systems\Embedded Workbench 8.0\8051\bin"));
    for d in &dirs {
        for n in names {
            cands.push(d.join(n));
        }
    }
    // Never pick ourselves if a future portable assembler takes the a8051 name.
    let me = std::env::current_exe().ok().and_then(|p| p.canonicalize().ok());
    cands.into_iter().find(|p| p.is_file() && p.canonicalize().ok() != me)
}

/// Write `obj` from the assembler source text `s51_text`. Returns an error message on failure.
pub fn write_object(s51_text: &str, obj: &Path, debug: bool) -> Result<(), String> {
    let asm = match find_assembler() {
        Some(a) => a,
        None => return Err("no object file writer is available on this system (native UBROF output is not implemented yet)".into()),
    };
    // Debug records in UBROF refer to the assembler source: preserve it in
    // debug builds so the reference remains valid after compilation.
    let tmp = if debug {
        obj.with_extension("r51.s51")
    } else {
        std::env::temp_dir().join(format!("icc8051_{}_{}.s51", std::process::id(), obj.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default()))
    };
    std::fs::write(&tmp, s51_text).map_err(|e| e.to_string())?;
    let mut cmd = std::process::Command::new(asm);
    cmd.arg(&tmp).arg("-o").arg(obj).arg("-S");
    if debug {
        cmd.arg("-r");
    }
    let out = cmd.output().map_err(|e| e.to_string());
    if !debug {
        let _ = std::fs::remove_file(&tmp);
    }
    let out = out?;
    if out.status.success() {
        Ok(())
    } else {
        Err(format!("assembling the object file failed: {}", String::from_utf8_lossy(&out.stdout).lines().filter(|l| l.contains("Error")).collect::<Vec<_>>().join(" ")))
    }
}
