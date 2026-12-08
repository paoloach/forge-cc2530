//! One link from a command line: messages (plain or IDE protocol), output files, exit code.

use crate::link::{Linker, Msg};
use crate::{clock, cmd, opts, out, report};

pub struct RunResult {
    /// Exit code: 0 ok, 2 errors, 3 fatal error.
    pub code: i32,
    /// What the program prints.
    pub text: String,
    /// Plain-language lines for the window.
    pub lines: Vec<String>,
    pub linker: Option<Linker>,
}

fn esc(s: &str) -> String {
    s.replace('\\', "\\\\").replace('"', "\\\"").replace('\n', "\\n")
}

struct Out {
    ide: u8,
    s: String,
}

impl Out {
    fn rec(&mut self, body: &str) {
        self.s.push_str(&format!("$$TOOL_BEGIN $$VERSION \"{}\" {} $$TOOL_END \r\n", self.ide, body));
    }
    fn dep(&mut self, p: &str) {
        if self.ide > 0 {
            self.rec(&format!("$$DEP_BEGIN $$FILEPATH \"{}\"", esc(p)));
        }
    }
    fn out(&mut self, p: &str) {
        if self.ide > 0 {
            self.rec(&format!("$$OUT_BEGIN $$FILEPATH \"{}\"", esc(p)));
        }
    }
    fn text(&mut self, t: &str) {
        if self.ide > 0 {
            self.rec(&format!("$$MSG_BEGIN $$MSG_POS \"0\" \"0\" \"0\" \"0\" $$TYPE \"2\" $$TXT_BEGIN \"{}\"", esc(t)));
        } else {
            self.s.push_str(t);
        }
    }
    fn diag(&mut self, m: &Msg, file: Option<&str>) {
        if self.ide > 0 {
            let ty = match m.sev {
                'w' => 10,
                'f' => 12,
                _ => 11,
            };
            let fp = file.map(|f| format!(" $$FILEPATH \"{}\"", esc(f))).unwrap_or_default();
            self.rec(&format!("$$MSG_BEGIN $$MSG_POS \"0\" \"0\" \"0\" \"0\" $$TYPE \"{}\" $$TAG \"{}\"{} $$TXT_BEGIN \"{}\n\"", ty, m.tag(), fp, esc(&m.text)));
        } else {
            self.s.push_str(&m.line());
            self.s.push('\n');
        }
    }
    fn finish(&mut self) {
        if self.ide > 0 {
            self.s.push_str(" $$TOOL_EXIT");
        }
    }
}

fn banner(o: &mut Out) {
    o.text(&format!("\n     {} V{}\n", report::PRODUCT, report::VERSION));
}

/// Run one link.
pub fn run(args: &[String]) -> RunResult {
    run_with(args, true)
}

/// Run one link; with `write` false nothing is written to disk (a preview).
pub fn run_with(args: &[String], write: bool) -> RunResult {
    let ide = if args.iter().any(|a| a == "--IDE3") {
        3
    } else if args.iter().any(|a| a == "--IDE2") {
        2
    } else {
        0
    };
    let mut o = Out { ide, s: String::new() };
    let mut lines = Vec::new();
    let fatal = |o: &mut Out, lines: &mut Vec<String>, text: String| -> RunResult {
        let m = Msg { sev: 'f', id: 12, text: text.clone() };
        o.diag(&m, None);
        lines.push(m.line());
        o.finish();
        RunResult { code: 3, text: std::mem::take(&mut o.s), lines: std::mem::take(lines), linker: None }
    };
    let c = match cmd::expand(args) {
        Ok(c) => c,
        Err((e, _)) => {
            banner(&mut o);
            return fatal(&mut o, &mut lines, e);
        }
    };
    for f in &c.files {
        o.dep(&report::abs_path(&f.to_string_lossy()));
    }
    banner(&mut o);
    let op = match opts::parse(&c) {
        Ok(x) => x,
        Err((e, _)) => return fatal(&mut o, &mut lines, e),
    };
    if op.inputs.is_empty() {
        return fatal(&mut o, &mut lines, "No input files".into());
    }
    let mut l = Linker { opts: op, cmdline_display: c.display.clone(), ..Default::default() };
    if l.opts.debug.is_some() && l.opts.format.as_deref().map(|f| !f.is_empty() && f != "debug" && f != "ubrof").unwrap_or(false) {
        l.warn(33, "Using \"-r\" overrides format options. Generating debugging output for C-SPY".into());
    }
    if let Some(lf) = l.opts.list.clone() {
        o.out(&report::abs_path(&lf));
    }
    let res = l.run();
    let files: Vec<String> = l.files.iter().map(|f| report::abs_path(f)).collect();
    for f in &files {
        o.dep(f);
    }
    if let Err(e) = res {
        return fatal(&mut o, &mut lines, e);
    }
    let now = clock::now();
    let failed = l.errors() > 0 && !l.opts.force;
    // output file
    if let Some(of) = l.opts.output.clone() {
        if !failed && write {
            let (fmt, debug) = report::format_of(&l);
            let data: Result<Vec<u8>, String> = if debug {
                let name = std::path::Path::new(&of).file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
                Ok(report::ubrof_debug(&l, &name, now.day as u8, now.month as u8, now.year as u16))
            } else {
                write_format(&l, &fmt)
            };
            match data {
                Ok(d) => {
                    if std::fs::write(&of, d).is_err() {
                        l.msgs.push(Msg { sev: 'e', id: 12, text: format!("Unable to open file '{}'", of) });
                    }
                }
                Err(e) => l.msgs.push(Msg { sev: 'e', id: 21, text: e }),
            }
            o.out(&report::abs_path(&of));
            for f in &files {
                o.dep(f);
            }
        }
    }
    for (fmt, f) in l.opts.extra_out.clone() {
        if failed || !write {
            break;
        }
        match write_format(&l, &fmt) {
            Ok(d) => {
                let _ = std::fs::write(&f, d);
                o.out(&report::abs_path(&f));
            }
            Err(e) => l.msgs.push(Msg { sev: 'e', id: 21, text: e }),
        }
    }
    // Optional source-debug sidecar; failures are explicit and fail the link.
    if let Some(path) = l.opts.cdb.clone().filter(|_| write && !failed) {
        match crate::cdb::generate(&l) {
            Ok(text) => {
                if let Err(e) = std::fs::write(&path, text) {
                    l.msgs.push(Msg { sev: 'e', id: 12, text: format!("Unable to write CDB '{}': {}", path, e) });
                } else {
                    o.out(&report::abs_path(&path));
                }
            }
            Err(e) => l.msgs.push(Msg { sev: 'e', id: 21, text: format!("CDB generation: {}", e) }),
        }
    }
    // list file
    if let Some(lf) = l.opts.list.clone().filter(|_| write) {
        let text = report::map_text(&l, &now.header());
        let _ = std::fs::write(&lf, text.replace('\n', "\r\n"));
    }
    for m in l.msgs.clone() {
        o.diag(&m, None);
        lines.push(m.line());
    }
    let summary = report::summary_lines(&l);
    let (e, w) = report::status_lines(&l);
    if !l.opts.silent || ide > 0 {
        o.text("\n");
        o.text(&summary);
        o.text(&format!("\n{}\n", e));
        o.text(&format!("{}\n\n", w));
    }
    for s in summary.lines() {
        lines.push(s.trim().to_string());
    }
    lines.push(e);
    lines.push(w);
    o.finish();
    let code = if l.msgs.iter().any(|m| m.sev == 'f') {
        3
    } else if l.errors() > 0 {
        2
    } else {
        0
    };
    RunResult { code, text: o.s, lines, linker: Some(l) }
}

fn write_format(l: &Linker, fmt: &str) -> Result<Vec<u8>, String> {
    // `format,(SPACE)`: only the bytes of that address space.
    if let Some((f, sp)) = fmt.split_once(',') {
        let name = sp.trim().trim_start_matches('(').trim_end_matches(')');
        let mem = crate::link::mem_by_name(name);
        if mem == 0 {
            return Err(format!("Output format '{}' is not supported by this version", fmt));
        }
        return match f.to_ascii_lowercase().as_str() {
            "intel-extended" | "intel-standard" | "hex" | "mpds-i" => Ok(out::intel_hex_space(l, mem).into_bytes()),
            _ => Err(format!("Output format '{}' is not supported by this version", fmt)),
        };
    }
    match fmt.to_ascii_lowercase().as_str() {
        "intel-extended" | "intel-standard" | "hex" | "mpds-i" => Ok(out::intel_hex(l).into_bytes()),
        "raw-binary" | "binary" | "simple" => Ok(out::raw_binary(l)),
        "debug" | "ubrof" | "ubrof10" => Ok(report::ubrof_debug(l, "output", 1, 1, 2000)),
        other => Err(format!("Output format '{}' is not supported by this version", other)),
    }
}
