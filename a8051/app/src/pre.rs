//! C-style preprocessor (#include, #define, #if ...) and assembler macros (MACRO ... ENDM).

use crate::expr;
use std::collections::HashMap;
use std::path::{Path, PathBuf};

#[derive(Clone, Debug)]
pub struct SrcLine {
    /// text after preprocessing and comment removal
    pub text: String,
    /// the line as written (for messages)
    pub raw: String,
    /// index into `Pre::files`
    pub file: usize,
    pub line: usize,
}

#[derive(Clone, Debug)]
pub struct Define {
    pub params: Option<Vec<String>>,
    pub body: String,
}

pub struct FileInfo {
    pub path: String,
    pub mtime: Option<std::time::SystemTime>,
}

pub struct Pre {
    pub files: Vec<FileInfo>,
    pub defines: HashMap<String, Define>,
    /// built-in names that are not listed in the object
    pub builtin: Vec<String>,
    pub include_dirs: Vec<PathBuf>,
    pub system_dirs: Vec<PathBuf>,
    pub out: Vec<SrcLine>,
    pub errors: Vec<(usize, usize, String)>,
    in_comment: bool,
    in_macro_def: bool,
}

fn latin1_string(b: &[u8]) -> String {
    b.iter().map(|&c| c as char).collect()
}

/// Remove /* */ comments (tracking state across lines), `//` comments and `;` comments.
fn strip_comments(l: &str, in_comment: &mut bool) -> String {
    let c: Vec<char> = l.chars().collect();
    let mut out = String::new();
    let mut i = 0;
    let mut q: Option<char> = None;
    while i < c.len() {
        if *in_comment {
            if c[i] == '*' && i + 1 < c.len() && c[i + 1] == '/' {
                *in_comment = false;
                i += 2;
                out.push(' ');
                continue;
            }
            i += 1;
            continue;
        }
        if let Some(qq) = q {
            if c[i] == qq {
                q = None;
            }
            out.push(c[i]);
            i += 1;
            continue;
        }
        if c[i] == '"' || c[i] == '`' || (c[i] == '\'' && !prev_is_ident(&out)) {
            q = Some(c[i]);
            out.push(c[i]);
            i += 1;
            continue;
        }
        if c[i] == ';' {
            break;
        }
        if c[i] == '/' && i + 1 < c.len() && c[i + 1] == '*' {
            *in_comment = true;
            i += 2;
            continue;
        }
        if c[i] == '/' && i + 1 < c.len() && c[i + 1] == '/' {
            break;
        }
        out.push(c[i]);
        i += 1;
    }
    out
}

fn prev_is_ident(s: &str) -> bool {
    s.chars().last().map(|c| c.is_ascii_alphanumeric()).unwrap_or(false)
}

impl Pre {
    pub fn new(defines: &[(String, String)], include_dirs: Vec<PathBuf>, system_dirs: Vec<PathBuf>) -> Pre {
        let mut d = HashMap::new();
        for (k, v) in defines {
            d.insert(k.clone(), Define { params: None, body: v.clone() });
        }
        let builtin = vec!["__IAR_SYSTEMS_ASM__".to_string(), "__A8051__".to_string()];
        for b in &builtin {
            d.insert(b.clone(), Define { params: None, body: "1".into() });
        }
        Pre {
            files: vec![],
            defines: d,
            builtin,
            include_dirs,
            system_dirs,
            out: vec![],
            errors: vec![],
            in_comment: false,
            in_macro_def: false,
        }
    }

    /// Object-like macros, sorted by name (as listed in debug objects).
    pub fn listed_defines(&self) -> Vec<(String, String)> {
        let mut v: Vec<(String, String)> = self
            .defines
            .iter()
            .filter(|(k, d)| d.params.is_none() && !self.builtin.contains(k))
            .map(|(k, d)| (k.clone(), d.body.clone()))
            .collect();
        v.sort();
        v
    }

    pub fn run_file(&mut self, path: &Path, display: String) -> Result<(), String> {
        let data = std::fs::read(path).map_err(|_| format!("Cannot open file \"{}\"", display))?;
        let mtime = std::fs::metadata(path).and_then(|m| m.modified()).ok();
        let idx = self.files.len();
        self.files.push(FileInfo { path: display, mtime });
        let text = latin1_string(&data);
        let mut lines: Vec<&str> = text.split('\n').collect();
        if text.ends_with('\n') {
            lines.pop();
        }
        // stack of (active, any branch taken, parent active)
        let mut cond: Vec<(bool, bool)> = Vec::new();
        let dir = path.parent().map(|p| p.to_path_buf()).unwrap_or_default();
        let mut i = 0;
        while i < lines.len() {
            let ln = i + 1;
            let mut raw = lines[i].strip_suffix('\r').unwrap_or(lines[i]).to_string();
            i += 1;
            let active = cond.iter().all(|c| c.0);
            let was_comment = self.in_comment;
            let mut stripped = strip_comments(&raw, &mut self.in_comment);
            // line continuation for preprocessor lines
            let t = stripped.trim_start().to_string();
            if t.starts_with('#') && !was_comment {
                while stripped.trim_end().ends_with('\\') && i < lines.len() {
                    let s = stripped.trim_end();
                    stripped = s[..s.len() - 1].to_string();
                    let nx = lines[i].strip_suffix('\r').unwrap_or(lines[i]);
                    raw.push_str(nx);
                    stripped.push(' ');
                    stripped.push_str(&strip_comments(nx, &mut self.in_comment));
                    i += 1;
                }
                let t = stripped.trim_start()[1..].trim_start().to_string();
                let (kw, rest) = match t.find(|c: char| !c.is_ascii_alphanumeric() && c != '_') {
                    Some(p) => (t[..p].to_string(), t[p..].trim().to_string()),
                    None => (t.clone(), String::new()),
                };
                match kw.as_str() {
                    "if" | "ifdef" | "ifndef" => {
                        let v = if !active {
                            false
                        } else if kw == "if" {
                            self.eval_cond(&rest, idx, ln)
                        } else {
                            let name = rest.split_whitespace().next().unwrap_or("");
                            let d = self.defines.contains_key(name);
                            if kw == "ifdef" {
                                d
                            } else {
                                !d
                            }
                        };
                        cond.push((v && active, v || !active));
                        // store whether parent active in the 'taken' slot when inactive parent
                    }
                    "elif" => {
                        let parent = cond.len() < 2 || cond[..cond.len() - 1].iter().all(|c| c.0);
                        if let Some(top) = cond.last().cloned() {
                            let v = parent && !top.1 && self.eval_cond(&rest, idx, ln);
                            let l = cond.len() - 1;
                            cond[l] = (v, top.1 || v);
                        }
                    }
                    "else" => {
                        let parent = cond.len() < 2 || cond[..cond.len() - 1].iter().all(|c| c.0);
                        if let Some(top) = cond.last().cloned() {
                            let l = cond.len() - 1;
                            cond[l] = (parent && !top.1, true);
                        }
                    }
                    "endif" => {
                        cond.pop();
                    }
                    _ if !active => {}
                    "define" => {
                        let r = rest.as_str();
                        let e = r.find(|c: char| !(c.is_ascii_alphanumeric() || c == '_' || c == '?')).unwrap_or(r.len());
                        let name = r[..e].to_string();
                        let after = &r[e..];
                        if after.starts_with('(') {
                            let close = after.find(')').unwrap_or(after.len() - 1);
                            let params: Vec<String> =
                                after[1..close].split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect();
                            self.defines.insert(name, Define { params: Some(params), body: after[close + 1..].trim().to_string() });
                        } else {
                            self.defines.insert(name, Define { params: None, body: after.trim().to_string() });
                        }
                    }
                    "undef" => {
                        let name = rest.split_whitespace().next().unwrap_or("").to_string();
                        self.defines.remove(&name);
                    }
                    "include" => {
                        let r = rest.trim();
                        let (name, sys) = if r.starts_with('<') {
                            (r[1..r.find('>').unwrap_or(r.len())].to_string(), true)
                        } else {
                            let r2 = r.trim_matches('"');
                            (r2.to_string(), false)
                        };
                        let mut cands: Vec<PathBuf> = Vec::new();
                        if !sys {
                            cands.push(dir.join(&name));
                        }
                        for d in self.include_dirs.iter().chain(self.system_dirs.iter()) {
                            cands.push(d.join(&name));
                        }
                        match cands.into_iter().find(|p| p.is_file()) {
                            Some(p) => {
                                let disp = display_path(&p);
                                let save = self.in_comment;
                                self.in_comment = false;
                                self.run_file(&p, disp)?;
                                self.in_comment = save;
                            }
                            None => {
                                return Err(format!("Cannot open include file \"{}\"", name));
                            }
                        }
                    }
                    "error" => {
                        if self.in_macro_def {
                            self.out.push(SrcLine { text: format!(" #error {}", rest), raw, file: idx, line: ln });
                        } else {
                            self.errors.push((idx, ln, format!("#error {}", rest)))
                        }
                    }
                    _ => {}
                }
                continue;
            }
            if !active {
                continue;
            }
            let text = self.expand(&stripped, 0);
            {
                let words: Vec<String> = text.split_whitespace().take(2).map(|w| w.to_ascii_uppercase()).collect();
                if words.iter().any(|w| w == "MACRO") && !text.starts_with(char::is_whitespace) {
                    self.in_macro_def = true;
                } else if words.first().map(|w| w == "ENDM" || w == "ENDMAC").unwrap_or(false) {
                    self.in_macro_def = false;
                }
            }
            self.out.push(SrcLine { text, raw, file: idx, line: ln });
        }
        Ok(())
    }

    fn eval_cond(&mut self, s: &str, file: usize, line: usize) -> bool {
        // replace defined(X) / defined X first
        let mut t = String::new();
        let c: Vec<char> = s.chars().collect();
        let mut i = 0;
        while i < c.len() {
            if c[i].is_ascii_alphabetic() || c[i] == '_' {
                let st = i;
                while i < c.len() && (c[i].is_ascii_alphanumeric() || c[i] == '_') {
                    i += 1;
                }
                let w: String = c[st..i].iter().collect();
                if w == "defined" {
                    let mut j = i;
                    while j < c.len() && c[j].is_whitespace() {
                        j += 1;
                    }
                    let paren = j < c.len() && c[j] == '(';
                    if paren {
                        j += 1;
                    }
                    while j < c.len() && c[j].is_whitespace() {
                        j += 1;
                    }
                    let ns = j;
                    while j < c.len() && (c[j].is_ascii_alphanumeric() || c[j] == '_') {
                        j += 1;
                    }
                    let name: String = c[ns..j].iter().collect();
                    if paren {
                        while j < c.len() && c[j] != ')' {
                            j += 1;
                        }
                        j += 1;
                    }
                    t.push_str(if self.defines.contains_key(&name) { " 1 " } else { " 0 " });
                    i = j;
                } else {
                    t.push_str(&w);
                }
                continue;
            }
            t.push(c[i]);
            i += 1;
        }
        let e = self.expand(&t, 0);
        // remaining identifiers are 0
        let toks = match expr::tokenize(&e) {
            Ok(t) => t,
            Err(_) => {
                self.errors.push((file, line, "Invalid syntax".into()));
                return false;
            }
        };
        let toks: Vec<expr::Tok> =
            toks.into_iter().map(|t| if let expr::Tok::Ident(_) = t { expr::Tok::Num(0) } else { t }).collect();
        let mut p = expr::Parser::new(&toks);
        match p.expr() {
            Ok(a) => eval_const(&a) != 0,
            Err(_) => {
                self.errors.push((file, line, "Invalid syntax".into()));
                false
            }
        }
    }

    /// Replace macro names in a line.
    pub fn expand(&self, s: &str, depth: usize) -> String {
        if depth > 32 || self.defines.is_empty() {
            return s.to_string();
        }
        let c: Vec<char> = s.chars().collect();
        let mut out = String::new();
        let mut i = 0;
        let mut changed = false;
        let mut q: Option<char> = None;
        while i < c.len() {
            let ch = c[i];
            if let Some(qq) = q {
                out.push(ch);
                if ch == qq {
                    q = None;
                }
                i += 1;
                continue;
            }
            if ch == '"' || ch == '`' {
                q = Some(ch);
                out.push(ch);
                i += 1;
                continue;
            }
            if ch.is_ascii_digit() {
                while i < c.len() && c[i].is_ascii_alphanumeric() {
                    out.push(c[i]);
                    i += 1;
                }
                continue;
            }
            if ch.is_ascii_alphabetic() || ch == '_' || ch == '?' {
                let st = i;
                while i < c.len() && (c[i].is_ascii_alphanumeric() || c[i] == '_' || c[i] == '?') {
                    i += 1;
                }
                let w: String = c[st..i].iter().collect();
                match self.defines.get(&w) {
                    Some(d) if d.params.is_none() => {
                        out.push_str(&d.body);
                        changed = true;
                    }
                    Some(d) => {
                        let mut j = i;
                        while j < c.len() && c[j].is_whitespace() {
                            j += 1;
                        }
                        if j < c.len() && c[j] == '(' {
                            // collect arguments
                            let mut depth2 = 0;
                            let mut args = vec![String::new()];
                            j += 1;
                            while j < c.len() {
                                let a = c[j];
                                if a == '(' {
                                    depth2 += 1;
                                } else if a == ')' {
                                    if depth2 == 0 {
                                        break;
                                    }
                                    depth2 -= 1;
                                } else if a == ',' && depth2 == 0 {
                                    args.push(String::new());
                                    j += 1;
                                    continue;
                                }
                                args.last_mut().unwrap().push(a);
                                j += 1;
                            }
                            let params = d.params.as_ref().unwrap();
                            let body = subst_params(&d.body, params, &args);
                            out.push_str(&body);
                            i = j + 1;
                            changed = true;
                        } else {
                            out.push_str(&w);
                        }
                    }
                    None => out.push_str(&w),
                }
                continue;
            }
            out.push(ch);
            i += 1;
        }
        if changed {
            self.expand(&out, depth + 1)
        } else {
            out
        }
    }
}

fn subst_params(body: &str, params: &[String], args: &[String]) -> String {
    let c: Vec<char> = body.chars().collect();
    let mut out = String::new();
    let mut i = 0;
    while i < c.len() {
        if c[i].is_ascii_alphabetic() || c[i] == '_' {
            let st = i;
            while i < c.len() && (c[i].is_ascii_alphanumeric() || c[i] == '_') {
                i += 1;
            }
            let w: String = c[st..i].iter().collect();
            match params.iter().position(|p| *p == w) {
                Some(k) => out.push_str(args.get(k).map(|s| s.trim()).unwrap_or("")),
                None => out.push_str(&w),
            }
            continue;
        }
        out.push(c[i]);
        i += 1;
    }
    out
}

pub fn eval_const(a: &expr::Ast) -> i64 {
    use expr::Ast::*;
    match a {
        Num(n) => *n,
        Un(op, x) => {
            let v = eval_const(x);
            match *op {
                "-" => -v,
                "~" => !v,
                "!" => (v == 0) as i64,
                _ => v,
            }
        }
        Bin(op, x, y) => match expr::fold_bin(op, expr::Val::Abs(eval_const(x)), expr::Val::Abs(eval_const(y))) {
            expr::Val::Abs(v) => v,
            _ => 0,
        },
        _ => 0,
    }
}

pub fn display_path(p: &Path) -> String {
    let abs = if p.is_absolute() {
        p.to_path_buf()
    } else {
        std::env::current_dir().map(|d| d.join(p)).unwrap_or_else(|_| p.to_path_buf())
    };
    // normalise . and .. without touching the file system (keeps the spelling used)
    let mut parts: Vec<std::path::Component> = Vec::new();
    for c in abs.components() {
        match c {
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                if matches!(parts.last(), Some(std::path::Component::Normal(_))) {
                    parts.pop();
                }
            }
            c => parts.push(c),
        }
    }
    let pb: PathBuf = parts.iter().collect();
    pb.display().to_string()
}

/// Assembler macros: NAME MACRO [params] ... ENDM, called as `NAME`, `NAME()` or `NAME a, b`.
pub fn expand_asm_macros(lines: Vec<SrcLine>) -> Vec<SrcLine> {
    struct M {
        params: Vec<String>,
        body: Vec<SrcLine>,
    }
    let mut macros: HashMap<String, M> = HashMap::new();
    let mut out = Vec::new();
    let mut lines = lines;
    let mut i = 0;
    let mut expansions = 0usize;
    let first_word = |s: &str| -> (String, String) {
        let t = s.trim();
        match t.find(char::is_whitespace) {
            Some(p) => (t[..p].to_string(), t[p..].trim().to_string()),
            None => (t.to_string(), String::new()),
        }
    };
    while i < lines.len() {
        let l = &lines[i];
        let t = l.text.clone();
        // definition: label MACRO params
        if !t.starts_with(|c: char| c.is_whitespace()) && !t.trim().is_empty() {
            let (name, rest) = first_word(&t);
            let name = name.trim_end_matches(':').to_string();
            let (kw, params) = first_word(&rest);
            if kw.eq_ignore_ascii_case("MACRO") {
                let params: Vec<String> =
                    params.split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect();
                let mut body = Vec::new();
                i += 1;
                while i < lines.len() {
                    let (k2, _) = first_word(&lines[i].text);
                    if k2.eq_ignore_ascii_case("ENDM") || k2.eq_ignore_ascii_case("ENDMAC") {
                        break;
                    }
                    body.push(lines[i].clone());
                    i += 1;
                }
                macros.insert(name, M { params, body });
                i += 1;
                continue;
            }
        }
        // call
        let (w, rest) = first_word(&t);
        let call = w.trim_end_matches("()").to_string();
        if t.starts_with(|c: char| c.is_whitespace()) {
            if let Some(m) = macros.get(&call) {
                let args: Vec<String> = if w.ends_with("()") || rest.is_empty() {
                    vec![]
                } else {
                    rest.split(',').map(|s| s.trim().to_string()).collect()
                };
                let mut new_lines = Vec::new();
                for bl in &m.body {
                    let mut text = bl.text.clone();
                    for (k, p) in m.params.iter().enumerate() {
                        let a = args.get(k).cloned().unwrap_or_default();
                        text = text.replace(&format!("\\{}", k + 1), &a);
                        if !p.is_empty() {
                            text = replace_word(&text, p, &a);
                        }
                    }
                    for k in 0..9 {
                        let a = args.get(k).cloned().unwrap_or_default();
                        text = text.replace(&format!("\\{}", k + 1), &a);
                    }
                    new_lines.push(SrcLine { text, raw: l.raw.clone(), file: l.file, line: l.line });
                }
                expansions += 1;
                if expansions < 100_000 {
                    // expanded lines are read again, so macros may call macros
                    lines.splice(i..i + 1, new_lines);
                } else {
                    i += 1;
                }
                continue;
            }
        }
        out.push(l.clone());
        i += 1;
    }
    out
}

fn replace_word(s: &str, w: &str, by: &str) -> String {
    let mut out = String::new();
    let c: Vec<char> = s.chars().collect();
    let mut i = 0;
    while i < c.len() {
        if c[i].is_ascii_alphabetic() || c[i] == '_' || c[i] == '?' {
            let st = i;
            while i < c.len() && (c[i].is_ascii_alphanumeric() || c[i] == '_' || c[i] == '?') {
                i += 1;
            }
            let word: String = c[st..i].iter().collect();
            out.push_str(if word == w { by } else { &word });
            continue;
        }
        out.push(c[i]);
        i += 1;
    }
    out
}
