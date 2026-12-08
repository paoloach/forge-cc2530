//! Expressions: tokenizer, parser and the value model used for relocations.

#[derive(Clone, Debug, PartialEq)]
pub enum Tok {
    Num(i64),
    Ident(String),
    Str(String),
    Op(&'static str),
    LParen,
    RParen,
    Comma,
    Hash,
    At,
    Slash, // also division
}

pub fn is_ident_start(c: char) -> bool {
    c.is_ascii_alphabetic() || c == '_' || c == '?' || c == '$'
}
pub fn is_ident_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_' || c == '?' || c == '$'
}

pub fn parse_number(s: &str) -> Option<i64> {
    let l = s.to_ascii_lowercase();
    if let Some(h) = l.strip_prefix("0x") {
        return i64::from_str_radix(h, 16).ok();
    }
    if l.ends_with('h') {
        return i64::from_str_radix(&l[..l.len() - 1], 16).ok();
    }
    if let Some(b) = l.strip_prefix("0b") {
        if let Ok(v) = i64::from_str_radix(b, 2) {
            return Some(v);
        }
    }
    if l.ends_with('b') && l[..l.len() - 1].chars().all(|c| c == '0' || c == '1') {
        return i64::from_str_radix(&l[..l.len() - 1], 2).ok();
    }
    if l.ends_with('q') || l.ends_with('o') {
        return i64::from_str_radix(&l[..l.len() - 1], 8).ok();
    }
    if l.ends_with('d') && l[..l.len() - 1].chars().all(|c| c.is_ascii_digit()) {
        return l[..l.len() - 1].parse().ok();
    }
    l.parse().ok()
}

pub fn tokenize(s: &str) -> Result<Vec<Tok>, String> {
    let c: Vec<char> = s.chars().collect();
    let mut i = 0;
    let mut out = Vec::new();
    while i < c.len() {
        let ch = c[i];
        if ch.is_whitespace() {
            i += 1;
            continue;
        }
        if ch == '`' {
            let st = i + 1;
            i += 1;
            while i < c.len() && c[i] != '`' {
                i += 1;
            }
            out.push(Tok::Ident(c[st..i].iter().collect()));
            i += 1;
            continue;
        }
        if ch == '"' || ch == '\'' {
            let q = ch;
            let mut v = String::new();
            i += 1;
            while i < c.len() {
                if c[i] == q {
                    if i + 1 < c.len() && c[i + 1] == q {
                        v.push(q);
                        i += 2;
                        continue;
                    }
                    break;
                }
                if c[i] == '\\' && i + 1 < c.len() {
                    i += 1;
                    let e = match c[i] {
                        'n' => '\n',
                        't' => '\t',
                        'r' => '\r',
                        '0' => '\0',
                        o => o,
                    };
                    v.push(e);
                    i += 1;
                    continue;
                }
                v.push(c[i]);
                i += 1;
            }
            i += 1;
            if q == '\'' && v.chars().count() <= 4 && !v.is_empty() {
                let mut n: i64 = 0;
                for b in v.chars() {
                    n = (n << 8) | (b as i64 & 0xff);
                }
                out.push(Tok::Num(n));
            } else {
                out.push(Tok::Str(v));
            }
            continue;
        }
        if ch.is_ascii_digit() {
            let st = i;
            while i < c.len() && (c[i].is_ascii_alphanumeric()) {
                i += 1;
            }
            let t: String = c[st..i].iter().collect();
            out.push(Tok::Num(parse_number(&t).ok_or_else(|| format!("bad number {}", t))?));
            continue;
        }
        if is_ident_start(ch) {
            let st = i;
            while i < c.len() && is_ident_char(c[i]) {
                i += 1;
            }
            out.push(Tok::Ident(c[st..i].iter().collect()));
            continue;
        }
        let two: String = c[i..(i + 2).min(c.len())].iter().collect();
        let op2: Option<&'static str> = match two.as_str() {
            "<<" => Some("<<"),
            ">>" => Some(">>"),
            "<=" => Some("<="),
            ">=" => Some(">="),
            "==" => Some("=="),
            "!=" => Some("!="),
            "<>" => Some("!="),
            "&&" => Some("&&"),
            "||" => Some("||"),
            _ => None,
        };
        if let Some(o) = op2 {
            out.push(Tok::Op(o));
            i += 2;
            continue;
        }
        let t = match ch {
            '(' => Tok::LParen,
            ')' => Tok::RParen,
            ',' => Tok::Comma,
            '#' => Tok::Hash,
            '@' => Tok::At,
            '/' => Tok::Slash,
            '+' => Tok::Op("+"),
            '-' => Tok::Op("-"),
            '*' => Tok::Op("*"),
            '%' => Tok::Op("%"),
            '&' => Tok::Op("&"),
            '|' => Tok::Op("|"),
            '^' => Tok::Op("^"),
            '~' => Tok::Op("~"),
            '!' => Tok::Op("!"),
            '<' => Tok::Op("<"),
            '>' => Tok::Op(">"),
            '=' => Tok::Op("=="),
            '.' => Tok::Op("."),
            ':' => Tok::Op(":"),
            _ => return Err(format!("unexpected character '{}'", ch)),
        };
        out.push(t);
        i += 1;
    }
    Ok(out)
}

#[derive(Clone, Debug)]
pub enum Ast {
    Num(i64),
    Sym(String),
    Loc, // $
    Un(&'static str, Box<Ast>),
    Bin(&'static str, Box<Ast>, Box<Ast>),
    Func(String, Box<Ast>),
}

pub struct Parser<'a> {
    pub t: &'a [Tok],
    pub p: usize,
}

const FUNCS: &[&str] = &["LOW", "HIGH", "BYTE1", "BYTE2", "BYTE3", "BYTE4", "LWRD", "HWRD", "SFB", "SFE", "SIZEOF", "NOT"];

impl<'a> Parser<'a> {
    pub fn new(t: &'a [Tok]) -> Self {
        Parser { t, p: 0 }
    }
    fn peek(&self) -> Option<&Tok> {
        self.t.get(self.p)
    }
    pub fn at_end(&self) -> bool {
        self.p >= self.t.len()
    }
    fn prec(op: &str) -> u8 {
        match op {
            "||" => 1,
            "&&" => 2,
            "|" => 3,
            "^" => 4,
            "&" => 5,
            "==" | "!=" => 6,
            "<" | ">" | "<=" | ">=" => 7,
            "<<" | ">>" => 8,
            "+" | "-" => 9,
            "*" | "/" | "%" => 10,
            _ => 0,
        }
    }
    pub fn expr(&mut self) -> Result<Ast, String> {
        self.bin(1)
    }
    fn bin(&mut self, min: u8) -> Result<Ast, String> {
        let mut l = self.unary()?;
        loop {
            let op: &'static str = match self.peek() {
                Some(Tok::Op(o)) if Self::prec(o) > 0 => o,
                Some(Tok::Slash) => "/",
                _ => break,
            };
            let pr = Self::prec(op);
            if pr < min {
                break;
            }
            self.p += 1;
            let r = self.bin(pr + 1)?;
            l = Ast::Bin(op, Box::new(l), Box::new(r));
        }
        Ok(l)
    }
    fn unary(&mut self) -> Result<Ast, String> {
        match self.peek().cloned() {
            Some(Tok::Op(o)) if o == "-" || o == "+" || o == "~" || o == "!" => {
                self.p += 1;
                let x = self.unary()?;
                Ok(if o == "+" { x } else { Ast::Un(o, Box::new(x)) })
            }
            Some(Tok::LParen) => {
                self.p += 1;
                let e = self.expr()?;
                if self.peek() != Some(&Tok::RParen) {
                    return Err("missing )".into());
                }
                self.p += 1;
                Ok(e)
            }
            Some(Tok::Num(n)) => {
                self.p += 1;
                Ok(Ast::Num(n))
            }
            Some(Tok::Ident(s)) => {
                self.p += 1;
                let up = s.to_ascii_uppercase();
                if FUNCS.contains(&up.as_str()) && self.peek() == Some(&Tok::LParen) {
                    self.p += 1;
                    let e = self.expr()?;
                    if self.peek() != Some(&Tok::RParen) {
                        return Err("missing )".into());
                    }
                    self.p += 1;
                    return Ok(Ast::Func(up, Box::new(e)));
                }
                if s == "$" {
                    return Ok(Ast::Loc);
                }
                Ok(Ast::Sym(s))
            }
            other => Err(format!("syntax error in expression near {:?}", other)),
        }
    }
}

/// A value: absolute, or something the linker must compute.
#[derive(Clone, Debug, PartialEq)]
pub enum Val {
    Abs(i64),
    Rel(u32, i64),
    Ext(u32, i64),
    Tree(Box<Node>),
}

#[derive(Clone, Debug, PartialEq)]
pub enum Node {
    Leaf(Val),
    Sfb(u32),
    Sfe(u32),
    Pcr,
    Bin(&'static str, Box<Node>, Box<Node>),
    Un(&'static str, Box<Node>),
}

impl Val {
    pub fn node(self) -> Node {
        match self {
            Val::Tree(n) => *n,
            v => Node::Leaf(v),
        }
    }
    pub fn is_abs(&self) -> Option<i64> {
        if let Val::Abs(v) = self {
            Some(*v)
        } else {
            None
        }
    }
}

pub fn fold_bin(op: &'static str, a: Val, b: Val) -> Val {
    use Val::*;
    if let (Abs(x), Abs(y)) = (&a, &b) {
        let (x, y) = (*x, *y);
        let r = match op {
            "+" => x.wrapping_add(y),
            "-" => x.wrapping_sub(y),
            "*" => x.wrapping_mul(y),
            "/" => {
                if y == 0 {
                    0
                } else {
                    x / y
                }
            }
            "%" => {
                if y == 0 {
                    0
                } else {
                    x % y
                }
            }
            "&" => x & y,
            "|" => x | y,
            "^" => x ^ y,
            "<<" => ((x as u32 as u64) << (y & 63)) as i64 as i32 as i64,
            ">>" => ((x as u32) >> (y.clamp(0, 31))) as i64,
            "==" => (x == y) as i64,
            "!=" => (x != y) as i64,
            "<" => (x < y) as i64,
            ">" => (x > y) as i64,
            "<=" => (x <= y) as i64,
            ">=" => (x >= y) as i64,
            "&&" => (x != 0 && y != 0) as i64,
            "||" => (x != 0 || y != 0) as i64,
            _ => 0,
        };
        return Abs(r);
    }
    match (op, &a, &b) {
        ("+", Rel(s, o), Abs(y)) => return Rel(*s, o + y),
        ("+", Abs(y), Rel(s, o)) => return Rel(*s, o + y),
        ("-", Rel(s, o), Abs(y)) => return Rel(*s, o - y),
        ("-", Rel(s1, o1), Rel(s2, o2)) if s1 == s2 => return Abs(o1 - o2),
        _ => {}
    }
    Tree(Box::new(Node::Bin(op, Box::new(a.node()), Box::new(b.node()))))
}

pub fn fold_un(op: &'static str, a: Val) -> Val {
    if let Val::Abs(x) = a {
        return Val::Abs(match op {
            "-" => x.wrapping_neg(),
            "~" => !x,
            "!" => (x == 0) as i64,
            _ => x,
        });
    }
    Val::Tree(Box::new(Node::Un(op, Box::new(a.node()))))
}
