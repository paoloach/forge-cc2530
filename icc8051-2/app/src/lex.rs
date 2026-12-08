//! Preprocessing tokens.

use std::rc::Rc;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TK {
    Ident,
    Num,
    Char,
    Str,
    Punct,
    Other,
    Newline,
    Eof,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Loc {
    pub file: u32,
    pub line: u32,
    pub col: u32,
}

#[derive(Clone, Debug)]
pub struct Tok {
    pub kind: TK,
    pub text: Rc<str>,
    pub space: bool,
    pub bol: bool,
    pub noexpand: bool,
    pub loc: Loc,
}

impl Tok {
    pub fn new(kind: TK, text: &str, loc: Loc) -> Tok {
        Tok { kind, text: Rc::from(text), space: false, bol: false, noexpand: false, loc }
    }
    pub fn is(&self, s: &str) -> bool {
        (self.kind == TK::Punct || self.kind == TK::Ident) && &*self.text == s
    }
}

const PUNCTS: [&str; 49] = [
    "%:%:", "...", "<<=", ">>=", "->", "++", "--", "<<", ">>", "<=", ">=", "==", "!=", "&&", "||",
    "*=", "/=", "%=", "+=", "-=", "&=", "^=", "|=", "##", "<:", ":>", "<%", "%>", "%:", "::",
    "[", "]", "(", ")", "{", "}", ".", "&", "*", "+", "-", "~", "!", "/", "%", "<", ">", "^", "|",
];
const PUNCTS1: [&str; 8] = ["?", ":", ";", "=", ",", "#", "@", "$"];

/// Lex a whole file into tokens (with Newline tokens at line ends).
pub fn lex(src: &str, file: u32) -> Vec<Tok> {
    // Logical characters with their physical line/column, line splices removed.
    let raw: Vec<char> = src.chars().collect();
    let mut chars: Vec<(char, u32, u32)> = Vec::with_capacity(raw.len());
    let (mut line, mut col) = (1u32, 1u32);
    let mut i = 0;
    while i < raw.len() {
        let c = raw[i];
        if c == '\\' {
            let mut j = i + 1;
            while j < raw.len() && (raw[j] == ' ' || raw[j] == '\t') {
                j += 1;
            }
            if j < raw.len() && (raw[j] == '\n' || raw[j] == '\r') {
                if raw[j] == '\r' && j + 1 < raw.len() && raw[j + 1] == '\n' {
                    j += 1;
                }
                i = j + 1;
                line += 1;
                col = 1;
                continue;
            }
        }
        if c == '\r' {
            if i + 1 < raw.len() && raw[i + 1] == '\n' {
                i += 1;
                continue;
            }
            chars.push(('\n', line, col));
            line += 1;
            col = 1;
            i += 1;
            continue;
        }
        chars.push((c, line, col));
        if c == '\n' {
            line += 1;
            col = 1;
        } else {
            col += 1;
        }
        i += 1;
    }
    let n = chars.len();
    let at = |k: usize| -> char { if k < n { chars[k].0 } else { '\0' } };
    let mut out = Vec::new();
    let mut k = 0;
    let mut space = false;
    let mut bol = true;
    while k < n {
        let c = at(k);
        let loc = Loc { file, line: chars[k].1, col: chars[k].2 };
        if c == '\n' {
            let mut t = Tok::new(TK::Newline, "\n", loc);
            t.bol = bol;
            out.push(t);
            bol = true;
            space = false;
            k += 1;
            continue;
        }
        if c == ' ' || c == '\t' || c == '\x0c' || c == '\x0b' {
            space = true;
            k += 1;
            continue;
        }
        if c == '/' && at(k + 1) == '/' {
            while k < n && at(k) != '\n' {
                k += 1;
            }
            space = true;
            continue;
        }
        if c == '/' && at(k + 1) == '*' {
            k += 2;
            while k < n && !(at(k) == '*' && at(k + 1) == '/') {
                k += 1;
            }
            k += 2;
            space = true;
            continue;
        }
        let start = k;
        let kind;
        if c.is_ascii_alphabetic() || c == '_' || (c as u32) > 127 {
            // Wide/prefixed literals.
            if (c == 'L' || c == 'u' || c == 'U') && (at(k + 1) == '\'' || at(k + 1) == '"') {
                k += 1;
                let q = at(k);
                k = skip_quoted(&chars, k, q);
                kind = if q == '"' { TK::Str } else { TK::Char };
            } else if c == 'u' && at(k + 1) == '8' && at(k + 2) == '"' {
                k = skip_quoted(&chars, k + 2, '"');
                kind = TK::Str;
            } else {
                while k < n && (at(k).is_ascii_alphanumeric() || at(k) == '_' || (at(k) as u32) > 127) {
                    k += 1;
                }
                kind = TK::Ident;
            }
        } else if c.is_ascii_digit() || (c == '.' && at(k + 1).is_ascii_digit()) {
            k += 1;
            loop {
                let d = at(k);
                if (d == '+' || d == '-') && matches!(at(k - 1), 'e' | 'E' | 'p' | 'P') {
                    k += 1;
                } else if d.is_ascii_alphanumeric() || d == '.' || d == '_' {
                    k += 1;
                } else {
                    break;
                }
            }
            kind = TK::Num;
        } else if c == '"' || c == '\'' {
            k = skip_quoted(&chars, k, c);
            kind = if c == '"' { TK::Str } else { TK::Char };
        } else {
            let mut matched = 0;
            for p in PUNCTS.iter() {
                let pc: Vec<char> = p.chars().collect();
                if (0..pc.len()).all(|j| at(k + j) == pc[j]) {
                    matched = pc.len();
                    break;
                }
            }
            if matched == 0 && PUNCTS1.iter().any(|p| p.starts_with(c)) {
                matched = 1;
            }
            if matched > 0 {
                k += matched;
                kind = TK::Punct;
            } else {
                k += 1;
                kind = TK::Other;
            }
        }
        let text: String = chars[start..k.min(n)].iter().map(|x| x.0).collect();
        let text = match text.as_str() {
            "<:" => "[".to_string(),
            ":>" => "]".to_string(),
            "<%" => "{".to_string(),
            "%>" => "}".to_string(),
            "%:" => "#".to_string(),
            "%:%:" => "##".to_string(),
            _ => text,
        };
        let mut t = Tok::new(kind, &text, loc);
        t.space = space;
        t.bol = bol;
        out.push(t);
        space = false;
        bol = false;
    }
    let mut nl = Tok::new(TK::Newline, "\n", Loc { file, line, col });
    nl.bol = bol;
    out.push(nl);
    out
}

fn skip_quoted(chars: &[(char, u32, u32)], mut k: usize, q: char) -> usize {
    k += 1;
    while k < chars.len() && chars[k].0 != q && chars[k].0 != '\n' {
        if chars[k].0 == '\\' {
            k += 1;
        }
        k += 1;
    }
    if k < chars.len() && chars[k].0 == q {
        k += 1;
    }
    k
}

/// Decode the body of a string or character literal (without quotes or prefix) into bytes.
pub fn unescape(body: &str) -> Vec<u32> {
    let c: Vec<char> = body.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < c.len() {
        if c[i] != '\\' {
            out.push(c[i] as u32);
            i += 1;
            continue;
        }
        i += 1;
        if i >= c.len() {
            break;
        }
        let e = c[i];
        i += 1;
        let v = match e {
            'n' => 10,
            't' => 9,
            'r' => 13,
            'a' => 7,
            'b' => 8,
            'f' => 12,
            'v' => 11,
            '0'..='7' => {
                let mut v = e.to_digit(8).unwrap();
                let mut cnt = 1;
                while cnt < 3 && i < c.len() && c[i].is_digit(8) {
                    v = v * 8 + c[i].to_digit(8).unwrap();
                    i += 1;
                    cnt += 1;
                }
                v
            }
            'x' => {
                let mut v = 0u32;
                while i < c.len() && c[i].is_ascii_hexdigit() {
                    v = v.wrapping_mul(16) + c[i].to_digit(16).unwrap();
                    i += 1;
                }
                v
            }
            other => other as u32,
        };
        out.push(v);
    }
    out
}

/// The value of a character constant token (`'a'`, `'\n'`, `L'x'`).
pub fn char_value(text: &str) -> i64 {
    let t = text.trim_start_matches(['L', 'u', 'U']);
    let body = &t[1..t.len().saturating_sub(1).max(1)];
    let v = unescape(body);
    let mut r: i64 = 0;
    for b in v {
        r = (r << 8) | (b as i64 & 0xff);
    }
    r
}

/// Parse an integer literal: value, unsigned suffix, long suffix.
pub fn parse_int(s: &str) -> Option<(u64, bool, bool)> {
    let lower = s.to_ascii_lowercase();
    let mut body = lower.as_str();
    let mut unsigned = false;
    let mut long = false;
    loop {
        if let Some(b) = body.strip_suffix('u') {
            unsigned = true;
            body = b;
        } else if let Some(b) = body.strip_suffix('l') {
            long = true;
            body = b;
        } else {
            break;
        }
    }
    let v = if let Some(h) = body.strip_prefix("0x") {
        u64::from_str_radix(h, 16).ok()?
    } else if let Some(b) = body.strip_prefix("0b") {
        u64::from_str_radix(b, 2).ok()?
    } else if body.len() > 1 && body.starts_with('0') {
        u64::from_str_radix(&body[1..], 8).ok()?
    } else {
        body.parse::<u64>().ok()?
    };
    Some((v, unsigned, long))
}
