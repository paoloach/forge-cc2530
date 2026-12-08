//! `--make-lib`: pack object files into one UBROF library file.
//!
//! Every module of every input becomes a library module (`t_beg_pgm` → `t_beg_lib`), so the
//! linker loads it only when it is needed (`-C`). The end-of-file marks that separate the
//! modules of the inputs are dropped: a library file holds its modules back to back and ends
//! with a single `t_ubrof_eof`. Each module's checksum is recomputed, because turning the
//! first byte from 0x01 into 0x00 changes it.
//!
//! Nothing is written unless the whole library has been built and read back.

use crate::link::Msg;
use crate::obj;
use crate::report;
use crate::ubrof::{self, Reader};

/// t_beg_lib: the module is only loaded when something needs it.
pub const T_BEG_LIB: u8 = 0x00;
/// t_beg_pgm: the module is loaded because it is on the command line.
pub const T_BEG_PGM: u8 = 0x01;
/// t_ubrof_eof.
pub const T_EOF: u8 = 0xFF;

/// The records that end a module. Each of them ends with a 16-bit checksum of the module.
pub const END_TAGS: [u8; 4] = [0x3D, 0x3E, 0x3F, 0xC8];

fn is_beg(tag: u8) -> bool {
    tag == T_BEG_LIB || tag == T_BEG_PGM
}

fn is_end(tag: u8) -> bool {
    END_TAGS.contains(&tag)
}

/// The module name, as `obj::load_file` reads it from the module record.
fn module_name(m: &[u8]) -> String {
    let mut r = Reader::new(m);
    match r.next() {
        Ok(Some(rec)) => rec.v.last().map(|x| x.s()).unwrap_or_default(),
        _ => String::new(),
    }
}

/// Split one file into its modules, dropping the end-of-file marks between them.
pub fn split_modules(data: &[u8], src: &str) -> Result<Vec<Vec<u8>>, String> {
    let mut r = Reader::new(data);
    let mut out: Vec<Vec<u8>> = Vec::new();
    let mut cur: Option<Vec<u8>> = None;
    while r.p < data.len() {
        let start = r.p;
        let rec = match r.next() {
            Ok(Some(x)) => x,
            Ok(None) => {
                // an end-of-file mark, only allowed between two modules
                if let Some(m) = cur.take() {
                    return Err(format!(
                        "{}: module {} is not terminated before the end-of-file mark",
                        src,
                        module_name(&m)
                    ));
                }
                continue;
            }
            Err(e) => return Err(format!("{}: {}", src, e)),
        };
        let raw = &data[start..r.p];
        if is_beg(rec.tag) {
            if let Some(m) = cur.take() {
                return Err(format!(
                    "{}: module {} is not terminated before module {}",
                    src,
                    module_name(&m),
                    module_name(raw)
                ));
            }
            cur = Some(raw.to_vec());
        } else if is_end(rec.tag) {
            let Some(mut m) = cur.take() else {
                return Err(format!(
                    "{}: {} at {:#x} outside a module",
                    src,
                    ubrof::tag_name(rec.tag),
                    rec.pos
                ));
            };
            if raw.len() < 3 {
                return Err(format!(
                    "{}: {} at {:#x} is too short to hold a checksum",
                    src,
                    ubrof::tag_name(rec.tag),
                    rec.pos
                ));
            }
            m.extend_from_slice(raw);
            out.push(m);
        } else {
            match cur.as_mut() {
                Some(m) => m.extend_from_slice(raw),
                None => {
                    return Err(format!(
                        "{}: {} at {:#x} outside a module",
                        src,
                        ubrof::tag_name(rec.tag),
                        rec.pos
                    ))
                }
            }
        }
    }
    if let Some(m) = cur.take() {
        return Err(format!(
            "{}: module {} is not terminated",
            src,
            module_name(&m)
        ));
    }
    if out.is_empty() {
        return Err(format!("{}: no modules", src));
    }
    Ok(out)
}

/// Turn one module into a library module and recompute its checksum.
pub fn to_library_module(m: &[u8], src: &str) -> Result<Vec<u8>, String> {
    if m.len() < 3 {
        return Err(format!("{}: module is too short", src));
    }
    let mut out = m.to_vec();
    if !is_beg(out[0]) {
        return Err(format!(
            "{}: module does not start with a module record (tag {:02X})",
            src, out[0]
        ));
    }
    out[0] = T_BEG_LIB;
    let n = out.len();
    let c = report::crc(&out[..n - 2]);
    out[n - 2..].copy_from_slice(&c.to_be_bytes());
    Ok(out)
}

/// Read the produced library back and check everything the linker relies on.
fn validate(data: &[u8], modules: usize) -> Result<(), String> {
    let mut r = Reader::new(data);
    let mut begins = 0usize;
    let mut ends = 0usize;
    let mut start: Option<usize> = None;
    while r.p < data.len() {
        let pos = r.p;
        match r.next() {
            Ok(Some(rec)) => {
                if is_beg(rec.tag) {
                    begins += 1;
                    start = Some(pos);
                } else if is_end(rec.tag) {
                    ends += 1;
                    let s = start.take().ok_or_else(|| {
                        "generated library: module end outside a module".to_string()
                    })?;
                    let body = &data[s..r.p];
                    let stored = u16::from_be_bytes([body[body.len() - 2], body[body.len() - 1]]);
                    if stored != report::crc(&body[..body.len() - 2]) {
                        return Err(format!(
                            "generated library: wrong checksum in module {}",
                            module_name(body)
                        ));
                    }
                }
            }
            Ok(None) => {
                if pos + 1 != data.len() {
                    return Err(format!(
                        "generated library: end-of-file mark at {:#x} is not the last byte",
                        pos
                    ));
                }
                if start.is_some() {
                    return Err(
                        "generated library: module is not terminated before the end-of-file mark"
                            .to_string(),
                    );
                }
            }
            Err(e) => return Err(format!("generated library: {}", e)),
        }
    }
    if begins != modules || ends != modules {
        return Err(format!(
            "generated library: {} module records for {} modules",
            begins, modules
        ));
    }
    let mods = obj::load_file(data, 0).map_err(|e| format!("generated library: {}", e))?;
    if mods.len() != modules {
        return Err(format!(
            "generated library: {} modules load, {} expected",
            mods.len(),
            modules
        ));
    }
    if let Some(m) = mods.iter().find(|m| !m.lib) {
        return Err(format!(
            "generated library: module {} is not a library module",
            m.name
        ));
    }
    Ok(())
}

/// Pack the modules of every input into one library file image, in input order.
pub fn pack(inputs: &[(String, Vec<u8>)]) -> Result<Vec<u8>, String> {
    pack_counted(inputs).map(|(data, _)| data)
}

fn pack_counted(inputs: &[(String, Vec<u8>)]) -> Result<(Vec<u8>, usize), String> {
    let mut out: Vec<u8> = Vec::new();
    let mut modules = 0usize;
    for (src, data) in inputs {
        for m in split_modules(data, src)? {
            out.extend_from_slice(&to_library_module(&m, src)?);
            modules += 1;
        }
    }
    if modules == 0 {
        return Err("No input modules".to_string());
    }
    out.push(T_EOF);
    validate(&out, modules)?;
    Ok((out, modules))
}

/// What `--make-lib` was asked to do.
#[derive(Clone, Debug, PartialEq)]
pub struct MakeLib {
    pub output: String,
    pub inputs: Vec<String>,
}

/// `xlink --make-lib [-o] <library> <object>...`: the first file name is the library to write
/// unless -o names it.
pub fn parse_args(args: &[String]) -> Result<MakeLib, String> {
    let mut output: Option<String> = None;
    let mut inputs: Vec<String> = Vec::new();
    let mut i = 0;
    while i < args.len() {
        let t = args[i].as_str();
        if t == "--make-lib" {
            // the option itself, already seen by the caller
        } else if t == "-o" || t == "--output" {
            i += 1;
            output = Some(
                args.get(i)
                    .cloned()
                    .ok_or_else(|| format!("Missing argument for option {}", t))?,
            );
        } else if let Some(p) = t.strip_prefix("--output=") {
            output = Some(p.to_string());
        } else if let Some(p) = t.strip_prefix("-o").filter(|p| !p.is_empty()) {
            output = Some(p.to_string());
        } else if t.starts_with('-') && t.len() > 1 {
            return Err(format!("Unknown option '{}'", t));
        } else if output.is_none() && inputs.is_empty() {
            output = Some(t.to_string());
        } else {
            inputs.push(t.to_string());
        }
        i += 1;
    }
    let output = output.ok_or_else(|| "Missing library file name".to_string())?;
    if inputs.is_empty() {
        return Err("No input files".to_string());
    }
    Ok(MakeLib { output, inputs })
}

/// What the program prints and the exit code it leaves.
pub struct Outcome {
    /// 0 ok, 2 errors in an input, 3 fatal (command line, reading, writing).
    pub code: i32,
    pub text: String,
}

pub fn run(args: &[String]) -> Outcome {
    match run_inner(args) {
        Ok(text) => Outcome { code: 0, text },
        Err((code, text)) => Outcome {
            code,
            text: format!(
                "{}\n",
                Msg {
                    sev: if code == 3 { 'f' } else { 'e' },
                    id: if code == 3 { 12 } else { 21 },
                    text
                }
                .line()
            ),
        },
    }
}

fn run_inner(args: &[String]) -> Result<String, (i32, String)> {
    let job = parse_args(args).map_err(|e| (3, e))?;
    let mut inputs: Vec<(String, Vec<u8>)> = Vec::new();
    for p in &job.inputs {
        let data = std::fs::read(p).map_err(|_| (3, format!("Unable to open file '{}'", p)))?;
        inputs.push((p.clone(), data));
    }
    // the whole library is built and read back before anything reaches the disk
    let (data, n) = pack_counted(&inputs).map_err(|e| (2, e))?;
    std::fs::write(&job.output, &data)
        .map_err(|e| (3, format!("Unable to write file '{}': {}", job.output, e)))?;
    Ok(format!(
        "{} module{} written to '{}'\n",
        n,
        if n == 1 { "" } else { "s" },
        job.output
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cmd;
    use crate::link::Linker;
    use crate::obj::{K_EXTERN, K_PUB_ABS};
    use crate::opts;

    /// The checksum the linker writes, written out again so the tests do not depend on it.
    fn crc16(data: &[u8]) -> u16 {
        let mut c: u16 = 0;
        for &b in data {
            c ^= b as u16;
            for _ in 0..8 {
                c = if c & 1 != 0 {
                    (c >> 1) ^ 0xA001
                } else {
                    c >> 1
                };
            }
        }
        c.reverse_bits()
    }

    /// A program module named `name` with the given (kind, symbol name) symbols.
    fn module(name: &str, syms: &[(u8, &str)]) -> Vec<u8> {
        let mut b: Vec<u8> = vec![T_BEG_PGM, 0x0B, 0x05, 0x00, 0x04, 0x0C, 0x7E];
        b.push(name.len() as u8);
        b.extend_from_slice(name.as_bytes());
        for (_, n) in syms {
            // t_scoped_name: length, sub-record 1, name length, name, parent
            b.push(0xCD);
            b.extend_from_slice(&((1 + 4 + n.len() + 4) as u32).to_be_bytes());
            b.push(1);
            b.extend_from_slice(&(n.len() as u32).to_be_bytes());
            b.extend_from_slice(n.as_bytes());
            b.extend_from_slice(&0xFFFF_FFFFu32.to_be_bytes());
        }
        for (i, (kind, _)) in syms.iter().enumerate() {
            // t_symbol_def2: length, kind, index, value, name index, type, items, final byte
            b.push(0xCE);
            b.extend_from_slice(&14u32.to_be_bytes());
            b.push(*kind);
            b.push(0);
            b.extend_from_slice(&0u32.to_be_bytes());
            b.extend_from_slice(&(i as u32).to_be_bytes());
            b.push(0);
            b.extend_from_slice(&0u16.to_be_bytes());
            b.push(0);
        }
        b.push(0x3F);
        let c = crc16(&b);
        b.extend_from_slice(&c.to_be_bytes());
        b
    }

    fn file(mods: &[Vec<u8>]) -> Vec<u8> {
        let mut d = Vec::new();
        for m in mods {
            d.extend_from_slice(m);
            d.push(T_EOF);
        }
        d
    }

    fn inputs(files: &[(&str, Vec<u8>)]) -> Vec<(String, Vec<u8>)> {
        files
            .iter()
            .map(|(n, d)| (n.to_string(), d.clone()))
            .collect()
    }

    /// The modules of a file, found by walking the records here rather than with the packer's.
    fn walk(data: &[u8]) -> Vec<Vec<u8>> {
        let mut r = Reader::new(data);
        let mut out = Vec::new();
        let mut cur: Option<Vec<u8>> = None;
        let mut eofs = 0;
        while r.p < data.len() {
            let start = r.p;
            match r.next().expect("record") {
                Some(rec) => {
                    let raw = &data[start..r.p];
                    if is_beg(rec.tag) {
                        cur = Some(raw.to_vec());
                    } else if is_end(rec.tag) {
                        let mut m = cur.take().expect("module record");
                        m.extend_from_slice(raw);
                        out.push(m);
                    } else {
                        cur.as_mut().expect("module record").extend_from_slice(raw);
                    }
                }
                None => {
                    assert!(cur.is_none(), "end-of-file mark inside a module");
                    eofs += 1;
                }
            }
        }
        assert_eq!(eofs, 1, "exactly one end-of-file mark");
        out
    }

    fn tmp(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("xlink-make-lib-{}-{}", std::process::id(), tag));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).expect("temp dir");
        d
    }

    #[test]
    fn packs_every_module_of_every_input_in_order() {
        let a = module("A", &[(K_PUB_ABS, "a")]);
        let b = module("B", &[(K_PUB_ABS, "b")]);
        let c = module("C", &[(K_PUB_ABS, "c")]);
        // one input with two modules, one with a single module
        let lib = pack(&inputs(&[
            ("one.r51", file(&[a.clone(), b.clone()])),
            ("two.r51", file(&[c.clone()])),
        ]))
        .expect("pack");
        let mods = walk(&lib);
        assert_eq!(mods.len(), 3);
        let names: Vec<String> = mods.iter().map(|m| module_name(m)).collect();
        assert_eq!(names, vec!["A", "B", "C"]);
        // the linker reads them back as library modules
        let loaded = obj::load_file(&lib, 0).expect("load");
        assert_eq!(loaded.len(), 3);
        assert!(loaded.iter().all(|m| m.lib));
        assert_eq!(
            loaded.iter().map(|m| m.name.as_str()).collect::<Vec<_>>(),
            vec!["A", "B", "C"]
        );
    }

    #[test]
    fn drops_the_end_of_file_marks_between_modules() {
        let m1 = module("A", &[(K_PUB_ABS, "a")]);
        let m2 = module("B", &[(K_PUB_ABS, "b")]);
        let lib = pack(&inputs(&[("in.r51", file(&[m1, m2]))])).expect("pack");
        assert_eq!(lib.last(), Some(&T_EOF));
        // the only end-of-file mark is the last byte: walking stops there and nowhere else
        let mut r = Reader::new(&lib);
        let mut marks = 0;
        while r.p < lib.len() {
            match r.next().expect("record") {
                Some(_) => {}
                None => {
                    marks += 1;
                    assert_eq!(r.p, lib.len(), "end-of-file mark is the last byte");
                }
            }
        }
        assert_eq!(marks, 1);
    }

    #[test]
    fn turns_program_modules_into_library_modules_and_updates_the_checksum() {
        let m = module("A", &[(K_PUB_ABS, "a")]);
        let lib = pack(&inputs(&[("in.r51", file(&[m.clone()]))])).expect("pack");
        assert_eq!(lib.len(), m.len() + 1);
        assert_eq!(lib[0], T_BEG_LIB);
        // the expected image: the input with its first byte and its checksum replaced
        let mut want = m.clone();
        want[0] = T_BEG_LIB;
        let n = want.len();
        let c = crc16(&want[..n - 2]);
        want[n - 2..].copy_from_slice(&c.to_be_bytes());
        assert_eq!(lib[..n], want[..]);
        assert_eq!(lib[n], T_EOF);
        // the checksum really changed, and it is the one of the library module
        let stored_in = u16::from_be_bytes([m[n - 2], m[n - 1]]);
        assert_ne!(stored_in, c);
        assert_eq!(crc16(&lib[..n - 2]), c);
    }

    #[test]
    fn an_input_that_is_already_a_library_module_stays_one() {
        let mut m = module("A", &[(K_PUB_ABS, "a")]);
        m[0] = T_BEG_LIB;
        let n = m.len();
        let c = crc16(&m[..n - 2]);
        m[n - 2..].copy_from_slice(&c.to_be_bytes());
        let lib = pack(&inputs(&[("in.r51", file(&[m.clone()]))])).expect("pack");
        assert_eq!(lib[..n], m[..]);
    }

    #[test]
    fn rejects_a_module_without_an_end_record() {
        let mut m = module("A", &[(K_PUB_ABS, "a")]);
        m.truncate(m.len() - 3); // drop t_end and its checksum
        let e = pack(&inputs(&[("in.r51", file(&[m]))])).unwrap_err();
        assert!(e.contains("not terminated"), "{}", e);
    }

    #[test]
    fn rejects_a_module_cut_short_by_an_end_of_file_mark() {
        let mut m = module("A", &[(K_PUB_ABS, "a")]);
        m.truncate(m.len() - 3);
        let mut d = m.clone();
        d.push(T_EOF);
        d.extend_from_slice(&module("B", &[(K_PUB_ABS, "b")]));
        d.push(T_EOF);
        let e = pack(&inputs(&[("in.r51", d)])).unwrap_err();
        assert!(e.contains("not terminated"), "{}", e);
    }

    #[test]
    fn rejects_a_record_outside_a_module() {
        // t_seg without a module record in front of it
        let mut d = vec![0x4B, 0x00, 0x00, 0x21, 0x04];
        d.extend_from_slice(b"TEST");
        d.push(T_EOF);
        let e = pack(&inputs(&[("in.r51", d)])).unwrap_err();
        assert!(e.contains("outside a module"), "{}", e);
    }

    #[test]
    fn rejects_an_unknown_record_and_a_truncated_one() {
        let mut d = module("A", &[(K_PUB_ABS, "a")]);
        d.push(0x77); // no such record
        d.push(T_EOF);
        let e = pack(&inputs(&[("in.r51", d)])).unwrap_err();
        assert!(e.contains("unknown record tag 77"), "{}", e);

        let mut t = module("A", &[(K_PUB_ABS, "a")]);
        t.truncate(t.len() - 1);
        let e = pack(&inputs(&[("in.r51", t)])).unwrap_err();
        assert!(e.contains("unexpected end of file"), "{}", e);
    }

    #[test]
    fn rejects_an_empty_input() {
        let e = pack(&inputs(&[("empty.r51", Vec::new())])).unwrap_err();
        assert!(e.contains("no modules"), "{}", e);
    }

    #[test]
    fn run_writes_the_library_only_when_everything_is_valid() {
        let dir = tmp("run");
        let good = dir.join("good.r51");
        let bad = dir.join("bad.r51");
        let out = dir.join("lib.r51");
        std::fs::write(&good, file(&[module("A", &[(K_PUB_ABS, "a")])])).unwrap();
        let mut broken = module("B", &[(K_PUB_ABS, "b")]);
        broken.truncate(broken.len() - 3);
        std::fs::write(&bad, file(&[broken])).unwrap();

        let args = |v: &[&str]| -> Vec<String> { v.iter().map(|s| s.to_string()).collect() };
        let r = run(&args(&[
            "--make-lib",
            out.to_str().unwrap(),
            good.to_str().unwrap(),
            bad.to_str().unwrap(),
        ]));
        assert_eq!(r.code, 2, "{}", r.text);
        assert!(
            !out.exists(),
            "nothing is written when an input is rejected"
        );

        let r = run(&args(&[
            "--make-lib",
            out.to_str().unwrap(),
            good.to_str().unwrap(),
        ]));
        assert_eq!(r.code, 0, "{}", r.text);
        assert!(r.text.contains("1 module written"), "{}", r.text);
        let written = std::fs::read(&out).unwrap();
        assert_eq!(
            written,
            pack(&inputs(&[("good.r51", std::fs::read(&good).unwrap())])).unwrap()
        );

        let missing = dir.join("nope.r51");
        let r = run(&args(&[
            "--make-lib",
            out.to_str().unwrap(),
            missing.to_str().unwrap(),
        ]));
        assert_eq!(r.code, 3, "{}", r.text);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn library_modules_load_on_demand_and_pull_in_what_they_need() {
        let dir = tmp("demand");
        let prog = dir.join("prog.r51");
        let lib_path = dir.join("lib.r51");
        // the program needs "a" only
        std::fs::write(&prog, file(&[module("P", &[(K_EXTERN, "a")])])).unwrap();
        // A defines "a" and needs "b", B defines "b", C is never needed
        let lib = pack(&inputs(&[(
            "lib.r51",
            file(&[
                module("A", &[(K_PUB_ABS, "a"), (K_EXTERN, "b")]),
                module("B", &[(K_PUB_ABS, "b")]),
                module("C", &[(K_PUB_ABS, "c")]),
            ]),
        )]))
        .expect("pack");
        std::fs::write(&lib_path, &lib).unwrap();

        let argv = vec![
            "-C".to_string(),
            lib_path.to_string_lossy().to_string(),
            prog.to_string_lossy().to_string(),
        ];
        let c = cmd::expand(&argv).expect("command line");
        let o = opts::parse(&c).expect("options");
        let mut l = Linker {
            opts: o,
            ..Default::default()
        };
        l.load().expect("load");

        let names: Vec<String> = l.mods.iter().map(|m| m.name.clone()).collect();
        assert_eq!(names, vec!["A", "B", "C", "P"]);
        let loaded: Vec<&str> = l
            .mods
            .iter()
            .enumerate()
            .filter(|(i, _)| l.loaded[*i])
            .map(|(_, m)| m.name.as_str())
            .collect();
        assert_eq!(loaded, vec!["A", "B", "P"], "A and B are needed, C is not");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
