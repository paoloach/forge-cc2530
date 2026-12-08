//! The assembler: reads source lines, keeps segments and symbols, and writes UBROF.

use crate::cfi::{self, Cfi};
use crate::expr::{self, Ast, Node, Parser, Tok, Val};
use crate::ubrof::*;
use std::collections::HashMap;

pub use crate::pre::SrcLine;

#[derive(Clone, Debug)]
pub struct Diag {
    pub file: String,
    pub raw: String,
    pub pass: u8,
    pub line: usize,
    pub col: usize,
    pub error: bool,
    pub num: u32,
    pub msg: String,
}

#[derive(Clone, Debug)]
pub struct Seg {
    pub name: String,
    pub kind: u8, // 1 rel, 2 abs, 3 common
    pub stype: u8,
    pub flags: u8,
    pub addr: i64,
    pub size: i64,
}

#[derive(Clone, Debug, Default)]
pub struct FuncInfo {
    pub fdef: u32,
    pub args: Vec<(u32, u32, u16)>,
    pub locs: Vec<(u32, u32, u16)>,
}

#[derive(Clone, Debug, Default)]
pub struct Sym {
    pub name: String,
    pub def: Option<Val>, // label value or EQU value
    pub is_label: bool,
    pub is_extern: bool,
    pub public: bool,
    pub weak: bool,
    pub decl: Option<usize>, // declaration order for EXTERN/PUBLIC/PUBWEAK
    pub ext_idx: u32,
    pub func: Option<FuncInfo>,
    pub func_order: usize,
    pub symbol_name: Option<(String, Option<String>)>,
}

enum Item {
    Raw(Vec<u8>),
    Names(usize),
    Common(usize),
    Block(usize),
    SrcCall(usize),
}

#[derive(Clone)]
struct Funcall {
    caller: String,
    callee: String,
    locs: Vec<(u32, u32, u16)>,
    args: Vec<(u32, u32, u16)>,
}

pub struct Options {
    /// -r: debug records (file references, macros, source lines, local symbols)
    pub debug: bool,
    /// file paths and modification times (local: sec, min, hour, day, month, year-1900)
    pub files: Vec<(String, [u8; 6])>,
    /// object-like #define macros, sorted
    pub macros: Vec<(String, String)>,
}

pub struct Asm {
    lines: Vec<SrcLine>,
    opt: Options,
    pub diags: Vec<Diag>,
    pub is_lib: bool,
    end_expr: Option<String>,
    end_val: Option<Val>,
    first_seen: HashMap<String, usize>,
    last_file: Option<usize>,
    cur_idx: usize,
    pass: u8,
    pub module: String,
    rtmodel: Vec<(String, String)>,
    pub segs: Vec<Seg>,
    cur: Option<usize>,
    pc: Vec<i64>,
    syms: HashMap<String, Sym>,
    sym_order: Vec<String>,
    decl_count: usize,
    ext_count: u32,
    func_decl_count: usize,
    symbol_dirs: Vec<String>,
    last_func_target: Option<FtTarget>,
    funcalls: Vec<Funcall>,
    items: Vec<Item>,
    mode_decl: u8,
    mode_emitted: u8,
    cfi: Cfi,
    pub bytes: usize,
    line_no: usize,
    ended: bool,
    err_token: Option<String>,
    conds: Vec<(bool, bool)>,
    used: std::collections::HashSet<String>,
}

#[derive(Clone)]
enum FtTarget {
    Func(String),
    Call(usize),
}

pub const GET_BYTE: [&str; 4] = ["byte0", "byte1", "byte2", "byte3"];

const SFRS: &[(&str, i64)] = &[
    ("P0", 0x80), ("SP", 0x81), ("DPL", 0x82), ("DPH", 0x83), ("PCON", 0x87), ("TCON", 0x88),
    ("TMOD", 0x89), ("TL0", 0x8A), ("TL1", 0x8B), ("TH0", 0x8C), ("TH1", 0x8D), ("P1", 0x90),
    ("SCON", 0x98), ("SBUF", 0x99), ("P2", 0xA0), ("IE", 0xA8), ("P3", 0xB0), ("IP", 0xB8),
    ("PSW", 0xD0), ("ACC", 0xE0), ("B", 0xF0),
];
const BITS: &[(&str, i64)] = &[
    ("CY", 0xD7), ("AC", 0xD6), ("F0", 0xD5), ("RS1", 0xD4), ("RS0", 0xD3), ("OV", 0xD2), ("P", 0xD0),
    ("EA", 0xAF), ("ES", 0xAC), ("ET1", 0xAB), ("EX1", 0xAA), ("ET0", 0xA9), ("EX0", 0xA8),
    ("TF1", 0x8F), ("TR1", 0x8E), ("TF0", 0x8D), ("TR0", 0x8C), ("IE1", 0x8B), ("IT1", 0x8A),
    ("IE0", 0x89), ("IT0", 0x88), ("SM0", 0x9F), ("SM1", 0x9E), ("SM2", 0x9D), ("REN", 0x9C),
    ("TB8", 0x9B), ("RB8", 0x9A), ("TI", 0x99), ("RI", 0x98),
];

#[derive(Clone, Debug)]
enum Op {
    A,
    AB,
    C,
    Dptr,
    AtDptr,
    AtADptr,
    AtAPc,
    AtR(u8),
    R(u8),
    Imm(Val),
    NotBit(Val),
    Dir(Val), // direct address, bit address or code address depending on the instruction
}

#[derive(Clone, Copy, PartialEq)]
enum Store {
    U8,
    Imm8,
    U16,
    Rel8,
    Bit,
    Abs11,
}

fn upper(s: &str) -> String {
    s.to_ascii_uppercase()
}

/// Remove ';' and '//' comments outside of quotes.
fn strip_line_comment(s: &str) -> String {
    let c: Vec<char> = s.chars().collect();
    let mut i = 0;
    let mut q: Option<char> = None;
    while i < c.len() {
        let ch = c[i];
        if let Some(qq) = q {
            if ch == qq {
                q = None;
            }
        } else if ch == '"' || ch == '\'' || ch == '`' {
            q = Some(ch);
        } else if ch == ';' || (ch == '/' && i + 1 < c.len() && c[i + 1] == '/') {
            return c[..i].iter().collect();
        }
        i += 1;
    }
    s.to_string()
}

fn split_operands(s: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut depth = 0;
    let mut q: Option<char> = None;
    for ch in s.chars() {
        if let Some(qq) = q {
            cur.push(ch);
            if ch == qq {
                q = None;
            }
            continue;
        }
        match ch {
            '"' | '\'' | '`' => {
                q = Some(ch);
                cur.push(ch)
            }
            '(' => {
                depth += 1;
                cur.push(ch)
            }
            ')' => {
                depth -= 1;
                cur.push(ch)
            }
            ',' if depth == 0 => {
                out.push(cur.trim().to_string());
                cur.clear()
            }
            _ => cur.push(ch),
        }
    }
    if !cur.trim().is_empty() || !out.is_empty() {
        out.push(cur.trim().to_string());
    }
    out
}

impl Asm {
    pub fn new(lines: Vec<SrcLine>, opt: Options) -> Asm {
        Asm {
            lines,
            opt,
            diags: vec![],
            is_lib: false,
            end_expr: None,
            end_val: None,
            first_seen: HashMap::new(),
            last_file: None,
            cur_idx: 0,
            pass: 1,
            module: String::new(),
            rtmodel: vec![],
            segs: vec![],
            cur: None,
            pc: vec![],
            syms: HashMap::new(),
            sym_order: vec![],
            decl_count: 0,
            ext_count: 0,
            func_decl_count: 0,
            symbol_dirs: vec![],
            last_func_target: None,
            funcalls: vec![],
            items: vec![],
            mode_decl: 1,
            mode_emitted: 0,
            cfi: Cfi::default(),
            bytes: 0,
            line_no: 0,
            ended: false,
            err_token: None,
            conds: vec![],
            used: Default::default(),
        }
    }

    fn cur_line(&self) -> &SrcLine {
        &self.lines[self.cur_idx]
    }

    fn err(&mut self, msg: &str) {
        let line = self.line_no;
        // syntax problems are reported in the first pass, symbol problems in the second
        let (num, early, text) = if msg.starts_with("Undefined symbol") {
            (50, false, msg.replace(": '", ":'"))
        } else if msg == "Bad instruction" {
            (40, true, msg.to_string())
        } else if msg.starts_with("Branch displacement") || msg.starts_with("Number out of range") {
            (36, false, msg.to_string())
        } else if msg == "Illegal addressing mode" {
            (33, true, msg.to_string())
        } else {
            (0, true, msg.to_string())
        };
        if (early && self.pass == 1) || (!early && self.pass == 2) {
            let idx = self.cur_idx;
            if self.diags.iter().any(|d| d.line == line && d.raw == self.lines[idx].raw) {
                return;
            }
            let raw = self.lines[idx].raw.clone();
            let col = match &self.err_token {
                Some(t) => raw.find(t.as_str()).map(|p| p + t.len() - if num == 40 { 1 } else { 0 }).unwrap_or(raw.len()),
                None => raw.trim_end().len(),
            };
            let file = self.opt.files.get(self.lines[idx].file).map(|f| f.0.clone()).unwrap_or_default();
            self.diags.push(Diag { file, raw, pass: self.pass, line, col, error: true, num, msg: text });
        }
    }
    fn reset_pass(&mut self) {
        self.cur = None;
        for p in self.pc.iter_mut() {
            *p = 0;
        }
        self.segs.clear();
        self.pc.clear();
        self.rtmodel.clear();
        self.decl_count = 0;
        self.ext_count = 0;
        self.func_decl_count = 0;
        self.symbol_dirs.clear();
        self.funcalls.clear();
        self.items.clear();
        self.mode_decl = 1;
        self.mode_emitted = 0;
        self.cfi = Cfi::default();
        self.bytes = 0;
        self.ended = false;
        self.conds.clear();
        self.last_file = None;
        // keep label values from pass 1, but forget declarations
        for s in self.syms.values_mut() {
            s.decl = None;
            s.func = None;
            s.symbol_name = None;
            s.public = false;
            s.weak = false;
            s.is_extern = false;
        }
        self.sym_order.clear();
    }

    pub fn run(&mut self) {
        for pass in 1..=2 {
            self.pass = pass;
            self.reset_pass();
            for i in 0..self.lines.len() {
                if self.ended {
                    break;
                }
                self.cur_idx = i;
                self.line_no = self.lines[i].line;
                self.err_token = None;
                let l = self.lines[i].text.clone();
                if let Err(e) = self.line(&l) {
                    self.err(&e);
                }
            }
        }
    }

    fn seen(&mut self, name: &str) {
        if !self.first_seen.contains_key(name) {
            let k = self.first_seen.len();
            self.first_seen.insert(name.to_string(), k);
        }
    }

    fn sym(&mut self, name: &str) -> &mut Sym {
        self.seen(name);
        if !self.syms.contains_key(name) {
            self.syms.insert(name.to_string(), Sym { name: name.to_string(), ..Default::default() });
        }
        self.syms.get_mut(name).unwrap()
    }

    fn declare(&mut self, name: &str) {
        let d = self.decl_count;
        let s = self.sym(name);
        if s.decl.is_none() {
            s.decl = Some(d);
            self.decl_count += 1;
            self.sym_order.push(name.to_string());
        }
    }

    // ---------------------------------------------------------------- output stream
    fn raw(&mut self) -> &mut Vec<u8> {
        if !matches!(self.items.last(), Some(Item::Raw(_))) {
            self.items.push(Item::Raw(Vec::new()));
        }
        match self.items.last_mut() {
            Some(Item::Raw(v)) => v,
            _ => unreachable!(),
        }
    }
    fn out(&mut self, b: &Buf) {
        if self.pass == 2 {
            self.raw().extend_from_slice(&b.b);
        }
    }
    fn mode(&mut self) {
        if self.mode_emitted != self.mode_decl {
            self.mode_emitted = self.mode_decl;
            let mut b = Buf::default();
            b.u8(T_MODE);
            b.u8(self.mode_decl);
            self.out(&b);
        }
    }
    fn here(&self) -> (u32, i64) {
        match self.cur {
            Some(s) => (s as u32, self.pc[s]),
            None => (0, 0),
        }
    }
    fn advance(&mut self, n: i64) {
        if let Some(s) = self.cur {
            self.pc[s] += n;
            if self.pc[s] > self.segs[s].size {
                self.segs[s].size = self.pc[s];
            }
        }
        self.bytes += n.max(0) as usize;
    }

    fn emit_abs(&mut self, bytes: &[u8]) {
        if self.pass == 2 {
            self.mode();
            let mut b = Buf::default();
            for x in bytes {
                b.u8(T_ABS_8);
                b.u8(*x);
            }
            self.out(&b);
        }
        self.advance(bytes.len() as i64);
    }

    fn error_text(&self, msg: &str) -> Vec<u8> {
        let mut s = Vec::new();
        s.extend_from_slice(b"\n ");
        s.extend_from_slice(msg.as_bytes());
        s.extend_from_slice(b"\n File: ");
        let l = self.cur_line();
        let path = self.opt.files.get(l.file).map(|f| f.0.clone()).unwrap_or_default();
        s.extend_from_slice(&latin1(&path));
        s.extend_from_slice(format!(", Line: {} \n Source: ", l.line).as_bytes());
        s.extend_from_slice(&latin1(&expand_tabs(&l.raw)));
        s.push(b'\n');
        s
    }

    /// Emit one relocatable (or absolute) field.
    fn emit_field(&mut self, v: &Val, st: Store) {
        let size = match st {
            Store::U16 => 2,
            _ => 1,
        };
        if self.pass == 1 {
            self.advance(size);
            return;
        }
        // absolute values are checked and written now
        if let Val::Abs(x) = v {
            let x = *x;
            let (lo, hi) = match st {
                Store::U8 | Store::Bit => (0, 255),
                Store::Imm8 => (-128, 255),
                Store::U16 => (-32768, 65535),
                Store::Rel8 => (-128, 127),
                Store::Abs11 => (0, 0xFFFF),
            };
            let _ = (lo, hi);
            if st == Store::Rel8 && (x < lo || x > hi) {
                self.err("Branch displacement > 8 bits");
            }
            if size == 2 {
                self.mode();
                let mut b = Buf::default();
                b.u8(T_ABS_16);
                b.u8((x >> 8) as u8);
                b.u8(x as u8);
                self.out(&b);
                self.advance(2);
            } else {
                self.emit_abs(&[x as u8]);
            }
            return;
        }
        self.mode();
        let mut b = Buf::default();
        match st {
            Store::Bit => {
                // X.N style bit address already built as tree X*8+N
                push_val(&mut b, v);
                b.u8(T_COPY);
                b.u8(T_COPY);
                b.u8(T_PUSH_ABS);
                b.u32(0x1FF);
                b.u8(0x83);
                b.u8(0x91);
                b.u32(0);
                b.u32(0xFFFF_FFFF);
                b.u8(0x68);
                b.u8(0x6F);
                b.u8(T_COPY);
                b.u8(T_COPY);
                b.u8(T_LSR);
                b.u32(3);
                b.u8(0x6F);
                b.u8(T_PUSH_ABS);
                b.u32(7);
                b.u8(0x68);
                b.u8(0x69);
                b.u8(0x6F);
                b.u8(T_PUSH_ABS);
                b.u32(0x1FF);
                b.u8(0x83);
                b.u8(0x91);
                b.u32(0xFFFF_FFFF);
                b.u32(0);
                b.u8(0x68);
                b.u8(0x69);
                b.u8(T_POP_8);
            }
            _ => {
                push_val(&mut b, v);
                let (msg, lo, hi): (&str, u32, u32) = match st {
                    Store::U8 => ("Number out of range", 0, 0xFF),
                    Store::Imm8 => ("Number out of range", 0xFFFF_FF80, 0xFF),
                    Store::U16 | Store::Abs11 => ("Number out of range", 0xFFFF_8000, 0xFFFF),
                    Store::Rel8 => {
                        b.u8(T_PUSH_PCR);
                        b.u32(0);
                        b.u8(0x64);
                        b.u8(T_PUSH_ABS);
                        b.u32(1);
                        b.u8(0x64);
                        ("Branch displacement > 8 bits", 0xFFFF_FF80, 0x7F)
                    }
                    Store::Bit => unreachable!(),
                };
                b.u8(T_STACK_ERROR);
                b.str8(&self.error_text(msg));
                b.u8(T_CHECK);
                b.u32(lo);
                b.u32(hi);
                b.u8(T_STACK_ERROR);
                b.u8(0);
                if size == 2 {
                    b.u8(T_COPY);
                    b.u8(T_LSR);
                    b.u32(8);
                    b.u8(T_POP_8);
                    b.u8(T_POP_8);
                } else {
                    b.u8(T_POP_8);
                }
            }
        }
        self.out(&b);
        self.advance(size);
    }

    // ---------------------------------------------------------------- expressions
    fn eval_ast(&mut self, a: &Ast) -> Result<Val, String> {
        Ok(match a {
            Ast::Num(n) => Val::Abs(*n),
            Ast::Loc => {
                let (s, o) = self.here();
                if self.cur.is_some() && self.segs[s as usize].kind == 2 {
                    Val::Abs(self.segs[s as usize].addr + o)
                } else {
                    Val::Rel(s, o)
                }
            }
            Ast::Sym(n) => self.sym_value(n)?,
            Ast::Un(op, x) => {
                let v = self.eval_ast(x)?;
                expr::fold_un(op, v)
            }
            Ast::Bin(op, x, y) => {
                let a1 = self.eval_ast(x)?;
                let b1 = self.eval_ast(y)?;
                expr::fold_bin(op, a1, b1)
            }
            Ast::Func(f, x) => match f.as_str() {
                "SFB" | "SFE" => {
                    let name = match &**x {
                        Ast::Sym(s) => s.clone(),
                        _ => return Err("segment name expected".into()),
                    };
                    let sno = self.segs.iter().position(|s| s.name == name).unwrap_or(0) as u32;
                    let n = if f == "SFB" { Node::Sfb(sno) } else { Node::Sfe(sno) };
                    Val::Tree(Box::new(Node::Bin("+", Box::new(Node::Leaf(Val::Abs(0))), Box::new(n))))
                }
                "LOW" | "BYTE1" | "HIGH" | "BYTE2" | "BYTE3" | "BYTE4" => {
                    let n = match f.as_str() {
                        "LOW" | "BYTE1" => 0,
                        "HIGH" | "BYTE2" => 1,
                        "BYTE3" => 2,
                        _ => 3,
                    };
                    let v = self.eval_ast(x)?;
                    match v {
                        Val::Abs(a) => Val::Abs((a >> (8 * n)) & 0xFF),
                        v => Val::Tree(Box::new(Node::Un(GET_BYTE[n as usize], Box::new(v.node())))),
                    }
                }
                "LWRD" => {
                    let v = self.eval_ast(x)?;
                    expr::fold_bin("&", v, Val::Abs(0xFFFF))
                }
                "HWRD" => {
                    let v = self.eval_ast(x)?;
                    let s = expr::fold_bin(">>", v, Val::Abs(16));
                    expr::fold_bin("&", s, Val::Abs(0xFFFF))
                }
                _ => self.eval_ast(x)?,
            },
        })
    }

    fn sym_value(&mut self, n: &str) -> Result<Val, String> {
        self.seen(n);
        if self.pass == 1 {
            self.used.insert(n.to_string());
        }
        if let Some(s) = self.syms.get(n) {
            if s.is_extern {
                return Ok(Val::Ext(s.ext_idx, 0));
            }
            if let Some(v) = &s.def {
                return Ok(v.clone());
            }
        }
        let up = upper(n);
        if let Some(&(_, v)) = SFRS.iter().find(|x| x.0 == up) {
            return Ok(Val::Abs(v));
        }
        if let Some(&(_, v)) = BITS.iter().find(|x| x.0 == up) {
            return Ok(Val::Abs(v));
        }
        if self.pass == 1 {
            return Ok(Val::Abs(0));
        }
        self.err_token = Some(n.to_string());
        Err(format!("Undefined symbol:'{}'", n))
    }

    fn eval(&mut self, s: &str) -> Result<Val, String> {
        let t = expr::tokenize(s)?;
        let mut p = Parser::new(&t);
        let a = p.expr()?;
        if !p.at_end() {
            return Err("Invalid syntax".into());
        }
        self.eval_ast(&a)
    }

    fn eval_abs(&mut self, s: &str) -> Result<i64, String> {
        match self.eval(s)? {
            Val::Abs(v) => Ok(v),
            _ => Err("Expression must be absolute".into()),
        }
    }

    // ---------------------------------------------------------------- segments
    fn open_seg(&mut self, name: String, kind: u8, stype: u8, flags: u8, addr: i64) {
        self.segs.push(Seg { name, kind, stype, flags, addr, size: 0 });
        self.pc.push(0);
        let id = self.segs.len() - 1;
        self.cur = Some(id);
        self.mode_decl = 1;
        self.mode_emitted = 0;
        let mut b = Buf::default();
        b.u8(T_ORG_REL1);
        b.leb(id as u64);
        b.u32(0);
        self.out(&b);
    }

    fn parse_seg_spec(&mut self, s: &str) -> Result<(String, u8, u8), String> {
        // NAME:TYPE:FLAGS...(align)
        let parts: Vec<&str> = s.split(':').collect();
        let name = parts[0].trim().trim_matches('`').to_string();
        let mut stype = 0u8;
        let mut flags = 0x80u8; // NOROOT unless ROOT is given (assembler default is ROOT?)
        let mut root_given = false;
        for p in &parts[1..] {
            let mut p = p.trim().to_string();
            let mut align = None;
            if let Some(i) = p.find('(') {
                let a = p[i + 1..p.rfind(')').unwrap_or(p.len())].to_string();
                align = Some(self.eval_abs(&a)? as u8);
                p = p[..i].to_string();
            }
            match upper(&p).as_str() {
                "ROOT" => {
                    flags &= !0x80;
                    root_given = true
                }
                "NOROOT" => {
                    flags |= 0x80;
                    root_given = true
                }
                "REORDER" => flags |= 0x20,
                "NOREORDER" => flags &= !0x20,
                "SORT" => flags |= 0x40,
                "NOSORT" => {}
                "" => {}
                t => {
                    let c = cfi::segtype_code(t);
                    if c != 0 || t == "UNTYPED" {
                        stype = c;
                    }
                }
            }
            if let Some(a) = align {
                flags = (flags & 0xE0) | (a & 0x1F);
            }
        }
        if !root_given {
            flags &= !0x80;
        }
        Ok((name, stype, flags))
    }

    // ---------------------------------------------------------------- lines
    fn line(&mut self, l: &str) -> Result<(), String> {
        let lt = l.trim_end();
        if lt.trim().is_empty() {
            return Ok(());
        }
        // conditional assembly
        {
            let t = lt.trim_start();
            let (w, rest) = match t.find(char::is_whitespace) {
                Some(p) => (t[..p].to_ascii_uppercase(), t[p..].trim()),
                None => (t.to_ascii_uppercase(), ""),
            };
            let active = self.conds.iter().all(|c| c.0);
            match w.as_str() {
                "IF" => {
                    let v = active && self.eval_abs(rest)? != 0;
                    self.conds.push((v, v || !active));
                    return Ok(());
                }
                "ELSEIF" | "ELIF" => {
                    let parent = self.conds.len() < 2 || self.conds[..self.conds.len() - 1].iter().all(|c| c.0);
                    if let Some(top) = self.conds.last().cloned() {
                        let v = parent && !top.1 && self.eval_abs(rest)? != 0;
                        let n = self.conds.len() - 1;
                        self.conds[n] = (v, top.1 || v);
                    }
                    return Ok(());
                }
                "ELSE" => {
                    let parent = self.conds.len() < 2 || self.conds[..self.conds.len() - 1].iter().all(|c| c.0);
                    if let Some(top) = self.conds.last().cloned() {
                        let n = self.conds.len() - 1;
                        self.conds[n] = (parent && !top.1, true);
                    }
                    return Ok(());
                }
                "ENDIF" => {
                    self.conds.pop();
                    return Ok(());
                }
                _ => {}
            }
            if !active {
                return Ok(());
            }
            if w == "#ERROR" {
                return Err(format!("#error {}", rest));
            }
        }
        let mut rest = lt;
        let mut label: Option<String> = None;
        let first = lt.chars().next().unwrap();
        if !first.is_whitespace() {
            if first == '#' {
                return Ok(()); // preprocessor lines are not supported beyond being ignored
            }
            // label
            let (name, r) = if first == '`' {
                let e = lt[1..].find('`').ok_or("Invalid syntax")? + 1;
                (lt[1..e].to_string(), &lt[e + 1..])
            } else {
                let e = lt.find(|c: char| !expr::is_ident_char(c)).unwrap_or(lt.len());
                (lt[..e].to_string(), &lt[e..])
            };
            let r = r.strip_prefix(':').unwrap_or(r);
            label = Some(name);
            rest = r;
        }
        let rest = rest.trim();
        let (op, args) = match rest.find(char::is_whitespace) {
            Some(i) => (&rest[..i], rest[i..].trim()),
            None => (rest, ""),
        };
        let opu = upper(op);
        // label-taking directives
        match opu.as_str() {
            "SYMBOL" => {
                let name = label.ok_or("Invalid syntax")?;
                let ops = split_operands(args);
                let s = ops[0].trim().trim_matches('"').to_string();
                let parent = ops.get(1).map(|p| p.trim().trim_matches('`').to_string());
                if self.pass == 2 {
                    self.sym(&name).symbol_name = Some((s, parent));
                    if !self.symbol_dirs.contains(&name) {
                        self.symbol_dirs.push(name);
                    }
                }
                return Ok(());
            }
            "EQU" | "=" | "SET" | "DEFINE" | "ASSIGN" | "VAR" => {
                let name = label.ok_or("Invalid syntax")?;
                let v = self.eval(args)?;
                let s = self.sym(&name);
                s.def = Some(v);
                s.is_label = false;
                return Ok(());
            }
            _ => {}
        }
        if let Some(name) = label {
            if !name.is_empty() {
                let (s, o) = self.here();
                let v = Val::Rel(s, o);
                let sy = self.sym(&name);
                sy.def = Some(v);
                sy.is_label = true;
            }
        }
        if op.is_empty() {
            return Ok(());
        }
        self.directive_or_insn(&opu, args)
    }

    fn frames(&mut self, args: &str, is_arg: bool) -> Result<(), String> {
        let ops = split_operands(args);
        let sname = ops[0].trim().to_string();
        let size = self.eval_abs(&ops[1])? as u32;
        let stat = ops.get(2).map(|s| upper(s.trim()) == "STATIC").unwrap_or(false);
        let sno = self.segs.iter().position(|s| s.name == sname).ok_or_else(|| format!("unknown segment {}", sname))? as u32;
        let flags: u16 = (is_arg as u16) | if stat { 2 } else { 0 };
        let e = (sno, size, flags);
        match self.last_func_target.clone() {
            Some(FtTarget::Func(f)) => {
                if let Some(fi) = self.sym(&f).func.as_mut() {
                    if is_arg {
                        fi.args.push(e)
                    } else {
                        fi.locs.push(e)
                    }
                }
            }
            Some(FtTarget::Call(i)) => {
                if is_arg {
                    self.funcalls[i].args.push(e)
                } else {
                    self.funcalls[i].locs.push(e)
                }
            }
            None => return Err("ARGFRAME/LOCFRAME without FUNCTION".into()),
        }
        Ok(())
    }

    fn directive_or_insn(&mut self, op: &str, args: &str) -> Result<(), String> {
        match op {
            "NAME" | "MODULE" | "PROGRAM" | "LIBRARY" => {
                self.module = args.split_whitespace().next().unwrap_or("").trim_matches('`').to_string();
                self.is_lib = op == "MODULE" || op == "LIBRARY";
            }
            "END" | "ENDMOD" => {
                self.ended = true;
                let a = args.trim();
                if !a.is_empty() {
                    self.end_expr = Some(a.to_string());
                    if self.pass == 2 {
                        self.end_val = Some(self.eval(a)?);
                    }
                }
            }
            "RTMODEL" => {
                let o = split_operands(args);
                let k = o[0].trim().trim_matches('"').to_string();
                let v = o.get(1).map(|x| x.trim().trim_matches('"').to_string()).unwrap_or_default();
                self.rtmodel.push((k, v));
            }
            "RSEG" | "COMMON" | "ASEGN" | "ASEG" => {
                let o = split_operands(args);
                if op == "ASEGN" {
                    let (name, stype, flags) = self.parse_seg_spec(&o[0])?;
                    let addr = self.eval_abs(&o[1])?;
                    self.open_seg(name, 2, stype, flags & 0x80, addr);
                } else if op == "ASEG" {
                    let addr = if o.is_empty() { 0 } else { self.eval_abs(&o[0])? };
                    self.open_seg(String::new(), 2, 0, 0, addr);
                } else {
                    let (name, stype, flags) = self.parse_seg_spec(&o[0])?;
                    self.open_seg(name, if op == "COMMON" { 3 } else { 1 }, stype, flags, 0);
                    if o.len() > 1 {
                        let v = self.eval_abs(&o[1])?;
                        self.org(v);
                    }
                }
            }
            "ORG" => {
                let v = self.eval(args)?;
                let off = match v {
                    Val::Abs(x) => x,
                    Val::Rel(_, o) => o,
                    _ => return Err("Expression must be absolute".into()),
                };
                self.org(off);
            }
            "EXTERN" | "IMPORT" | "EXTRN" | "EXTWEAK" => {
                for n in split_operands(args) {
                    let n = n.trim().trim_matches('`').to_string();
                    let idx = self.ext_count;
                    // externs that are never used are not written and get no index
                    let used = self.pass == 1 || self.used.contains(&n);
                    if used {
                        self.declare(&n);
                    }
                    let s = self.sym(&n);
                    if !s.is_extern {
                        s.is_extern = true;
                        s.ext_idx = idx;
                        if used {
                            self.ext_count += 1;
                        }
                    }
                }
            }
            "PUBLIC" | "EXPORT" | "PUBWEAK" => {
                for n in split_operands(args) {
                    let n = n.trim().trim_matches('`').to_string();
                    self.declare(&n);
                    let s = self.sym(&n);
                    s.public = true;
                    s.weak = op == "PUBWEAK";
                }
            }
            "FUNCTION" => {
                let o = split_operands(args);
                let n = o[0].trim().trim_matches('`').to_string();
                self.used.insert(n.clone());
                let fdef = self.eval_abs(o.get(1).map(|s| s.as_str()).unwrap_or("0"))? as u32;
                let order = self.func_decl_count;
                self.func_decl_count += 1;
                let s = self.sym(&n);
                s.func = Some(FuncInfo { fdef, ..Default::default() });
                s.func_order = order;
                self.last_func_target = Some(FtTarget::Func(n));
            }
            "ARGFRAME" => self.frames(args, true)?,
            "LOCFRAME" => self.frames(args, false)?,
            "FUNCALL" => {
                let o = split_operands(args);
                let c1 = o[0].trim().trim_matches('`').to_string();
                let c2 = o.get(1).map(|x| x.trim().trim_matches('`').to_string()).unwrap_or_default();
                self.used.insert(c1.clone());
                self.used.insert(c2.clone());
                self.funcalls.push(Funcall { caller: c1, callee: c2, locs: vec![], args: vec![] });
                let i = self.funcalls.len() - 1;
                self.last_func_target = Some(FtTarget::Call(i));
                if self.pass == 2 {
                    self.items.push(Item::SrcCall(i));
                }
            }
            "REQUIRE" => {
                for n in split_operands(args) {
                    let v = self.eval(&n)?;
                    let mut b = Buf::default();
                    push_val(&mut b, &v);
                    b.u8(T_DELETE_TOS);
                    self.out(&b);
                }
            }
            "CODE" | "DATA8" | "DATA" | "DATA16" | "DATA24" | "DATA32" => {
                self.mode_decl = match op {
                    "CODE" => 1,
                    "DATA16" => 0x0B,
                    "DATA24" => 0x0C,
                    "DATA32" => 0x0D,
                    _ => 0x0A,
                };
                self.mode_emitted = 0;
            }
            "DS" | "DS8" | "DS16" | "DS24" | "DS32" | "BLOCK" => {
                let n = self.eval_abs(args)?;
                let mul = match op {
                    "DS16" => 2,
                    "DS24" => 3,
                    "DS32" => 4,
                    _ => 1,
                };
                let (s, o) = self.here();
                let no = o + n * mul;
                self.org(no);
                let _ = s;
            }
            "DB" | "DC8" | "BYTE" => self.data(args, 1)?,
            "DW" | "DC16" | "WORD" => self.data(args, 2)?,
            "DC24" => self.data(args, 3)?,
            "DD" | "DC32" | "DWORD" => self.data(args, 4)?,
            "CFI" => {
                let (s, o) = self.here();
                if self.pass == 2 {
                    match self.cfi.directive(args, s, o)? {
                        cfi::Action::BlockStart(b) => {
                            let c = self.cfi.blocks[b].common;
                            if !self.cfi.commons[c].emitted {
                                let n = self.cfi.commons[c].names;
                                if !self.cfi.names[n].emitted {
                                    self.cfi.names[n].emitted = true;
                                    self.items.push(Item::Names(n));
                                }
                                self.cfi.commons[c].emitted = true;
                                self.items.push(Item::Common(c));
                            }
                            self.items.push(Item::Block(b));
                        }
                        cfi::Action::None => {}
                    }
                }
            }
            "ALIGN" | "EVEN" | "ALIGNRAM" => {
                let a = if op == "EVEN" { 1 } else { self.eval_abs(args)? };
                let (_, o) = self.here();
                let m = 1i64 << a;
                let no = (o + m - 1) / m * m;
                if no != o {
                    self.org(no);
                }
            }
            "LSTOUT" | "LSTCND" | "LSTCOD" | "LSTEXP" | "LSTMAC" | "LSTREP" | "LSTXRF" | "PAGE" | "PAGSIZ" | "COL"
            | "SFRTYPE" | "CASEON" | "CASEOFF" | "RADIX" | "LSTPAG" => {}
            _ => return self.insn(op, args),
        }
        Ok(())
    }

    fn org(&mut self, off: i64) {
        if let Some(s) = self.cur {
            self.pc[s] = off;
            if off > self.segs[s].size {
                self.segs[s].size = off;
            }
            let mut b = Buf::default();
            b.u8(T_ORG_REL1);
            b.leb(s as u64);
            b.u32(off as u32);
            self.out(&b);
        }
    }

    fn data(&mut self, args: &str, size: usize) -> Result<(), String> {
        for item in split_operands(args) {
            let t = expr::tokenize(&item)?;
            if t.len() == 1 {
                if let Tok::Str(s) = &t[0] {
                    let mut bytes = latin1(s);
                    if item.trim_start().starts_with('"') {
                        bytes.push(0);
                    }
                    for ch in bytes {
                        self.data_value(Val::Abs(ch as i64), size);
                    }
                    continue;
                }
            }
            let v = self.eval(&item)?;
            self.data_value(v, size);
        }
        Ok(())
    }

    fn data_value(&mut self, v: Val, size: usize) {
        if self.pass == 1 {
            self.advance(size as i64);
            return;
        }
        self.mode();
        let mut b = Buf::default();
        match v {
            Val::Abs(x) => match size {
                1 => {
                    b.u8(T_ABS_8);
                    b.u8(x as u8)
                }
                2 => {
                    b.u8(T_ABS_16);
                    b.bytes(&(x as u16).to_le_bytes())
                }
                3 => {
                    b.u8(0xA3);
                    b.bytes(&(x as u32).to_le_bytes()[..3])
                }
                _ => {
                    b.u8(T_ABS_32);
                    b.bytes(&(x as u32).to_le_bytes())
                }
            },
            v => {
                push_val(&mut b, &v);
                b.u8(match size {
                    1 => T_POP_8,
                    2 => T_POP_16,
                    3 => T_POP_24,
                    _ => T_POP_32,
                });
            }
        }
        self.out(&b);
        self.advance(size as i64);
    }

    // ---------------------------------------------------------------- instructions
    fn operand(&mut self, s: &str) -> Result<Op, String> {
        let s = s.trim();
        let u = upper(s);
        match u.as_str() {
            "A" => return Ok(Op::A),
            "AB" => return Ok(Op::AB),
            "C" => return Ok(Op::C),
            "DPTR" => return Ok(Op::Dptr),
            "@DPTR" => return Ok(Op::AtDptr),
            "@A+DPTR" => return Ok(Op::AtADptr),
            "@A+PC" => return Ok(Op::AtAPc),
            "@R0" => return Ok(Op::AtR(0)),
            "@R1" => return Ok(Op::AtR(1)),
            _ => {}
        }
        let u2: String = u.chars().filter(|c| !c.is_whitespace()).collect();
        match u2.as_str() {
            "@A+DPTR" => return Ok(Op::AtADptr),
            "@A+PC" => return Ok(Op::AtAPc),
            _ => {}
        }
        if u.len() == 2 && u.starts_with('R') && u.as_bytes()[1].is_ascii_digit() && u.as_bytes()[1] < b'8' {
            return Ok(Op::R(u.as_bytes()[1] - b'0'));
        }
        if let Some(r) = s.strip_prefix('#') {
            return Ok(Op::Imm(self.eval(r)?));
        }
        if let Some(r) = s.strip_prefix('/') {
            return Ok(Op::NotBit(self.bit_value(r)?));
        }
        Ok(Op::Dir(self.dir_value(s)?))
    }

    /// Direct operand that may be a bit address written as X.N
    fn dir_value(&mut self, s: &str) -> Result<Val, String> {
        if let Some(p) = find_bit_dot(s) {
            let base = self.eval(&s[..p])?;
            let bit = self.eval_abs(&s[p + 1..])?;
            return Ok(bit_of(base, bit));
        }
        if upper(s.trim()) == "A" {
            return Ok(Val::Abs(0xE0));
        }
        self.eval(s)
    }
    fn bit_value(&mut self, s: &str) -> Result<Val, String> {
        self.dir_value(s)
    }

    fn rel_target(&mut self, v: &Val, insn_len: i64) -> Val {
        // displacement from the end of the instruction
        let (s, o) = self.here();
        let end = o + insn_len;
        match v {
            Val::Rel(ts, to) if *ts == s => Val::Abs(to - end),
            Val::Abs(x) if self.cur.map(|c| self.segs[c].kind == 2).unwrap_or(false) => {
                Val::Abs(x - (self.segs[s as usize].addr + end))
            }
            _ => Val::Tree(Box::new(Node::Leaf(v.clone()))),
        }
    }

    fn insn(&mut self, op: &str, args: &str) -> Result<(), String> {
        let ops_s = split_operands(args);
        let mut ops = Vec::new();
        for o in &ops_s {
            ops.push(self.operand(o)?);
        }
        if self.pass == 2 && self.opt.debug {
            self.mode();
            let (file, line) = (self.cur_line().file, self.cur_line().line);
            let mut b = Buf::default();
            if self.last_file != Some(file) {
                self.last_file = Some(file);
                b.u8(0xBA);
                b.u16(file as u16);
            }
            let end = visual_len(&self.cur_line().raw) + 1;
            b.u8(0x47);
            b.u16(line as u16);
            b.u16(1);
            b.u16(line as u16);
            b.u16(end as u16);
            b.u8(0x0F);
            self.out(&b);
        }
        use Op::*;
        let bad = || Err::<(), String>("Illegal addressing mode".into());
        // helper closures can't borrow self mutably; use small macros
        macro_rules! b1 {
            ($x:expr) => {{
                self.emit_abs(&[$x]);
            }};
        }
        macro_rules! rel {
            ($v:expr, $len:expr) => {{
                let r = self.rel_target(&$v, $len);
                match r {
                    Val::Tree(_) => self.emit_field(&$v, Store::Rel8),
                    r => self.emit_field(&r, Store::Rel8),
                }
            }};
        }
        match (op, ops.as_slice()) {
            ("NOP", []) => b1!(0x00),
            ("RET", []) => b1!(0x22),
            ("RETI", []) => b1!(0x32),
            ("LJMP", [Dir(v)]) => {
                b1!(0x02);
                self.emit_field(v, Store::U16)
            }
            ("LCALL", [Dir(v)]) => {
                b1!(0x12);
                self.emit_field(v, Store::U16)
            }
            ("AJMP", [Dir(v)]) | ("ACALL", [Dir(v)]) => {
                let base = if op == "AJMP" { 0x01 } else { 0x11 };
                if let Val::Abs(x) = v {
                    self.emit_abs(&[base | (((x >> 8) & 7) << 5) as u8, *x as u8]);
                } else {
                    // not used by the compiler: encode the low 8 bits via the linker
                    b1!(base);
                    self.emit_field(v, Store::U8);
                }
            }
            ("SJMP", [Dir(v)]) => {
                b1!(0x80);
                rel!(v, 1);
            }
            ("JMP", [AtADptr]) => b1!(0x73),
            ("JC", [Dir(v)]) | ("JNC", [Dir(v)]) | ("JZ", [Dir(v)]) | ("JNZ", [Dir(v)]) => {
                b1!(match op {
                    "JC" => 0x40,
                    "JNC" => 0x50,
                    "JZ" => 0x60,
                    _ => 0x70,
                });
                rel!(v, 1);
            }
            ("JB", [Dir(b), Dir(v)]) | ("JNB", [Dir(b), Dir(v)]) | ("JBC", [Dir(b), Dir(v)]) => {
                b1!(match op {
                    "JBC" => 0x10,
                    "JB" => 0x20,
                    _ => 0x30,
                });
                self.emit_bit(b);
                rel!(v, 1);
            }
            ("DJNZ", [R(r), Dir(v)]) => {
                b1!(0xD8 + r);
                rel!(v, 1);
            }
            ("DJNZ", [Dir(d), Dir(v)]) => {
                b1!(0xD5);
                self.emit_field(d, Store::U8);
                rel!(v, 1);
            }
            ("CJNE", [A, Imm(i), Dir(v)]) => {
                b1!(0xB4);
                self.emit_field(i, Store::Imm8);
                rel!(v, 1);
            }
            ("CJNE", [A, Dir(d), Dir(v)]) => {
                b1!(0xB5);
                self.emit_field(d, Store::U8);
                rel!(v, 1);
            }
            ("CJNE", [AtR(r), Imm(i), Dir(v)]) => {
                b1!(0xB6 + r);
                self.emit_field(i, Store::Imm8);
                rel!(v, 1);
            }
            ("CJNE", [R(r), Imm(i), Dir(v)]) => {
                b1!(0xB8 + r);
                self.emit_field(i, Store::Imm8);
                rel!(v, 1);
            }
            ("RR", [A]) => b1!(0x03),
            ("RRC", [A]) => b1!(0x13),
            ("RL", [A]) => b1!(0x23),
            ("RLC", [A]) => b1!(0x33),
            ("SWAP", [A]) => b1!(0xC4),
            ("DA", [A]) => b1!(0xD4),
            ("CLR", [A]) => b1!(0xE4),
            ("CPL", [A]) => b1!(0xF4),
            ("CLR", [C]) => b1!(0xC3),
            ("SETB", [C]) => b1!(0xD3),
            ("CPL", [C]) => b1!(0xB3),
            ("CLR", [Dir(b)]) | ("SETB", [Dir(b)]) | ("CPL", [Dir(b)]) => {
                b1!(match op {
                    "CLR" => 0xC2,
                    "SETB" => 0xD2,
                    _ => 0xB2,
                });
                self.emit_bit(b);
            }
            ("MUL", [AB]) => b1!(0xA4),
            ("DIV", [AB]) => b1!(0x84),
            ("INC", [A]) => b1!(0x04),
            ("DEC", [A]) => b1!(0x14),
            ("INC", [Dptr]) => b1!(0xA3),
            ("INC", [R(r)]) => b1!(0x08 + r),
            ("DEC", [R(r)]) => b1!(0x18 + r),
            ("INC", [AtR(r)]) => b1!(0x06 + r),
            ("DEC", [AtR(r)]) => b1!(0x16 + r),
            ("INC", [Dir(d)]) | ("DEC", [Dir(d)]) => {
                b1!(if op == "INC" { 0x05 } else { 0x15 });
                self.emit_field(d, Store::U8);
            }
            ("PUSH", [Dir(d)]) | ("POP", [Dir(d)]) => {
                b1!(if op == "PUSH" { 0xC0 } else { 0xD0 });
                self.emit_field(d, Store::U8);
            }
            ("PUSH", [A]) | ("POP", [A]) => {
                self.emit_abs(&[if op == "PUSH" { 0xC0 } else { 0xD0 }, 0xE0]);
            }
            ("ADD", _) | ("ADDC", _) | ("SUBB", _) | ("ORL", _) | ("ANL", _) | ("XRL", _) => {
                let base: u8 = match op {
                    "ADD" => 0x20,
                    "ADDC" => 0x30,
                    "ORL" => 0x40,
                    "ANL" => 0x50,
                    "XRL" => 0x60,
                    _ => 0x90,
                };
                match ops.as_slice() {
                    [A, Imm(i)] => {
                        b1!(base + 4);
                        self.emit_field(i, Store::Imm8);
                    }
                    [A, Dir(d)] => {
                        b1!(base + 5);
                        self.emit_field(d, Store::U8);
                    }
                    [A, AtR(r)] => b1!(base + 6 + r),
                    [A, R(r)] => b1!(base + 8 + r),
                    [Dir(d), A] if base >= 0x40 && base <= 0x60 => {
                        b1!(base + 2);
                        self.emit_field(d, Store::U8);
                    }
                    [Dir(d), Imm(i)] if base >= 0x40 && base <= 0x60 => {
                        b1!(base + 3);
                        self.emit_field(d, Store::U8);
                        self.emit_field(i, Store::Imm8);
                    }
                    [C, Dir(b)] if base == 0x40 || base == 0x50 => {
                        b1!(if base == 0x40 { 0x72 } else { 0x82 });
                        self.emit_bit(b);
                    }
                    [C, NotBit(b)] if base == 0x40 || base == 0x50 => {
                        b1!(if base == 0x40 { 0xA0 } else { 0xB0 });
                        self.emit_bit(b);
                    }
                    _ => return bad(),
                }
            }
            ("XCH", [A, Dir(d)]) => {
                b1!(0xC5);
                self.emit_field(d, Store::U8);
            }
            ("XCH", [A, AtR(r)]) => b1!(0xC6 + r),
            ("XCH", [A, R(r)]) => b1!(0xC8 + r),
            ("XCHD", [A, AtR(r)]) => b1!(0xD6 + r),
            ("MOVC", [A, AtADptr]) => b1!(0x93),
            ("MOVC", [A, AtAPc]) => b1!(0x83),
            ("MOVX", [A, AtDptr]) => b1!(0xE0),
            ("MOVX", [A, AtR(r)]) => b1!(0xE2 + r),
            ("MOVX", [AtDptr, A]) => b1!(0xF0),
            ("MOVX", [AtR(r), A]) => b1!(0xF2 + r),
            ("MOV", _) => match ops.as_slice() {
                [A, Imm(i)] => {
                    b1!(0x74);
                    self.emit_field(i, Store::Imm8);
                }
                [A, Dir(d)] => {
                    b1!(0xE5);
                    self.emit_field(d, Store::U8);
                }
                [A, AtR(r)] => b1!(0xE6 + r),
                [A, R(r)] => b1!(0xE8 + r),
                [R(r), A] => b1!(0xF8 + r),
                [R(r), Imm(i)] => {
                    b1!(0x78 + r);
                    self.emit_field(i, Store::Imm8);
                }
                [R(r), Dir(d)] => {
                    b1!(0xA8 + r);
                    self.emit_field(d, Store::U8);
                }
                [AtR(r), A] => b1!(0xF6 + r),
                [AtR(r), Imm(i)] => {
                    b1!(0x76 + r);
                    self.emit_field(i, Store::Imm8);
                }
                [AtR(r), Dir(d)] => {
                    b1!(0xA6 + r);
                    self.emit_field(d, Store::U8);
                }
                [Dptr, Imm(i)] => {
                    b1!(0x90);
                    self.emit_field(i, Store::U16);
                }
                [C, Dir(b)] => {
                    b1!(0xA2);
                    self.emit_bit(b);
                }
                [Dir(b), C] => {
                    b1!(0x92);
                    self.emit_bit(b);
                }
                [Dir(d), A] => {
                    b1!(0xF5);
                    self.emit_field(d, Store::U8);
                }
                [Dir(d), R(r)] => {
                    b1!(0x88 + r);
                    self.emit_field(d, Store::U8);
                }
                [Dir(d), AtR(r)] => {
                    b1!(0x86 + r);
                    self.emit_field(d, Store::U8);
                }
                [Dir(d), Imm(i)] => {
                    b1!(0x75);
                    self.emit_field(d, Store::U8);
                    self.emit_field(i, Store::Imm8);
                }
                [Dir(d), Dir(s)] => {
                    b1!(0x85);
                    self.emit_field(s, Store::U8);
                    self.emit_field(d, Store::U8);
                }
                _ => return bad(),
            },
            _ => {
                if is_known_mnemonic(op) {
                    return Err("Illegal addressing mode".to_string());
                }
                let raw = self.cur_line().raw.clone();
                self.err_token = raw.split_whitespace().find(|w| upper(w) == op).map(|w| w.to_string());
                return Err("Bad instruction".to_string());
            }
        }
        Ok(())
    }

    fn emit_bit(&mut self, v: &Val) {
        match v {
            Val::Abs(_) => self.emit_field(v, Store::U8),
            _ => self.emit_field(v, Store::Bit),
        }
    }

    // ---------------------------------------------------------------- object file
    pub fn object(&mut self, date: (u8, u8, u8)) -> Vec<u8> {
        let mut o = Buf::default();
        o.u8(if self.is_lib { 0x00 } else { 0x01 });
        o.bytes(&[0x0B, 0x05, 0x00, date.0, date.1, date.2]);
        o.str8(self.module.as_bytes());
        o.bytes(&[0xBD, 0x0B, 0x01, 0x00, 0x00]);
        o.bytes(&[0x53, 0x00, 0x01]);
        o.bytes(&[0x54, 0x20, 0x00]);
        o.str8(b" Assembler V10.20.1.5333/W32");
        if self.opt.debug {
            o.bytes(&[0x52, 0x00]);
            for (i, (p, t)) in self.opt.files.iter().enumerate() {
                o.u8(0xB9);
                o.u16(i as u16);
                o.u16(p.len() as u16);
                o.bytes(&latin1(p));
                o.bytes(t);
            }
        }
        for (k, v) in &self.rtmodel {
            o.u8(0xC9);
            o.u32((8 + k.len() + v.len()) as u32);
            o.str32(k.as_bytes());
            o.str32(v.as_bytes());
        }
        // ---- symbols to output
        let mut out_syms: Vec<String> = Vec::new();
        let mut locals: Vec<(usize, String)> = self
            .syms
            .values()
            .filter(|s| (s.func.is_some() || self.opt.debug) && !s.is_extern && !s.public && s.is_label)
            .map(|s| {
                let k = if self.opt.debug { *self.first_seen.get(&s.name).unwrap_or(&0) } else { s.func_order };
                (k, s.name.clone())
            })
            .collect();
        locals.sort();
        for (_, n) in &locals {
            out_syms.push(n.clone());
        }
        for n in &self.sym_order {
            out_syms.push(n.clone());
        }
        // scoped names
        let mut name_idx: HashMap<String, u32> = HashMap::new();
        let mut names: Vec<(Vec<u8>, u32)> = Vec::new();
        for sn in &self.symbol_dirs {
            let s = &self.syms[sn];
            if let Some((str_, parent)) = &s.symbol_name {
                let p = parent.as_ref().and_then(|p| name_idx.get(p).cloned()).unwrap_or(0xFFFF_FFFF);
                name_idx.insert(sn.clone(), names.len() as u32);
                names.push((latin1(str_), p));
            }
        }
        for n in &out_syms {
            if !name_idx.contains_key(n) {
                name_idx.insert(n.clone(), names.len() as u32);
                names.push((latin1(n), 0xFFFF_FFFF));
            }
        }
        if self.opt.debug {
            for (k, v) in &self.opt.macros {
                o.u8(0x4E);
                o.str8(&latin1(k));
                o.u8(0);
                o.str8(&latin1(v));
            }
        }
        for (s, p) in &names {
            o.u8(0xCD);
            o.u32((9 + s.len()) as u32);
            o.u8(1);
            o.str32(s);
            o.u32(*p);
        }
        o.bytes(&[0x4A, 0x64, 0x24, 0x00, 0x00, 0x80, 0x50, 0x01]);
        o.bytes(&[0x4A, 0x65, 0x24, 0x00, 0x00, 0x80, 0x50, 0x03]);
        o.bytes(&[0x4A, 0x66, 0x24, 0x00, 0x00, 0x80, 0x50, 0x07]);
        for (i, s) in self.segs.iter().enumerate() {
            if s.kind == 2 {
                o.u8(0xC5);
                o.leb(i as u64);
                o.u8(if s.flags & 0x80 != 0 { 0x40 } else { 0x20 } | s.stype);
                o.u32(s.addr as u32);
                o.str8(s.name.as_bytes());
            } else {
                o.u8(0x4B);
                o.u8(s.flags);
                o.leb(i as u64);
                o.u8((if s.kind == 3 { 0x60 } else { 0x20 }) | s.stype);
                o.str8(s.name.as_bytes());
            }
        }
        // function indexes
        let mut findex: HashMap<String, u16> = HashMap::new();
        for n in &out_syms {
            if self.syms[n].func.is_some() {
                let k = findex.len() as u16;
                findex.insert(n.clone(), k);
            }
        }
        for n in &out_syms {
            let s = &self.syms[n];
            let mut body = Buf::default();
            let (kind, idx, val) = if s.is_extern {
                (5u8, s.ext_idx as u64, 0i64)
            } else {
                let (seg, off) = match &s.def {
                    Some(Val::Rel(sg, of)) => (*sg as u64, *of),
                    Some(Val::Abs(x)) => (0, *x),
                    _ => (0, 0),
                };
                let k = if s.public {
                    if s.weak {
                        0x18
                    } else {
                        2
                    }
                } else {
                    4
                };
                (k, seg, off)
            };
            body.u8(kind);
            body.leb(idx);
            body.u32(val as u32);
            body.u32(name_idx[n]);
            body.u32(0);
            o.u8(0xCE);
            o.u32(body.b.len() as u32);
            o.bytes(&body.b);
            if let Some(f) = &s.func {
                if s.is_extern {
                    o.u8(0xB1);
                    o.u16(findex[n]);
                    o.u32(f.fdef);
                    frames_out(&mut o, &f.args);
                } else {
                    o.u8(0xB0);
                    o.u16(findex[n]);
                    o.u16(0xFFFF);
                    o.u16(0xFFFF);
                    o.u32(f.fdef);
                    o.u16(0);
                    frames_out(&mut o, &f.args);
                    frames_out(&mut o, &f.locs);
                }
            }
        }
        // body
        let n_calls = self.funcalls.len();
        for it in &self.items {
            match it {
                Item::Raw(v) => o.bytes(v),
                Item::Names(n) => {
                    let p = self.cfi.names[*n].encode();
                    o.u8(T_CFI);
                    o.leb(p.len() as u64);
                    o.bytes(&p);
                }
                Item::Common(c) => {
                    let p = self.cfi.encode_common(*c);
                    o.u8(T_CFI);
                    o.leb(p.len() as u64);
                    o.bytes(&p);
                }
                Item::Block(b) => {
                    let bl = &self.cfi.blocks[*b];
                    let f = match &bl.func {
                        Some(fname) if !bl.nofunction => name_idx.get(fname).map(|x| x + 1).unwrap_or(0),
                        _ => 0,
                    };
                    let syms = &self.syms;
                    let loc = |l: &str| -> Option<(u32, i64)> {
                        match syms.get(l).and_then(|s| s.def.clone()) {
                            Some(Val::Rel(s, o)) => Some((s, o)),
                            _ => None,
                        }
                    };
                    let p = self.cfi.encode_block(*b, f, &loc);
                    o.u8(T_CFI);
                    o.leb(p.len() as u64);
                    o.bytes(&p);
                }
                Item::SrcCall(i) => {
                    let fc = &self.funcalls[*i];
                    let callee_call = &self.funcalls[(*i + n_calls - 1) % n_calls];
                    o.u8(T_SRC_CALL);
                    o.u16(*findex.get(&fc.caller).unwrap_or(&0));
                    o.u16(*findex.get(&callee_call.callee).unwrap_or(&0));
                    o.u16(0);
                    frames_out(&mut o, &fc.locs);
                    frames_out(&mut o, &fc.args);
                }
            }
        }
        match &self.end_val {
            Some(Val::Rel(s, off)) => {
                o.u8(0xC8);
                o.leb(*s as u64);
                o.u32(*off as u32);
            }
            Some(Val::Abs(a)) => {
                o.u8(0x3D);
                o.u32(*a as u32);
            }
            _ => o.u8(0x3F),
        }
        let c = crc(&o.b);
        o.u16(c);
        o.b
    }
}

fn expand_tabs(s: &str) -> String {
    let mut out = String::new();
    let mut col = 0;
    for ch in s.chars() {
        if ch == '\t' {
            let n = 8 - col % 8;
            out.push_str(&" ".repeat(n));
            col += n;
        } else {
            out.push(ch);
            col += 1;
        }
    }
    out
}

/// Width of a source line as shown with 8-column tabs, without a trailing comment.
fn visual_len(raw: &str) -> usize {
    let mut q: Option<char> = None;
    let mut end = raw.len();
    for (i, ch) in raw.char_indices() {
        if let Some(qq) = q {
            if ch == qq {
                q = None;
            }
            continue;
        }
        if ch == '"' || ch == '`' {
            q = Some(ch);
        } else if ch == ';' {
            end = i;
            break;
        }
    }
    let t = raw[..end].trim_end();
    let mut col = 0;
    for ch in t.chars() {
        if ch == '\t' {
            col = (col / 8 + 1) * 8;
        } else {
            col += 1;
        }
    }
    col
}

fn frames_out(o: &mut Buf, f: &[(u32, u32, u16)]) {
    o.u8(T_COUNT);
    o.u32(f.len() as u32);
    for (sno, size, flags) in f {
        o.u8(T_FRAME_SIZE);
        o.u8(*sno as u8);
        o.u32(*size);
        o.u16(*flags);
    }
}

fn find_bit_dot(s: &str) -> Option<usize> {
    // last '.' outside backquotes followed by an expression
    let mut bq = false;
    let mut last = None;
    for (i, ch) in s.char_indices() {
        if ch == '`' {
            bq = !bq;
        }
        if ch == '.' && !bq {
            last = Some(i);
        }
    }
    last.filter(|&p| p > 0 && p + 1 < s.len())
}

fn bit_of(base: Val, bit: i64) -> Val {
    if let Val::Abs(b) = base {
        if b >= 0x80 {
            return Val::Abs(b + bit);
        }
        return Val::Abs((b - 0x20) * 8 + bit);
    }
    // relocatable: X*8 + N
    let m = Node::Bin("*", Box::new(base.node()), Box::new(Node::Leaf(Val::Abs(8))));
    Val::Tree(Box::new(Node::Bin("+", Box::new(m), Box::new(Node::Leaf(Val::Abs(bit))))))
}

fn is_known_mnemonic(op: &str) -> bool {
    [
        "ACALL", "ADD", "ADDC", "AJMP", "ANL", "CJNE", "CLR", "CPL", "DA", "DEC", "DIV", "DJNZ", "INC", "JB", "JBC", "JC",
        "JMP", "JNB", "JNC", "JNZ", "JZ", "LCALL", "LJMP", "MOV", "MOVC", "MOVX", "MUL", "NOP", "ORL", "POP", "PUSH",
        "RET", "RETI", "RL", "RLC", "RR", "RRC", "SETB", "SJMP", "SUBB", "SWAP", "XCH", "XCHD", "XRL", "CALL",
    ]
    .contains(&op)
}

pub fn latin1(s: &str) -> Vec<u8> {
    s.chars().map(|c| if (c as u32) < 256 { c as u8 } else { b'?' }).collect()
}
