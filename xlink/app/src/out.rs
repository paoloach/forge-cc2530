//! Output files: Intel HEX, raw binary, and the UBROF debug file.

use crate::link::Linker;
use std::collections::BTreeMap;

/// Code bytes at physical addresses (after -M translation).
pub fn code_image(l: &Linker) -> BTreeMap<i64, u8> {
    let mut out = BTreeMap::new();
    if let Some(img) = l.image.get(&1) {
        for (&a, &b) in img {
            out.insert(l.phys(a), b);
        }
    }
    out
}

fn hex_rec(out: &mut String, addr: u16, typ: u8, data: &[u8]) {
    let mut sum: u32 = data.len() as u32 + (addr >> 8) as u32 + (addr & 0xFF) as u32 + typ as u32;
    out.push_str(&format!(":{:02X}{:04X}{:02X}", data.len(), addr, typ));
    for &b in data {
        out.push_str(&format!("{:02X}", b));
        sum += b as u32;
    }
    out.push_str(&format!("{:02X}\r\n", (0x100 - (sum & 0xFF)) & 0xFF));
}

/// Intel HEX with extended linear addresses: contiguous runs in 16-byte records, a new upper
/// address record whenever the upper 16 bits change, the entry address, then the end record.
pub fn intel_hex(l: &Linker) -> String {
    intel_hex_of(&code_image(l), l.entry.map(|e| l.phys(e)))
}

/// Intel HEX of one address space only (`-Ointel-extended,(XDATA)=file`). Code is translated
/// like the plain format; other spaces keep their logical addresses and get no entry record.
pub fn intel_hex_space(l: &Linker, mem: u8) -> String {
    let sp = crate::link::space_of(mem);
    if sp == 1 {
        return intel_hex(l);
    }
    let mut img = l.image.get(&sp).cloned().unwrap_or_default();
    // CONST segments (constants in xdata, `XDATA_ROM_C`) live in the XDATA address space.
    if sp == 3 {
        if let Some(c) = l.image.get(&7) {
            img.extend(c.iter().map(|(&a, &b)| (a, b)));
        }
    }
    intel_hex_of(&img, None)
}

fn intel_hex_of(img: &BTreeMap<i64, u8>, entry: Option<i64>) -> String {
    let mut s = String::new();
    let mut upper: Option<i64> = None;
    let mut run: Vec<u8> = Vec::new();
    let mut run_start = 0i64;
    let flush = |s: &mut String, upper: &mut Option<i64>, start: i64, data: &[u8]| {
        let mut a = start;
        let mut i = 0;
        while i < data.len() {
            let up = a >> 16;
            if *upper != Some(up) {
                hex_rec(s, 0, 4, &[(up >> 8) as u8, up as u8]);
                *upper = Some(up);
            }
            let room = (0x10000 - (a & 0xFFFF)) as usize;
            let n = 16.min(data.len() - i).min(room);
            hex_rec(s, (a & 0xFFFF) as u16, 0, &data[i..i + n]);
            a += n as i64;
            i += n;
        }
    };
    for (&a, &b) in img {
        if !run.is_empty() && a == run_start + run.len() as i64 {
            run.push(b);
        } else {
            if !run.is_empty() {
                flush(&mut s, &mut upper, run_start, &run);
            }
            run.clear();
            run.push(b);
            run_start = a;
        }
    }
    if !run.is_empty() {
        flush(&mut s, &mut upper, run_start, &run);
    }
    if let Some(e) = entry {
        let e = e as u32;
        hex_rec(&mut s, 0, 5, &e.to_be_bytes());
    }
    hex_rec(&mut s, 0, 1, &[]);
    s
}

/// Raw binary from the lowest to the highest code address, gaps filled with 0xFF.
pub fn raw_binary(l: &Linker) -> Vec<u8> {
    let img = code_image(l);
    let (Some((&lo, _)), Some((&hi, _))) = (img.iter().next(), img.iter().next_back()) else { return Vec::new() };
    let mut v = vec![0xFFu8; (hi - lo + 1) as usize];
    for (&a, &b) in &img {
        v[(a - lo) as usize] = b;
    }
    v
}
