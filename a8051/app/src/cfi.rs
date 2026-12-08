//! Call frame information (CFI) directives and their UBROF encoding.

use crate::ubrof::Buf;
use std::collections::HashMap;

#[derive(Clone, Debug)]
pub enum FrameKind {
    Stack { col: usize, segtype: u8 },
    Overlay { seg: String },
}

#[derive(Clone, Debug, Default)]
pub struct Names {
    pub name: String,
    pub id: usize,
    pub frames: Vec<(String, FrameKind)>,
    pub cols: Vec<(String, u32, bool)>, // name, bits, virtual
    pub parts: Vec<(usize, Vec<usize>)>,
    pub emitted: bool,
    pub pending: Vec<(usize, String)>,
}

impl Names {
    pub fn col(&self, n: &str) -> Option<usize> {
        self.cols.iter().position(|c| c.0 == n)
    }
    pub fn frame(&self, n: &str) -> Option<usize> {
        self.frames.iter().position(|c| c.0 == n)
    }
    pub fn is_part_of_concat(&self, col: usize, rules: &HashMap<usize, Rule>) -> bool {
        self.parts
            .iter()
            .any(|(c, ps)| ps.contains(&col) && matches!(rules.get(c), Some(Rule::Concat)))
    }
    pub fn encode(&self) -> Vec<u8> {
        let mut o = Buf::default();
        o.u8(5);
        o.u8(self.id as u8);
        o.u8(1);
        // most common column size is the default
        let mut cnt: HashMap<u32, usize> = HashMap::new();
        for c in &self.cols {
            *cnt.entry(c.1).or_default() += 1;
        }
        let mut def = 8u32;
        let mut best = 0;
        for (k, v) in &cnt {
            if *v > best || (*v == best && *k < def) {
                best = *v;
                def = *k;
            }
        }
        o.u16(def as u16);
        o.u8(self.frames.len() as u8);
        for (_, f) in &self.frames {
            match f {
                FrameKind::Stack { col, segtype } => {
                    o.u8(0);
                    o.leb(*col as u64);
                    o.u8(*segtype);
                }
                FrameKind::Overlay { seg } => {
                    o.u8(1);
                    o.str8(seg.as_bytes());
                }
            }
        }
        o.leb(self.cols.len() as u64);
        let nb = (self.cols.len() + 7) / 8;
        let mut mask = vec![0u8; nb];
        for (i, c) in self.cols.iter().enumerate() {
            if c.1 == def {
                mask[i / 8] |= 0x80 >> (i % 8);
            }
        }
        o.bytes(&mask);
        let virt: Vec<usize> = (0..self.cols.len()).filter(|&i| self.cols[i].2).collect();
        o.leb(virt.len() as u64);
        for v in virt {
            o.leb(v as u64);
        }
        for c in &self.cols {
            o.str8(c.0.as_bytes());
            if c.1 != def {
                o.leb(c.1 as u64);
            }
        }
        for (c, ps) in &self.parts {
            o.leb(ps.len() as u64);
            o.leb(*c as u64);
            for p in ps {
                o.leb(*p as u64);
            }
        }
        o.u8(0);
        o.b
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum Rule {
    Same,
    Undefined,
    Concat,
    Frame(usize, i64),           // frame index, offset
    Load(u32, u8, usize, i64),    // size, segtype, frame, literal
    CfaOff(i64),                  // frame register + offset (SP+N)
    CfaExpr(usize, i64),          // add(reg col, N)
    Used,                         // static overlay
    Raw(Vec<u8>),                 // unsupported expression kept as is
    Reg(usize),                   // value lives in another register
}

#[derive(Clone, Debug)]
pub struct Common {
    pub name: String,
    pub id: usize,
    pub names: usize,
    pub code_align: i64,
    pub data_align: i64,
    pub ret_col: usize,
    pub ret_seg: u8,
    pub frame_rules: HashMap<usize, Rule>,
    pub col_rules: HashMap<usize, Rule>,
    pub emitted: bool,
    pub default_same: bool,
}

#[derive(Clone, Debug)]
pub struct Block {
    pub name: String,
    pub common: usize,
    pub seg: u32,
    pub start: i64,
    pub end: i64,
    pub func: Option<String>,
    pub nofunction: bool,
    pub picker: bool,
    pub conditional: Vec<String>,
    pub events: Vec<(i64, Key, Rule)>,
    pub invalid_at: Vec<i64>,
    pub valid_at: Vec<i64>,
}

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Copy)]
pub enum Key {
    Frame(usize),
    Col(usize),
}

pub fn segtype_code(s: &str) -> u8 {
    match s.to_ascii_uppercase().as_str() {
        "CODE" => 1,
        "DATA" => 2,
        "XDATA" => 3,
        "IDATA" => 4,
        "BIT" => 5,
        "CONST" => 7,
        "HUGECODE" => 0xF,
        _ => 0,
    }
}

#[derive(Default)]
pub struct Cfi {
    pub names: Vec<Names>,
    pub commons: Vec<Common>,
    pub blocks: Vec<Block>,
    pub open: Vec<usize>,
    cur_names: Option<usize>,
    cur_common: Option<usize>,
}

/// What a CFI directive asks the assembler to do in the output stream.
pub enum Action {
    None,
    /// A block was opened: place its record(s) here.
    BlockStart(usize),
}

fn split_top(s: &str, sep: char) -> Vec<String> {
    let mut out = Vec::new();
    let mut depth = 0;
    let mut bq = false;
    let mut cur = String::new();
    for ch in s.chars() {
        match ch {
            '`' => bq = !bq,
            '(' if !bq => depth += 1,
            ')' if !bq => depth -= 1,
            _ => {}
        }
        if ch == sep && depth == 0 && !bq {
            out.push(cur.trim().to_string());
            cur.clear();
        } else {
            cur.push(ch);
        }
    }
    if !cur.trim().is_empty() {
        out.push(cur.trim().to_string());
    }
    out
}

fn unq(s: &str) -> String {
    s.trim().trim_matches('`').to_string()
}

fn first_word(s: &str) -> (String, String) {
    let s = s.trim();
    if let Some(r) = s.strip_prefix('`') {
        if let Some(e) = r.find('`') {
            return (r[..e].to_string(), r[e + 1..].trim().to_string());
        }
    }
    match s.find(char::is_whitespace) {
        Some(i) => (s[..i].to_string(), s[i..].trim().to_string()),
        None => (s.to_string(), String::new()),
    }
}

impl Cfi {
    fn names_of(&self, common: usize) -> &Names {
        &self.names[self.commons[common].names]
    }

    pub fn parse_rule(&self, names: &Names, key: Key, text: &str) -> Result<Rule, String> {
        let t = text.trim();
        let tl = t.to_ascii_lowercase();
        if tl == "samevalue" {
            return Ok(Rule::Same);
        }
        if tl == "undefined" {
            return Ok(Rule::Undefined);
        }
        if tl == "concat" {
            return Ok(Rule::Concat);
        }
        if tl == "used" {
            return Ok(Rule::Used);
        }
        if let Some(r) = tl.strip_prefix("frame(") {
            let inner = &t[6..t.len() - 1];
            let a = split_top(inner, ',');
            let _ = r;
            let f = names.frame(&unq(&a[0])).ok_or("unknown frame")?;
            let n = parse_int(&a[1])?;
            return Ok(Rule::Frame(f, n));
        }
        if tl.starts_with("load(") {
            // load(size, SEG, add(FRAME, literal(N)))
            let inner = &t[5..t.len() - 1];
            let a = split_top(inner, ',');
            let size = parse_int(&a[0])? as u32;
            let seg = segtype_code(&a[1]);
            let addx = &a[2];
            if addx.to_ascii_lowercase().starts_with("add(") {
                let ai = split_top(&addx[4..addx.len() - 1], ',');
                let f = names.frame(&unq(&ai[0])).ok_or("unknown frame")?;
                let lit = &ai[1];
                let n = if lit.to_ascii_lowercase().starts_with("literal(") {
                    parse_int(&lit[8..lit.len() - 1])?
                } else {
                    parse_int(lit)?
                };
                return Ok(Rule::Load(size, seg, f, n));
            }
            return Err("unsupported load".into());
        }
        if tl.starts_with("add(") {
            let ai = split_top(&t[4..t.len() - 1], ',');
            let c = names.col(&unq(&ai[0])).ok_or("unknown resource")?;
            let n = parse_int(&ai[1])?;
            return Ok(Rule::CfaExpr(c, n));
        }
        if let (Key::Col(_), Some(rc)) = (key, names.col(&unq(t))) {
            return Ok(Rule::Reg(rc));
        }
        // REG+N or REG-N (frame CFA)
        if let Key::Frame(_) = key {
            let pos = t.rfind(|c| c == '+' || c == '-').ok_or("bad cfa")?;
            let mut num = &t[pos..];
            if num.starts_with("+") {
                num = &num[1..];
            }
            let n = parse_int(num)?;
            return Ok(Rule::CfaOff(n));
        }
        Err(format!("unsupported CFI rule '{}'", t))
    }

    /// Handle one `CFI ...` directive. `cur` = (segment part, offset).
    pub fn directive(&mut self, text: &str, seg: u32, off: i64) -> Result<Action, String> {
        let mut text = text.trim().to_string();
        let mut target: Option<usize> = None;
        if text.starts_with('(') {
            let e = text.find(')').ok_or("missing )")?;
            let bname = text[1..e].trim().to_string();
            target = self.open.iter().rev().cloned().find(|&b| self.blocks[b].name == bname);
            if target.is_none() {
                return Err(format!("unknown CFI block {}", bname));
            }
            text = text[e + 1..].trim().to_string();
        }
        let (kw, rest) = first_word(&text);
        let kwl = kw.to_ascii_lowercase();
        // --- names block
        if let Some(n) = self.cur_names {
            let nm = &mut self.names[n];
            match kwl.as_str() {
                "stackframe" => {
                    let w: Vec<&str> = rest.split_whitespace().collect();
                    let col = usize::MAX;
                    nm.pending.push((nm.frames.len(), unq(w[1])));
                    nm.frames.push((unq(w[0]), FrameKind::Stack { col, segtype: segtype_code(w[2]) }));
                    return Ok(Action::None);
                }
                "staticoverlayframe" => {
                    let w: Vec<&str> = rest.split_whitespace().collect();
                    nm.frames.push((unq(w[0]), FrameKind::Overlay { seg: unq(w[1]) }));
                    return Ok(Action::None);
                }
                "resource" | "virtualresource" => {
                    for item in split_top(&rest, ',') {
                        let (n2, b) = match item.rfind(':') {
                            Some(p) if !item[p..].contains('`') => (unq(&item[..p]), item[p + 1..].trim().parse::<u32>().unwrap_or(8)),
                            _ => (unq(&item), 8),
                        };
                        nm.cols.push((n2, b, kwl == "virtualresource"));
                    }
                    // stack frames declared before resources are fixed later
                    return Ok(Action::None);
                }
                "resourceparts" => {
                    let (c, ps) = first_word(&rest);
                    let ci = nm.col(&c).ok_or("unknown resource")?;
                    let pv: Vec<usize> = split_top(&ps, ',').iter().filter_map(|p| nm.col(&unq(p))).collect();
                    nm.parts.push((ci, pv));
                    return Ok(Action::None);
                }
                "endnames" => {
                    // resolve stack frame columns (frames may name registers declared later)
                    let pend = std::mem::take(&mut nm.pending);
                    for (fi, reg) in pend {
                        let cc = nm.col(&reg).ok_or("unknown resource")?;
                        if let FrameKind::Stack { col, .. } = &mut nm.frames[fi].1 {
                            *col = cc;
                        }
                    }
                    self.cur_names = None;
                    return Ok(Action::None);
                }
                _ => {}
            }
        }
        if kwl == "names" {
            let id = self.names.len();
            self.names.push(Names { name: unq(&rest), id, ..Default::default() });
            self.cur_names = Some(id);
            return Ok(Action::None);
        }
        if kwl == "common" {
            // Common NAME Using NAMES
            let w: Vec<&str> = rest.split_whitespace().collect();
            let nmid = self.names.iter().position(|n| n.name == unq(w[2])).ok_or("unknown names block")?;
            let id = self.commons.len();
            self.commons.push(Common {
                name: unq(w[0]),
                id,
                names: nmid,
                code_align: 1,
                data_align: 1,
                ret_col: 0,
                ret_seg: 1,
                frame_rules: HashMap::new(),
                col_rules: HashMap::new(),
                emitted: false,
                default_same: true,
            });
            self.cur_common = Some(id);
            return Ok(Action::None);
        }
        if let Some(c) = self.cur_common {
            match kwl.as_str() {
                "endcommon" => {
                    let nm = &self.names[self.commons[c].names];
                    let (mut same, mut und) = (0, 0);
                    for (col, r) in &self.commons[c].col_rules {
                        if nm.parts.iter().any(|(cc, ps)| cc == col || ps.contains(col)) {
                            continue;
                        }
                        match r {
                            Rule::Same => same += 1,
                            Rule::Undefined => und += 1,
                            _ => {}
                        }
                    }
                    self.commons[c].default_same = same >= und;
                    self.cur_common = None;
                    return Ok(Action::None);
                }
                "codealign" => {
                    self.commons[c].code_align = parse_int(&rest)?;
                    return Ok(Action::None);
                }
                "dataalign" => {
                    self.commons[c].data_align = parse_int(&rest)?;
                    return Ok(Action::None);
                }
                "returnaddress" => {
                    let w: Vec<&str> = rest.split_whitespace().collect();
                    let nm = &self.names[self.commons[c].names];
                    self.commons[c].ret_col = nm.col(&unq(w[0])).ok_or("unknown resource")?;
                    self.commons[c].ret_seg = segtype_code(w.get(1).unwrap_or(&"CODE"));
                    return Ok(Action::None);
                }
                _ => {
                    let nm = self.names[self.commons[c].names].clone();
                    let (k, r) = first_word(&text);
                    let key = if let Some(f) = nm.frame(&k) {
                        Key::Frame(f)
                    } else if let Some(col) = nm.col(&k) {
                        Key::Col(col)
                    } else {
                        return Err(format!("unknown CFI resource {}", k));
                    };
                    let rule = self.parse_rule(&nm, key, &r)?;
                    match key {
                        Key::Frame(f) => self.commons[c].frame_rules.insert(f, rule),
                        Key::Col(cl) => self.commons[c].col_rules.insert(cl, rule),
                    };
                    return Ok(Action::None);
                }
            }
        }
        match kwl.as_str() {
            "block" => {
                // Block NAME Using COMMON
                let w: Vec<&str> = rest.split_whitespace().collect();
                let cid = self.commons.iter().position(|c| c.name == unq(w[2])).ok_or("unknown common block")?;
                let id = self.blocks.len();
                self.blocks.push(Block {
                    name: unq(w[0]),
                    common: cid,
                    seg,
                    start: off,
                    end: off,
                    func: None,
                    nofunction: false,
                    picker: false,
                    conditional: vec![],
                    events: vec![],
                    invalid_at: vec![],
                    valid_at: vec![],
                });
                self.open.push(id);
                return Ok(Action::BlockStart(id));
            }
            "endblock" => {
                let bname = unq(&rest);
                let pos = self.open.iter().position(|&b| self.blocks[b].name == bname).ok_or("unknown block")?;
                let b = self.open.remove(pos);
                self.blocks[b].end = off;
                return Ok(Action::None);
            }
            _ => {}
        }
        let b = match target.or_else(|| self.open.first().cloned()) {
            Some(b) => b,
            None => return Err("CFI directive outside a block".into()),
        };
        match kwl.as_str() {
            "function" => {
                self.blocks[b].func = Some(unq(&rest));
            }
            "nofunction" => {
                self.blocks[b].nofunction = true;
            }
            "picker" => {
                self.blocks[b].picker = true;
            }
            "conditional" => {
                for l in split_top(&rest, ',') {
                    self.blocks[b].conditional.push(unq(&l));
                }
            }
            "invalid" => {
                self.blocks[b].invalid_at.push(off);
            }
            "valid" => {
                self.blocks[b].valid_at.push(off);
            }
            _ => {
                let nm = self.names_of(self.blocks[b].common).clone();
                let (k, r) = first_word(&text);
                let key = if let Some(f) = nm.frame(&k) {
                    Key::Frame(f)
                } else if let Some(col) = nm.col(&k) {
                    Key::Col(col)
                } else {
                    return Err(format!("unknown CFI resource {}", k));
                };
                let rule = self.parse_rule(&nm, key, &r)?;
                self.blocks[b].events.push((off, key, rule));
            }
        }
        Ok(Action::None)
    }

    /// Initial instruction for a rule (used both in common and data blocks).
    fn encode_rule(&self, o: &mut Buf, nm: &Names, common: &Common, key: Key, rule: &Rule, in_common: bool) {
        let daf = if common.data_align == 0 { 1 } else { common.data_align };
        match key {
            Key::Frame(f) => {
                let reg = match &nm.frames[f].1 {
                    FrameKind::Stack { col, .. } => *col,
                    _ => 0,
                };
                match rule {
                    Rule::CfaOff(n) => {
                        let v = n / daf;
                        if f == 0 {
                            if in_common {
                                o.u8(0x0C);
                                o.leb(reg as u64);
                                o.leb(v as u64);
                            } else if v >= 0 {
                                o.u8(0x0E);
                                o.leb(v as u64);
                            } else {
                                o.u8(0x13);
                                o.sleb(v);
                            }
                        } else {
                            o.u8(0x1C);
                            o.leb(f as u64);
                            o.leb(reg as u64);
                            o.leb(*n as u64);
                        }
                    }
                    Rule::CfaExpr(c, n) => {
                        let mut e = Buf::default();
                        e.u8(0x92);
                        e.leb(*c as u64);
                        e.sleb(*n);
                        o.u8(0x23);
                        o.leb(f as u64);
                        o.leb(e.b.len() as u64);
                        o.bytes(&e.b);
                    }
                    Rule::Used => {
                        o.u8(0x1F);
                        o.leb(f as u64);
                    }
                    _ => {}
                }
            }
            Key::Col(c) => match rule {
                Rule::Undefined => {
                    o.u8(0x07);
                    o.leb(c as u64);
                }
                Rule::Same => {
                    o.u8(0x08);
                    o.leb(c as u64);
                }
                Rule::Reg(r) => {
                    o.u8(0x09);
                    o.leb(c as u64);
                    o.leb(*r as u64);
                }
                Rule::Frame(f, n) => {
                    let v = n / daf.abs();
                    if *f == 0 {
                        if c < 64 && v >= 0 {
                            o.u8(0x80 | c as u8);
                            o.leb(v as u64);
                        } else {
                            o.u8(0x05);
                            o.leb(c as u64);
                            o.leb(v as u64);
                        }
                    } else {
                        // offset relative to another frame: IAR extension
                        o.u8(0x1D);
                        o.leb(*f as u64);
                        o.leb(c as u64);
                        o.sleb(*n);
                    }
                }
                Rule::Load(size, seg, f, n) => {
                    let mut e = Buf::default();
                    e.u8(0xE0);
                    e.leb(*f as u64);
                    e.u8(0x11);
                    e.sleb(*n);
                    e.u8(0x22);
                    e.u8(0x95);
                    e.u8(*size as u8);
                    e.u8(*seg);
                    o.u8(0x24);
                    o.leb(c as u64);
                    o.leb(e.b.len() as u64);
                    o.bytes(&e.b);
                }
                _ => {}
            },
        }
    }

    pub fn encode_common(&self, c: usize) -> Vec<u8> {
        let cm = &self.commons[c];
        let nm = &self.names[cm.names];
        let mut o = Buf::default();
        o.u8(2);
        o.u8(cm.id as u8);
        o.u8(1);
        o.str8(b"IAR 2");
        o.leb(cm.code_align as u64);
        o.sleb(cm.data_align);
        o.leb(cm.ret_col as u64);
        o.u8(cm.ret_seg);
        o.u8(if cm.default_same { 2 } else { 0 });
        o.u8(cm.names as u8);
        for f in 0..nm.frames.len() {
            if let Some(r) = cm.frame_rules.get(&f) {
                self.encode_rule(&mut o, nm, cm, Key::Frame(f), r, true);
            }
        }
        for c2 in 0..nm.cols.len() {
            if let Some(r) = cm.col_rules.get(&c2) {
                let part = nm.parts.iter().any(|(_, ps)| ps.contains(&c2));
                match r {
                    Rule::Concat => {}
                    Rule::Same if !part && cm.default_same => {}
                    Rule::Undefined if !part && !cm.default_same => {}
                    _ => self.encode_rule(&mut o, nm, cm, Key::Col(c2), r, true),
                }
            }
        }
        o.b
    }

    fn initial(&self, common: usize, key: Key) -> Rule {
        let cm = &self.commons[common];
        match key {
            Key::Frame(f) => cm.frame_rules.get(&f).cloned().unwrap_or(Rule::Undefined),
            Key::Col(c) => cm.col_rules.get(&c).cloned().unwrap_or(if cm.default_same { Rule::Same } else { Rule::Undefined }),
        }
    }

    /// Data record for a block. `func_name` gives the scoped name index + 1 (0 for none),
    /// `loc` resolves a label to (segment part, offset).
    pub fn encode_block(&self, b: usize, func_name: u32, loc: &dyn Fn(&str) -> Option<(u32, i64)>) -> Vec<u8> {
        let bl = &self.blocks[b];
        let cm = &self.commons[bl.common];
        let nm = &self.names[cm.names];
        let mut o = Buf::default();
        let ext = bl.picker || !bl.conditional.is_empty();
        o.u8(if ext { 6 } else { 3 });
        o.u8(cm.id as u8);
        o.leb((bl.end - bl.start).max(0) as u64);
        o.leb(func_name as u64);
        if ext {
            let mut flags = 0u8;
            if !bl.conditional.is_empty() {
                flags |= 1;
            }
            flags |= 2;
            o.u8(flags);
            if !bl.conditional.is_empty() {
                o.leb(bl.conditional.len() as u64);
                for l in &bl.conditional {
                    let (s, off) = loc(l).unwrap_or((0, 0));
                    o.u8(1);
                    o.leb(s as u64);
                    o.leb(off as u64);
                }
            }
        }
        // group events by offset
        let mut cur: HashMap<Key, Rule> = HashMap::new();
        let mut offs: Vec<i64> = bl.events.iter().map(|e| e.0).chain(bl.invalid_at.iter().cloned()).chain(bl.valid_at.iter().cloned()).collect();
        offs.sort();
        offs.dedup();
        let mut last = bl.start;
        for at in offs {
            if at >= bl.end && at > bl.start {
                continue;
            }
            let mut ch: Vec<(Key, Rule)> = Vec::new();
            for (o2, k, r) in &bl.events {
                if *o2 == at {
                    if let Some(e) = ch.iter_mut().find(|e| e.0 == *k) {
                        e.1 = r.clone();
                    } else {
                        ch.push((*k, r.clone()));
                    }
                }
            }
            ch.sort_by_key(|e| e.0);
            let inv = bl.invalid_at.contains(&at);
            let mut body = Buf::default();
            if inv {
                body.u8(0x22);
            }
            if bl.valid_at.contains(&at) {
                body.u8(0x21);
            }
            for (k, r) in &ch {
                let now = cur.get(k).cloned().unwrap_or_else(|| self.initial(bl.common, *k));
                if &now == r && !inv {
                    continue;
                }
                let init = self.initial(bl.common, *k);
                if let Key::Col(c) = k {
                    if &init == r && c < &64 {
                        body.u8(0xC0 | *c as u8);
                        cur.insert(*k, r.clone());
                        continue;
                    }
                }
                self.encode_rule(&mut body, nm, cm, *k, r, false);
                cur.insert(*k, r.clone());
            }
            if body.b.is_empty() {
                continue;
            }
            let d = at - last;
            if d > 0 {
                let d = d as u64 / (cm.code_align.max(1) as u64);
                if d < 64 {
                    o.u8(0x40 | d as u8);
                } else if d < 256 {
                    o.u8(0x02);
                    o.u8(d as u8);
                } else if d < 65536 {
                    o.u8(0x03);
                    o.u16(d as u16);
                } else {
                    o.u8(0x04);
                    o.u32(d as u32);
                }
            }
            last = at;
            o.bytes(&body.b);
        }
        o.b
    }
}

pub fn parse_int(s: &str) -> Result<i64, String> {
    let s = s.trim();
    let (neg, s2) = match s.strip_prefix('-') {
        Some(r) => (true, r.trim()),
        None => (false, s.strip_prefix('+').unwrap_or(s).trim()),
    };
    let v = crate::expr::parse_number(s2).ok_or_else(|| format!("bad number '{}'", s))?;
    Ok(if neg { -v } else { v })
}
