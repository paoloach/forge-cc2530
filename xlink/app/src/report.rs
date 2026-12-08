//! The list (map) file, the memory summary and the debug output file.

use crate::link::{mem_name, space_of, Def, Linker, PartKey};
use crate::obj::K_EXTERN;
use crate::ubrof;
use std::collections::{BTreeMap, BTreeSet, HashMap};

pub const VERSION: &str = "6.5.2.97";
pub const PRODUCT: &str = "xlink 8051 linker, XLINK compatible";

/// Group digits by three with a space: 229573 → "229 573".
pub fn grouped(n: i64) -> String {
    let s = n.abs().to_string();
    let mut out = String::new();
    for (i, c) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(' ');
        }
        out.push(c);
    }
    if n < 0 {
        format!("-{}", out)
    } else {
        out
    }
}

/// Bytes used per memory (relative, absolute), in memory type order.
pub fn usage(l: &Linker) -> Vec<(u8, i64, i64)> {
    let mut rel: BTreeMap<u8, i64> = BTreeMap::new();
    let mut abs: BTreeMap<u8, i64> = BTreeMap::new();
    for (&m, &v) in &l.seg_bytes {
        *rel.entry(m).or_default() += v;
    }
    for &(m, p) in &l.included {
        let part = &l.mods[m].parts[p];
        if part.abs.is_some() && !l.superseded.contains_key(&(m, p)) {
            *abs.entry(part.mem()).or_default() += part.size as i64;
        }
    }
    let mut keys: BTreeSet<u8> = rel.keys().copied().collect();
    keys.extend(abs.keys().copied());
    keys.into_iter()
        .map(|k| (k, rel.get(&k).copied().unwrap_or(0), abs.get(&k).copied().unwrap_or(0)))
        .filter(|&(_, r, a)| r > 0 || a > 0)
        .collect()
}

/// " 229 573 bytes of CODE  memory" lines.
pub fn summary_lines(l: &Linker) -> String {
    let u = usage(l);
    let w = u.iter().map(|x| grouped(x.1).len()).max().unwrap_or(1);
    let nw = u.iter().map(|x| mem_name(x.0).len()).max().unwrap_or(4);
    let mut s = String::new();
    for (m, r, a) in u {
        let unit = if m == 5 { "bits " } else { "bytes" };
        s.push_str(&format!(" {:>w$} {} of {:<nw$} memory", grouped(r), unit, mem_name(m), w = w, nw = nw));
        if a > 0 {
            s.push_str(&format!(" (+ {} absolute )", grouped(a)));
        }
        s.push('\n');
    }
    s
}

pub fn status_lines(l: &Linker) -> (String, String) {
    let e = l.errors();
    let w = l.warnings();
    (
        if e == 0 { "Errors: none".into() } else { format!("Errors: {}", e) },
        if w == 0 { "Warnings: none".into() } else { format!("Warnings: {}", w) },
    )
}

// ---------------------------------------------------------------------------------------------
// Map file

const W: usize = 80;

fn hash_line(s: &mut String, text: &str) {
    s.push_str(&format!("#{:<78}#\n", text));
}

/// Word-wrap tokens into 49-column pieces the way the header does.
fn wrap(tokens: &[String], width: usize) -> Vec<String> {
    let mut lines: Vec<String> = Vec::new();
    let mut cur = String::new();
    for t in tokens {
        let need = if cur.is_empty() { t.len() } else { cur.len() + 1 + t.len() };
        if need < width - 1 {
            if !cur.is_empty() {
                cur.push(' ');
            }
            cur.push_str(t);
            continue;
        }
        if !cur.is_empty() {
            lines.push(std::mem::take(&mut cur));
        }
        let mut rest: &str = t;
        let split = rest.len() > width;
        while rest.len() > width {
            let cut = rest.char_indices().nth(width).map(|x| x.0).unwrap_or(rest.len());
            lines.push(rest[..cut].to_string());
            rest = &rest[cut..];
        }
        if split {
            // the end of a split argument keeps its own line
            lines.push(rest.to_string());
        } else {
            cur = rest.to_string();
        }
    }
    if !cur.is_empty() {
        lines.push(cur);
    }
    lines
}

fn field(s: &mut String, label: &str, tokens: &[String]) {
    let lines = wrap(tokens, 49);
    for (i, ln) in lines.iter().enumerate() {
        if i == 0 {
            hash_line(s, &format!("           {:<13} =  {}", label, ln));
        } else {
            hash_line(s, &format!("                            {}", ln));
        }
    }
    if lines.is_empty() {
        hash_line(s, &format!("           {:<13} =", label));
    }
}

fn banner(s: &mut String, title: &str) {
    s.push_str("                ****************************************\n");
    s.push_str("                *                                      *\n");
    let pad = 38 - title.len();
    let left = pad / 2;
    s.push_str(&format!("                *{}{}{}*\n", " ".repeat(left), title, " ".repeat(pad - left)));
    s.push_str("                *                                      *\n");
    s.push_str("                ****************************************\n\n");
}

/// The name a part is known by: its first public, else its first local symbol.
fn part_names(l: &Linker) -> HashMap<PartKey, String> {
    let mut out = HashMap::new();
    for (m, md) in l.mods.iter().enumerate() {
        if !l.loaded[m] {
            continue;
        }
        for pass in 0..2 {
            for s in &md.syms {
                let ok = if pass == 0 { s.is_public() } else { s.is_local() };
                if !ok || !s.is_rel() {
                    continue;
                }
                if let Some(&pi) = md.part_ix.get(&s.idx) {
                    out.entry((m, pi)).or_insert_with(|| s.name.trim_start_matches("<internal>::").to_string());
                }
            }
        }
    }
    out
}

fn addr_text(l: &Linker, k: PartKey, a: i64) -> String {
    let p = &l.mods[k.0].parts[k.1];
    if p.mem() == 5 {
        return format!("{:08X}.{}", 0x20 + a / 8, a % 8);
    }
    if space_of(p.mem()) == 1 {
        format!("{:08X}", l.phys(a))
    } else {
        format!("{:08X}", a)
    }
}

fn space_label(l: &Linker, k: PartKey) -> &'static str {
    let p = &l.mods[k.0].parts[k.1];
    let seg = l.segs.get(&p.seg);
    mem_name(seg.map(|s| s.mem).filter(|&m| m != 0).unwrap_or(if p.mem() == 0xF { 1 } else { p.mem() }))
}

pub fn map_text(l: &Linker, now: &str) -> String {
    let mut s = String::new();
    s.push_str(&"#".repeat(W));
    s.push('\n');
    hash_line(&mut s, "");
    hash_line(&mut s, &format!("      {} V{}", PRODUCT, VERSION));
    hash_line(&mut s, "");
    field(&mut s, "Link time", &[now.to_string()]);
    field(&mut s, "Target CPU", &[l.opts.cpu.clone().unwrap_or_else(|| "x51".into())]);
    if let Some(lf) = &l.opts.list {
        field(&mut s, "List file", &[format!("\"{}\"", abs_path(lf))]);
    }
    if let Some(o) = &l.opts.output {
        field(&mut s, "Output file 1", &[format!("\"{}\"", abs_path(o))]);
        let (fmt, debug) = format_of(l);
        hash_line(&mut s, &format!("                            Format: {}", fmt));
        if debug {
            hash_line(&mut s, "                            UBROF version 10.0.6");
            if l.opts.debug.as_deref() == Some("t") {
                hash_line(&mut s, "                            Using library modules for C-SPY (-rt)");
            }
        }
    }
    field(&mut s, "Command line", &l.cmdline_display);
    hash_line(&mut s, "");
    s.push_str(&"#".repeat(W));
    s.push_str("\n\n\n\n\n");

    banner(&mut s, "CROSS REFERENCE");
    if let Some(e) = l.entry {
        let from = l.entry_mod.map(|m| l.mods[m].name.clone()).unwrap_or_default();
        s.push_str(&format!("       Program entry at : CODE      {:08X}  Relocatable, from module : {}\n\n\n\n\n", l.phys(e), from));
    }
    banner(&mut s, "RUNTIME MODEL");
    let mut rt: BTreeMap<String, String> = BTreeMap::new();
    for (i, m) in l.mods.iter().enumerate() {
        if l.loaded[i] {
            for (k, v) in &m.runtime {
                rt.entry(k.clone()).or_insert_with(|| v.clone());
            }
        }
    }
    for (k, v) in &rt {
        s.push_str(&format!("  {:<24} = {}\n", k, v));
    }
    s.push('\n');
    banner(&mut s, "AUTOMATIC SYMBOL REDIRECTIONS");
    s.push_str("                  There are no automatic symbol redirections.\n\n\n\n");
    banner(&mut s, "MODULE MAP");
    s.push('\n');
    module_map(l, &mut s);
    banner(&mut s, "MODULE SUMMARY");
    module_summary(l, &mut s);
    banner(&mut s, "SEGMENTS IN ADDRESS ORDER");
    segments_in_order(l, &mut s);
    banner(&mut s, "END OF CROSS REFERENCE");
    s.push_str(&summary_lines(l));
    s.push('\n');
    let (e, w) = status_lines(l);
    s.push_str(&format!("{}\n{}\n", e, w));
    s
}

pub fn abs_path(p: &str) -> String {
    let pb = std::path::Path::new(p);
    let full = if pb.is_absolute() { pb.to_path_buf() } else { std::env::current_dir().map(|d| d.join(pb)).unwrap_or_else(|_| pb.to_path_buf()) };
    // drop "." and resolve ".." without touching the disk
    let mut out = std::path::PathBuf::new();
    for c in full.components() {
        match c {
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out.to_string_lossy().to_string()
}

/// (format name, is the debug format).
pub fn format_of(l: &Linker) -> (String, bool) {
    if l.opts.debug.is_some() {
        return ("ubrof10".into(), true);
    }
    match l.opts.format.as_deref() {
        None | Some("") | Some("debug") | Some("ubrof") | Some("ubrof10") => ("ubrof10".into(), true),
        Some(f) => (f.to_string(), false),
    }
}

/// Who references each part: (referencing part, target part).
fn ref_graph(l: &Linker) -> Vec<(PartKey, PartKey)> {
    let mut out = Vec::new();
    for &(m, p) in &l.included {
        for r in &l.mods[m].parts[p].refs {
            let t = match r {
                crate::obj::Ref::Part(no) => l.mods[m].part_ix.get(no).map(|&pi| l.real((m, pi))),
                crate::obj::Ref::Ext(e) => l.mods[m].ext.get(e).and_then(|n| l.def_part(&l.rename(n))),
            };
            if let Some(t) = t {
                if t != (m, p) {
                    out.push(((m, p), t));
                }
            }
        }
    }
    out
}

fn entry_line(s: &mut String, name: &str, addr: &str, refs: &[String]) {
    if name.len() > 22 {
        s.push_str(&format!("           {}\n", name));
        s.push_str(&format!("{:35}{} ", "", addr));
    } else {
        s.push_str(&format!("           {:<24}{} ", name, addr));
    }
    for (i, r) in refs.iter().enumerate() {
        if i == 0 {
            s.push_str(&format!("       {}\n", r));
        } else {
            s.push_str(&format!("{:51}{}\n", "", r));
        }
    }
    if refs.is_empty() {
        s.push('\n');
    }
}

fn module_map(l: &Linker, s: &mut String) {
    let (_, runs) = packed_runs(l);
    let names = part_names(l);
    let graph = ref_graph(l);
    let mut refs_to: HashMap<PartKey, BTreeSet<String>> = HashMap::new();
    let mut intra: HashMap<PartKey, BTreeSet<String>> = HashMap::new();
    for (from, to) in &graph {
        let Some(n) = names.get(from) else { continue };
        if from.0 == to.0 {
            intra.entry(*to).or_default().insert(n.clone());
        } else {
            refs_to.entry(*to).or_default().insert(format!("{} ({})", n, l.mods[from.0].name));
        }
    }
    // absolute entries (-D)
    s.push_str("  DEFINED ABSOLUTE ENTRIES\n    *************************************************************************\n\n");
    s.push_str("  DEFINED ABSOLUTE ENTRIES\n  PROGRAM MODULE, NAME : ?ABS_ENTRY_MOD\n\nAbsolute parts\n");
    s.push_str("           ENTRY                   ADDRESS         REF BY\n           =====                   =======         ======\n");
    for (n, v) in l.abs_defs.iter().rev() {
        entry_line(s, n, &format!("{:08X}", l.phys(*v)), &[]);
    }
    s.push_str("    *************************************************************************\n\n");
    // parts per module
    let mut per_mod: BTreeMap<usize, Vec<PartKey>> = BTreeMap::new();
    for &k in &l.included {
        per_mod.entry(k.0).or_default().push(k);
    }
    for (fi, f) in l.files.iter().enumerate() {
        s.push_str(&format!("  FILE NAME : {}\n", abs_path(f)));
        for (m, md) in l.mods.iter().enumerate() {
            if md.file != fi {
                continue;
            }
            let Some(parts) = per_mod.get(&m) else { continue };
            let mut parts = parts.clone();
            parts.sort_by_key(|k| (l.mods[k.0].parts[k.1].order, l.mods[k.0].parts[k.1].no));
            s.push_str(&format!("  {} MODULE, NAME : {}\n\n", if md.lib { "LIBRARY" } else { "PROGRAM" }, md.name));
            s.push_str("  SEGMENTS IN THE MODULE\n  ======================\n");
            for k in parts {
                let p = &md.parts[k.1];
                let Some(&a) = l.addr.get(&k) else { continue };
                match runs.get(&k) {
                    Some(r) => s.push_str(&format!("{} (was {})\n", r, p.seg)),
                    None => s.push_str(&format!("{}\n", p.seg)),
                }
                let kind = if p.common() { "Common" } else { "Relative" };
                if p.size > 0 {
                    s.push_str(&format!(
                        "  {} segment, address: {} {} - {} ({:#x} bytes), align: {}\n",
                        kind,
                        space_label(l, k),
                        addr_text(l, k, a),
                        addr_text(l, k, a + p.size as i64 - 1),
                        p.size,
                        p.align()
                    ));
                } else {
                    s.push_str(&format!("  {} segment, address: {} {}, align: {}\n", kind, space_label(l, k), addr_text(l, k, a), p.align()));
                }
                let mut head = format!("  Segment part {}.", p.no);
                if p.root() {
                    head.push_str(" ROOT");
                }
                let intra_v: Vec<String> = intra.get(&k).map(|x| x.iter().cloned().collect()).unwrap_or_default();
                if intra_v.is_empty() {
                    s.push_str(&format!("{}\n", head));
                } else {
                    for (i, n) in intra_v.iter().enumerate() {
                        if i == 0 {
                            s.push_str(&format!("{:<30}Intra module refs:   {}\n", head, n));
                        } else {
                            s.push_str(&format!("{:51}{}\n", "", n));
                        }
                    }
                }
                let pubs: Vec<_> = md.syms.iter().filter(|x| x.is_public() && x.is_rel() && x.idx == p.no && !matches!(l.defs.get(&x.name), Some(Def::Sym(m2, _)) if *m2 != m)).collect();
                let locs: Vec<_> = md.syms.iter().filter(|x| x.is_local() && x.is_rel() && x.idx == p.no).collect();
                if !pubs.is_empty() {
                    s.push_str("           ENTRY                   ADDRESS         REF BY\n           =====                   =======         ======\n");
                    for x in pubs {
                        let r: Vec<String> = refs_to.get(&k).map(|v| v.iter().cloned().collect()).unwrap_or_default();
                        entry_line(s, x.name.trim_start_matches("<internal>::"), &addr_text(l, k, a + x.value as i64), &r);
                    }
                }
                if !locs.is_empty() {
                    s.push_str("           LOCAL                   ADDRESS         \n           =====                   =======         \n");
                    for x in locs {
                        entry_line(s, x.name.trim_start_matches("<internal>::"), &addr_text(l, k, a + x.value as i64), &[]);
                    }
                }
                s.push_str("    -------------------------------------------------------------------------\n");
            }
        }
        s.push('\n');
    }
    s.push('\n');
}

fn module_summary(l: &Linker, s: &mut String) {
    let cols = [1u8, 2, 3, 4, 5, 7];
    let mut rows: BTreeMap<String, BTreeMap<u8, i64>> = BTreeMap::new();
    for &(m, p) in &l.included {
        let part = &l.mods[m].parts[p];
        if l.superseded.contains_key(&(m, p)) {
            continue;
        }
        let mem = l.segs.get(&part.seg).map(|x| x.mem).filter(|&x| x != 0).unwrap_or(part.mem());
        let mem = if mem == 0xF { 1 } else { mem };
        *rows.entry(l.mods[m].name.clone()).or_default().entry(mem).or_default() += part.size as i64;
    }
    s.push_str("Module                      CODE      DATA      XDATA  IDATA    BIT  CONST\n");
    s.push_str("------                      ----      ----      -----  -----    ---  -----\n");
    let mut tot: BTreeMap<u8, i64> = BTreeMap::new();
    for (n, r) in &rows {
        let mut line = format!("{:<24}", n);
        for c in cols {
            let v = r.get(&c).copied().unwrap_or(0);
            *tot.entry(c).or_default() += v;
            line.push_str(&format!(" {:>8}", if v > 0 { grouped(v) } else { String::new() }));
        }
        s.push_str(line.trim_end());
        s.push('\n');
    }
    let mut line = format!("{:<24}", "Total:");
    for c in cols {
        line.push_str(&format!(" {:>8}", grouped(tot.get(&c).copied().unwrap_or(0))));
    }
    s.push_str(&line);
    s.push_str("\n\n\n");
}

fn segments_in_order(l: &Linker, s: &mut String) {
    s.push_str("SEGMENT              SPACE    START ADDRESS   END ADDRESS     SIZE  TYPE  ALIGN\n");
    s.push_str("=======              =====    =============   ===========     ====  ====  =====\n");
    let mut rows: Vec<(u8, i64, String)> = Vec::new();
    let (pruns, _) = packed_runs(l);
    for (name, mem, lo, hi) in pruns {
        let (plo, phi) = if space_of(mem) == 1 { (l.phys(lo), l.phys(hi)) } else { (lo, hi) };
        let nm = if name.len() > 20 { format!("{}
{:21}", name, "") } else { format!("{:<21}", name) };
        rows.push((mem, plo, format!("{}{:<9}{:>13} - {:08X}{:>12}   rel    0", nm, mem_name(mem), format!("{:08X}", plo), phi, format!("{:X}", phi - plo + 1))));
    }
    for (name, info) in &l.segs {
        let Some(lo) = info.lo else { continue };
        if info.packed {
            continue;
        }
        let mem = if info.mem == 0xF { 1 } else { info.mem };
        let sp = space_of(mem);
        let (plo, phi) = if sp == 1 { (l.phys(lo), info.hi.map(|h| l.phys(h))) } else { (lo, info.hi) };
        let typ = if info.common { "com" } else if info.hi.is_none() { "dse" } else { "rel" };
        let nm = if name.len() > 20 { format!("{}\n{:21}", name, "") } else { format!("{:<21}", name) };
        let line = match phi {
            Some(h) => format!("{}{:<9}{:>13} - {:08X}{:>12}   {}    0", nm, mem_name(mem), format!("{:08X}", plo), h, format!("{:X}", h - plo + 1), typ),
            None => format!("{}{:<9}{:>18}{:<21}{}    0", nm, mem_name(mem), format!("{:08X}", plo), "", typ),
        };
        rows.push((mem, plo, line));
    }
    rows.sort_by_key(|r| (r.0, r.1));
    for (_, _, ln) in rows {
        s.push_str(&ln);
        s.push('\n');
    }
    s.push('\n');
}

// ---------------------------------------------------------------------------------------------
// Debug output: a UBROF program module with the placed bytes and the global symbols.

pub(crate) fn crc(data: &[u8]) -> u16 {
    let mut c: u16 = 0;
    for &b in data {
        c ^= b as u16;
        for _ in 0..8 {
            c = if c & 1 != 0 { (c >> 1) ^ 0xA001 } else { c >> 1 };
        }
    }
    c.reverse_bits()
}

struct B(Vec<u8>);
impl B {
    fn u8(&mut self, v: u8) {
        self.0.push(v)
    }
    fn u16(&mut self, v: u16) {
        self.0.extend_from_slice(&v.to_be_bytes())
    }
    fn u32(&mut self, v: u32) {
        self.0.extend_from_slice(&v.to_be_bytes())
    }
    fn leb(&mut self, mut v: u64) {
        loop {
            let mut b = (v & 0x7F) as u8;
            v >>= 7;
            if v != 0 {
                b |= 0x80;
            }
            self.0.push(b);
            if v == 0 {
                break;
            }
        }
    }
    fn str8(&mut self, s: &[u8]) {
        let n = s.len().min(255);
        self.0.push(n as u8);
        self.0.extend_from_slice(&s[..n]);
    }
}

pub fn ubrof_debug(l: &Linker, name: &str, day: u8, month: u8, year: u16) -> Vec<u8> {
    let mut b = B(Vec::new());
    b.u8(0x01);
    b.0.extend_from_slice(&[0x0B, 0x05, 0x00, day, month, (year - 1900) as u8]);
    b.str8(name.as_bytes());
    b.0.extend_from_slice(&[0xBD, 0x0B, 0x01, 0x00, 0x00]);
    b.0.extend_from_slice(&[0x53, 0x00, 0x01]);
    b.u8(0x54);
    b.u16(0x2000);
    b.str8(format!(" {} V{}", PRODUCT, VERSION).as_bytes());
    // runtime model
    let mut rt: BTreeMap<String, String> = BTreeMap::new();
    for (i, m) in l.mods.iter().enumerate() {
        if l.loaded[i] {
            for (k, v) in &m.runtime {
                rt.entry(k.clone()).or_insert_with(|| v.clone());
            }
        }
    }
    for (k, v) in &rt {
        b.u8(0xC9);
        b.u32((8 + k.len() + v.len()) as u32);
        b.u32(k.len() as u32);
        b.0.extend_from_slice(k.as_bytes());
        b.u32(v.len() as u32);
        b.0.extend_from_slice(v.as_bytes());
    }
    // global symbols with their final addresses
    let mut syms: Vec<(String, i64)> = Vec::new();
    for n in l.defs.keys() {
        if let Some(v) = l.sym_value(n) {
            syms.push((n.clone(), v));
        }
    }
    syms.sort();
    for (i, (n, _)) in syms.iter().enumerate() {
        let _ = i;
        b.u8(0xCD);
        b.u32((1 + 4 + n.len() + 4) as u32);
        b.u8(1);
        b.u32(n.len() as u32);
        b.0.extend_from_slice(n.as_bytes());
        b.u32(0xFFFF_FFFF);
    }
    // one absolute segment part per contiguous run of bytes, per memory
    let mut segno = 0u64;
    let mut runs: Vec<(u64, Vec<u8>)> = Vec::new();
    for (sp, img) in &l.image {
        let mut start = -1i64;
        let mut data: Vec<u8> = Vec::new();
        let mut flush = |b: &mut B, start: i64, data: &mut Vec<u8>, segno: &mut u64, runs: &mut Vec<(u64, Vec<u8>)>| {
            if data.is_empty() {
                return;
            }
            b.u8(0xC5);
            b.leb(*segno);
            b.u8(0x20 | *sp);
            b.u32(start as u32);
            b.str8(format!("{}_IMAGE", mem_name(*sp)).as_bytes());
            runs.push((*segno, std::mem::take(data)));
            *segno += 1;
        };
        for (&a, &x) in img {
            if !data.is_empty() && a == start + data.len() as i64 {
                data.push(x);
            } else {
                flush(&mut b, start, &mut data, &mut segno, &mut runs);
                start = a;
                data.push(x);
            }
        }
        flush(&mut b, start, &mut data, &mut segno, &mut runs);
    }
    for (i, (_, v)) in syms.iter().enumerate() {
        b.u8(0xCE);
        b.u32(14);
        b.u8(crate::obj::K_PUB_ABS);
        b.leb(0);
        b.u32(*v as u32);
        b.u32(i as u32);
        b.leb(0);
        b.u16(0);
        b.u8(0);
    }
    for (no, data) in runs {
        b.u8(0xC7);
        b.leb(no);
        b.u32(0);
        for chunk in data.chunks(255) {
            b.u8(0x39);
            b.u8(chunk.len() as u8);
            b.0.extend_from_slice(chunk);
        }
    }
    // entry point
    b.u8(0x3F);
    let c = crc(&b.0);
    b.u16(c);
    b.u8(0xFF);
    let _ = K_EXTERN;
    let _ = ubrof::tag_name(0);
    b.0
}

/// Packed areas as the list file names them: contiguous runs of packed parts in one memory,
/// called "<SEG,SEG..> n". Returns the runs (name, memory, low, high) and each part's run name.
pub fn packed_runs(l: &Linker) -> (Vec<(String, u8, i64, i64)>, HashMap<PartKey, String>) {
    let mut parts: Vec<(u8, i64, i64, PartKey)> = Vec::new();
    for &k in &l.included {
        let p = &l.mods[k.0].parts[k.1];
        let Some(info) = l.segs.get(&p.seg) else { continue };
        if !info.packed || p.size == 0 {
            continue;
        }
        let Some(&a) = l.addr.get(&k) else { continue };
        let mem = if info.mem == 0xF { 1 } else { info.mem };
        parts.push((mem, a, a + p.size as i64 - 1, k));
    }
    parts.sort();
    let mut groups: Vec<(u8, i64, i64, Vec<PartKey>)> = Vec::new();
    for (mem, lo, hi, k) in parts {
        match groups.last_mut() {
            Some(g) if g.0 == mem && lo <= g.2 + 1 => {
                g.2 = g.2.max(hi);
                g.3.push(k);
            }
            _ => groups.push((mem, lo, hi, vec![k])),
        }
    }
    let mut count: HashMap<String, usize> = HashMap::new();
    let mut runs = Vec::new();
    let mut by_part = HashMap::new();
    for (mem, lo, hi, ks) in groups {
        let names: BTreeSet<String> = ks.iter().map(|k| l.mods[k.0].parts[k.1].seg.clone()).collect();
        let mut text = String::new();
        let mut cut = false;
        for n in &names {
            let next = if text.is_empty() { n.clone() } else { format!("{},{}", text, n) };
            if next.len() > 29 {
                cut = true;
                break;
            }
            text = next;
        }
        if cut {
            text.push_str("..");
        }
        let base = format!("<{}>", text);
        let c = count.entry(base.clone()).or_insert(0);
        *c += 1;
        let name = format!("{} {}", base, c);
        for k in &ks {
            by_part.insert(*k, name.clone());
        }
        runs.push((name, mem, lo, hi));
    }
    (runs, by_part)
}
