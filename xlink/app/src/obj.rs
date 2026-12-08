//! Object modules: what the linker keeps from each UBROF module.

use crate::ubrof::{latin1, Reader, Rec, V};
use std::collections::HashMap;

/// One step of a part's contents, replayed after placement.
#[derive(Clone, Debug)]
pub enum Op {
    /// Plain bytes.
    Bytes(Vec<u8>),
    PushAbs(i64),
    /// Part (segment number) + offset.
    PushRel(u32, i64),
    /// External index + offset.
    PushExt(u32, i64),
    PushSfb(u32, i64),
    PushSfe(u32, i64),
    PushPcr(i64),
    /// Binary operator by record tag.
    Bin(u8),
    /// Unary operator by record tag.
    Un(u8),
    /// Operator with a 32-bit argument (lsl, lsr, load_ind, get_byte).
    Arg(u8, u32),
    Check(i64, i64),
    Check2,
    Error(String),
    Copy,
    Swap,
    Drop,
    /// Write the top of the stack as n bytes.
    Pop(u8),
    Quest(u32, u32),
    QuestVar,
}

/// Contents written from one org onwards.
#[derive(Clone, Debug, Default)]
pub struct Chunk {
    pub off: u32,
    pub ops: Vec<Op>,
}

/// A reference that keeps something in the program.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Ref {
    Part(u32),
    Ext(u32),
}

#[derive(Clone, Debug)]
pub struct Part {
    pub no: u32,
    /// Position of its first contents in the object file (the order the list file uses).
    pub order: u32,
    pub seg: String,
    pub spa: u8,
    pub ty: u8,
    /// Absolute address (ASEG / t_seg_abs).
    pub abs: Option<u32>,
    pub size: u32,
    pub chunks: Vec<Chunk>,
    pub refs: Vec<Ref>,
}

impl Part {
    pub fn root(&self) -> bool {
        self.spa & 0x80 == 0
    }
    pub fn reorder(&self) -> bool {
        self.spa & 0x20 != 0
    }
    pub fn align(&self) -> u32 {
        (self.spa & 0x1F) as u32
    }
    pub fn common(&self) -> bool {
        self.ty & 0x40 != 0
    }
    pub fn mem(&self) -> u8 {
        self.ty & 0x1F
    }
}

/// Symbol kinds in t_symbol_def2.
pub const K_PUB_ABS: u8 = 1;
pub const K_PUB_REL: u8 = 2;
pub const K_LOC_ABS: u8 = 3;
pub const K_LOC_REL: u8 = 4;
pub const K_EXTERN: u8 = 5;
pub const K_WEAK_REL: u8 = 0x18;

#[derive(Clone, Debug)]
pub struct Sym {
    pub kind: u8,
    /// Part number (relative kinds) or external index (EXTERNAL).
    pub idx: u32,
    pub value: u32,
    pub name: String,
}

impl Sym {
    pub fn is_public(&self) -> bool {
        matches!(self.kind, K_PUB_ABS | K_PUB_REL | K_WEAK_REL)
    }
    pub fn is_local(&self) -> bool {
        matches!(self.kind, K_LOC_ABS | K_LOC_REL)
    }
    pub fn is_rel(&self) -> bool {
        matches!(self.kind, K_PUB_REL | K_LOC_REL | K_WEAK_REL)
    }
}

/// Instruction location recorded by the assembler, before final placement.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SourceLine {
    pub file: u32,
    pub line: u32,
    pub part: u32,
    pub offset: u32,
}

#[derive(Clone, Debug, Default)]
pub struct Module {
    pub name: String,
    pub file: usize,
    pub lib: bool,
    pub parts: Vec<Part>,
    pub part_ix: HashMap<u32, usize>,
    pub syms: Vec<Sym>,
    /// Source files and instruction locations from UBROF debug records.
    pub source_files: HashMap<u32, String>,
    pub source_lines: Vec<SourceLine>,
    /// External index → symbol name.
    pub ext: HashMap<u32, String>,
    pub runtime: Vec<(String, String)>,
    pub entry: Option<(u32, u32)>,
    /// REQUIRE outside any segment part: needed whenever the module is loaded.
    pub mod_refs: Vec<Ref>,
    /// Program module created by the linker for -D symbols.
    pub synthetic: bool,
}

impl Module {
    pub fn part(&self, no: u32) -> Option<&Part> {
        self.part_ix.get(&no).map(|&i| &self.parts[i])
    }
}

fn scoped(names: &[(String, u32)], i: u32, depth: u32) -> String {
    let Some((n, parent)) = names.get(i as usize) else { return format!("?{}", i) };
    if *parent != 0xFFFF_FFFF && depth < 16 {
        let p = scoped(names, *parent, depth + 1);
        if p == "<internal>" {
            return format!("{}::{}", p, n);
        }
        return format!("{}::{}", p, n);
    }
    n.clone()
}

fn num(v: &[V], i: usize) -> u64 {
    v.get(i).map(|x| x.n()).unwrap_or(0)
}

/// Read every module of one object or library file.
pub fn load_file(data: &[u8], file: usize) -> Result<Vec<Module>, String> {
    let mut r = Reader::new(data);
    let mut out = Vec::new();
    let mut cur: Option<Module> = None;
    let mut names: Vec<(String, u32)> = Vec::new();
    let mut raw_syms: Vec<(u8, u32, u32, u32)> = Vec::new();
    // current place: part index and offset
    let mut at: Option<(usize, u32)> = None;
    let mut pc: u32 = 0;
    let mut source_file: Option<u32> = None;

    fn emit(m: &mut Module, at: &mut Option<(usize, u32)>, pc: &mut u32, op: Op) {
        let Some((pi, _)) = *at else { return };
        let p = &mut m.parts[pi];
        let ch = p.chunks.last_mut().unwrap();
        let adv = match &op {
            Op::Bytes(b) => b.len() as u32,
            Op::Pop(n) => *n as u32,
            _ => 0,
        };
        if let (Op::Bytes(b), Some(Op::Bytes(prev))) = (&op, ch.ops.last_mut()) {
            prev.extend_from_slice(b);
        } else {
            ch.ops.push(op);
        }
        *pc += adv;
        if *pc > p.size {
            p.size = *pc;
        }
    }

    fn add_ref(m: &mut Module, at: &Option<(usize, u32)>, rf: Ref) {
        match at {
            Some((pi, _)) => {
                let p = &mut m.parts[*pi];
                if !p.refs.contains(&rf) {
                    p.refs.push(rf);
                }
            }
            None => {
                if !m.mod_refs.contains(&rf) {
                    m.mod_refs.push(rf);
                }
            }
        }
    }

    loop {
        let rec: Rec = match r.next()? {
            Some(x) => x,
            None => break,
        };
        let v = &rec.v;
        match rec.tag {
            0x00 | 0x01 => {
                names.clear();
                raw_syms.clear();
                at = None;
                pc = 0;
                source_file = None;
                cur = Some(Module {
                    name: v.last().map(|x| x.s()).unwrap_or_default(),
                    file,
                    lib: rec.tag == 0,
                    ..Default::default()
                });
            }
            0x3F | 0xC8 | 0x3D | 0x3E => {
                if let Some(mut m) = cur.take() {
                    if rec.tag == 0xC8 {
                        m.entry = Some((num(v, 0) as u32, num(v, 1) as u32));
                    }
                    // symbols get their names now (scoped names come before them)
                    for (kind, idx, value, nm) in raw_syms.drain(..) {
                        let name = scoped(&names, nm, 0);
                        if kind == K_EXTERN {
                            m.ext.insert(idx, name.clone());
                        }
                        m.syms.push(Sym { kind, idx, value, name });
                    }
                    out.push(m);
                }
            }
            _ => {}
        }
        let Some(m) = cur.as_mut() else { continue };
        match rec.tag {
            0xB9 => {
                // t_file_ref: file number, path and timestamp.
                if let Some(path) = v.get(1) {
                    m.source_files.insert(num(v, 0) as u32, path.s());
                }
            }
            0xBA => source_file = Some(num(v, 0) as u32),
            0x47 => {
                // t_src_stat precedes the bytes of this instruction. `pc`
                // is the current part-relative position, not a final address.
                if let (Some(file), Some((pi, _))) = (source_file, at) {
                    m.source_lines.push(SourceLine {
                        file,
                        line: num(v, 0) as u32,
                        part: m.parts[pi].no,
                        offset: pc,
                    });
                }
            }
            0xC9 => {
                // t_key_value: len, key, value
                let k = v.get(1).map(|x| x.s()).unwrap_or_default();
                let val = v.get(2).map(|x| x.s()).unwrap_or_default();
                m.runtime.push((k, val));
            }
            0xCD => {
                // t_scoped_name: len, sub-record
                if let Some(V::Sub(k, f)) = v.get(1) {
                    match k {
                        1 | 8 => names.push((f.first().map(|x| x.s()).unwrap_or_default(), num(f, 1) as u32)),
                        _ => names.push((format!("?scope{}", k), 0xFFFF_FFFF)),
                    }
                }
            }
            0x4B => {
                // t_seg: spa, segno, type, name
                let no = num(v, 1) as u32;
                let p = Part {
                    order: u32::MAX,
                    no,
                    seg: v.get(3).map(|x| x.s()).unwrap_or_default(),
                    spa: num(v, 0) as u8,
                    ty: num(v, 2) as u8,
                    abs: None,
                    size: 0,
                    chunks: Vec::new(),
                    refs: Vec::new(),
                };
                m.part_ix.insert(no, m.parts.len());
                m.parts.push(p);
            }
            0xC5 => {
                // t_seg_abs: segno, type, address, name
                let no = num(v, 0) as u32;
                let t = num(v, 1) as u8;
                let p = Part {
                    order: u32::MAX,
                    no,
                    seg: v.get(3).map(|x| x.s()).unwrap_or_default(),
                    // absolute parts are always root (copies of a weak SFR are dropped later)
                    spa: 0,
                    ty: 0x20 | (t & 0x1F),
                    abs: Some(num(v, 2) as u32),
                    size: 0,
                    chunks: Vec::new(),
                    refs: Vec::new(),
                };
                m.part_ix.insert(no, m.parts.len());
                m.parts.push(p);
            }
            0xCE => {
                // t_symbol_def2: len, kind, idx, value, name, type, ...
                raw_syms.push((num(v, 1) as u8, num(v, 2) as u32, num(v, 3) as u32, num(v, 4) as u32));
            }
            0xC7 => {
                let no = num(v, 0) as u32;
                let off = num(v, 1) as u32;
                if let Some(&pi) = m.part_ix.get(&no) {
                    at = Some((pi, off));
                    if m.parts[pi].order == u32::MAX {
                        m.parts[pi].order = rec.pos as u32;
                    }
                    pc = off;
                    m.parts[pi].chunks.push(Chunk { off, ops: Vec::new() });
                    if off > m.parts[pi].size {
                        m.parts[pi].size = off;
                    }
                } else {
                    return Err(format!("module {}: org to unknown segment part {}", m.name, no));
                }
            }
            0x36 => emit(m, &mut at, &mut pc, Op::Bytes(vec![num(v, 0) as u8])),
            0x37 => {
                let x = num(v, 0) as u16;
                emit(m, &mut at, &mut pc, Op::Bytes(x.to_be_bytes().to_vec()))
            }
            0xA3 => {
                let x = num(v, 0) as u32;
                emit(m, &mut at, &mut pc, Op::Bytes(x.to_be_bytes()[1..].to_vec()))
            }
            0x38 => {
                let x = num(v, 0) as u32;
                emit(m, &mut at, &mut pc, Op::Bytes(x.to_be_bytes().to_vec()))
            }
            0x39 => {
                if let Some(V::S(b)) = v.first() {
                    emit(m, &mut at, &mut pc, Op::Bytes(b.clone()))
                }
            }
            0x61 => emit(m, &mut at, &mut pc, Op::PushAbs(num(v, 0) as u32 as i32 as i64)),
            0x5E | 0x5D | 0x5F | 0x60 => {
                let n = num(v, 0) as u32;
                let off = num(v, 1) as u32 as i32 as i64;
                let (op, rf) = match rec.tag {
                    0x5E => (Op::PushRel(n, off), Ref::Part(n)),
                    0x5D => (Op::PushExt(n, off), Ref::Ext(n)),
                    0x5F => (Op::PushSfb(n, off), Ref::Part(n)),
                    _ => (Op::PushSfe(n, off), Ref::Part(n)),
                };
                // SFB/SFE name a segment, they don't keep the part
                if matches!(rec.tag, 0x5E | 0x5D) {
                    add_ref(m, &at, rf);
                }
                emit(m, &mut at, &mut pc, op);
            }
            0x62 => emit(m, &mut at, &mut pc, Op::PushPcr(num(v, 0) as u32 as i32 as i64)),
            0x63..=0x6A | 0x82..=0x8B | 0x8E..=0x90 | 0xAA | 0xAB => emit(m, &mut at, &mut pc, Op::Bin(rec.tag)),
            0x6B | 0x6C | 0x8C | 0x8D | 0x9A | 0x9B => emit(m, &mut at, &mut pc, Op::Un(rec.tag)),
            0x6D | 0x6E | 0x71 | 0x99 => emit(m, &mut at, &mut pc, Op::Arg(rec.tag, num(v, 0) as u32)),
            0x6F => emit(m, &mut at, &mut pc, Op::Swap),
            0x70 => emit(m, &mut at, &mut pc, Op::Copy),
            0x73 => emit(
                m,
                &mut at,
                &mut pc,
                Op::Check(num(v, 0) as u32 as i32 as i64, num(v, 1) as u32 as i32 as i64),
            ),
            0x9E => emit(m, &mut at, &mut pc, Op::Check2),
            0x9D => emit(m, &mut at, &mut pc, Op::Error(v.first().map(|x| latin1(x.bytes())).unwrap_or_default())),
            0x9C => emit(m, &mut at, &mut pc, Op::Drop),
            0x5A => emit(m, &mut at, &mut pc, Op::Pop(1)),
            0x5B => emit(m, &mut at, &mut pc, Op::Pop(2)),
            0xA4 => emit(m, &mut at, &mut pc, Op::Pop(3)),
            0x5C => emit(m, &mut at, &mut pc, Op::Pop(4)),
            0x91 => emit(m, &mut at, &mut pc, Op::Quest(num(v, 0) as u32, num(v, 1) as u32)),
            0x92 => emit(m, &mut at, &mut pc, Op::QuestVar),
            _ => {}
        }
    }
    Ok(out)
}

#[cfg(test)]
mod debug_line_tests {
    use super::*;

    #[test]
    fn ubrof_debug_lines_keep_file_and_part_offsets() {
        // Generated with a8051 -r: NOP on assembler line 4, MOV A,#1 on 5.
        let data = include_bytes!("../tests/fixtures/ubrof_debug_lines.r51");
        let modules = load_file(data, 0).expect("valid assembler object");
        assert_eq!(modules.len(), 1);
        let module = &modules[0];
        assert!(module.source_files[&0].ends_with("ubrof-debug-test.s51"));
        assert_eq!(module.source_lines, vec![
            SourceLine { file: 0, line: 4, part: 0, offset: 0 },
            SourceLine { file: 0, line: 5, part: 0, offset: 1 },
        ]);
    }
}
