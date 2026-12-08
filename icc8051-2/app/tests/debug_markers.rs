//! Debug metadata emitted for optimized code, and the guarantee that it never changes the
//! generated instructions. Runs the built compiler; the object file step (needs `a8051`) may
//! fail here, only the assembler list (`-lA`) is inspected.
use std::path::{Path, PathBuf};
use std::process::Command;

const SOURCE: &str = r#"#include "defs.h"
static unsigned char sbuf[8];
static unsigned int scount = 3;
unsigned char gval;
struct big { unsigned char a; unsigned int b[3]; } gbig;
struct nested { unsigned char a; struct { unsigned char x, y; } in; } gnest;
struct bits { unsigned char a : 3; unsigned char b : 5; } gbits;
union u { unsigned char c; unsigned int i; } gun;
const unsigned char gconst[2] = {1, 2};
enum e { A, B } genum;

static unsigned char sq(unsigned char x)
{
  return x * x + 1;
}

static unsigned char pick(unsigned char x)
{
  if (x == 1) return 10;
  if (x == 2) return 20;
  if (x == 3) return 30;
  return 0;
}

unsigned char work(unsigned char n)
{
  static unsigned char inner;
  unsigned char i, s = 0;
  for (i = 0; i < n; i++)
  {
    s += sq(i);
    sbuf[i & 7] = s;
    inner++;
  }
  return s + pick(n);
}

void main(void)
{
  gval = work(4);
  gval += hdr_twice(gval);
  gbig.b[1] = scount;
  gun.i = gconst[1] + genum + gnest.in.y + gbits.b;
  for (;;) {}
}
"#;

const HEADER: &str = "static unsigned char hdr_twice(unsigned char v)\n{\n  unsigned char r;\n  r = v + v;\n  return r;\n}\n";

fn compiler() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_icc8051"))
}

/// Compile SOURCE with `flags` and return the assembler list.
fn s51(tag: &str, flags: &[&str]) -> Vec<String> {
    let dir = std::env::temp_dir().join(format!("icc-debug-markers-{}-{}", std::process::id(), tag));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("sample.c"), SOURCE).unwrap();
    std::fs::write(dir.join("defs.h"), HEADER).unwrap();
    let list = dir.join("sample.s51");
    let mut cmd = Command::new(compiler());
    cmd.current_dir(&dir).arg("sample.c").arg("-o").arg(&dir).arg("-lA").arg(&list)
        .args(["--core=plain", "--dptr=16,1", "--data_model=small", "--code_model=near",
               "--calling_convention=idata_reentrant", "--nr_virtual_regs", "8"]).args(flags);
    let out = cmd.output().unwrap();
    let text = std::fs::read_to_string(&list).unwrap_or_else(|e| panic!("no assembler list ({}): {}", e, String::from_utf8_lossy(&out.stdout)));
    let _ = std::fs::remove_dir_all(&dir);
    text.lines().map(str::to_string).collect()
}

fn hex(s: &str) -> String { s.bytes().map(|b| format!("{:02x}", b)).collect() }

fn instructions(lines: &[String]) -> Vec<&str> {
    // Everything that is code or data; comments (source echo and debug markers) excluded.
    lines.iter().map(String::as_str).filter(|l| !l.trim_start().starts_with("//") && !l.trim_start().starts_with(';'))
        .filter(|l| !l.is_empty()).collect()
}

#[test]
fn optimized_code_has_function_line_and_global_markers() {
    let l = s51("opt", &["-Ohz", "--debug"]);
    let has = |prefix: &str| l.iter().any(|x| x.starts_with(prefix));
    // Every emitted function, with its definition line as the optional fourth field.
    assert!(has(&format!("// ICC8051-DEBUG-FUNCTION {} 1 0 ", hex("work"))));
    assert!(has(&format!("// ICC8051-DEBUG-FUNCTION {} 1 0 ", hex("main"))));
    // Public, file-static and opaque globals.
    assert!(has(&format!("// ICC8051-DEBUG-GLOBAL {} SC:U 1 ", hex("gval"))));
    assert!(has(&format!("// ICC8051-DEBUG-STATIC {} SI:U 2 ", hex("scount"))));
    assert!(has(&format!("// ICC8051-DEBUG-STATIC {} DA8d,SC:U 8 ", hex("sbuf"))));
    assert!(has(&format!("// ICC8051-DEBUG-GLOBAL {} DA7d,SC:U 7 ", hex("gbig"))));
    assert!(has(&format!("// ICC8051-DEBUG-GLOBAL {} DA2d,SC:U 2 ", hex("gun"))));
    assert!(has(&format!("// ICC8051-DEBUG-GLOBAL {} DA3d,SC:U 3 ", hex("gnest"))));
    assert!(has(&format!("// ICC8051-DEBUG-GLOBAL {} DA1d,SC:U 1 ", hex("gbits"))));
    // Header lines (inlined hdr_twice) and lines of the inlined callee `sq` (line 14).
    assert!(l.iter().any(|x| x.starts_with("// ICC8051-DEBUG-FILE ") && x.ends_with(&hex("defs.h")) || x.contains(&hex("defs.h"))));
    assert!(has("// ICC8051-DEBUG-LINE 14"), "inlined callee line kept");
    // Optimized returns through shared stubs are return sites.
    assert!(has("// ICC8051-DEBUG-RETURN"));
}

#[test]
fn unrepresentable_objects_are_omitted() {
    let l = s51("neg", &["-Ohz", "--debug"]);
    let any = |name: &str| l.iter().any(|x| x.starts_with("// ICC8051-DEBUG-") && x.contains(&format!(" {} ", hex(name))));
    assert!(!any("gconst"), "const objects are not described");
    assert!(!any("inner"), "function-local statics are not described");
    assert!(!any("work::inner"));
    // Nested and bit-field structs are raw bytes, never an ST record with fields.
    assert!(!l.iter().any(|x| (x.contains(&hex("gnest")) || x.contains(&hex("gbits"))) && x.contains(" ST")));
}

#[test]
fn no_markers_without_debug_and_only_globals_with_globals_only() {
    let plain = s51("plain", &["-Ohz"]);
    assert!(!plain.iter().any(|x| x.starts_with("// ICC8051-DEBUG-")));
    let globals = s51("glob", &["-Ohz", "--debug-globals-only"]);
    assert!(globals.iter().any(|x| x.starts_with("// ICC8051-DEBUG-GLOBAL ")));
    assert!(!globals.iter().any(|x| x.starts_with("// ICC8051-DEBUG-LINE") || x.starts_with("// ICC8051-DEBUG-FUNCTION")));
}

#[test]
fn debug_metadata_never_changes_the_generated_instructions() {
    for level in ["-On", "-Ol", "-Om", "-Oh", "-Ohz"] {
        let plain = s51(&format!("p{}", level), &[level]);
        let debug = s51(&format!("d{}", level), &[level, "--debug"]);
        let a = instructions(&plain);
        let b = instructions(&debug);
        // Headers differ only in the file name echoed; compare from the first NAME directive.
        assert!(a.len() > 50);
        let from = |v: &[&str]| v.iter().position(|l| l.trim_start().starts_with("NAME ")).unwrap();
        assert_eq!(a[from(&a)..], b[from(&b)..], "code differs with --debug at {}", level);
    }
}

#[allow(dead_code)]
fn _unused(_: &Path) {}
