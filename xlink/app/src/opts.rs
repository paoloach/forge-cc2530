//! Linker options and the small expression language of XLINK command lines.

use crate::cmd::{Arg, Cmd};
use std::collections::HashMap;

#[derive(Clone, Debug, PartialEq)]
pub enum InputKind {
    /// Given on the command line: program modules always load, library modules when needed.
    Normal,
    /// -C: every module loads only when needed.
    Library,
    /// -A: every module loads.
    Program,
}

#[derive(Clone, Debug)]
pub struct Input {
    pub path: String,
    pub kind: InputKind,
}

#[derive(Clone, Debug)]
pub struct SegSpec {
    pub name: String,
    /// "+size" in the placement command.
    pub size: Option<String>,
}

#[derive(Clone, Debug)]
pub struct Placement {
    pub packed: bool,
    pub mem: String,
    pub segs: Vec<SegSpec>,
    /// '#': allocate from the top of the range.
    pub top: bool,
    pub ranges: String,
    /// The command as written (for messages and the map).
    pub text: String,
}

#[derive(Clone, Debug)]
pub struct Mapping {
    pub mem: String,
    pub text: String,
}

#[derive(Clone, Debug, Default)]
pub struct Opts {
    pub inputs: Vec<Input>,
    pub output: Option<String>,
    /// Experimental sdcdb CDB sidecar, independent of output format.
    pub cdb: Option<String>,
    pub list: Option<String>,
    pub xref: Option<String>,
    pub incdirs: Vec<String>,
    /// -D in command-line order.
    pub defs: Vec<(String, String)>,
    /// -e new=old.
    pub renames: Vec<(String, String)>,
    pub entry: Option<String>,
    pub format: Option<String>,
    pub debug: Option<String>,
    pub placements: Vec<Placement>,
    /// -U(mem)a-b=(mem)c-d
    pub shares: Vec<String>,
    pub maps: Vec<Mapping>,
    /// -Q segment=initializer
    pub inits: Vec<(String, String)>,
    /// -w ids set to ignore (lower case, e.g. "w69", "e24").
    pub warn_off: Vec<String>,
    pub warn_all_off: bool,
    pub cpu: Option<String>,
    pub ide: u8,
    pub extra_out: Vec<(String, String)>,
    pub silent: bool,
    pub force: bool,
    pub range_check_off: bool,
    pub required: Vec<String>,
    pub fill: Option<String>,
    pub unknown: Vec<String>,
}

pub fn parse(cmd: &Cmd) -> Result<Opts, (String, Option<Arg>)> {
    let mut o = Opts::default();
    let a = &cmd.args;
    let mut i = 0;
    let take = |i: &mut usize, cur: &Arg| -> Result<String, (String, Option<Arg>)> {
        *i += 1;
        a.get(*i).map(|x| x.text.clone()).ok_or_else(|| (format!("Missing argument for option {}", cur.text), Some(cur.clone())))
    };
    while i < a.len() {
        let arg = &a[i];
        let t = arg.text.as_str();
        if t == "--cdb" {
            o.cdb = Some(take(&mut i, arg)?);
        } else if let Some(path) = t.strip_prefix("--cdb=") {
            if path.is_empty() { return Err(("Missing argument for option --cdb".into(), Some(arg.clone()))); }
            o.cdb = Some(path.to_string());
        } else if t == "--IDE2" {
            o.ide = 2;
        } else if t == "--IDE3" {
            o.ide = 3;
        } else if !t.starts_with('-') || t == "-" {
            o.inputs.push(Input { path: t.to_string(), kind: InputKind::Normal });
        } else {
            let c = t.as_bytes()[1] as char;
            let rest = &t[2..];
            match c {
                'o' => o.output = Some(if rest.is_empty() { take(&mut i, arg)? } else { rest.to_string() }),
                'l' => o.list = Some(if rest.is_empty() { take(&mut i, arg)? } else { rest.to_string() }),
                'L' => o.list = Some(if rest.is_empty() { take(&mut i, arg)? } else { rest.to_string() }),
                'x' => o.xref = Some(rest.to_string()),
                'I' => o.incdirs.push(rest.to_string()),
                'D' => {
                    let (lhs, rhs) = rest.split_once('=').ok_or_else(|| ("Faulty symbol definition -D".to_string(), Some(arg.clone())))?;
                    let rhs = rhs.trim_start_matches("?=");
                    for n in lhs.split(',') {
                        o.defs.push((n.to_string(), rhs.to_string()));
                    }
                }
                'e' => {
                    let (new, old) = rest.split_once('=').ok_or_else(|| ("Faulty replacement definition -e".to_string(), Some(arg.clone())))?;
                    for x in old.split(',') {
                        o.renames.push((new.to_string(), x.to_string()));
                    }
                }
                's' => o.entry = Some(if rest.is_empty() { take(&mut i, arg)? } else { rest.to_string() }),
                'F' => o.format = Some(rest.to_string()),
                'r' => o.debug = Some(rest.to_string()),
                'c' => o.cpu = Some(rest.to_string()),
                'C' | 'A' => {
                    let list = if rest.is_empty() { take(&mut i, arg)? } else { rest.to_string() };
                    let kind = if c == 'C' { InputKind::Library } else { InputKind::Program };
                    for p in list.split(',') {
                        o.inputs.push(Input { path: p.to_string(), kind: kind.clone() });
                    }
                }
                'Z' | 'P' => o.placements.push(parse_placement(t, c == 'P').map_err(|e| (e, Some(arg.clone())))?),
                'U' => o.shares.push(rest.to_string()),
                'M' => {
                    let (mem, body) = split_mem(rest);
                    o.maps.push(Mapping { mem, text: body });
                }
                'Q' => {
                    let (s, init) = rest.split_once('=').ok_or_else(|| ("Faulty -Q option".to_string(), Some(arg.clone())))?;
                    o.inits.push((s.to_string(), init.to_string()));
                }
                'w' => {
                    if rest.is_empty() {
                        o.warn_all_off = true;
                    } else {
                        for w in rest.split(',') {
                            let (id, sev) = w.split_once('=').unwrap_or((w, "i"));
                            if sev == "i" {
                                o.warn_off.push(id.to_ascii_lowercase());
                            }
                        }
                    }
                }
                'O' => {
                    if let Some((f, file)) = rest.split_once('=') {
                        o.extra_out.push((f.to_string(), file.to_string()));
                    }
                }
                'S' => o.silent = true,
                'B' => o.force = true,
                'R' => o.range_check_off = true,
                'g' => o.required.extend(rest.split(',').map(|s| s.to_string())),
                'H' => o.fill = Some(rest.to_string()),
                // accepted, no effect in this version
                'n' | 'z' | 'K' | 'J' | 'a' | 'q' | '@' | 'p' | 'G' | 'y' | 'Y' | 'h' | 'j' | 'k' | 'd' | 'v' => {}
                'E' | 'N' | 'X' => {
                    if rest.is_empty() {
                        take(&mut i, arg)?;
                    }
                }
                _ => {
                    return Err((format!("Unknown option '{}'", t), Some(arg.clone())));
                }
            }
        }
        i += 1;
    }
    Ok(o)
}

/// Split "(MEM)rest" into the memory name and the rest.
pub fn split_mem(s: &str) -> (String, String) {
    if let Some(r) = s.strip_prefix('(') {
        if let Some(e) = r.find(')') {
            return (r[..e].to_string(), r[e + 1..].to_string());
        }
    }
    (String::new(), s.to_string())
}

fn parse_placement(t: &str, packed: bool) -> Result<Placement, String> {
    let (mem, body) = split_mem(&t[2..]);
    // segment list, then '=' or '#' and the ranges
    let eq = body.find(['=', '#']).unwrap_or(body.len());
    let segs_text = &body[..eq];
    let top = body[eq..].starts_with('#');
    let ranges = if eq < body.len() { body[eq + 1..].to_string() } else { String::new() };
    let mut segs = Vec::new();
    for s in segs_text.split(',') {
        if s.is_empty() {
            continue;
        }
        let (name, size) = match s.find('+') {
            Some(p) => (s[..p].to_string(), Some(s[p + 1..].to_string())),
            None => (s.to_string(), None),
        };
        segs.push(SegSpec { name, size });
    }
    Ok(Placement { packed, mem, segs, top, ranges, text: t.to_string() })
}

// ---------------------------------------------------------------------------------------------
// Expressions: numbers are hexadecimal unless written otherwise; symbols are -D definitions.

#[derive(Clone, Debug, PartialEq)]
enum Tok {
    Num(i64),
    Sym(String),
    Op(char),
}

fn lex(s: &str) -> Result<Vec<Tok>, String> {
    let c: Vec<char> = s.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < c.len() {
        let ch = c[i];
        if ch.is_whitespace() {
            i += 1;
        } else if "+-*/()%&|^~<>".contains(ch) {
            out.push(Tok::Op(ch));
            i += 1;
        } else if ch.is_ascii_alphanumeric() || ch == '_' || ch == '?' || ch == '.' || ch == '$' {
            let st = i;
            while i < c.len() && (c[i].is_ascii_alphanumeric() || c[i] == '_' || c[i] == '?' || c[i] == '.' || c[i] == '$') {
                i += 1;
            }
            let w: String = c[st..i].iter().collect();
            out.push(word(&w));
        } else {
            return Err(format!("Unexpected character '{}' in expression '{}'", ch, s));
        }
    }
    Ok(out)
}

fn word(w: &str) -> Tok {
    let l = w.to_ascii_lowercase();
    if let Some(h) = l.strip_prefix("0x") {
        if let Ok(v) = i64::from_str_radix(h, 16) {
            return Tok::Num(v);
        }
    }
    if l.len() > 1 && l.ends_with('h') && l.chars().next().unwrap().is_ascii_digit() {
        if let Ok(v) = i64::from_str_radix(&l[..l.len() - 1], 16) {
            return Tok::Num(v);
        }
    }
    if l.chars().all(|x| x.is_ascii_hexdigit()) {
        if let Ok(v) = i64::from_str_radix(&l, 16) {
            return Tok::Num(v);
        }
    }
    Tok::Sym(w.to_string())
}

/// Lookup used while evaluating; returns None when a symbol isn't known (yet).
pub trait Env {
    fn get(&mut self, name: &str) -> Option<i64>;
}

struct P<'a, E: Env> {
    t: Vec<Tok>,
    i: usize,
    env: &'a mut E,
}

impl<'a, E: Env> P<'a, E> {
    fn peek(&self) -> Option<&Tok> {
        self.t.get(self.i)
    }
    fn prim(&mut self) -> Result<i64, String> {
        match self.t.get(self.i).cloned() {
            Some(Tok::Num(v)) => {
                self.i += 1;
                Ok(v)
            }
            Some(Tok::Sym(s)) => {
                self.i += 1;
                self.env.get(&s).ok_or_else(|| format!("?{}", s))
            }
            Some(Tok::Op('(')) => {
                self.i += 1;
                let v = self.or()?;
                if self.peek() == Some(&Tok::Op(')')) {
                    self.i += 1;
                }
                Ok(v)
            }
            Some(Tok::Op('-')) => {
                self.i += 1;
                Ok(-self.prim()?)
            }
            Some(Tok::Op('+')) => {
                self.i += 1;
                self.prim()
            }
            Some(Tok::Op('~')) => {
                self.i += 1;
                Ok(!self.prim()?)
            }
            other => Err(format!("Syntax error in expression near {:?}", other)),
        }
    }
    fn mul(&mut self) -> Result<i64, String> {
        let mut v = self.prim()?;
        while let Some(Tok::Op(c)) = self.peek().cloned() {
            if !"*/%".contains(c) {
                break;
            }
            self.i += 1;
            let r = self.prim()?;
            v = match c {
                '*' => v.wrapping_mul(r),
                '/' => {
                    if r == 0 {
                        return Err("Division by zero".into());
                    }
                    v / r
                }
                _ => {
                    if r == 0 {
                        return Err("Division by zero".into());
                    }
                    v % r
                }
            };
        }
        Ok(v)
    }
    fn add(&mut self) -> Result<i64, String> {
        let mut v = self.mul()?;
        while let Some(Tok::Op(c)) = self.peek().cloned() {
            if c != '+' && c != '-' {
                break;
            }
            self.i += 1;
            let r = self.mul()?;
            v = if c == '+' { v.wrapping_add(r) } else { v.wrapping_sub(r) };
        }
        Ok(v)
    }
    fn or(&mut self) -> Result<i64, String> {
        let mut v = self.add()?;
        while let Some(Tok::Op(c)) = self.peek().cloned() {
            if !"&|^".contains(c) {
                break;
            }
            self.i += 1;
            let r = self.add()?;
            v = match c {
                '&' => v & r,
                '|' => v | r,
                _ => v ^ r,
            };
        }
        Ok(v)
    }
}

/// Evaluate an expression. An unknown symbol gives Err("?name").
pub fn eval<E: Env>(s: &str, env: &mut E) -> Result<i64, String> {
    let t = lex(s)?;
    let mut p = P { t, i: 0, env };
    let v = p.or()?;
    if p.i != p.t.len() {
        return Err(format!("Syntax error in expression '{}'", s));
    }
    Ok(v)
}

/// The -D symbols, evaluated the way XLINK does: in order, postponing the ones that use symbols
/// defined later. Returns (name, value) in the order the values were settled.
pub fn eval_defs(defs: &[(String, String)]) -> Result<Vec<(String, i64)>, String> {
    struct Known<'a>(&'a HashMap<String, i64>);
    impl Env for Known<'_> {
        fn get(&mut self, n: &str) -> Option<i64> {
            self.0.get(n).copied()
        }
    }
    let mut known: HashMap<String, i64> = HashMap::new();
    let mut order = Vec::new();
    let mut pending: Vec<(String, String)> = Vec::new();
    for (n, e) in defs {
        match eval(e, &mut Known(&known)) {
            Ok(v) => {
                known.insert(n.clone(), v);
                order.push((n.clone(), v));
            }
            Err(m) if m.starts_with('?') => pending.push((n.clone(), e.clone())),
            Err(m) => return Err(format!("{} in -D{}={}", m, n, e)),
        }
    }
    loop {
        let mut progress = false;
        let mut still = Vec::new();
        for (n, e) in pending.drain(..) {
            match eval(&e, &mut Known(&known)) {
                Ok(v) => {
                    known.insert(n.clone(), v);
                    order.push((n, v));
                    progress = true;
                }
                Err(m) if m.starts_with('?') => still.push((n, e)),
                Err(m) => return Err(format!("{} in -D{}={}", m, n, e)),
            }
        }
        pending = still;
        if pending.is_empty() || !progress {
            break;
        }
    }
    if let Some((n, e)) = pending.first() {
        let m = eval(e, &mut Known(&known)).err().unwrap_or_default();
        return Err(format!("Undefined symbol {} in -D{}={}", m.trim_start_matches('?'), n, e));
    }
    Ok(order)
}

/// One address range [lo, hi].
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Range {
    pub lo: i64,
    pub hi: i64,
    /// An open range ("start" alone): may grow upwards without limit.
    pub open: bool,
}

/// Split at top-level commas.
fn top_split(s: &str, sep: char) -> Vec<String> {
    let mut out = Vec::new();
    let mut depth = 0;
    let mut cur = String::new();
    for ch in s.chars() {
        match ch {
            '(' | '[' => depth += 1,
            ')' | ']' => depth -= 1,
            _ => {}
        }
        if ch == sep && depth == 0 {
            out.push(std::mem::take(&mut cur));
        } else {
            cur.push(ch);
        }
    }
    out.push(cur);
    out
}

/// Find the top-level '-' that separates the start and end of a range.
fn range_dash(s: &str) -> Option<usize> {
    let mut depth = 0;
    for (i, ch) in s.char_indices() {
        match ch {
            '(' | '[' => depth += 1,
            ')' | ']' => depth -= 1,
            '-' if depth == 0 && i > 0 => return Some(i),
            _ => {}
        }
    }
    None
}

/// Parse a range list such as `08-7F`, `_CODE_START-_CODE_END,0x18000-0x1FFFF`, `40` or
/// `[a-b]*n+inc`.
pub fn ranges<E: Env>(s: &str, env: &mut E) -> Result<Vec<Range>, String> {
    let mut out = Vec::new();
    for item in top_split(s, ',') {
        let item = item.trim();
        if item.is_empty() {
            continue;
        }
        let item = item.strip_prefix("CODE:").unwrap_or(item);
        if let Some(inner) = item.strip_prefix('[') {
            // [a-b]*n+inc  or [a-b]/inc
            let close = inner.find(']').ok_or("Missing ] in range")?;
            let body = &inner[..close];
            let rest = &inner[close + 1..];
            let mut count = 1i64;
            let mut inc = 0i64;
            if let Some(r) = rest.strip_prefix('*') {
                let (c, i2) = match r.find('+') {
                    Some(p) => (&r[..p], Some(&r[p + 1..])),
                    None => (r, None),
                };
                count = eval(c, env)?;
                if let Some(x) = i2 {
                    inc = eval(x, env)?;
                }
            }
            let d = range_dash(body).ok_or("Bad range")?;
            let lo = eval(&body[..d], env)?;
            let hi = eval(&body[d + 1..], env)?;
            if inc == 0 {
                inc = hi - lo + 1;
            }
            for k in 0..count {
                out.push(Range { lo: lo + k * inc, hi: hi + k * inc, open: false });
            }
            continue;
        }
        if let Some(sz) = item.find(":+") {
            let lo = eval(&item[..sz], env)?;
            let n = eval(&item[sz + 2..], env)?;
            out.push(Range { lo, hi: lo + n - 1, open: false });
            continue;
        }
        match range_dash(item) {
            Some(d) => {
                let lo = eval(&item[..d], env)?;
                let hi = eval(&item[d + 1..], env)?;
                out.push(Range { lo, hi, open: false });
            }
            None => {
                let lo = eval(item, env)?;
                out.push(Range { lo, hi: 0xFFFF_FFFF, open: true });
            }
        }
    }
    Ok(out)
}

/// A -M translation: logical ranges, each mapped to a physical start.
pub fn mapping<E: Env>(text: &str, env: &mut E) -> Result<Vec<(Range, i64)>, String> {
    let (lhs, rhs) = text.rsplit_once('=').ok_or("Faulty -M option")?;
    let logical = ranges(lhs, env)?;
    let mut dest = eval(rhs, env)?;
    let mut out = Vec::new();
    for r in logical {
        out.push((r, dest));
        dest += r.hi - r.lo + 1;
    }
    Ok(out)
}
