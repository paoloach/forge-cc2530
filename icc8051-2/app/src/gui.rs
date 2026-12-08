//! `--screenshot <file.png>`: this is a command-line program, so no window is opened. The
//! console output of a run without a source file (banner and option list) is drawn as a
//! terminal-style picture and saved as a PNG.

pub fn run(shot: Option<String>) -> i32 {
    let path = match shot {
        Some(p) => p,
        None => {
            eprintln!("This is a command-line program: use it with compiler arguments.");
            return 0;
        }
    };
    let r = crate::driver::run(&[]);
    let (out, _) = r.render();
    let text = out.replace("\r\n", "\n");
    let png = crate::png::render_terminal("icc8051 (Rust) - command line", &text);
    if let Some(dir) = std::path::Path::new(&path).parent() {
        if !dir.as_os_str().is_empty() {
            let _ = std::fs::create_dir_all(dir);
        }
    }
    match std::fs::write(&path, png) {
        Ok(_) => 0,
        Err(_) => 4,
    }
}
