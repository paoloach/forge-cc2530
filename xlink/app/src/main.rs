//! 8051 linker compatible with IAR XLINK command lines.
//!
//! With arguments it links like the original (command line, -f files, --IDE2/--IDE3).
//! Without arguments it prints the usage text, like the original.

mod cdb;
mod clock;
mod cmd;
mod driver;
mod link;
mod makelib;
mod msort;
mod obj;
mod opts;
mod out;
mod report;
mod syntax;
mod ubrof;

use std::io::Write;

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() <= 1 {
        // like the original: banner and the option list, exit code 0
        let mut so = std::io::stdout();
        let mut t = format!("\n     {} V{}\n{}", report::PRODUCT, report::VERSION, include_str!("usage.txt"));
        if cfg!(windows) {
            t = t.replace('\n', "\r\n");
        }
        let _ = so.write_all(t.as_bytes());
        let _ = so.flush();
        return;
    }
    // developer aids
    if a.len() >= 3 && a[1] == "--dump-ubrof" {
        for f in &a[2..] {
            let d = std::fs::read(f).unwrap_or_default();
            match ubrof::dump(&d) {
                Ok(s) => print!("{}", s),
                Err(s) => {
                    print!("{}", s);
                    eprintln!("FAILED {}", f);
                }
            }
        }
        return;
    }
    // --make-lib packs object files into a library file instead of linking
    if a.iter().any(|x| x == "--make-lib") {
        let r = makelib::run(&a[1..]);
        let mut so = std::io::stdout();
        let _ = so.write_all(r.text.as_bytes());
        let _ = so.flush();
        std::process::exit(r.code);
    }
    let dump_parts = a.iter().any(|x| x == "--dump-parts");
    let args: Vec<String> = a[1..].iter().filter(|x| *x != "--dump-parts").cloned().collect();
    let r = driver::run(&args);
    let mut text = r.text.clone();
    if !args.iter().any(|x| x == "--IDE2" || x == "--IDE3") && cfg!(windows) {
        text = text.replace('\n', "\r\n");
    }
    let mut so = std::io::stdout();
    let _ = so.write_all(text.as_bytes());
    let _ = so.flush();
    if let Some(l) = &r.linker {
        if let Ok(p) = std::env::var("XL_HEX") {
            let _ = std::fs::write(&p, out::intel_hex(l));
        }
        if dump_parts {
            let mut v: Vec<(i64, String)> = Vec::new();
            for (&(m, p), &ad) in &l.addr {
                let part = &l.mods[m].parts[p];
                let sp = link::space_of(part.mem());
                let a2 = if sp == 1 { l.phys(ad) } else { ad };
                v.push((a2, format!("{:08X} {:x} {} | {} {}", a2, part.size, part.seg, l.mods[m].name, part.no)));
            }
            v.sort();
            let mut e = std::io::stderr();
            for (_, s) in v {
                let _ = writeln!(e, "{}", s);
            }
        }
    }
    std::process::exit(r.code);
}
