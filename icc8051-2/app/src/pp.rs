//! C preprocessor: #include with the original's search order, object/function-like macros
//! (#, ##, __VA_ARGS__), conditional compilation, #pragma passing, dependency recording.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::rc::Rc;

use crate::lex::{char_value, lex, parse_int, Loc, Tok, TK};
use crate::paths;

#[derive(Clone)]
pub struct Macro {
    pub params: Option<Vec<String>>,
    pub variadic: bool,
    pub body: Vec<Tok>,
}

pub struct FileInfo {
    pub path: String,
    pub text: String,
}

struct Source {
    toks: Vec<Tok>,
    pos: usize,
    file: u32,
    dir: PathBuf,
    conds_at_entry: usize,
}

struct Ctx {
    toks: Vec<Tok>,
    pos: usize,
    mac: Option<Rc<str>>,
    barrier: bool,
}

struct Cond {
    active: bool,
    taken: bool,
    parent_active: bool,
}

pub struct Message {
    pub loc: Loc,
    pub error: bool,
    pub text: String,
}

pub struct Pp {
    pub macros: HashMap<String, Macro>,
    pub files: Vec<FileInfo>,
    sources: Vec<Source>,
    ctx: Vec<Ctx>,
    disabled: HashMap<Rc<str>, u32>,
    conds: Vec<Cond>,
    pub include_dirs: Vec<String>,
    pub sys_dirs: Vec<String>,
    once: HashSet<String>,
    /// Files opened, in first-open order (normalised absolute paths).
    pub deps: Vec<String>,
    dep_set: HashSet<String>,
    pub messages: Vec<Message>,
    pending: Vec<Tok>,
    pub counter: u32,
    pub date: String,
    pub time: String,
}

impl Pp {
    pub fn new() -> Pp {
        Pp {
            macros: HashMap::new(),
            files: Vec::new(),
            sources: Vec::new(),
            ctx: Vec::new(),
            disabled: HashMap::new(),
            conds: Vec::new(),
            include_dirs: Vec::new(),
            sys_dirs: Vec::new(),
            once: HashSet::new(),
            deps: Vec::new(),
            dep_set: HashSet::new(),
            messages: Vec::new(),
            pending: Vec::new(),
            counter: 0,
            date: String::new(),
            time: String::new(),
        }
    }

    /// Define macros from `#define` lines (the predefined set).
    pub fn define_text(&mut self, text: &str) {
        let toks = lex(text, u32::MAX);
        let mut line: Vec<Tok> = Vec::new();
        for t in toks {
            if t.kind == TK::Newline {
                if line.len() >= 2 && line[0].is("#") && &*line[1].text == "define" {
                    self.do_define(&line[2..]);
                }
                line.clear();
            } else {
                line.push(t);
            }
        }
    }

    pub fn define(&mut self, name: &str, value: Option<&str>) {
        let text = format!("#define {} {}\n", name, value.unwrap_or("1"));
        self.define_text(&text);
    }

    pub fn undef(&mut self, name: &str) {
        self.macros.remove(name);
    }

    fn add_dep(&mut self, p: &str) {
        // Windows file names are case-insensitive: "osal.h" and "OSAL.h" are one file.
        let key = if cfg!(windows) { p.to_lowercase() } else { p.to_string() };
        if self.dep_set.insert(key) {
            self.deps.push(p.to_string());
        }
    }

    pub fn push_file(&mut self, path: &Path) -> bool {
        let norm = paths::normalize(path);
        let real = match paths::find_file(path) {
            Some(r) => r,
            None => return false,
        };
        let bytes = match std::fs::read(&real) {
            Ok(b) => b,
            Err(_) => return false,
        };
        let text: String = match String::from_utf8(bytes.clone()) {
            Ok(s) => s,
            Err(_) => bytes.iter().map(|&b| b as char).collect(),
        };
        let id = self.files.len() as u32;
        let toks = lex(&text, id);
        self.files.push(FileInfo { path: norm.clone(), text });
        self.add_dep(&norm);
        let dir = PathBuf::from(&norm).parent().map(|p| p.to_path_buf()).unwrap_or_default();
        self.sources.push(Source { toks, pos: 0, file: id, dir, conds_at_entry: self.conds.len() });
        true
    }

    fn error(&mut self, loc: Loc, text: String) {
        self.messages.push(Message { loc, error: true, text });
    }

    fn active(&self) -> bool {
        self.conds.last().map_or(true, |c| c.active)
    }

    // ---------------------------------------------------------------- raw reading

    /// Next token from the expansion contexts or the current file. Returns Eof at a barrier.
    fn read(&mut self) -> Tok {
        loop {
            if let Some(c) = self.ctx.last_mut() {
                if c.pos < c.toks.len() {
                    let t = c.toks[c.pos].clone();
                    c.pos += 1;
                    return t;
                }
                if c.barrier {
                    return Tok::new(TK::Eof, "", Loc::default());
                }
                let c = self.ctx.pop().unwrap();
                if let Some(m) = c.mac {
                    if let Some(n) = self.disabled.get_mut(&m) {
                        *n -= 1;
                    }
                }
                continue;
            }
            let t = match self.read_file() {
                Some(t) => t,
                None => return Tok::new(TK::Eof, "", Loc::default()),
            };
            return t;
        }
    }

    /// Peek whether the next significant token is `(`, without consuming anything else.
    fn next_is_lparen(&mut self) -> bool {
        // Look through contexts first.
        let mut skipped_nl: Vec<Tok> = Vec::new();
        loop {
            if let Some(c) = self.ctx.last_mut() {
                if c.pos < c.toks.len() {
                    return c.toks[c.pos].is("(");
                }
                if c.barrier {
                    return false;
                }
                let c = self.ctx.pop().unwrap();
                if let Some(m) = c.mac {
                    if let Some(n) = self.disabled.get_mut(&m) {
                        *n -= 1;
                    }
                }
                continue;
            }
            // File level: newlines may separate the name and '('.
            let t = match self.read_file() {
                Some(t) => t,
                None => {
                    self.pending.extend(skipped_nl.into_iter().rev());
                    return false;
                }
            };
            if t.kind == TK::Newline {
                skipped_nl.push(t);
                continue;
            }
            let is = t.is("(");
            self.pending.push(t);
            if !is {
                // keep newlines (they matter for nothing after this point, but keep order)
            }
            return is;
        }
    }

    /// Read the next token of the current file, processing directives and skipped groups.
    fn read_file(&mut self) -> Option<Tok> {
        loop {
            if let Some(t) = self.pending.pop() {
                return Some(t);
            }
            let src = self.sources.last_mut()?;
            if src.pos >= src.toks.len() {
                let s = self.sources.pop().unwrap();
                if self.conds.len() > s.conds_at_entry {
                    let loc = Loc { file: s.file, line: 0, col: 0 };
                    self.error(loc, "the #if for this directive is missing its #endif".into());
                    self.conds.truncate(s.conds_at_entry);
                }
                if self.sources.is_empty() {
                    return None;
                }
                continue;
            }
            let t = src.toks[src.pos].clone();
            src.pos += 1;
            if t.is("#") && t.bol {
                self.directive();
                continue;
            }
            if !self.active() {
                continue;
            }
            return Some(t);
        }
    }

    fn line_tokens(&mut self) -> Vec<Tok> {
        let mut v = Vec::new();
        if let Some(src) = self.sources.last_mut() {
            while src.pos < src.toks.len() {
                let t = src.toks[src.pos].clone();
                src.pos += 1;
                if t.kind == TK::Newline {
                    break;
                }
                v.push(t);
            }
        }
        v
    }

    // ---------------------------------------------------------------- directives

    fn directive(&mut self) {
        let line = self.line_tokens();
        if line.is_empty() {
            return;
        }
        let name = line[0].text.to_string();
        let loc = line[0].loc;
        let rest = &line[1..];
        let active = self.active();
        match name.as_str() {
            "if" | "ifdef" | "ifndef" => {
                if !active {
                    self.conds.push(Cond { active: false, taken: true, parent_active: false });
                    return;
                }
                let v = match name.as_str() {
                    "ifdef" => rest.first().map_or(false, |t| self.macros.contains_key(&*t.text)),
                    "ifndef" => !rest.first().map_or(false, |t| self.macros.contains_key(&*t.text)),
                    _ => self.eval_if(rest.to_vec(), loc),
                };
                self.conds.push(Cond { active: v, taken: v, parent_active: true });
            }
            "elif" => {
                let (pa, taken) = match self.conds.last() {
                    Some(c) => (c.parent_active, c.taken),
                    None => {
                        self.error(loc, "#elif without #if".into());
                        return;
                    }
                };
                let v = if pa && !taken { self.eval_if(rest.to_vec(), loc) } else { false };
                let c = self.conds.last_mut().unwrap();
                c.active = v;
                c.taken |= v;
            }
            "else" => match self.conds.last_mut() {
                Some(c) => {
                    c.active = c.parent_active && !c.taken;
                    c.taken = true;
                }
                None => self.error(loc, "#else without #if".into()),
            },
            "endif" => {
                if self.conds.pop().is_none() {
                    self.error(loc, "#endif without #if".into());
                }
            }
            _ if !active => {}
            "define" => self.do_define(rest),
            "undef" => {
                if let Some(t) = rest.first() {
                    self.macros.remove(&*t.text);
                }
            }
            "include" | "include_next" => self.do_include(rest.to_vec(), loc),
            "pragma" => self.do_pragma(rest.to_vec(), loc),
            "error" => {
                let msg: Vec<String> = rest.iter().map(|t| t.text.to_string()).collect();
                self.error(loc, format!("#error directive: {}", msg.join(" ")));
            }
            "warning" | "line" | "ident" | "sccs" | "assert" | "unassert" => {}
            _ => {}
        }
    }

    fn do_define(&mut self, toks: &[Tok]) {
        if toks.is_empty() {
            return;
        }
        let name = toks[0].text.to_string();
        let mut i = 1;
        let mut params = None;
        let mut variadic = false;
        if i < toks.len() && toks[i].is("(") && !toks[i].space {
            let mut ps = Vec::new();
            i += 1;
            while i < toks.len() && !toks[i].is(")") {
                if toks[i].is(",") {
                    i += 1;
                    continue;
                }
                if toks[i].is("...") {
                    variadic = true;
                    ps.push("__VA_ARGS__".to_string());
                } else if i + 1 < toks.len() && toks[i + 1].is("...") {
                    variadic = true;
                    ps.push(toks[i].text.to_string());
                    i += 1;
                } else {
                    ps.push(toks[i].text.to_string());
                }
                i += 1;
            }
            i += 1;
            params = Some(ps);
        }
        let mut body: Vec<Tok> = toks[i.min(toks.len())..].to_vec();
        if let Some(f) = body.first_mut() {
            f.space = false;
        }
        self.macros.insert(name, Macro { params, variadic, body });
    }

    fn do_include(&mut self, rest: Vec<Tok>, loc: Loc) {
        let mut toks = rest;
        if toks.first().map_or(false, |t| t.kind == TK::Ident) {
            toks = self.expand_list(toks);
        }
        if toks.is_empty() {
            return;
        }
        let (name, angled) = if toks[0].kind == TK::Str {
            let t = &toks[0].text;
            (t[1..t.len() - 1].to_string(), false)
        } else if toks[0].is("<") {
            let mut s = String::new();
            for t in &toks[1..] {
                if t.is(">") {
                    break;
                }
                if t.space && !s.is_empty() {
                    s.push(' ');
                }
                s.push_str(&t.text);
            }
            (s, true)
        } else {
            self.error(loc, "expected a file name".into());
            return;
        };
        let mut cands: Vec<PathBuf> = Vec::new();
        let nname = paths::native(&name);
        if !angled {
            if let Some(src) = self.sources.last() {
                cands.push(src.dir.join(&nname));
            }
        }
        for d in &self.include_dirs {
            cands.push(PathBuf::from(paths::native(d)).join(&nname));
        }
        for d in &self.sys_dirs {
            cands.push(PathBuf::from(paths::native(d)).join(&nname));
        }
        for c in cands {
            let norm = paths::normalize(&c);
            if self.once.contains(&norm) {
                return;
            }
            if paths::find_file(&c).is_some() {
                if self.push_file(Path::new(&norm)) {
                    return;
                }
            }
        }
        self.messages.push(Message { loc, error: true, text: format!("cannot open source file \"{}\"", name) });
    }

    fn do_pragma(&mut self, rest: Vec<Tok>, loc: Loc) {
        if rest.is_empty() {
            return;
        }
        let first = rest[0].text.to_string();
        if first == "once" {
            if let Some(s) = self.sources.last() {
                let p = self.files[s.file as usize].path.clone();
                self.once.insert(p);
            }
            return;
        }
        if first.starts_with("diag_") || first == "message" || first == "system_include" {
            return;
        }
        // Pass the pragma to the parser.
        let mut b = Tok::new(TK::Other, "#pragma", loc);
        b.bol = true;
        self.pending_pragma(b, rest, loc);
    }

    fn pending_pragma(&mut self, b: Tok, rest: Vec<Tok>, loc: Loc) {
        let mut v = vec![b];
        v.extend(rest);
        v.push(Tok::new(TK::Other, "#pragma_end", loc));
        // Push in reverse onto pending (pending is a stack).
        for t in v.into_iter().rev() {
            self.pending.push(t);
        }
    }

    // ---------------------------------------------------------------- #if evaluation

    fn eval_if(&mut self, toks: Vec<Tok>, loc: Loc) -> bool {
        // Replace defined X / defined(X) first.
        let mut v = Vec::new();
        let mut i = 0;
        while i < toks.len() {
            if &*toks[i].text == "defined" && toks[i].kind == TK::Ident {
                let (name, adv) = if i + 1 < toks.len() && toks[i + 1].is("(") {
                    (toks.get(i + 2).map(|t| t.text.to_string()).unwrap_or_default(), 4)
                } else {
                    (toks.get(i + 1).map(|t| t.text.to_string()).unwrap_or_default(), 2)
                };
                let val = if self.macros.contains_key(&name) { "1" } else { "0" };
                v.push(Tok::new(TK::Num, val, toks[i].loc));
                i += adv;
                continue;
            }
            v.push(toks[i].clone());
            i += 1;
        }
        let v = self.expand_list(v);
        let mut e = IfEval { t: v, p: 0, err: false };
        let r = e.cond();
        if e.err {
            self.error(loc, "expected an expression".into());
            return false;
        }
        r.0 != 0
    }

    // ---------------------------------------------------------------- macro expansion

    /// Expand a token list completely (used for #if, #include and macro arguments).
    pub fn expand_list(&mut self, toks: Vec<Tok>) -> Vec<Tok> {
        let saved = std::mem::take(&mut self.ctx);
        self.ctx.push(Ctx { toks, pos: 0, mac: None, barrier: true });
        let mut out = Vec::new();
        loop {
            let t = self.read();
            if t.kind == TK::Eof {
                break;
            }
            if let Some(r) = self.try_expand(t) {
                out.push(r);
            }
        }
        // Pop the barrier and any leftover contexts.
        while let Some(c) = self.ctx.pop() {
            if let Some(m) = c.mac {
                if let Some(n) = self.disabled.get_mut(&m) {
                    *n -= 1;
                }
            }
        }
        self.ctx = saved;
        out
    }

    /// Next fully expanded token for the parser.
    pub fn next(&mut self) -> Tok {
        loop {
            let t = self.read();
            if t.kind == TK::Eof {
                return t;
            }
            if t.kind == TK::Newline {
                continue;
            }
            if let Some(r) = self.try_expand(t) {
                return r;
            }
        }
    }

    /// If `t` is an expandable macro name, push its expansion and return None; else return it.
    fn try_expand(&mut self, mut t: Tok) -> Option<Tok> {
        if t.kind != TK::Ident || t.noexpand {
            return Some(t);
        }
        let name = t.text.clone();
        // Built-in macros.
        match &*name {
            "__LINE__" => {
                let mut r = Tok::new(TK::Num, &t.loc.line.to_string(), t.loc);
                r.space = t.space;
                return Some(r);
            }
            "__FILE__" | "__BASE_FILE__" => {
                let f = if &*name == "__BASE_FILE__" { 0 } else { t.loc.file as usize };
                let p = self.files.get(f).map(|f| f.path.clone()).unwrap_or_default();
                let mut r = Tok::new(TK::Str, &format!("\"{}\"", p.replace('\\', "\\\\")), t.loc);
                r.space = t.space;
                return Some(r);
            }
            "__DATE__" => {
                let mut r = Tok::new(TK::Str, &format!("\"{}\"", self.date), t.loc);
                r.space = t.space;
                return Some(r);
            }
            "__TIME__" => {
                let mut r = Tok::new(TK::Str, &format!("\"{}\"", self.time), t.loc);
                r.space = t.space;
                return Some(r);
            }
            "__COUNTER__" => {
                let mut r = Tok::new(TK::Num, &self.counter.to_string(), t.loc);
                self.counter += 1;
                r.space = t.space;
                return Some(r);
            }
            "_Pragma" => {
                if self.next_is_lparen() {
                    let args = self.collect_args(1).unwrap_or_default();
                    if let Some(a) = args.first() {
                        if let Some(s) = a.iter().find(|x| x.kind == TK::Str) {
                            let body = &s.text[1..s.text.len() - 1];
                            let body = body.replace("\\\"", "\"").replace("\\\\", "\\");
                            let toks: Vec<Tok> = lex(&body, t.loc.file).into_iter().filter(|x| x.kind != TK::Newline).collect();
                            let mut v = vec![Tok::new(TK::Other, "#pragma", t.loc)];
                            v.extend(toks);
                            v.push(Tok::new(TK::Other, "#pragma_end", t.loc));
                            self.ctx.push(Ctx { toks: v, pos: 0, mac: None, barrier: false });
                        }
                    }
                    return None;
                }
                return Some(t);
            }
            _ => {}
        }
        let m = match self.macros.get(&*name) {
            Some(m) => m.clone(),
            None => return Some(t),
        };
        if self.disabled.get(&name).copied().unwrap_or(0) > 0 {
            t.noexpand = true;
            return Some(t);
        }
        let body = if let Some(params) = &m.params {
            if !self.next_is_lparen() {
                return Some(t);
            }
            let args = match self.collect_args(params.len()) {
                Some(a) => a,
                None => return Some(t),
            };
            self.substitute(&m, params, args, &t)
        } else {
            let mut b = m.body.clone();
            for x in b.iter_mut() {
                x.loc = t.loc;
                x.bol = false;
            }
            self.paste_all(b)
        };
        let mut body = body;
        if let Some(f) = body.first_mut() {
            f.space = t.space;
        }
        *self.disabled.entry(name.clone()).or_insert(0) += 1;
        self.ctx.push(Ctx { toks: body, pos: 0, mac: Some(name), barrier: false });
        None
    }

    /// Collect macro arguments after the `(` (which is the next token).
    fn collect_args(&mut self, nparams: usize) -> Option<Vec<Vec<Tok>>> {
        let lp = self.read_nonl();
        if !lp.is("(") {
            return None;
        }
        let mut args: Vec<Vec<Tok>> = vec![Vec::new()];
        let mut depth = 0;
        loop {
            let t = self.read();
            if t.kind == TK::Eof {
                return None;
            }
            if t.kind == TK::Newline {
                if let Some(a) = args.last_mut() {
                    if !a.is_empty() {
                        // newline acts as whitespace
                    }
                }
                continue;
            }
            if t.is("(") {
                depth += 1;
            } else if t.is(")") {
                if depth == 0 {
                    break;
                }
                depth -= 1;
            } else if t.is(",") && depth == 0 && args.len() < nparams.max(1) {
                args.push(Vec::new());
                continue;
            }
            args.last_mut().unwrap().push(t);
        }
        Some(args)
    }

    fn read_nonl(&mut self) -> Tok {
        loop {
            let t = self.read();
            if t.kind != TK::Newline {
                return t;
            }
        }
    }

    fn substitute(&mut self, m: &Macro, params: &[String], mut args: Vec<Vec<Tok>>, call: &Tok) -> Vec<Tok> {
        while args.len() < params.len() {
            args.push(Vec::new());
        }
        if params.is_empty() && args.len() == 1 && args[0].is_empty() {
            args.clear();
        }
        let idx = |s: &str| params.iter().position(|p| p == s);
        let body = &m.body;
        let mut expanded: HashMap<usize, Vec<Tok>> = HashMap::new();
        let mut out: Vec<Tok> = Vec::new();
        let mut i = 0;
        while i < body.len() {
            let bt = &body[i];
            // Stringify.
            if bt.is("#") && i + 1 < body.len() {
                if let Some(p) = idx(&body[i + 1].text) {
                    let s = stringify(&args[p]);
                    let mut r = Tok::new(TK::Str, &s, call.loc);
                    r.space = bt.space;
                    out.push(r);
                    i += 2;
                    continue;
                }
            }
            if bt.kind == TK::Ident {
                if let Some(p) = idx(&bt.text) {
                    let next_paste = i + 1 < body.len() && body[i + 1].is("##");
                    let prev_paste = i > 0 && body[i - 1].is("##");
                    let mut repl: Vec<Tok> = if next_paste || prev_paste {
                        args[p].clone()
                    } else {
                        if !expanded.contains_key(&p) {
                            let e = self.expand_list(args[p].clone());
                            expanded.insert(p, e);
                        }
                        expanded[&p].clone()
                    };
                    // GNU comma elision: , ## __VA_ARGS__ with empty args.
                    if prev_paste && m.variadic && p == params.len() - 1 && repl.is_empty() {
                        if out.last().map_or(false, |t| t.is("##")) {
                            out.pop();
                            if out.last().map_or(false, |t| t.is(",")) {
                                out.pop();
                            }
                        }
                        i += 1;
                        continue;
                    }
                    if repl.is_empty() && (next_paste || prev_paste) {
                        out.push(Tok::new(TK::Other, "", call.loc)); // placemarker
                    } else {
                        for (k, r) in repl.iter_mut().enumerate() {
                            r.loc = call.loc;
                            r.bol = false;
                            if k == 0 {
                                r.space = bt.space;
                            }
                        }
                        out.extend(repl);
                    }
                    i += 1;
                    continue;
                }
            }
            let mut c = bt.clone();
            c.loc = call.loc;
            c.bol = false;
            out.push(c);
            i += 1;
        }
        self.paste_all(out)
    }

    fn paste_all(&mut self, toks: Vec<Tok>) -> Vec<Tok> {
        if !toks.iter().any(|t| t.is("##")) {
            return toks.into_iter().filter(|t| !(t.kind == TK::Other && t.text.is_empty())).collect();
        }
        let mut out: Vec<Tok> = Vec::new();
        let mut i = 0;
        while i < toks.len() {
            if toks[i].is("##") && !out.is_empty() && i + 1 < toks.len() {
                let l = out.pop().unwrap();
                let r = &toks[i + 1];
                let text = format!("{}{}", l.text, r.text);
                let mut lexed: Vec<Tok> = lex(&text, l.loc.file).into_iter().filter(|t| t.kind != TK::Newline).collect();
                for t in lexed.iter_mut() {
                    t.loc = l.loc;
                }
                if let Some(f) = lexed.first_mut() {
                    f.space = l.space;
                }
                if lexed.is_empty() {
                    let mut pm = Tok::new(TK::Other, "", l.loc);
                    pm.space = l.space;
                    out.push(pm);
                } else {
                    out.extend(lexed);
                }
                i += 2;
                continue;
            }
            out.push(toks[i].clone());
            i += 1;
        }
        out.into_iter().filter(|t| !(t.kind == TK::Other && t.text.is_empty())).collect()
    }
}

fn stringify(toks: &[Tok]) -> String {
    let mut s = String::from("\"");
    for (i, t) in toks.iter().enumerate() {
        if i > 0 && t.space {
            s.push(' ');
        }
        if t.kind == TK::Str || t.kind == TK::Char {
            for c in t.text.chars() {
                if c == '"' || c == '\\' {
                    s.push('\\');
                }
                s.push(c);
            }
        } else {
            s.push_str(&t.text);
        }
    }
    s.push('"');
    s
}

/// #if expression evaluator (values as i64 with an unsigned flag).
struct IfEval {
    t: Vec<Tok>,
    p: usize,
    err: bool,
}

impl IfEval {
    fn peek(&self) -> &str {
        self.t.get(self.p).map_or("", |t| &t.text)
    }
    fn eat(&mut self, s: &str) -> bool {
        if self.peek() == s && self.p < self.t.len() && self.t[self.p].kind == TK::Punct {
            self.p += 1;
            true
        } else {
            false
        }
    }
    fn cond(&mut self) -> (i64, bool) {
        let c = self.binary(0);
        if self.eat("?") {
            let a = self.cond();
            if !self.eat(":") {
                self.err = true;
            }
            let b = self.cond();
            return if c.0 != 0 { (a.0, a.1 || b.1) } else { (b.0, a.1 || b.1) };
        }
        c
    }
    fn prec(op: &str) -> i32 {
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
            _ => -1,
        }
    }
    fn binary(&mut self, min: i32) -> (i64, bool) {
        let mut l = self.unary();
        loop {
            let op = self.peek().to_string();
            let p = Self::prec(&op);
            if p < 0 || p < min || self.t.get(self.p).map_or(true, |t| t.kind != TK::Punct) {
                return l;
            }
            self.p += 1;
            let r = self.binary(p + 1);
            let u = l.1 || r.1;
            let (a, b) = (l.0, r.0);
            let v = match op.as_str() {
                "||" => ((a != 0) || (b != 0)) as i64,
                "&&" => ((a != 0) && (b != 0)) as i64,
                "|" => a | b,
                "^" => a ^ b,
                "&" => a & b,
                "==" => (a == b) as i64,
                "!=" => (a != b) as i64,
                "<" => if u { ((a as u64) < (b as u64)) as i64 } else { (a < b) as i64 },
                ">" => if u { ((a as u64) > (b as u64)) as i64 } else { (a > b) as i64 },
                "<=" => if u { ((a as u64) <= (b as u64)) as i64 } else { (a <= b) as i64 },
                ">=" => if u { ((a as u64) >= (b as u64)) as i64 } else { (a >= b) as i64 },
                "<<" => a.wrapping_shl(b as u32),
                ">>" => if u { ((a as u64) >> (b as u32 & 63)) as i64 } else { a >> (b as u32 & 63) },
                "+" => a.wrapping_add(b),
                "-" => a.wrapping_sub(b),
                "*" => a.wrapping_mul(b),
                "/" => if b == 0 { self.err = true; 0 } else if u { ((a as u64) / (b as u64)) as i64 } else { a.wrapping_div(b) },
                "%" => if b == 0 { self.err = true; 0 } else if u { ((a as u64) % (b as u64)) as i64 } else { a.wrapping_rem(b) },
                _ => 0,
            };
            let cmp = matches!(op.as_str(), "||" | "&&" | "==" | "!=" | "<" | ">" | "<=" | ">=");
            l = (v, if cmp { false } else { u });
        }
    }
    fn unary(&mut self) -> (i64, bool) {
        if self.eat("!") {
            let v = self.unary();
            return ((v.0 == 0) as i64, false);
        }
        if self.eat("-") {
            let v = self.unary();
            return (v.0.wrapping_neg(), v.1);
        }
        if self.eat("+") {
            return self.unary();
        }
        if self.eat("~") {
            let v = self.unary();
            return (!v.0, v.1);
        }
        if self.eat("(") {
            let v = self.cond();
            if !self.eat(")") {
                self.err = true;
            }
            return v;
        }
        let t = match self.t.get(self.p) {
            Some(t) => t.clone(),
            None => {
                self.err = true;
                return (0, false);
            }
        };
        self.p += 1;
        match t.kind {
            TK::Num => match parse_int(&t.text) {
                Some((v, u, _)) => (v as i64, u || v > i64::MAX as u64),
                None => {
                    self.err = true;
                    (0, false)
                }
            },
            TK::Char => (char_value(&t.text), false),
            TK::Ident => {
                if &*t.text == "true" {
                    (1, false)
                } else {
                    (0, false)
                }
            }
            _ => {
                self.err = true;
                (0, false)
            }
        }
    }
}
