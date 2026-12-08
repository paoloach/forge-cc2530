//! Generic UBROF record reader driven by the layout table in `syntax.rs`.

use crate::syntax::{MAIN, SCOPE_SUB, TYPE_SUB};
use std::sync::OnceLock;

/// One decoded field.
#[derive(Clone, Debug)]
pub enum V {
    /// A number (byte, word, long or LEB128).
    N(u64),
    /// A counted string of bytes.
    S(Vec<u8>),
    /// A counted group: fields read once, then the repeated items.
    Rep(Vec<V>, Vec<Vec<V>>),
    /// A nested sub-record (its kind byte and fields).
    Sub(u8, Vec<V>),
}

impl V {
    pub fn n(&self) -> u64 {
        match self {
            V::N(x) => *x,
            _ => 0,
        }
    }
    pub fn s(&self) -> String {
        match self {
            V::S(b) => latin1(b),
            _ => String::new(),
        }
    }
    pub fn bytes(&self) -> &[u8] {
        match self {
            V::S(b) => b,
            _ => &[],
        }
    }
}

pub fn latin1(b: &[u8]) -> String {
    b.iter().map(|&c| c as char).collect()
}

/// A record: its tag, where it starts, its fields.
#[derive(Clone, Debug)]
pub struct Rec {
    pub tag: u8,
    pub pos: usize,
    pub v: Vec<V>,
}

struct Tables {
    main: Vec<Option<(&'static str, Vec<u8>)>>,
    typ: Vec<Option<(&'static str, Vec<u8>)>>,
    scope: Vec<Option<(&'static str, Vec<u8>)>>,
}

fn unhex(s: &str) -> Vec<u8> {
    (0..s.len() / 2).map(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).unwrap()).collect()
}

fn tables() -> &'static Tables {
    static T: OnceLock<Tables> = OnceLock::new();
    T.get_or_init(|| {
        let build = |src: &[(u8, &'static str, &'static str)]| {
            let mut v: Vec<Option<(&'static str, Vec<u8>)>> = vec![None; 256];
            for (t, n, s) in src {
                v[*t as usize] = Some((*n, unhex(s)));
            }
            v
        };
        Tables { main: build(MAIN), typ: build(TYPE_SUB), scope: build(SCOPE_SUB) }
    })
}

pub fn tag_name(tag: u8) -> &'static str {
    if tag == 0xFF {
        return "t_ubrof_eof";
    }
    tables().main[tag as usize].as_ref().map(|x| x.0).unwrap_or("t_unknown")
}

pub fn sub_name(parent: u8, k: u8) -> &'static str {
    let t = if parent == 0x4A { &tables().typ } else { &tables().scope };
    t[k as usize].as_ref().map(|x| x.0).unwrap_or("?")
}

pub struct Reader<'a> {
    pub d: &'a [u8],
    pub p: usize,
}

impl<'a> Reader<'a> {
    pub fn new(d: &'a [u8]) -> Self {
        Reader { d, p: 0 }
    }
    fn byte(&mut self) -> Result<u8, String> {
        let b = *self.d.get(self.p).ok_or_else(|| format!("unexpected end of file at {:#x}", self.p))?;
        self.p += 1;
        Ok(b)
    }
    fn be(&mut self, n: usize) -> Result<u64, String> {
        let mut v = 0u64;
        for _ in 0..n {
            v = (v << 8) | self.byte()? as u64;
        }
        Ok(v)
    }
    fn leb(&mut self) -> Result<u64, String> {
        let mut v = 0u64;
        let mut sh = 0;
        loop {
            let b = self.byte()?;
            if sh < 64 {
                v |= ((b & 0x7f) as u64) << sh;
            }
            sh += 7;
            if b & 0x80 == 0 {
                return Ok(v);
            }
        }
    }

    /// Skip the layout of one group without reading data; returns the index after its end.
    fn skip_syn(syn: &[u8], mut i: usize) -> Result<usize, String> {
        loop {
            let c = *syn.get(i).ok_or("layout overrun")?;
            i += 1;
            match c {
                1 => return Ok(i),
                0x13..=0x16 => {
                    i = Self::skip_syn(syn, i)?;
                    i = Self::skip_syn(syn, i)?;
                }
                _ => {}
            }
        }
    }

    fn group(&mut self, syn: &[u8], mut i: usize, parent: u8, out: &mut Vec<V>) -> Result<usize, String> {
        loop {
            let c = *syn.get(i).ok_or("layout overrun")?;
            i += 1;
            match c {
                1 => return Ok(i),
                3 | 4 | 8 | 0xC => {
                    let x = self.byte()? as u64;
                    out.push(V::N(x));
                }
                5 | 9 | 0xD => {
                    let x = self.be(2)?;
                    out.push(V::N(x));
                }
                6 | 0xA | 0xE => {
                    let x = self.be(4)?;
                    out.push(V::N(x));
                }
                7 | 0xB | 0x10 | 0x11 => {
                    let x = self.leb()?;
                    out.push(V::N(x));
                }
                0xF => {
                    let x = self.byte()? as u64;
                    out.push(V::N(x));
                }
                0x12 => {
                    let k = self.byte()?;
                    let t = if parent == 0x4A { &tables().typ } else { &tables().scope };
                    let s = t[k as usize].as_ref().ok_or_else(|| format!("unknown sub-record {:02X} of {:02X} at {:#x}", k, parent, self.p - 1))?;
                    let mut sub = Vec::new();
                    self.group(&s.1, 0, 0, &mut sub)?;
                    out.push(V::Sub(k, sub));
                }
                0x13..=0x16 => {
                    let n = match c {
                        0x13 => self.byte()? as u64,
                        0x14 => self.be(2)?,
                        0x15 => self.be(4)?,
                        _ => self.leb()?,
                    };
                    let mut pre = Vec::new();
                    let rep_at = self.group(syn, i, parent, &mut pre)?;
                    // a plain string: no prefix, one byte per item
                    let item_end = Self::skip_syn(syn, rep_at)?;
                    if pre.is_empty() && item_end == rep_at + 2 && matches!(syn[rep_at], 3 | 4 | 8 | 0xC) {
                        let n = n as usize;
                        if self.p + n > self.d.len() {
                            return Err(format!("string past end of file at {:#x}", self.p));
                        }
                        out.push(V::S(self.d[self.p..self.p + n].to_vec()));
                        self.p += n;
                        i = item_end;
                        continue;
                    }
                    let mut items = Vec::new();
                    for _ in 0..n {
                        let mut it = Vec::new();
                        self.group(syn, rep_at, parent, &mut it)?;
                        items.push(it);
                    }
                    i = item_end;
                    out.push(V::Rep(pre, items));
                }
                0x17 => {
                    // only in t_seg_info: a LEB128 value (estimated)
                    let x = self.leb()?;
                    out.push(V::N(x));
                }
                _ => return Err(format!("unknown layout code {:02X}", c)),
            }
        }
    }

    /// Read the next record. `None` at the end-of-file mark (0xFF) or the end of the data.
    pub fn next(&mut self) -> Result<Option<Rec>, String> {
        if self.p >= self.d.len() {
            return Ok(None);
        }
        let pos = self.p;
        let tag = self.byte()?;
        if tag == 0xFF {
            return Ok(None);
        }
        let syn = match &tables().main[tag as usize] {
            Some(s) => &s.1,
            None => return Err(format!("unknown record tag {:02X} at offset {:#x}", tag, pos)),
        };
        let mut v = Vec::new();
        self.group(syn, 0, tag, &mut v)?;
        Ok(Some(Rec { tag, pos, v }))
    }
}

/// Read every record of a file (all modules).
pub fn read_all(d: &[u8]) -> Result<Vec<Rec>, String> {
    let mut r = Reader::new(d);
    let mut out = Vec::new();
    while let Some(x) = r.next()? {
        out.push(x);
    }
    Ok(out)
}

fn fmt_v(v: &V, out: &mut String) {
    match v {
        V::N(x) => out.push_str(&format!("{:X}", x)),
        V::S(b) => out.push_str(&format!("'{}'", latin1(b).replace('\n', "\\n"))),
        V::Rep(p, it) => {
            out.push('{');
            for x in p {
                fmt_v(x, out);
                out.push(' ');
            }
            out.push_str(&format!("#{}", it.len()));
            for i in it {
                out.push_str(" [");
                for (k, x) in i.iter().enumerate() {
                    if k > 0 {
                        out.push(' ');
                    }
                    fmt_v(x, out);
                }
                out.push(']');
            }
            out.push('}');
        }
        V::Sub(k, f) => {
            out.push_str(&format!("<{:02X}", k));
            for x in f {
                out.push(' ');
                fmt_v(x, out);
            }
            out.push('>');
        }
    }
}

/// One line per record, for checking the reader.
pub fn dump(d: &[u8]) -> Result<String, String> {
    let mut r = Reader::new(d);
    let mut s = String::new();
    loop {
        let x = match r.next() {
            Ok(Some(x)) => x,
            Ok(None) => break,
            Err(e) => {
                s.push_str(&format!("ERROR {}\n", e));
                return Err(s);
            }
        };
        s.push_str(&format!("{:06X} {:<24}", x.pos, tag_name(x.tag)));
        for f in &x.v {
            s.push(' ');
            fmt_v(f, &mut s);
        }
        s.push('\n');
    }
    Ok(s)
}
