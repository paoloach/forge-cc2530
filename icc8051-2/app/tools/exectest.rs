// Differential execution tests: every program is built twice, with the original IAR compiler
// (reference, -On) and with the compiler under test, linked with CLib and run in the C-SPY
// simulator; the printed output must be identical.
//
//   rustc --edition 2021 -O tools/exectest.rs -o target/exectest.exe
//   target/exectest.exe --new target/release/icc8051.exe [--tests tests/exec] [--work DIR]
//
// Programs run in the built-in 8051 core (sim8051.rs); SIM=cspy uses C-SPY instead. The
// reference output is cached in the work folder while the program does not change.
//                       [--only NAME] [--fuzz N] [--seed S]
//
// A test NAME.c may have a companion NAME.orig.c that is always built by the original (it checks
// that both compilers follow the same calling convention).

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

const IAR: &str = r"C:\Program Files (x86)\IAR Systems\Embedded Workbench 8.0";
const ZS: &str = r"C:\Texas Instruments\Z-Stack 3.0.2\Projects\zstack";

const COMMON: &[&str] = &[
    "--core=plain", "--dptr=16,1", "--data_model=large", "--code_model=banked",
    "--calling_convention=xdata_reentrant", "--place_constants=data_rom",
    "--nr_virtual_regs", "16", "-e", "--silent", "--debug",
];

const HEADER: &str = r"#include <stdio.h>
typedef unsigned char u8; typedef signed char s8; typedef unsigned int u16;
typedef signed int s16; typedef unsigned long u32; typedef signed long s32;
void p8(u8 v); void p16(u16 v); void p32(u32 v); void nl(void); void done(void);
";

const OUT_C: &str = r#"#include "t.h"
static void hexd(u8 d){ putchar(d<10 ? '0'+d : 'a'+d-10); }
static void hex2(u8 v){ hexd(v>>4); hexd(v&15); }
void p8(u8 v){ hex2(v); putchar(' '); }
void p16(u16 v){ hex2((u8)(v>>8)); hex2((u8)v); putchar(' '); }
void p32(u32 v){ hex2((u8)(v>>24)); hex2((u8)(v>>16)); hex2((u8)(v>>8)); hex2((u8)v); putchar(' '); }
void nl(void){ putchar(10); }
void done(void){ putchar('E'); putchar('N'); putchar('D'); putchar(10); STOP }
"#;

fn text_of(o: &std::process::Output) -> String {
    let mut s = String::from_utf8_lossy(&o.stdout).into_owned();
    s.push_str(&String::from_utf8_lossy(&o.stderr));
    s
}

/// Run a child with a time limit; a hung compiler or tool is killed and reported.
fn limited(cmd: &mut Command, secs: u64) -> Result<std::process::Output, String> {
    use std::io::Read;
    let mut child = cmd.stdin(std::process::Stdio::null()).stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::piped()).spawn().map_err(|e| e.to_string())?;
    let mut o = child.stdout.take().unwrap();
    let mut e = child.stderr.take().unwrap();
    let read = |r: &mut dyn Read| {
        // Keep the first 200 KB only: a looping program prints without end.
        let mut v = Vec::new();
        let mut buf = [0u8; 4096];
        while let Ok(n) = r.read(&mut buf) {
            if n == 0 {
                break;
            }
            if v.len() < 200_000 {
                v.extend_from_slice(&buf[..n]);
            }
        }
        v
    };
    let ho = std::thread::spawn(move || read(&mut o));
    let he = std::thread::spawn(move || read(&mut e));
    let start = std::time::Instant::now();
    let status = loop {
        if let Some(s) = child.try_wait().map_err(|e| e.to_string())? {
            break s;
        }
        if start.elapsed().as_secs() >= secs {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!("timeout after {} s", secs));
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    };
    Ok(std::process::Output { status, stdout: ho.join().unwrap(), stderr: he.join().unwrap() })
}

fn tail(s: &str) -> String {
    let v: Vec<&str> = s.lines().filter(|l| !l.trim().is_empty()).collect();
    let errs: Vec<&str> = v.iter().copied().filter(|l| l.contains("rror")).collect();
    let pick = if errs.is_empty() { &v } else { &errs };
    let from = pick.len().saturating_sub(4);
    pick[from..].join(" | ")
}

fn stem_of(src: &Path) -> String {
    src.file_name().unwrap().to_string_lossy().trim_end_matches(".c").to_string()
}

fn compile(cc: &Path, src: &Path, out: &Path, inc: &Path, level: &str) -> Result<PathBuf, String> {
    fs::create_dir_all(out).map_err(|e| e.to_string())?;
    let stem = stem_of(src);
    let obj = out.join(format!("{}.r51", stem));
    let _ = fs::remove_file(&obj);
    let o = limited(Command::new(cc).arg(src).args(COMMON).arg(level).arg("-I").arg(inc).arg("-lA").arg(out).arg("-o").arg(&obj), 40).map_err(|e| format!("compile {}: {}", stem, e))?;
    if o.status.code().unwrap_or(9) >= 2 || !obj.exists() {
        return Err(format!("compile {}: {}", stem, tail(&text_of(&o))));
    }
    Ok(obj)
}

fn link(objs: &[PathBuf], dir: &Path) -> Result<PathBuf, String> {
    let d51 = dir.join("test.d51");
    let _ = fs::remove_file(&d51);
    let mut l: Vec<String> = objs.iter().map(|o| format!("\"{}\"", o.display())).collect();
    l.push(format!("-o \"{}\"", d51.display()));
    // One image per address space: XLINK refuses to mix them in an Intel hex file.
    for (space, file) in [("CODE", "code.hex"), ("XDATA", "xdata.hex")] {
        let hex = dir.join(file);
        let _ = fs::remove_file(&hex);
        if !use_cspy() {
            l.push(format!("-Ointel-extended,({})=\"{}\"", space, hex.display()));
        }
    }
    // The project's linker file, without the remapping of XDATA constants into flash: the
    // CC2530 shows that flash in XDATA, the generic simulator does not.
    let board_path = env::var("EXEC_XCL").unwrap_or_else(|_| format!("{}\\Tools\\CC2530DB\\f8w2530.xcl", ZS));
    let board = fs::read(&board_path).map_err(|e| e.to_string())?;
    let board = String::from_utf8_lossy(&board);
    let sim_xcl: Vec<&str> = board.lines().filter(|l| !l.starts_with("-QXDATA_ROM_C") && !l.starts_with("-P(CODE)XDATA_ROM_C_FLASH")).collect();
    fs::write(dir.join("sim.xcl"), sim_xcl.join("\n") + "\n").map_err(|e| e.to_string())?;
    l.push(format!("-f \"{}\"", dir.join("sim.xcl").display()));
    l.push("-D_NR_OF_VIRTUAL_REGISTERS=10 -D?PBANK=0x93 -D?CBANK=0x9F -D?CBANK_MASK=0xFF -e?BCALL_FF=?BCALL -e?BRET_FF=?BRET -e?BDISPATCH_FF=?BDISPATCH -D_CODEBANK_START=0x8000 -D_CODEBANK_END=0xFFFF -D_NR_OF_BANKS=0x07 -e_small_write=_formatted_write -e_medium_read=_formatted_read -rt -s __program_start".to_string());
    l.push(format!("\"{}\"", env::var("EXEC_CLIB").unwrap_or_else(|_| format!("{}\\8051\\LIB\\CLIB\\cl-pli-blxd-1e16x01.r51", IAR))));
    l.push("-D_IDATA_STACK_SIZE=0xC0 -D?ESP=0 -D?ESP_MASK=0 -D_EXTENDED_STACK_START=0 -D_EXTENDED_STACK_SIZE=0 -D_PDATA_STACK_SIZE=0x80 -D_XDATA_STACK_SIZE=0x600 -D_XDATA_HEAP_SIZE=0x00 -D_FAR_HEAP_SIZE=0x000 -D_HUGE_HEAP_SIZE=0x000 -D_FAR22_HEAP_SIZE=0xFFF".to_string());
    let xcl = dir.join("link.xcl");
    fs::write(&xcl, l.join("\n") + "\n").map_err(|e| e.to_string())?;
    let o = limited(Command::new(env::var("EXEC_XLINK").unwrap_or_else(|_| format!("{}\\8051\\bin\\xlink.exe", IAR))).arg("-f").arg(&xcl).current_dir(dir), 40).map_err(|e| format!("link: {}", e))?;
    if !o.status.success() || !d51.exists() {
        return Err(format!("link: {}", tail(&text_of(&o))));
    }
    Ok(d51)
}

fn use_cspy() -> bool {
    env::var("SIM").map(|s| s == "cspy").unwrap_or(false)
}

fn simulate(d51: &Path) -> Result<String, String> {
    if !use_cspy() {
        let read = |f: &str| fs::read_to_string(d51.with_file_name(f)).map_err(|e| format!("{}: {}", f, e));
        return run_hex(&read("code.hex")?, &read("xdata.hex")?).map_err(|e| format!("simulate: {}", e));
    }
    let bin = format!("{}\\8051\\bin", IAR);
    let mut cmd = Command::new(format!("{}\\common\\bin\\cspybat.exe", IAR));
    cmd
        .arg(format!("{}\\8051proc.dll", bin))
        .arg(format!("{}\\8051sim.dll", bin))
        .arg(d51)
        .arg("--plugin")
        .arg(format!("{}\\8051bat.dll", bin))
        .args(["--silent", "--timeout", "150000", "--backend", "--proc_core", "plain", "--proc_code_model", "banked", "--proc_nr_virtual_regs", "16", "--proc_pdata_bank_reg_addr", "0x93", "--proc_dptr_nr_of", "1", "--proc_codebank_reg", "0x9F", "--proc_codebank_start", "0x8000", "--proc_codebank_end", "0xFFFF", "--proc_codebank_mask", "0xFF", "--proc_data_model", "large", "--proc_driver", "sim"]);
    let o = limited(&mut cmd, 160).map_err(|e| format!("simulate: {}", e))?;
    Ok(text_of(&o).replace('\r', ""))
}

fn code_size(dir: &Path, stem: &str) -> u32 {
    let s = fs::read(dir.join(format!("{}.s51", stem))).unwrap_or_default();
    for line in String::from_utf8_lossy(&s).lines() {
        if line.starts_with("//") && line.contains("of HUGECODE") {
            let digits: String = line.split("byte").next().unwrap_or("").chars().filter(|c| c.is_ascii_digit()).collect();
            return digits.parse().unwrap_or(0);
        }
    }
    0
}

struct Outcome {
    name: String,
    error: Option<String>,
    ref_size: u32,
    new_size: u32,
    /// The original disagrees with itself (-On against -Ohz) and the new build matches -Ohz.
    ref_split: bool,
}

/// The original IAR compiler. The one under test may be installed as icc8051.exe, with the
/// original renamed icc8051_.exe: pick by size and refuse anything else as the reference.
fn original_cc() -> PathBuf {
    // EXEC_REF_CC: any compiler taken as the reference (for example an earlier build of this one).
    if let Ok(p) = env::var("EXEC_REF_CC") {
        return PathBuf::from(p);
    }
    for name in ["icc8051_.exe", "icc8051.exe"] {
        let p = PathBuf::from(format!("{}\\8051\\bin\\{}", IAR, name));
        if fs::metadata(&p).is_ok_and(|m| m.len() == 16_975_872) {
            return p;
        }
    }
    panic!("the original IAR icc8051 was not found in {}\\8051\\bin", IAR);
}
fn run_one(name: &str, src: &Path, companion: Option<&Path>, new_cc: &Path, work: &Path, out_obj: &Path) -> Outcome {
    let orig = original_cc();
    let dir = work.join(name);
    let rdir = dir.join("ref");
    let ndir = dir.join("new");
    let mut res = Outcome { name: name.to_string(), error: None, ref_size: 0, new_size: 0, ref_split: false };
    let build = |cc: &Path, d: &Path, level: &str| -> Result<String, String> {
        let mut objs = vec![compile(cc, src, d, work, level)?];
        if let Some(c) = companion {
            objs.push(compile(&orig, c, d, work, "-On")?);
        }
        objs.push(out_obj.to_path_buf());
        let d51 = link(&objs, d)?;
        simulate(&d51)
    };
    let key = fs::read_to_string(src).unwrap_or_default() + &companion.map(|c| fs::read_to_string(c).unwrap_or_default()).unwrap_or_default() + if use_cspy() { "cspy" } else { "sim" };
    let (kf, ef) = (rdir.join("key.txt"), rdir.join("expected.txt"));
    let cached = if fs::read_to_string(&kf).ok().as_deref() == Some(key.as_str()) { fs::read_to_string(&ef).ok() } else { None };
    let expected = match cached.map(Ok).unwrap_or_else(|| build(&orig, &rdir, "-On")) {
        Ok(s) => s,
        Err(e) => {
            res.error = Some(format!("reference: {}", e));
            return res;
        }
    };
    if !expected.contains("END") {
        res.error = Some(format!("reference did not finish: {}", tail(&expected)));
        return res;
    }
    let _ = fs::write(&ef, &expected);
    let _ = fs::write(&kf, &key);
    let level = env::var("EXEC_LEVEL").unwrap_or_else(|_| "-Ohz".into());
    match build(new_cc, &ndir, &level) {
        Err(e) => res.error = Some(e),
        Ok(got) => {
            // The original at -On has been seen to miscompile (`bool % 1`), so a mismatch
            // gets a second opinion from the original at -Ohz.
            if got != expected && build(&orig, &dir.join("ref2"), "-Ohz").ok().as_ref() == Some(&got) {
                res.ref_split = true;
                println!("REF {}: original -On and -Ohz disagree, new matches -Ohz", res.name);
            } else if got != expected {
                let a: Vec<&str> = expected.lines().collect();
                let b: Vec<&str> = got.lines().collect();
                let i = (0..a.len().max(b.len())).find(|&i| a.get(i) != b.get(i)).unwrap_or(0);
                res.error = Some(format!("output differs at line {}: expected `{}` got `{}`", i + 1, a.get(i).unwrap_or(&"<end>"), b.get(i).unwrap_or(&"<end>")));
            }
        }
    }
    res.ref_size = code_size(&rdir, &stem_of(src));
    res.new_size = code_size(&ndir, &stem_of(src));
    res
}

fn plain(p: PathBuf) -> PathBuf {
    let c = fs::canonicalize(&p).unwrap_or(p);
    PathBuf::from(c.display().to_string().trim_start_matches(r"\\?\"))
}

include!("exectest_gen.rs");
include!("sim8051.rs");
include!("exectest_mem.rs");

/// True when both builds finish and print different things.
fn differs(lines: &[String], dir: &Path, new_cc: &Path, work: &Path, out_obj: &Path) -> bool {
    fs::create_dir_all(dir).unwrap();
    let src = dir.join("red.c");
    fs::write(&src, lines.join("\n") + "\n").unwrap();
    fs::write(dir.join("t.h"), HEADER).unwrap();
    let r = run_one("case", &src, None, new_cc, dir, out_obj);
    let _ = work;
    matches!(r.error, Some(e) if e.starts_with("output differs") || e.starts_with("simulate:"))
}

/// Delete lines and brace-balanced blocks while the two builds still disagree.
fn reduce(path: &Path, new_cc: &Path, work: &Path, out_obj: &Path, threads: usize) {
    let mut lines: Vec<String> = fs::read_to_string(path).unwrap().lines().map(String::from).collect();
    if !differs(&lines, &work.join("red0"), new_cc, work, out_obj) {
        println!("nothing to reduce: the builds agree");
        return;
    }
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(env::var("REDUCE_SECS").ok().and_then(|s| s.parse().ok()).unwrap_or(450));
    loop {
        let mut cands: Vec<(usize, usize)> = Vec::new();
        for i in 0..lines.len() {
            let mut depth = 0i32;
            let mut j = i;
            while j < lines.len() {
                depth += lines[j].matches('{').count() as i32 - lines[j].matches('}').count() as i32;
                if depth <= 0 {
                    break;
                }
                j += 1;
            }
            // Never drop a return statement: reading the value would then be undefined.
            if depth == 0 && j < lines.len() && !lines[i].contains("main") && !lines[i].starts_with('#') && !lines[i].trim_start().starts_with("return") {
                cands.push((i, j));
            }
        }
        cands.sort_by_key(|c| std::cmp::Reverse(c.1 - c.0));
        let mut applied = false;
        for batch in cands.chunks(threads) {
            if std::time::Instant::now() > deadline {
                break;
            }
            let ok: Vec<bool> = std::thread::scope(|sc| {
                let hs: Vec<_> = batch.iter().enumerate().map(|(k, &(i, j))| {
                    let mut v = lines.clone();
                    v.drain(i..=j);
                    let dir = work.join(format!("red{}", k + 1));
                    sc.spawn(move || differs(&v, &dir, new_cc, work, out_obj))
                }).collect();
                hs.into_iter().map(|h| h.join().unwrap()).collect()
            });
            if let Some(k) = ok.iter().position(|&b| b) {
                let (i, j) = batch[k];
                lines.drain(i..=j);
                applied = true;
                break;
            }
        }
        if !applied {
            break;
        }
    }
    let out = path.with_extension("reduced.c");
    fs::write(&out, lines.join("\n") + "\n").unwrap();
    println!("reduced to {} lines: {}", lines.len(), out.display());
    if lines.len() <= 80 {
        for l in &lines {
            println!("{}", l);
        }
    }
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let opt = |name: &str| args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned();
    let new_cc = plain(PathBuf::from(opt("--new").unwrap_or_else(|| "target\\release\\icc8051.exe".into())));
    let work = PathBuf::from(opt("--work").unwrap_or_else(|| env::temp_dir().join("icc_exectest").display().to_string()));
    let tests = opt("--tests").map(PathBuf::from);
    let only = opt("--only");
    let fuzz: u64 = opt("--fuzz").and_then(|s| s.parse().ok()).unwrap_or(0);
    let mem: u64 = opt("--mem").and_then(|s| s.parse().ok()).unwrap_or(0);
    if args.iter().any(|a| a == "--inline") {
        env::set_var("FUZZ_INLINE", "1");
    }
    if args.iter().any(|a| a == "--shifts") {
        env::set_var("FUZZ_SHIFTS", "1");
    }
    let irq: u64 = opt("--irq").and_then(|s| s.parse().ok()).unwrap_or(0);
    let seed: u64 = opt("--seed").and_then(|s| s.parse().ok()).unwrap_or(1);
    fs::create_dir_all(&work).expect("work dir");
    fs::write(work.join("t.h"), HEADER).unwrap();
    let out_c = if use_cspy() {
        OUT_C.replace(" STOP", "")
    } else {
        // Characters and the stop request go to two XDATA addresses the simulator watches.
        OUT_C.replace("static void hexd", "#define putchar(c) (*(volatile char __xdata *)0x7000 = (char)(c))\nstatic void hexd").replace(" STOP", " *(volatile char __xdata *)0x7001 = 1;")
    };
    fs::write(work.join("out.c"), out_c).unwrap();
    let orig = original_cc();
    let out_obj = compile(&orig, &work.join("out.c"), &work.join("lib"), &work, "-On").expect("out.c");
    if let Some(p) = opt("--reduce") {
        let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4).min(4);
        reduce(&PathBuf::from(p), &new_cc, &work, &out_obj, threads);
        return;
    }
    if let Some(p) = opt("--show") {
        let src = plain(PathBuf::from(p));
        let level = env::var("EXEC_LEVEL").unwrap_or_else(|_| "-Ohz".into());
        for (cc, lv, d) in [(&orig, "-On".to_string(), "ref"), (&new_cc, level, "new")] {
            let dir = work.join("show").join(d);
            let out = compile(cc, &src, &dir, &work, &lv).and_then(|o| link(&[o, out_obj.clone()], &dir)).and_then(|x| simulate(&x));
            println!("--- {} {}\n{}", d, lv, out.unwrap_or_else(|e| e));
        }
        return;
    }
    let mut jobs: Vec<(String, PathBuf, Option<PathBuf>)> = Vec::new();
    if let Some(t) = &tests {
        let mut files: Vec<PathBuf> = fs::read_dir(t).expect("tests dir").filter_map(|e| e.ok().map(|e| e.path())).collect();
        files.sort();
        for f in files {
            let n = f.file_name().unwrap().to_string_lossy().into_owned();
            if n.ends_with(".c") && !n.ends_with(".orig.c") {
                let stem = n.trim_end_matches(".c").to_string();
                let comp = t.join(format!("{}.orig.c", stem));
                let comp = if comp.exists() { Some(plain(comp)) } else { None };
                jobs.push((stem, plain(f), comp));
            }
        }
    }
    for i in 0..fuzz {
        let s = seed + i;
        let name = format!("fz{}", s);
        let dir = work.join("fuzz");
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join(format!("{}.c", name));
        fs::write(&path, random_program(s)).unwrap();
        jobs.push((name, path, None));
    }
    for i in 0..mem {
        let s = seed + i;
        let name = format!("mem{}", s);
        let dir = work.join("memfuzz");
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join(format!("{}.c", name));
        fs::write(&path, mem_program(s)).unwrap();
        jobs.push((name, path, None));
    }
    for i in 0..irq {
        let s = seed + i;
        let name = format!("irq{}", s);
        let dir = work.join("irqfuzz");
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join(format!("{}.c", name));
        fs::write(&path, irq_program(s)).unwrap();
        jobs.push((name, path, None));
    }
    if let Some(o) = &only {
        jobs.retain(|j| j.0 == *o);
    }
    let next = AtomicUsize::new(0);
    let results = Mutex::new(Vec::new());
    let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4).min(4);
    std::thread::scope(|sc| {
        for _ in 0..threads {
            sc.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::SeqCst);
                if i >= jobs.len() {
                    break;
                }
                let (name, src, comp) = &jobs[i];
                let r = run_one(name, src, comp.as_deref(), &new_cc, &work, &out_obj);
                if let Some(e) = &r.error {
                    println!("FAIL {}: {}", r.name, e.chars().take(160).collect::<String>());
                }
                results.lock().unwrap().push(r);
            });
        }
    });
    let mut results = results.into_inner().unwrap();
    results.sort_by(|a, b| a.name.cmp(&b.name));
    let mut failed = 0;
    let (mut rs, mut ns) = (0u64, 0u64);
    for r in &results {
        match &r.error {
            Some(e) => {
                failed += 1;
                let _ = e;
            }
            None => {
                rs += r.ref_size as u64;
                ns += r.new_size as u64;
            }
        }
    }
    let split = results.iter().filter(|r| r.ref_split).count();
    println!("{} tests, {} failed, {} reference splits; HUGECODE of passing tests: new {} / original -On {}", results.len(), failed, split, ns, rs);
    std::process::exit(if failed == 0 { 0 } else { 1 });
}
