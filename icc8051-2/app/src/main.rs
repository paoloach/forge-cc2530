//! icc8051 — a portable (Windows/Linux) 8051 C compiler compatible with the command line,
//! console output and list files of the original IAR icc8051 V10.20 for the Z-Stack
//! configuration (banked code, large data, xdata reentrant).
//!
//! Run with compiler arguments it behaves as the command-line compiler. `--gui` opens a small
//! window to run compilations; `--screenshot <file.png>` opens that window, draws it and saves
//! a picture.

mod ast;
mod clock;
mod cmdline;
mod diag;
mod driver;
mod emit;
mod gen;
mod gui;
mod inline;
mod lex;
mod lifetime;
mod merge;
mod listing;
mod obj;
mod opt;
mod outline;
mod parse;
mod paths;
mod png;
mod pp;
mod ubrof;

use std::io::Write;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Some(i) = args.iter().position(|a| a == "--screenshot") {
        let out = args.get(i + 1).cloned().unwrap_or_else(|| "screenshot.png".into());
        std::process::exit(gui::run(Some(out)));
    }
    if args.iter().any(|a| a == "--gui") {
        std::process::exit(gui::run(None));
    }
    let r = driver::run(&args);
    let (out, err) = r.render();
    let so = std::io::stdout();
    let mut so = so.lock();
    let _ = so.write_all(out.as_bytes());
    let _ = so.flush();
    if !err.is_empty() {
        let _ = std::io::stderr().write_all(err.as_bytes());
    }
    std::process::exit(r.exit);
}
