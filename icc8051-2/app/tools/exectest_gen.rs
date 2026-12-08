// Random C programs using only defined behaviour (included by exectest.rs): arithmetic on
// unsigned types, non-zero divisors (small positive ones for signed), masked shift counts.

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
    fn pick(&mut self, v: &[&'static str]) -> &'static str {
        v[self.below(v.len() as u64) as usize]
    }
}

const TYPES: &[&str] = &["u8", "u8", "u8", "s8", "u16", "u16", "s16", "u32", "s32"];

struct Gen {
    r: Rng,
    vars: Vec<(String, &'static str)>,
    funcs: Vec<(String, Vec<&'static str>)>,
    loop_n: u32,
    /// Also generate `<<=` and `>>=` (off by default: it changes what each seed produces).
    shifts: bool,
    /// Static functions, each called at most once from `main` (to exercise inlining).
    inline: bool,
}

impl Gen {
    fn ty(&mut self) -> &'static str {
        self.r.pick(TYPES)
    }
    fn konst(&mut self) -> String {
        match self.r.below(6) {
            0 => "0".into(),
            1 => "1".into(),
            2 => format!("{}", self.r.below(10)),
            3 => format!("{}u", self.r.below(256)),
            4 => format!("0x{:x}u", self.r.below(65536)),
            _ => format!("0x{:x}ul", self.r.below(1u64 << 32)),
        }
    }
    fn var(&mut self) -> String {
        let i = self.r.below(self.vars.len() as u64) as usize;
        self.vars[i].0.clone()
    }
    fn expr(&mut self, depth: u32) -> String {
        if depth == 0 || self.r.below(4) == 0 {
            return match self.r.below(8) {
                0 => self.konst(),
                1 => format!("ga[({}) & 7]", self.var()),
                2 => format!("gw[({}) & 3]", self.var()),
                3 => format!("gs.{}", self.r.pick(&["a", "b", "c", "d"])),
                _ => self.var(),
            };
        }
        let d = depth - 1;
        match self.r.below(14) {
            0 | 1 => {
                let w = self.r.pick(&["u16", "u16", "u32"]);
                let op = self.r.pick(&["+", "-", "*"]);
                let a = self.expr(d);
                let b = self.expr(d);
                format!("(({}){} {} ({}){})", w, a, op, w, b)
            }
            2 => {
                let op = self.r.pick(&["&", "|", "^"]);
                let a = self.expr(d);
                let b = self.expr(d);
                format!("({} {} {})", a, op, b)
            }
            3 => {
                let w = self.r.pick(&["u8", "u16", "u32"]);
                let op = self.r.pick(&["<<", ">>"]);
                let m = if w == "u32" { 31 } else if w == "u16" { 15 } else { 7 };
                let a = self.expr(d);
                let b = self.expr(d);
                format!("({})(({}){} {} (({}) & {}))", w, w, a, op, b, m)
            }
            4 => {
                let w = self.r.pick(&["u16", "u32"]);
                let op = self.r.pick(&["/", "%"]);
                let a = self.expr(d);
                let b = self.expr(d);
                if self.r.below(2) == 0 {
                    format!("(({}){} {} ({})((({}) & 0x3f) + 1))", w, a, op, w, b)
                } else {
                    format!("(({}){} {} (({}){} | 1))", w, a, op, w, b)
                }
            }
            5 => {
                let w = self.r.pick(&["s8", "s16", "s32"]);
                let op = self.r.pick(&["/", "%"]);
                let a = self.expr(d);
                let b = self.expr(d);
                format!("(({}){} {} ({})((({}) & 0x1f) + 1))", w, a, op, w, b)
            }
            6 => {
                let op = self.r.pick(&["<", ">", "<=", ">=", "==", "!="]);
                let t = self.ty();
                let u = if self.r.below(3) == 0 { self.ty() } else { t };
                let a = self.expr(d);
                let b = self.expr(d);
                format!("(({}){} {} ({}){})", t, a, op, u, b)
            }
            7 => {
                let op = self.r.pick(&["&&", "||"]);
                let a = self.expr(d);
                let b = self.expr(d);
                format!("({} {} {})", a, op, b)
            }
            8 => {
                let op = self.r.pick(&["!", "~", "-(u16)", "-(u32)"]);
                format!("({}({}))", op, self.expr(d))
            }
            9 => {
                let c = self.expr(d);
                let a = self.expr(d);
                let b = self.expr(d);
                format!("({} ? {} : {})", c, a, b)
            }
            10 => {
                let t = self.ty();
                format!("(({}){})", t, self.expr(d))
            }
            11 => {
                let w = self.r.pick(&["s8", "s16", "s32"]);
                let m = if w == "s32" { 31 } else if w == "s16" { 15 } else { 7 };
                let a = self.expr(d);
                let b = self.expr(d);
                format!("(({}){} >> (({}) & {}))", w, a, b, m)
            }

            _ => {
                let op = self.r.pick(&["+", "-"]);
                let k = self.r.below(5);
                format!("((u16){} {} {}u)", self.expr(d), op, k)
            }
        }
    }
    fn lvalue(&mut self) -> (String, &'static str) {
        match self.r.below(8) {
            0 => (format!("ga[({}) & 7]", self.var()), "u8"),
            1 => (format!("gw[({}) & 3]", self.var()), "u16"),
            2 => {
                let f = self.r.pick(&["a", "b", "c", "d"]);
                let t = match f {
                    "a" => "u8",
                    "b" => "u16",
                    "c" => "u32",
                    _ => "s8",
                };
                (format!("gs.{}", f), t)
            }
            _ => {
                let i = self.r.below(self.vars.len() as u64) as usize;
                (self.vars[i].0.clone(), self.vars[i].1)
            }
        }
    }
    fn stmt(&mut self, depth: u32, ind: &str, out: &mut String) {
        // Calls are statements of their own: functions change globals, and C leaves the order
        // of evaluation inside an expression unspecified.
        if !self.funcs.is_empty() && self.r.below(8) == 0 {
            let i = self.r.below(self.funcs.len() as u64) as usize;
            let (f, ps) = self.funcs[i].clone();
            let args: Vec<String> = ps.iter().map(|t| format!("({}){}", t, self.expr(1))).collect();
            let (l, t) = self.lvalue();
            let n = self.loop_n;
            self.loop_n += 1;
            out.push_str(&format!("{}{{ {} r{} = ({}){}({}); {} = r{}; }}\n", ind, t, n, t, f, args.join(", "), l, n));
            return;
        }
        let k = if depth == 0 { self.r.below(4) } else { self.r.below(11) };
        match k {
            0 | 1 => {
                let (l, t) = self.lvalue();
                let e = self.expr(3);
                out.push_str(&format!("{}{} = ({}){};\n", ind, l, t, e));
            }
            2 => {
                let (l, t) = self.lvalue();
                if self.shifts && self.r.below(2) == 0 {
                    // Left shifts of unsigned only; the count stays below the width.
                    let op = if t.starts_with('u') { self.r.pick(&["<<=", ">>="]) } else { ">>=" };
                    let m = if t.ends_with("32") { 31 } else if t.ends_with("16") { 15 } else { 7 };
                    let e = self.expr(2);
                    out.push_str(&format!("{}{} {} (u8)(({}) & {});\n", ind, l, op, e, m));
                    return;
                }
                let op = if t.starts_with('u') { self.r.pick(&["+=", "-=", "^=", "|=", "&="]) } else { self.r.pick(&["^=", "|=", "&="]) };
                let e = self.expr(2);
                out.push_str(&format!("{}{} {} ({}){};\n", ind, l, op, t, e));
            }
            3 => {
                let (l, t) = self.lvalue();
                if t.starts_with('u') {
                    let op = self.r.pick(&["++", "--"]);
                    if self.r.below(2) == 0 {
                        out.push_str(&format!("{}{}{};\n", ind, op, l));
                    } else {
                        let i = self.r.below(self.vars.len() as u64) as usize;
                        let (l2, t2) = self.vars[i].clone();
                        if l.contains(l2.as_str()) {
                            out.push_str(&format!("{}{}{};\n", ind, l, op));
                        } else {
                            out.push_str(&format!("{}{} = ({}){}{};\n", ind, l2, t2, l, op));
                        }
                    }
                } else {
                    let k = self.konst();
                    out.push_str(&format!("{}{} = ({}){};\n", ind, l, t, k));
                }
            }
            4 | 5 => {
                let c = self.expr(3);
                out.push_str(&format!("{}if ({}) {{\n", ind, c));
                self.block(depth - 1, ind, out);
                if self.r.below(2) == 0 {
                    out.push_str(&format!("{}}} else {{\n", ind));
                    self.block(depth - 1, ind, out);
                }
                out.push_str(&format!("{}}}\n", ind));
            }
            6 => {
                let n = self.loop_n;
                self.loop_n += 1;
                let bound = 1 + self.r.below(5);
                let t = self.r.pick(&["u8", "u16", "s8"]);
                out.push_str(&format!("{}{{ {} i{}; for (i{} = 0; i{} < {}; i{}++) {{\n", ind, t, n, n, n, bound, n));
                self.block(depth - 1, ind, out);
                if self.r.below(3) == 0 {
                    let kw = self.r.pick(&["break", "continue"]);
                    let c = self.expr(2);
                    out.push_str(&format!("{}  if ({}) {};\n", ind, c, kw));
                    self.block(depth - 1, ind, out);
                }
                out.push_str(&format!("{}  gs.b += i{};\n{}}} }}\n", ind, n, ind));
            }
            7 => {
                let n = self.loop_n;
                self.loop_n += 1;
                let bound = 1 + self.r.below(4);
                out.push_str(&format!("{}{{ u8 c{} = {}; do {{\n", ind, n, bound));
                self.block(depth - 1, ind, out);
                out.push_str(&format!("{}}} while (--c{}); }}\n", ind, n));
            }
            8 => {
                let t = self.r.pick(&["u8", "u16", "s8"]);
                let dense = self.r.below(2) == 0;
                let e = self.expr(2);
                out.push_str(&format!("{}switch (({})(({}) & 7)) {{\n", ind, t, e));
                let n = 2 + self.r.below(5);
                for c in 0..n {
                    let v = if dense { c } else { c * 2 + (c > 2) as u64 };
                    out.push_str(&format!("{}case {}:\n", ind, v));
                    self.block(depth - 1, ind, out);
                    if self.r.below(4) != 0 {
                        out.push_str(&format!("{}  break;\n", ind));
                    }
                }
                if self.r.below(2) == 0 {
                    out.push_str(&format!("{}default:\n", ind));
                    self.block(depth - 1, ind, out);
                }
                out.push_str(&format!("{}}}\n", ind));
            }
            9 => {
                let t = self.r.pick(&["u8", "u16"]);
                let arr = if t == "u8" { "ga" } else { "gw" };
                let m = if t == "u8" { 7 } else { 3 };
                let n = self.loop_n;
                self.loop_n += 1;
                let e1 = self.var();
                let e2 = self.expr(2);
                out.push_str(&format!("{}{{ {} *p{} = &{}[({}) & {}]; *p{} += ({}){}; gs.a ^= (u8)*p{}; }}\n", ind, t, n, arr, e1, m, n, t, e2, n));
            }
            _ => {
                let (l, t) = self.lvalue();
                let e = self.expr(4);
                out.push_str(&format!("{}{} = ({}){};\n", ind, l, t, e));
            }
        }
    }
    fn block(&mut self, depth: u32, ind: &str, out: &mut String) {
        let inner = format!("{}  ", ind);
        let n = 1 + self.r.below(3);
        for _ in 0..n {
            self.stmt(depth, &inner, out);
        }
    }
    fn program(&mut self) -> String {
        let mut s = String::from("#include \"t.h\"\n");
        s.push_str("struct S { u8 a; u16 b; u32 c; s8 d; };\nstruct S gs;\nu8 ga[8];\nu16 gw[4];\n");
        let mut globals = Vec::new();
        for i in 0..8 {
            let t = self.ty();
            let k = self.konst();
            s.push_str(&format!("{} g{} = ({}){};\n", t, i, t, k));
            globals.push((format!("g{}", i), t));
        }
        let nf = 3 + self.r.below(3);
        for f in 0..nf {
            let ret = self.ty();
            let np = self.r.below(6);
            let params: Vec<&'static str> = (0..np).map(|_| self.ty()).collect();
            let name = format!("f{}", f);
            self.vars = globals.clone();
            let mut head = Vec::new();
            for (i, t) in params.iter().enumerate() {
                head.push(format!("{} a{}", t, i));
                self.vars.push((format!("a{}", i), *t));
            }
            let mut body = String::new();
            let nl = self.r.below(5);
            for i in 0..nl {
                let t = self.ty();
                let e = self.expr(2);
                body.push_str(&format!("  {} l{} = ({}){};\n", t, i, t, e));
                self.vars.push((format!("l{}", i), t));
            }
            let ns = 2 + self.r.below(4);
            for _ in 0..ns {
                self.stmt(2, "  ", &mut body);
            }
            for i in 0..nl {
                body.push_str(&format!("  gs.c += (u32)l{};\n", i));
            }
            let e = self.expr(3);
            body.push_str(&format!("  return ({}){};\n", ret, e));
            let h = if head.is_empty() { "void".to_string() } else { head.join(", ") };
            let st = if self.r.below(3) == 0 || self.inline { "static " } else { "" };
            s.push_str(&format!("{}{} {}({})\n{{\n{}}}\n", st, ret, name, h, body));
            self.funcs.push((name, params));
        }
        self.vars = globals.clone();
        s.push_str("static void dump(void)\n{\n  u8 i;\n  for (i = 0; i < 8; i++) p8(ga[i]);\n  for (i = 0; i < 4; i++) p16(gw[i]);\n  p8(gs.a); p16(gs.b); p32(gs.c); p8((u8)gs.d);\n");
        for i in 0..8 {
            s.push_str(&format!("  p32((u32)g{});\n", i));
        }
        s.push_str("  nl();\n}\nint main(void)\n{\n");
        let defs = s.clone();
        for (n, ps) in self.funcs.clone() {
            // With `inline`, a function another one calls gets no second use from here.
            let used = defs.matches(&format!("){}(", n)).count() > 0;
            for _ in 0..if !self.inline { 2 } else if used { 0 } else { 1 } {
                let args: Vec<String> = ps.iter().map(|t| format!("({}){}", t, self.konst())).collect();
                s.push_str(&format!("  p32((u32){}({}));\n  dump();\n", n, args.join(", ")));
            }
        }
        s.push_str("  done();\n  return 0;\n}\n");
        s
    }
}

fn random_program(seed: u64) -> String {
    let mut g = Gen { r: Rng(seed.wrapping_mul(0x9E3779B97F4A7C15) | 1), vars: Vec::new(), funcs: Vec::new(), loop_n: 0, shifts: std::env::var("FUZZ_SHIFTS").is_ok(), inline: std::env::var("FUZZ_INLINE").is_ok() };
    for _ in 0..8 {
        g.r.next();
    }
    g.program()
}

/// Prefix the global names of a generated program (`g0`, `gs`, `ga`, `gw`, `f1`).
fn rename_globals(s: &str) -> String {
    let mut out = String::new();
    let mut word = String::new();
    let flush = |word: &mut String, out: &mut String| {
        let w = word.as_str();
        let numbered = w.len() > 1 && (w.starts_with('g') || w.starts_with('f')) && w[1..].chars().all(|c| c.is_ascii_digit());
        if numbered || w == "gs" || w == "ga" || w == "gw" {
            out.push_str("q_");
        }
        out.push_str(w);
        word.clear();
    };
    for c in s.chars() {
        if c.is_ascii_alphanumeric() || c == '_' {
            word.push(c);
        } else {
            flush(&mut word, &mut out);
            out.push(c);
        }
    }
    flush(&mut word, &mut out);
    out
}

/// A random program with a random interrupt function running underneath it. The interrupt
/// resets its own globals first, so what it computes does not depend on how often it ran.
fn irq_program(seed: u64) -> String {
    let main = random_program(seed);
    let mut g = Gen { r: Rng(seed.wrapping_mul(0xD1B54A32D192ED03) | 1), vars: Vec::new(), funcs: Vec::new(), loop_n: 0, shifts: std::env::var("FUZZ_SHIFTS").is_ok(), inline: std::env::var("FUZZ_INLINE").is_ok() };
    for _ in 0..8 {
        g.r.next();
    }
    let p = g.program();
    let top = &p[p.find("struct S gs;").unwrap()..p.find("static void dump").unwrap()];
    let mut reset = String::new();
    for l in top.lines() {
        if let Some((decl, value)) = l.split_once(" = ") {
            if let Some((_, name)) = decl.split_once(' ') {
                if !l.starts_with(' ') && name.starts_with('g') {
                    reset.push_str(&format!("  {} = {}\n", name, value));
                }
            }
        }
    }
    reset.push_str("  { u8 z; for (z = 0; z < 8; z++) ga[z] = z; for (z = 0; z < 4; z++) gw[z] = z; }\n  gs.a = 1; gs.b = 2; gs.c = 3; gs.d = 4;\n");
    let mut body = String::new();
    for i in 0..4 {
        let t = g.ty();
        let k = g.konst();
        body.push_str(&format!("  {} v{} = ({}){};\n", t, i, t, k));
        g.vars.push((format!("v{}", i), t));
    }
    let mut stmts = String::new();
    let n = 2 + g.r.below(4);
    for _ in 0..n {
        g.stmt(1, "  ", &mut stmts);
    }
    // At least one call from the interrupt itself.
    let (f, ps) = g.funcs[0].clone();
    let args: Vec<String> = ps.iter().map(|t| format!("({}){}", t, g.expr(1))).collect();
    stmts.push_str(&format!("  gs.c += (u32){}({});\n", f, args.join(", ")));
    stmts.push_str("  gs.b += (u16)v0 + (u16)v1; gs.c ^= (u32)v2 + (u32)v3;\n");
    let mut keep = String::new();
    for i in 0..8 {
        keep.push_str(&format!("  res[{}] = (u32)g{};\n", i, i));
    }
    keep.push_str("  res[8] = gs.c; res[9] = ((u32)gs.b << 16) | ((u32)gs.a << 8) | (u8)gs.d;\n  res[10] = ((u32)gw[0] << 16) | (gw[1] ^ gw[2] ^ gw[3]);\n  res[11] = ((u32)(ga[0] ^ ga[1] ^ ga[2] ^ ga[3]) << 8) | (u8)(ga[4] + ga[5] + ga[6] + ga[7]);\n");
    let part = rename_globals(&format!(
        "{}__interrupt void q_isr(void);\n#pragma vector = 0x03\n__interrupt void q_isr(void)\n{{\n{}{}{}{}  fired = 1;\n}}\n",
        top, body, reset, stmts, keep
    ));
    let isr = format!("#include <intrinsics.h>\n#define SIM_IRQ (*(volatile u8 __xdata *)0x7002)\nu32 res[12];\nvolatile u8 fired;\n{}", part);
    let at = main.find("int main(void)").unwrap();
    let (head, tail) = main.split_at(at);
    let tail = tail
        .replacen("{\n", "{\n  SIM_IRQ = 3;\n  __enable_interrupt();\n", 1)
        .replacen("  done();\n", "  while (!fired) ;\n  __disable_interrupt();\n  { u8 i; for (i = 0; i < 12; i++) p32(res[i]); nl(); }\n  done();\n", 1);
    format!("{}{}{}", head, isr, tail)
}
