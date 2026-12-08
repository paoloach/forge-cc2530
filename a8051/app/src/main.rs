mod asm;
mod cfi;
mod dump;
mod expr;
mod pre;
mod shot;
mod ubrof;

use std::path::{Path, PathBuf};

const BANNER: &str = "    a8051 assembler for 8051, IAR V10.20.1 compatible\n";

const USAGE: &str = "Usage:        a8051 {<options>} <sourcefile> {<options>}
Sourcefile:   source file with default extension: .msa, or .s51

Environment:  ASM8051
Options (specified order is of no importance):
-c{DEAOM}     Listing options
                 D: Disable listing,             E: Disable macro expansion
                 A: List only assembled part     O: List several lines of code
                 M: List Macro definition
-o file       Put object  on: <file> <.r51>
-Opath        Put object on: <path> \\ <source> <.r51>
-v0           Select processor option: plain (default)
-v1           Select processor option: tiny
-v2           Select processor option: extended1
-ws           To make warnings generate exit code 1
-wstring      Disable warnings
                 string: <+|-,><+|-range><,+|-range>...
                 range: low_warning_nr<-high_warning_nr>
                 example: -w turns all warnings off
                          -w-,+10-12,+20 turns all but 10,11,12 and 20 off

-Enumber      Allow <number> errors
-f file       Extend command line with <file> <.xcl>
-r            Enable debugger output in object
-B            Print debug info for assembler macros
-Mab          Change asm.macro argument quote chars,
                  where a is start-of-quote and b is end-of-quote char.
                  default is a == < and b == >.
-l file       Generate a list on: <file> <.lst>
-Lpath        Generate a list on: <path> \\ <source> <.lst>
-tn           Set tab spacing between 2 and 9 (default 8)
-x{DI2}       Generate cross-reference list
                 D: Show all #defines, I: Show Internal table
                 2: Dual line space listing
-i            List #included files
-pnn          Page listing with 'nn' lines/page (10-150)
-DSYMB        Equivalent to: #define SYMB 1
-DSYMB=xx     Equivalent to: #define SYMB xx
-USYMB        Equivalent to: #undef SYMB
-Ipath        Add #include search path
-G            Open standard input as source
-s{+|-}       Set case sensitivity for user symbols
                 -s and -s+ enables sensitivity, -s- disables it.
-S            Silent operation of assembler
-N            No header in listing
-n            Enable multibytes
-g            No system include
--system_include_directory <path>
              Set system header directory
--no_path_in_file_macros 
              Strip path from __FILE__ macros
";

/// Local time of a moment: (sec, min, hour, day, month, year-1900).
#[cfg(windows)]
fn local_tm(t: std::time::SystemTime) -> [u8; 6] {
    #[repr(C)]
    struct St {
        y: u16,
        m: u16,
        dow: u16,
        d: u16,
        h: u16,
        mi: u16,
        s: u16,
        ms: u16,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn FileTimeToSystemTime(a: *const u64, b: *mut St) -> i32;
        fn SystemTimeToTzSpecificLocalTime(tz: *const u8, utc: *const St, local: *mut St) -> i32;
    }
    let secs = t.duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let ft: u64 = (secs + 11_644_473_600) * 10_000_000;
    let mut utc = St { y: 1970, m: 1, dow: 0, d: 1, h: 0, mi: 0, s: 0, ms: 0 };
    let mut st = St { y: 1970, m: 1, dow: 0, d: 1, h: 0, mi: 0, s: 0, ms: 0 };
    unsafe {
        FileTimeToSystemTime(&ft, &mut utc);
        // daylight saving time of that date, like the C library's localtime
        SystemTimeToTzSpecificLocalTime(std::ptr::null(), &utc, &mut st);
    }
    [st.s as u8, st.mi as u8, st.h as u8, st.d as u8, st.m as u8, (st.y as i32 - 1900) as u8]
}

#[cfg(unix)]
fn local_tm(t: std::time::SystemTime) -> [u8; 6] {
    #[repr(C)]
    struct Tm {
        sec: i32,
        min: i32,
        hour: i32,
        mday: i32,
        mon: i32,
        year: i32,
        wday: i32,
        yday: i32,
        isdst: i32,
        gmtoff: i64,
        zone: *const u8,
    }
    extern "C" {
        fn localtime_r(t: *const i64, tm: *mut Tm) -> *mut Tm;
    }
    let secs = t.duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
    let mut tm = Tm { sec: 0, min: 0, hour: 0, mday: 1, mon: 0, year: 70, wday: 0, yday: 0, isdst: 0, gmtoff: 0, zone: std::ptr::null() };
    unsafe {
        localtime_r(&secs, &mut tm);
    }
    [tm.sec as u8, tm.min as u8, tm.hour as u8, tm.mday as u8, (tm.mon + 1) as u8, tm.year as u8]
}

#[cfg(not(any(windows, unix)))]
fn local_tm(_t: std::time::SystemTime) -> [u8; 6] {
    [0, 0, 0, 1, 1, 70]
}

fn local_date() -> (u8, u8, u8) {
    if let Ok(d) = std::env::var("A8051_DATE") {
        // dd/mm/yyyy
        let p: Vec<i32> = d.split(|c| c == '/' || c == '-').filter_map(|x| x.parse().ok()).collect();
        if p.len() == 3 {
            return (p[0] as u8, p[1] as u8, (p[2] - 1900) as u8);
        }
    }
    let t = local_tm(std::time::SystemTime::now());
    (t[3], t[4], t[5])
}

/// Split a command file into arguments the way the original does: quotes group text and are removed.
fn split_command_file(t: &str) -> Vec<String> {
    let mut words = Vec::new();
    let mut cur = String::new();
    let mut q = false;
    let mut any = false;
    for ch in t.chars() {
        if ch == '"' {
            q = !q;
            any = true;
            continue;
        }
        if ch.is_whitespace() && !q {
            if !cur.is_empty() || any {
                words.push(std::mem::take(&mut cur));
            }
            any = false;
        } else {
            cur.push(ch);
        }
    }
    if !cur.is_empty() || any {
        words.push(cur);
    }
    words
}

fn expand_args(args: Vec<String>, out: &mut Vec<String>, cmd_files: &mut Vec<String>) -> Result<(), String> {
    let mut i = 0;
    while i < args.len() {
        let a = &args[i];
        if a == "-f" {
            let name = args.get(i + 1).ok_or_else(|| "Error in command line option '-f': missing argument".to_string())?;
            let mut p = PathBuf::from(name);
            if p.extension().is_none() {
                p.set_extension("xcl");
            }
            let t = std::fs::read(&p).map_err(|_| format!("Cannot open command file \"{}\"", p.display()))?;
            let t: String = t.iter().map(|&b| b as char).collect();
            cmd_files.push(pre::display_path(&p));
            expand_args(split_command_file(&t), out, cmd_files)?;
            i += 2;
            continue;
        }
        out.push(a.clone());
        i += 1;
    }
    Ok(())
}

/// Options that take their value in the next argument.
const NEXT_ARG: &[&str] = &["-o", "-l", "-f", "--system_include_directory"];

fn option_ok(a: &str) -> bool {
    if a.starts_with("--") {
        return a == "--system_include_directory" || a == "--no_path_in_file_macros" || a == "--IDE2";
    }
    let b = a.as_bytes();
    if b.len() < 2 {
        return false;
    }
    match b[1] {
        b'c' => a[2..].chars().all(|c| "DEAOM".contains(c)),
        b'o' | b'l' | b'f' => a.len() == 2,
        b'O' | b'L' | b'D' | b'U' | b'I' | b'E' | b'p' | b'w' => true,
        b'v' => matches!(&a[2..], "0" | "1" | "2"),
        b't' => a.len() == 3 && (b'2'..=b'9').contains(&b[2]),
        b'x' => a[2..].chars().all(|c| "DI2".contains(c)),
        b's' => matches!(&a[2..], "" | "+" | "-"),
        b'M' => a.len() == 4,
        b'r' | b'B' | b'i' | b'G' | b'S' | b'N' | b'n' | b'g' => a.len() == 2,
        _ => false,
    }
}

fn line_op(text: &str) -> String {
    let t = text.trim_end();
    let mut rest = t;
    if !t.starts_with(char::is_whitespace) {
        // skip a label
        if let Some(r) = t.strip_prefix('`') {
            rest = r.find('`').map(|p| &r[p + 1..]).unwrap_or("");
        } else {
            let e = t.find(|c: char| !(c.is_ascii_alphanumeric() || c == '_' || c == '?' || c == '$')).unwrap_or(t.len());
            rest = &t[e..];
        }
        rest = rest.strip_prefix(':').unwrap_or(rest);
    }
    rest.split_whitespace().next().unwrap_or("").to_ascii_uppercase()
}

fn main() {
    let raw: Vec<String> = std::env::args().skip(1).collect();
    if raw.len() >= 2 && raw[0] == "--dump-ubrof" {
        let b = std::fs::read(&raw[1]).expect("read");
        match dump::dump(&b) {
            Ok(s) => print!("{}", s),
            Err(e) => {
                print!("{}", e);
                std::process::exit(1);
            }
        }
        return;
    }
    if raw.len() >= 2 && raw[0] == "--screenshot" {
        let text = format!("{}\n{}", BANNER, USAGE);
        match shot::save_text_png(&raw[1], &text) {
            Ok(()) => std::process::exit(0),
            Err(e) => {
                eprintln!("{}", e);
                std::process::exit(1);
            }
        }
    }
    let mut args = Vec::new();
    if let Ok(env) = std::env::var("ASM8051") {
        args.extend(split_command_file(&env));
    }
    let ide = raw.iter().any(|a| a == "--IDE2");
    let con = Con { ide };
    let mut cmd_files = Vec::new();
    if let Err(e) = expand_args(raw, &mut args, &mut cmd_files) {
        con.line(&e);
        con.exit(3);
    }
    let ide = ide || args.iter().any(|a| a == "--IDE2");
    let con = Con { ide };
    let mut silent = false;
    let mut source: Option<String> = None;
    let mut out: Option<String> = None;
    let mut out_dir: Option<String> = None;
    let mut warn_exit = false;
    let mut debug = false;
    let mut no_system = false;
    let mut defines: Vec<(String, String)> = Vec::new();
    let mut include_dirs: Vec<PathBuf> = Vec::new();
    let mut system_dirs: Vec<PathBuf> = Vec::new();
    let mut i = 0;
    while i < args.len() {
        let a = args[i].clone();
        if a.starts_with('-') && a.len() > 1 {
            if !option_ok(&a) {
                con.line(&format!("Error in command line option '{}': No such option", a));
                con.exit(3);
            }
            let mut val = String::new();
            if NEXT_ARG.contains(&a.as_str()) {
                i += 1;
                match args.get(i) {
                    Some(v) => val = v.clone(),
                    None => {
                        con.line(&format!("Error in command line option '{}': Missing argument", a));
                        con.exit(3);
                    }
                }
            }
            match a.as_str() {
                "-o" => out = Some(val),
                "-S" => silent = true,
                "-ws" => warn_exit = true,
                "-r" => debug = true,
                "-g" => no_system = true,
                "--system_include_directory" => system_dirs.push(PathBuf::from(val)),
                _ => {
                    if let Some(p) = a.strip_prefix("-O") {
                        out_dir = Some(p.to_string());
                    } else if let Some(d) = a.strip_prefix("-D") {
                        let (k, v) = match d.find('=') {
                            Some(p) => (d[..p].to_string(), d[p + 1..].to_string()),
                            None => (d.to_string(), "1".to_string()),
                        };
                        defines.retain(|x| x.0 != k);
                        defines.push((k, v));
                    } else if let Some(u) = a.strip_prefix("-U") {
                        defines.retain(|x| x.0 != u);
                    } else if let Some(p) = a.strip_prefix("-I") {
                        include_dirs.push(PathBuf::from(p));
                    }
                }
            }
        } else {
            source = Some(a);
        }
        i += 1;
    }
    let source = match source {
        Some(s) => s,
        None => {
            if ide {
                con.exit(0);
            }
            con.text(&format!("\n{}\n{}", BANNER, USAGE));
            std::process::exit(0);
        }
    };
    if !silent && !ide {
        con.text(&format!("\n{}", BANNER));
    }
    let mut sp = PathBuf::from(&source);
    if !sp.exists() && sp.extension().is_none() {
        for e in ["msa", "s51"] {
            let c = sp.with_extension(e);
            if c.exists() {
                sp = c;
                break;
            }
        }
    }
    let obj_path = match (&out, &out_dir) {
        (Some(o), _) => {
            let mut p = PathBuf::from(o);
            if p.extension().is_none() {
                p.set_extension("r51");
            }
            p
        }
        (None, Some(d)) => Path::new(d).join(Path::new(sp.file_stem().unwrap_or_default()).with_extension("r51")),
        (None, None) => PathBuf::from(sp.file_stem().unwrap_or_default()).with_extension("r51"),
    };
    // the system header folder: next to the program (..\inc), unless -g
    if !no_system {
        if let Ok(exe) = std::env::current_exe() {
            if let Some(bin) = exe.parent() {
                system_dirs.push(bin.join("..").join("inc"));
                system_dirs.push(bin.join("inc"));
            }
        }
        if let Ok(e) = std::env::var("A8051_INC") {
            system_dirs.push(PathBuf::from(e));
        }
        // an IAR installation on this computer, if there is one
        for root in ["C:\\Program Files (x86)\\IAR Systems", "C:\\Program Files\\IAR Systems", "/opt/iar"] {
            if let Ok(rd) = std::fs::read_dir(root) {
                let mut v: Vec<PathBuf> = rd.filter_map(|e| e.ok()).map(|e| e.path().join("8051").join("inc")).filter(|p| p.is_dir()).collect();
                v.sort();
                system_dirs.extend(v);
            }
        }
    }
    for f in &cmd_files {
        con.dep(f);
    }
    if ide && !sp.is_file() {
        con.out(".r51");
        con.com(0, 0, "11", 4, None, "Error[4]: Unexpected end of file encountered");
        con.exit(3);
    }
    let full = pre::display_path(&sp);
    con.dep(&full);
    con.out(&pre::display_path(&obj_path));
    let mut pp = pre::Pre::new(&defines, include_dirs, system_dirs);
    let res = pp.run_file(&sp, full.clone());
    for f in pp.files.iter().skip(1) {
        con.dep(&f.path);
    }
    if let Err(e) = res {
        if ide {
            con.com(0, 0, "11", 4, None, &format!("Fatal error: {}", e));
            con.exit(2);
        }
        if !sp.exists() {
            con.line(&format!("\nFatal error: Cannot open source file \"{}\"", sp.display()));
        } else {
            con.line(&format!("\nFatal error: {}", e));
        }
        con.line("Errors: 1\nWarnings: 0\nBytes: 0");
        std::process::exit(2);
    }
    let files: Vec<(String, [u8; 6])> = pp
        .files
        .iter()
        .map(|f| (f.path.clone(), f.mtime.map(local_tm).unwrap_or([0, 0, 0, 1, 1, 70])))
        .collect();
    let macros = pp.listed_defines();
    let lines = pre::expand_asm_macros(std::mem::take(&mut pp.out));
    // split into modules
    let mut modules: Vec<Vec<pre::SrcLine>> = Vec::new();
    let mut cur: Vec<pre::SrcLine> = Vec::new();
    let mut has_name = false;
    // a bare END after the last ENDMOD still gets its own (empty) summary
    let mut trailing_end = false;
    for l in lines {
        let op = line_op(&l.text);
        if matches!(op.as_str(), "NAME" | "MODULE" | "PROGRAM" | "LIBRARY") {
            has_name = true;
        }
        let end = op == "END" || op == "ENDMOD";
        cur.push(l);
        if end {
            if has_name || cur.iter().any(|x| !matches!(line_op(&x.text).as_str(), "" | "END" | "ENDMOD")) {
                modules.push(std::mem::take(&mut cur));
            } else if op == "END" && !modules.is_empty() {
                trailing_end = true;
            }
            cur.clear();
            has_name = false;
            if op == "END" {
                break;
            }
        }
    }
    if !cur.is_empty() && cur.iter().any(|x| !line_op(&x.text).is_empty()) {
        modules.push(cur);
    }
    let date = local_date();
    let mut obj: Vec<u8> = Vec::new();
    let (mut tot_err, mut tot_warn) = (0usize, 0usize);
    for (e_file, e_line, msg) in &pp.errors {
        let f = pp.files.get(*e_file).map(|f| f.path.clone()).unwrap_or_default();
        if ide {
            con.com(*e_line, 1, "11", 46, Some(&f), &format!("Error[46]: {}", msg));
        } else {
            con.line(&format!("\n\"{}\",{}  Error[46]: {}", f, e_line, msg));
        }
        tot_err += 1;
    }
    let nmods = modules.len();
    for m in modules {
        let mut a = asm::Asm::new(m, asm::Options { debug, files: files.clone(), macros: macros.clone() });
        a.run();
        let mut diags = a.diags.clone();
        diags.sort_by_key(|d| d.pass);
        let errors = diags.iter().filter(|d| d.error).count();
        let warnings = diags.len() - errors;
        for d in &diags {
            let kind = if d.error { "Error" } else { "Warning" };
            if ide {
                let txt = format!("{}[{}]: {}", kind, d.num, d.msg);
                con.com(d.line, d.col + 1, if d.error { "11" } else { "10" }, d.num, Some(&d.file), &txt);
            } else {
                con.line(&format!("\n{}", d.raw));
                con.line(&format!("{}^", "-".repeat(d.col)));
                con.line(&format!("\"{}\",{}  {}[{}]: {}", d.file, d.line, kind, d.num, d.msg));
            }
        }
        if !silent || errors > 0 || warnings > 0 {
            if !ide {
                con.line("");
            }
            con.summary(&format!("Errors:   {}", errors));
            con.summary(&format!("Warnings: {}", warnings));
            con.summary(&format!("Bytes: {}", a.bytes));
        }
        tot_err += errors;
        tot_warn += warnings;
        if errors == 0 {
            obj.extend_from_slice(&a.object(date));
        }
    }
    if trailing_end && !silent {
        if !ide {
            con.line("");
        }
        con.summary("Errors:   0");
        con.summary("Warnings: 0");
        con.summary("Bytes: 0");
    }
    if nmods > 1 && (!silent || tot_err > 0 || tot_warn > 0) {
        if !ide {
            con.line("");
        }
        con.summary(&format!("Modules:   {}", nmods));
        con.summary(&format!("Total errors:   {}", tot_err));
        con.summary(&format!("Total warnings: {}", tot_warn));
    }
    if tot_err == 0 {
        obj.push(0xFF);
        if let Err(e) = std::fs::write(&obj_path, obj) {
            con.line(&format!("\nFatal error: Cannot create object file \"{}\" ({})", obj_path.display(), e));
            con.exit(2);
        }
    } else {
        let _ = std::fs::remove_file(&obj_path);
        con.exit(2);
    }
    if tot_warn > 0 && warn_exit {
        con.exit(1);
    }
    con.exit(0);
}

#[cfg(windows)]
const NL: &str = "\r\n";
#[cfg(not(windows))]
const NL: &str = "\n";

/// Console output: plain text, or the IDE message protocol (--IDE2).
struct Con {
    ide: bool,
}

fn ide_quote(s: &str) -> String {
    let mut o = String::new();
    for ch in s.chars() {
        match ch {
            '\\' => o.push_str("\\\\"),
            '"' => o.push_str("\\\""),
            '\n' => o.push_str("\\n"),
            c => o.push(c),
        }
    }
    o
}

impl Con {
    fn write(&self, s: &str) {
        use std::io::Write;
        let mut so = std::io::stdout();
        let _ = so.write_all(&asm::latin1(s));
        let _ = so.flush();
    }
    /// plain text with the platform's line ends
    fn text(&self, s: &str) {
        self.write(&s.replace('\n', NL));
    }
    fn line(&self, s: &str) {
        self.text(&format!("{}\n", s));
    }
    fn tool(&self, body: &str) {
        self.write(&format!("$$TOOL_BEGIN $$VERSION \"2\" {} $$TOOL_END {}", body, NL));
    }
    fn dep(&self, path: &str) {
        if self.ide {
            self.tool(&format!("$$DEP_BEGIN $$FILEPATH \"{}\"", ide_quote(path)));
        }
    }
    fn out(&self, path: &str) {
        if self.ide {
            self.tool(&format!("$$OUT_BEGIN $$FILEPATH \"{}\"", ide_quote(path)));
        }
    }
    fn com(&self, line: usize, col: usize, ty: &str, tag: u32, file: Option<&str>, txt: &str) {
        let f = match file {
            Some(f) => format!(" $$FILEPATH \"{}\"", ide_quote(f)),
            None => String::new(),
        };
        self.tool(&format!(
            "$$COM_BEGIN $$COM_POS \"{}\" \"{}\" $$TYPE \"{}\" $$TAG \"{}\"{} $$TXT_BEGIN \"{}\"",
            line,
            col,
            ty,
            tag,
            f,
            ide_quote(txt)
        ));
    }
    /// a summary line (Errors:, Warnings:, Bytes: ...)
    fn summary(&self, s: &str) {
        if self.ide {
            self.com(0, 0, "2", 0, None, &format!("{}\n", s));
        } else {
            self.line(s);
        }
    }
    fn exit(&self, code: i32) -> ! {
        if self.ide {
            self.write(" $$TOOL_EXIT");
        }
        std::process::exit(code)
    }
}