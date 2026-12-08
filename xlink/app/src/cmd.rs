//! Command line and option files (-f), as XLINK reads them.

use std::path::{Path, PathBuf};

/// One argument and where it came from (option file, or none for the real command line).
#[derive(Clone, Debug)]
pub struct Arg {
    pub text: String,
    /// Index into `Cmd::files` of the -f file it came from, or None.
    pub from: Option<usize>,
    /// Character offset of the argument in that file (for messages).
    pub pos: usize,
}

/// The expanded command line.
#[derive(Clone, Debug, Default)]
pub struct Cmd {
    pub args: Vec<Arg>,
    /// Option files in the order they were opened.
    pub files: Vec<PathBuf>,
    /// The command line as the map header shows it.
    pub display: Vec<String>,
}

/// Split option-file text into arguments: whitespace separates, double quotes group (and are
/// removed, text glued to them stays part of the argument), `//` and `/* */` start comments,
/// a backslash at the end of a line joins the next line.
pub fn split(text: &str) -> Vec<(String, usize)> {
    let c: Vec<char> = text.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    let mut cur = String::new();
    let mut have = false;
    let mut start = 0;
    let mut inq = false;
    while i < c.len() {
        let ch = c[i];
        if inq {
            if ch == '"' {
                inq = false;
            } else {
                cur.push(ch);
            }
            i += 1;
            continue;
        }
        if ch == '\\' {
            // line continuation
            let mut j = i + 1;
            while j < c.len() && (c[j] == ' ' || c[j] == '\t') {
                j += 1;
            }
            if j < c.len() && (c[j] == '\n' || c[j] == '\r') {
                if c[j] == '\r' && j + 1 < c.len() && c[j + 1] == '\n' {
                    j += 1;
                }
                i = j + 1;
                continue;
            }
            if j >= c.len() {
                i = j;
                continue;
            }
        }
        if ch == '/' && i + 1 < c.len() && c[i + 1] == '/' {
            while i < c.len() && c[i] != '\n' {
                i += 1;
            }
            continue;
        }
        if ch == '/' && i + 1 < c.len() && c[i + 1] == '*' {
            i += 2;
            while i + 1 < c.len() && !(c[i] == '*' && c[i + 1] == '/') {
                i += 1;
            }
            i += 2;
            continue;
        }
        if ch.is_whitespace() {
            if have {
                out.push((std::mem::take(&mut cur), start));
                have = false;
            }
            i += 1;
            continue;
        }
        if !have {
            have = true;
            start = i;
        }
        if ch == '"' {
            inq = true;
        } else {
            cur.push(ch);
        }
        i += 1;
    }
    if have {
        out.push((cur, start));
    }
    out
}

fn read_text(p: &Path) -> Result<String, String> {
    let b = std::fs::read(p).map_err(|_| format!("Unable to open file '{}'", p.display()))?;
    // option files are 8-bit text; keep every byte as one character
    Ok(match String::from_utf8(b.clone()) {
        Ok(s) => s,
        Err(_) => b.iter().map(|&x| x as char).collect(),
    })
}

/// Expand -f option files recursively.
pub fn expand(argv: &[String]) -> Result<Cmd, (String, Option<usize>)> {
    let mut cmd = Cmd::default();
    let list: Vec<Arg> = argv.iter().map(|a| Arg { text: a.clone(), from: None, pos: 0 }).collect();
    let mut disp = Vec::new();
    expand_into(&mut cmd, list, &mut disp, 0)?;
    cmd.display = disp;
    Ok(cmd)
}

fn quote(s: &str) -> String {
    if s.contains(' ') {
        format!("\"{}\"", s)
    } else {
        s.to_string()
    }
}

fn expand_into(cmd: &mut Cmd, list: Vec<Arg>, disp: &mut Vec<String>, depth: usize) -> Result<(), (String, Option<usize>)> {
    let mut i = 0;
    while i < list.len() {
        let a = &list[i];
        if a.text == "-f" || (a.text.starts_with("-f") && a.text.len() > 2 && !a.text.starts_with("--")) {
            let name = if a.text == "-f" {
                i += 1;
                match list.get(i) {
                    Some(x) => x.text.clone(),
                    None => return Err(("Missing file name after -f".into(), a.from)),
                }
            } else {
                a.text[2..].to_string()
            };
            if depth > 16 {
                return Err(("Too deeply nested -f files".into(), a.from));
            }
            let mut p = PathBuf::from(&name);
            if p.extension().is_none() && !p.exists() {
                p.set_extension("xcl");
            }
            let text = read_text(&p).map_err(|e| (e, a.from))?;
            cmd.files.push(p.clone());
            let fi = cmd.files.len() - 1;
            let sub: Vec<Arg> = split(&text).into_iter().map(|(t, pos)| Arg { text: t, from: Some(fi), pos }).collect();
            let mut inner = Vec::new();
            expand_into(cmd, sub, &mut inner, depth + 1)?;
            disp.push("-f".to_string());
            disp.push(quote(&name));
            let n = inner.len();
            for (k, t) in inner.into_iter().enumerate() {
                let mut t = t;
                if k == 0 {
                    t = format!("({}", t);
                }
                if k + 1 == n {
                    t.push(')');
                }
                disp.push(t);
            }
        } else {
            if !(a.text == "--IDE2" || a.text == "--IDE3") {
                disp.push(quote(&a.text));
            }
            cmd.args.push(a.clone());
        }
        i += 1;
    }
    Ok(())
}
