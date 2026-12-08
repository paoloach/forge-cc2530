//! Writers for the assembler list file (.s51) and the C list file (.lst), with the original's
//! header, line interleaving and summaries (see MECHANICS.md).

use std::collections::BTreeMap;

use crate::emit::quote_sym;
use crate::obj::{layout, Item, Module, Part, Placed, RelKind};

pub const PRODUCT: &str = "icc8051 C compiler, IAR V10.20.1 compatible";

// These are the compiler's function epilogues, not arbitrary jumps. A banked
// function returns through a common-code helper rather than an 8051 RET.
fn is_debug_return(mnem: &str, ops: &str) -> bool {
    mnem.eq_ignore_ascii_case("RET") ||
        (mnem.eq_ignore_ascii_case("LJMP") &&
         (matches!(ops, "?BRET" | "?BANKED_LEAVE_XDATA" | "?FUNC_LEAVE_XDATA" |
                        "?INTERRUPT_LEAVE_XSP") ||
          // Stubs shared by the whole program that end in the return of the function.
          ops.starts_with("?ICC_LEAVE_") || ops.starts_with("?ICC_FREE_") || ops.starts_with("?ICC_POPDPTR_")))
}

#[cfg(test)]
mod debug_return_tests {
    use super::is_debug_return;

    #[test]
    fn identifies_only_generated_return_instructions() {
        for (mnemonic, operand) in [("RET", ""), ("LJMP", "?BRET"),
                                    ("LJMP", "?BANKED_LEAVE_XDATA"),
                                    ("LJMP", "?FUNC_LEAVE_XDATA"),
                                    ("LJMP", "?INTERRUPT_LEAVE_XSP"),
                                    ("LJMP", "?ICC_LEAVE_B_1"), ("LJMP", "?ICC_FREE_F_4"),
                                    ("LJMP", "?ICC_POPDPTR_B")] {
            assert!(is_debug_return(mnemonic, operand));
        }
        for (mnemonic, operand) in [("LJMP", "other_function"),
                                    ("LCALL", "?BANKED_LEAVE_XDATA"),
                                    ("SJMP", "?BRET"), ("NOP", ""), ("LCALL", "?ICC_LEAVE_B_1"),
                                    ("LJMP", "?ICC_XDATA_LOAD16_R23")] {
            assert!(!is_debug_return(mnemonic, operand));
        }
    }
}

pub struct HeaderInfo {
    pub date: String,
    pub core: String,
    pub code_model: String,
    pub data_model: String,
    pub calling_convention: String,
    pub constant_location: String,
    pub dptr_setup: String,
    pub source: String,
    pub command_line: String,
    pub locale: String,
    pub list_file: String,
    pub object_file: Option<String>,
}

/// Word-wrap `text` into lines of at most 79 characters with `prefix`.
pub fn wrap(prefix: &str, text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut line = String::from(prefix);
    let mut empty = true;
    for w in text.split(' ') {
        if w.is_empty() {
            continue;
        }
        if !empty && line.len() + 1 + w.len() > 79 {
            out.push(line);
            line = String::from(prefix);
            empty = true;
        }
        if !empty {
            line.push(' ');
        }
        line.push_str(w);
        empty = false;
    }
    if !empty {
        out.push(line);
    }
    out
}

pub fn header(c: &str, h: &HeaderInfo, rule: char) -> Vec<String> {
    let mut v = Vec::new();
    let rl: String = std::iter::repeat(rule).take(79).collect();
    v.push(rl.clone());
    v.push(c.to_string());
    let first = format!("{} {}", c, PRODUCT);
    let pad = 79usize.saturating_sub(first.len() + h.date.len());
    v.push(format!("{}{}{}", first, " ".repeat(pad), h.date));
    v.push(c.to_string());
    let ind = format!("{}    ", c);
    v.push(format!("{}Core               =  {}", ind, h.core));
    v.push(format!("{}Code model         =  {}", ind, h.code_model));
    v.push(format!("{}Data model         =  {}", ind, h.data_model));
    v.push(format!("{}Calling convention =  {}", ind, h.calling_convention));
    v.push(format!("{}Constant location  =  {}", ind, h.constant_location));
    v.push(format!("{}Dptr setup         =  {}", ind, h.dptr_setup));
    v.push(format!("{}                      ", ind));
    let wp = format!("{}        ", c);
    v.push(format!("{}Source file        =  ", ind));
    v.extend(wrap(&wp, &h.source));
    v.push(format!("{}Command line       =  ", ind));
    v.extend(wrap(&wp, &h.command_line));
    v.push(format!("{}Locale             =  {}", ind, h.locale));
    v.push(format!("{}List file          =  ", ind));
    v.extend(wrap(&wp, &h.list_file));
    if let Some(o) = &h.object_file {
        v.push(format!("{}Object file        =  ", ind));
        v.extend(wrap(&wp, o));
    }
    v.push(c.to_string());
    v.push(rl);
    v
}

/// Group thousands with a space: 3179 -> "3 179".
pub fn group(n: u32) -> String {
    let s = n.to_string();
    let mut out = String::new();
    for (i, ch) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(' ');
        }
        out.push(ch);
    }
    out
}

pub fn memory_of(seg: &str, seg_type: &str) -> &'static str {
    match seg_type {
        "HUGECODE" => "HUGECODE",
        "XDATA" => "XDATA",
        "IDATA" => "IDATA",
        "DATA" => "DATA",
        "CONST" => if seg.starts_with("XDATA_ROM") { "CONST" } else { "CODE" },
        _ => "CODE",
    }
}

pub struct Laid {
    pub part: Part,
    pub placed: Vec<Placed>,
    pub size: u32,
}

pub fn lay_out(m: &Module) -> Vec<Laid> {
    m.parts.iter().map(|p| {
        let (placed, size) = layout(p);
        Laid { part: p.clone(), placed, size }
    }).collect()
}

/// Memory sizes: (own bytes, shared bytes). Absolute (ASEGN), COMMON and PUBWEAK parts are
/// shared: the original prints them as "(+ N bytes shared)".
pub fn summaries(laid: &[Laid]) -> (BTreeMap<String, u32>, BTreeMap<String, (u32, u32)>) {
    let mut segs = BTreeMap::new();
    let mut mems: BTreeMap<String, (u32, u32)> = BTreeMap::new();
    for l in laid {
        *segs.entry(l.part.seg.clone()).or_insert(0) += l.size;
        let e = mems.entry(memory_of(&l.part.seg, &l.part.seg_type).to_string()).or_insert((0, 0));
        if l.part.abs.is_some() || l.part.common.is_some() || l.part.weak {
            e.1 += l.size;
        } else {
            e.0 += l.size;
        }
    }
    segs.retain(|_, v| *v > 0);
    mems.retain(|_, v| v.0 + v.1 > 0);
    (segs, mems)
}

/// Lines like "   127 bytes of CODE     memory (+  6 bytes shared)".
pub fn memory_lines(mems: &BTreeMap<String, (u32, u32)>) -> Vec<String> {
    if mems.is_empty() {
        return vec![" No bytes in any memory".into()];
    }
    let w = mems.values().map(|v| group(v.0).len()).max().unwrap_or(1);
    let sw = mems.values().filter(|v| v.1 > 0).map(|v| group(v.1).len()).max().unwrap_or(1);
    let nw = mems.keys().map(|k| k.len()).max().unwrap_or(1);
    let plural = mems.values().any(|v| v.0 != 1);
    let splural = mems.values().any(|v| v.1 > 1);
    mems.iter()
        .map(|(k, v)| {
            let unit = if v.0 == 1 { if plural { "byte " } else { "byte" } } else { "bytes" };
            let mut s = format!(" {:>w$} {} of {:<nw$} memory", group(v.0), unit, k, w = w, nw = nw);
            if v.1 > 0 {
                let su = if v.1 == 1 { if splural { "byte " } else { "byte" } } else { "bytes" };
                s.push_str(&format!(" (+ {:>sw$} {} shared)", group(v.1), su, sw = sw));
            }
            s
        })
        .collect()
}

pub fn segment_lines(segs: &BTreeMap<String, u32>) -> Vec<String> {
    let w = segs.values().map(|v| group(*v).len()).max().unwrap_or(1);
    let plural = segs.values().any(|v| *v != 1);
    segs.iter()
        .map(|(k, v)| {
            let unit = if *v == 1 { if plural { "byte " } else { "byte" } } else { "bytes" };
            format!(" {:>w$} {} in segment {}", group(*v), unit, k, w = w)
        })
        .collect()
}

fn src_line_s51(n: u32, text: &str) -> String {
    let mut t = text.trim_end_matches(['\r']).to_string();
    if t.ends_with('\\') {
        t.push(' ');
    }
    format!("//{:>5} {}", n, t)
}

fn src_line_lst(n: u32, text: &str) -> String {
    format!("{:>7}          {}", n, text.trim_end_matches(['\r']))
}

fn ins_text(mnem: &str, ops: &str) -> String {
    if ops.is_empty() {
        mnem.to_string()
    } else {
        format!("{:<10}{}", mnem, ops)
    }
}

fn rseg_lines(p: &Part) -> Vec<String> {
    if let Some(a) = p.abs {
        return vec![format!("        ASEGN {}:{}:NOROOT,0{:x}H", p.seg, p.seg_type, a)];
    }
    if let Some(o) = p.common {
        return vec![format!("        COMMON {}:{}:ROOT(0)", p.seg, p.seg_type), format!("        ORG {}", o)];
    }
    let mut s = format!("        RSEG {}:{}", p.seg, p.seg_type);
    if p.reorder {
        s.push_str(":REORDER");
    }
    s.push_str(if p.root { ":ROOT(0)" } else { ":NOROOT(0)" });
    vec![s]
}

/// The assembler list file.
pub fn write_s51(m: &Module, laid: &[Laid], src: &[String], h: &HeaderInfo, rtmodel: &[(String, String)], errors: usize, warnings: usize, debug: bool, debug_globals_only: bool, source_paths: &[String], global_markers: &[String]) -> Vec<String> {
    let mut o = header("//", h, '/');
    if debug {
        // Explicit markers represent the IR line positions, independent of the
        // human-readable source listing (which is emitted only once per line).
        let path: String = h.source.as_bytes().iter().map(|b| format!("{:02x}", b)).collect();
        o.push(format!("// ICC8051-DEBUG-FILE {}", path));
        o.extend(global_markers.iter().cloned());
    }
    o.push(String::new());
    o.push(format!("        NAME {}", m.name));
    o.push(String::new());
    for (k, v) in rtmodel {
        o.push(format!("        RTMODEL \"{}\", \"{}\"", k, v));
    }
    o.push(String::new());
    for s in ["DOVERLAY:DATA", "IOVERLAY:IDATA", "ISTACK:IDATA", "PSTACK:XDATA", "XSTACK:XDATA"] {
        o.push(format!("        RSEG {}:NOROOT(0)", s));
    }
    o.push(String::new());
    // Runtime externals first (?V*, ?routines, __INIT_*), like the original.
    let mut vregs: Vec<&String> = m.externs.iter().filter(|e| e.starts_with("?V") && e[2..].parse::<u32>().is_ok()).collect();
    vregs.sort_by_key(|e| e[2..].parse::<u32>().unwrap());
    for e in &vregs {
        o.push(format!("        EXTERN {}", e));
    }
    for e in m.externs.iter().filter(|e| (e.starts_with('?') && !e.starts_with("??") && !(e.starts_with("?V") && e[2..].parse::<u32>().is_ok())) || e.starts_with("__INIT_")) {
        o.push(format!("        EXTERN {}", quote_sym(e)));
    }
    o.push(String::new());
    for f in &m.functions {
        if !f.near {
            let r = format!("??{}::?relay", f.name);
            if f.public {
                o.push(format!("        PUBLIC {}", quote_sym(&r)));
            }
            o.push(format!("        FUNCTION {},0203H", quote_sym(&r)));
        }
    }
    for f in &m.functions {
        if f.public {
            o.push(format!("        PUBLIC {}", quote_sym(&f.name)));
        }
        let flags = if f.calls.is_empty() { "0203H" } else { "0a1203H" };
        o.push(format!("        FUNCTION {},{}", quote_sym(&f.name), flags));
        o.push(format!("        ARGFRAME XSTACK, {}, STACK", f.argframe));
        o.push(format!("        LOCFRAME XSTACK, {}, STACK", f.xstack));
    }
    for p in m.publics.iter() {
        if m.functions.iter().any(|f| &f.name == p) || p.starts_with("??") {
            continue;
        }
        o.push(format!("        PUBLIC {}", quote_sym(p)));
    }
    for l in laid.iter().filter(|l| l.part.abs.is_some() || l.part.common.is_some() || l.part.weak) {
        o.push(format!("        PUBWEAK {}", quote_sym(&l.part.name)));
    }
    for l in include_str!("cfi_common.txt").lines() {
        o.push(l.to_string());
    }
    // Banked functions defined or used here: declare the relay as the scoped name "?relay" of
    // the function, as the original does. The IAR libraries are linked by these scoped names.
    let relay_ext: Vec<&str> = m.externs.iter().filter_map(|e| e.strip_prefix("??")?.strip_suffix("::?relay")).collect();
    let relay_pub = m.functions.iter().filter(|f| !f.near && f.public).map(|f| f.name.as_str());
    for f in relay_ext.iter().copied().chain(relay_pub) {
        let r = format!("??{}::?relay", f);
        o.push(format!("{:<19} SYMBOL \"{}\"", quote_sym(f), f));
        o.push(format!("{} SYMBOL \"?relay\", {}", quote_sym(&r), quote_sym(f)));
    }
    for e in m.externs.iter().filter(|e| !e.starts_with('?') && !e.starts_with("__INIT_")) {
        o.push(format!("        EXTERN {}", quote_sym(e)));
    }
    for e in m.externs.iter().filter(|e| e.starts_with("??") && e.ends_with("::?relay")) {
        o.push(format!("        EXTERN {}", quote_sym(e)));
        o.push(format!("        FUNCTION {},00H", quote_sym(e)));
    }
    for f in &relay_ext {
        if m.functions.iter().any(|g| g.name == *f) || m.externs.iter().any(|e| e == f) {
            continue;
        }
        o.push(format!("        EXTERN {}", quote_sym(f)));
        o.push(format!("        FUNCTION {},0202H", quote_sym(f)));
    }
    let mut debug_file = 0u32;
    let switch_debug_file = |o: &mut Vec<String>, current: &mut u32, file: u32| {
        if *current == file { return; }
        // A missing ID emits an invalid NUL path, so debug consumers fail
        // closed instead of retaining the previous source filename.
        let path = source_paths.get(file as usize).map(String::as_str).unwrap_or("\0");
        let encoded: String = path.as_bytes().iter().map(|b| format!("{:02x}", b)).collect();
        o.push(format!("// ICC8051-DEBUG-FILE {}", encoded));
        *current = file;
    };
    let mut next = 1u32;
    let flush = |o: &mut Vec<String>, next: &mut u32, upto: u32| {
        while *next <= upto && (*next as usize) <= src.len() {
            o.push(src_line_s51(*next, &src[*next as usize - 1]));
            *next += 1;
        }
    };
    for l in laid {
        let p = &l.part;
        if p.line != u32::MAX {
            flush(&mut o, &mut next, p.line.saturating_sub(1));
        }
        o.push(String::new());
        o.extend(rseg_lines(p));
        if debug && !debug_globals_only {
            if let Some(f) = &p.func {
                switch_debug_file(&mut o, &mut debug_file, f.debug_file);
                let name: String = f.name.as_bytes().iter().map(|b| format!("{:02x}", b)).collect();
                o.push(format!("// ICC8051-DEBUG-FUNCTION {} {} {} {}", name, u8::from(f.public), u8::from(f.debug_void_no_params), p.line));
                for (local, ty, kind, reg, line) in &f.debug_locals {
                    let name: String = local.as_bytes().iter().map(|b| format!("{:02x}", b)).collect();
                    o.push(format!("// ICC8051-DEBUG-LOCAL {} {} {} {} {}", name, ty, kind, reg, line));
                }
            }
        }
        if let Some(n) = &p.note {
            o.push(format!("// {}", n));
        }
        let mut mode: &str = "";
        let mut first_label = true;
        for pl in &l.placed {
            match &pl.item {
                Item::Label(name) => {
                    if first_label && p.line != u32::MAX {
                        flush(&mut o, &mut next, p.line);
                    }
                    first_label = false;
                    o.push(format!("{}:", quote_sym(name)));
                }
                Item::Line(loc) => {
                    if loc.file == 0 { flush(&mut o, &mut next, loc.line); }
                    if debug && !debug_globals_only {
                        switch_debug_file(&mut o, &mut debug_file, loc.file);
                        o.push(format!("// ICC8051-DEBUG-LINE {}", loc.line));
                    }
                },
                Item::Ins { mnem, ops, comment, .. } => {
                    if mode != "CODE" {
                        o.push("        CODE".into());
                        mode = "CODE";
                    }
                    if debug && !debug_globals_only && is_debug_return(mnem, ops) {
                        o.push("// ICC8051-DEBUG-RETURN".into());
                    }
                    let mut s = format!("        {}", ins_text(mnem, ops));
                    if let Some(c) = comment {
                        s.push_str(c);
                    }
                    o.push(s);
                }
                Item::Comment(c) => o.push(format!("        {}", c)),
                Item::Dir(d) => o.push(format!("        {}", d)),
                Item::Data { text, mode: dm, .. } => {
                    if mode != *dm {
                        o.push(format!("        {}", dm));
                        mode = dm;
                    }
                    o.push(format!("        {}", text));
                }
                Item::Space(n, dm) => {
                    if mode != *dm {
                        o.push(format!("        {}", dm));
                        mode = dm;
                    }
                    o.push(format!("        DS {}", n));
                }
                Item::Branch { .. } => {}
            }
        }
    }
    o.push(String::new());
    o.push("        END".into());
    flush(&mut o, &mut next, u32::MAX - 1);
    let (segs, mems) = summaries(laid);
    o.push("// ".into());
    for s in segment_lines(&segs) {
        o.push(format!("//{}", s));
    }
    o.push("// ".into());
    for s in memory_lines(&mems) {
        o.push(format!("//{}", s));
    }
    o.push("//".into());
    o.push(format!("//Errors: {}", count(errors)));
    o.push(format!("//Warnings: {}", count(warnings)));
    o
}

pub fn count(n: usize) -> String {
    if n == 0 { "none".into() } else { n.to_string() }
}

fn bytes_field(bytes: &[u8], relocs: &[crate::obj::Reloc]) -> String {
    let mut mark = vec![false; bytes.len()];
    for r in relocs {
        let n = match r.kind {
            RelKind::Abs16 | RelKind::Data16 => 2,
            RelKind::Low8 | RelKind::High8 => 1,
            RelKind::Data24 => 3,
        };
        for k in 0..n {
            if r.at + k < mark.len() {
                mark[r.at + k] = true;
            }
        }
    }
    bytes.iter().zip(mark.iter()).map(|(b, m)| if *m { "..".to_string() } else { format!("{:02X}", b) }).collect()
}

/// The C list file.
pub fn write_lst(m: &Module, laid: &[Laid], src: &[String], src_path: &str, h: &HeaderInfo, errors: usize, warnings: usize) -> Vec<String> {
    let mut o = header("#", h, '#');
    o.push(String::new());
    o.push(src_path.to_string());
    let mut next = 1u32;
    let flush = |o: &mut Vec<String>, next: &mut u32, upto: u32| {
        while *next <= upto && (*next as usize) <= src.len() {
            o.push(src_line_lst(*next, &src[*next as usize - 1]));
            *next += 1;
        }
    };
    for l in laid {
        let p = &l.part;
        if p.line != u32::MAX {
            flush(&mut o, &mut next, p.line.saturating_sub(1));
        }
        o.push(String::new());
        let mut hdr = format!("   \\                                 In  segment {}", p.seg);
        if let Some(a) = p.abs {
            hdr.push_str(&format!(", at 0x{:x}", a));
        } else if let Some(o) = p.common {
            hdr.push_str(&format!(", offset 0x{:x}", o));
        } else {
            hdr.push_str(", align 1");
            if !p.reorder {
                hdr.push_str(", keep-with-next");
            }
        }
        if p.root || p.common.is_some() {
            hdr.push_str(", root");
        }
        o.push(hdr);
        if let Some(n) = &p.note {
            o.push(format!("   \\   {}", n));
        }
        let base = p.common.unwrap_or(0);
        let mut first_label = true;
        for pl in &l.placed {
            match &pl.item {
                Item::Label(name) => {
                    if first_label && p.line != u32::MAX {
                        flush(&mut o, &mut next, p.line);
                    }
                    first_label = false;
                    o.push(format!("   \\                     {}:", quote_sym(name)));
                }
                Item::Line(loc) => {
                    if loc.file == 0 { flush(&mut o, &mut next, loc.line); }
                },
                Item::Ins { mnem, ops, bytes, relocs, comment } => {
                    let mut s = format!("   \\   {:06X}   {:<13}{}", pl.off + base, bytes_field(bytes, relocs), ins_text(mnem, ops));
                    if let Some(c) = comment {
                        s.push_str(c);
                    }
                    o.push(s);
                }
                Item::Comment(c) => o.push(format!("   \\   {:06X}                {}", pl.off + base, c)),
                Item::Dir(d) => o.push(format!("   \\   {:06X}                {}", pl.off + base, d)),
                Item::Data { text, bytes, relocs, .. } => {
                    o.push(format!("   \\   {:06X}   {:<13}{}", pl.off + base, bytes_field(bytes, relocs), text));
                }
                Item::Space(n, _) => o.push(format!("   \\   {:06X}                DS {}", pl.off + base, n)),
                Item::Branch { .. } => {}
            }
        }
    }
    flush(&mut o, &mut next, u32::MAX - 1);
    o.push(String::new());
    o.push("   Maximum stack usage in bytes:".into());
    o.push(String::new());
    o.push("   ISTACK XSTACK Function".into());
    o.push("   ------ ------ --------".into());
    let mut funcs = m.functions.clone();
    funcs.sort_by(|a, b| a.name.cmp(&b.name));
    for f in &funcs {
        o.push(format!("   {:>4} {:>6}   {}", f.istack, f.xstack, f.name));
        let mut calls = f.calls.clone();
        calls.sort();
        for c in calls {
            o.push(format!("     {:>4} {:>6}   -> {}", 0, f.xstack, c));
        }
    }
    o.push(String::new());
    o.push(String::new());
    o.push("   Segment part sizes:".into());
    o.push(String::new());
    o.push("   Bytes  Function/Label".into());
    o.push("   -----  --------------".into());
    let mut sizes: Vec<(String, u32)> = laid.iter().map(|l| (l.part.name.trim_start_matches("??").to_string(), l.size)).collect();
    sizes.sort();
    for (n, s) in sizes {
        o.push(format!("   {:>5}  {}", group(s), n));
    }
    o.push(String::new());
    o.push(" ".into());
    let (segs, mems) = summaries(laid);
    o.extend(segment_lines(&segs));
    o.push(" ".into());
    o.extend(memory_lines(&mems));
    o.push(String::new());
    o.push(format!("Errors: {}", count(errors)));
    o.push(format!("Warnings: {}", count(warnings)));
    o
}
