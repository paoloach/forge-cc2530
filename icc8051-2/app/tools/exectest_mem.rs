// Programs that stress memory accesses (included by exectest.rs, `--mem N`): pointers, structs
// and bit-fields, a union, arrays of long, compound assignments through every kind of lvalue,
// constants of every width, and calls between computing an address and storing through it.
// Only defined behaviour. Comparisons appear as conditions only, never as values (the original
// compiler gets arithmetic on them wrong, which would drown real differences).

const MTYPES: &[&str] = &["u8", "s8", "u16", "s16", "u32", "u32", "s32"];

#[derive(Clone)]
struct MLv {
    text: String,
    ty: &'static str,
    bits: bool,
}

fn mlv(text: String, ty: &'static str) -> MLv {
    MLv { text, ty, bits: false }
}

fn width(ty: &str) -> u32 {
    if ty.ends_with("32") { 32 } else if ty.ends_with("16") { 16 } else { 8 }
}

struct MemGen {
    r: Rng,
    /// Variables that may be read, written and used in indexes.
    scalars: Vec<(String, &'static str)>,
    /// Loop counters: only read.
    counters: Vec<String>,
    /// Extra lvalues visible in the current function or block.
    locals: Vec<MLv>,
    n: u32,
    funcs: u32,
}

impl MemGen {
    fn konst(&mut self) -> String {
        let v: u64 = match self.r.below(12) {
            0 => 0,
            1 => 1,
            2 => self.r.below(10),
            3 => 0x7f,
            4 => 0xff,
            5 => 0x100,
            6 => 0x7fff,
            7 => 0xffff,
            8 => 0x10000,
            9 => 0x80000000,
            10 => 0xffffffff,
            _ => self.r.below(1 << 32),
        };
        format!("0x{:x}UL", v)
    }
    fn index_var(&mut self) -> String {
        let n = self.scalars.len() + self.counters.len();
        let i = self.r.below(n as u64) as usize;
        if i < self.scalars.len() { self.scalars[i].0.clone() } else { self.counters[i - self.scalars.len()].clone() }
    }
    fn idx(&mut self, size: u64) -> String {
        if self.r.below(3) == 0 {
            format!("{}", self.r.below(size))
        } else if size.is_power_of_two() {
            format!("(u8)({}) & {}", self.index_var(), size - 1)
        } else {
            format!("(u8)({}) % {}", self.index_var(), size)
        }
    }
    fn inner(&mut self) -> String {
        match self.r.below(3) {
            0 => format!("q_so.ins[{}]", self.idx(2)),
            1 => format!("q_ao[{}].ins[{}]", self.idx(2), self.idx(2)),
            _ => "(*q_pin)".into(),
        }
    }
    fn outer(&mut self) -> String {
        match self.r.below(3) {
            0 => "q_so".into(),
            1 => format!("q_ao[{}]", self.idx(2)),
            _ => "(*q_po)".into(),
        }
    }
    fn lv(&mut self) -> MLv {
        if !self.locals.is_empty() && self.r.below(4) == 0 {
            let i = self.r.below(self.locals.len() as u64) as usize;
            return self.locals[i].clone();
        }
        match self.r.below(24) {
            0 => mlv(format!("q_al[{}]", self.idx(4)), "u32"),
            1 => mlv(format!("q_sl[{}]", self.idx(4)), "s32"),
            2 => mlv(format!("q_aw[{}]", self.idx(4)), "u16"),
            3 => mlv(format!("q_ab[{}]", self.idx(8)), "u8"),
            4 => mlv(format!("q_m[{}][{}]", self.idx(2), self.idx(3)), "u32"),
            5 => mlv(format!("{}.v", self.inner()), "u32"),
            6 => mlv(format!("{}.w", self.inner()), "u16"),
            7 => mlv(format!("{}.k", self.inner()), "u8"),
            8 => mlv("(*q_pl)".into(), "u32"),
            9 => mlv("(*q_ps)".into(), "s32"),
            10 => mlv("(*q_pw)".into(), "u16"),
            11 => mlv("(*q_pb)".into(), "u8"),
            12 => mlv(format!("{}.s", self.outer()), "s32"),
            13 => mlv(format!("{}.tag", self.outer()), "u8"),
            14 => {
                let f = self.r.pick(&["f", "g", "i"]);
                MLv { text: format!("{}.{}", self.outer(), f), ty: "u16", bits: true }
            }
            15 => MLv { text: format!("{}.h", self.outer()), ty: "s16", bits: true },
            16 => mlv("q_gu.l".into(), "u32"),
            17 => mlv(format!("q_gu.w[{}]", self.idx(2)), "u16"),
            18 => mlv(format!("q_gu.b[{}]", self.idx(4)), "u8"),
            19 => mlv("q_pin->v".into(), "u32"),
            20 => mlv(format!("q_po->ins[{}].v", self.idx(2)), "u32"),
            _ => {
                let i = self.r.below(self.scalars.len() as u64) as usize;
                mlv(self.scalars[i].0.clone(), self.scalars[i].1)
            }
        }
    }
    fn expr(&mut self, depth: u32) -> String {
        if depth == 0 || self.r.below(3) == 0 {
            return match self.r.below(7) {
                0 | 1 => self.konst(),
                2 => format!("q_ct[{}]", self.idx(4)),
                3 => format!("q_cw[{}]", self.idx(4)),
                _ => self.lv().text,
            };
        }
        let a = self.expr(depth - 1);
        let b = self.expr(depth - 1);
        match self.r.below(12) {
            0 => format!("((u32)({}) {} (u32)({}))", a, self.r.pick(&["+", "-", "*"]), b),
            1 => format!("((u16)({}) {} (u16)({}))", a, self.r.pick(&["+", "-", "*"]), b),
            2 => format!("(({}) {} ({}))", a, self.r.pick(&["&", "|", "^"]), b),
            3 => format!("((u32)({}) << ((u8)({}) & 31))", a, b),
            4 => format!("((u32)({}) >> ((u8)({}) & 31))", a, b),
            5 => format!("((s32)({}) >> ((u8)({}) & 31))", a, b),
            6 => format!("((u32)({}) {} ((u32)({}) | 1))", a, self.r.pick(&["/", "%"]), b),
            7 => format!("((s32)({}) {} (s32)(((u8)({}) & 31) + 1))", a, self.r.pick(&["/", "%"]), b),
            8 => format!("({}({}))", self.r.pick(&["~(u32)", "-(u32)", "~(u16)"]), a),
            9 => format!("(({})({}))", self.r.pick(MTYPES), a),
            10 => {
                let c = self.cond();
                format!("(({}) ? ({}) : ({}))", c, a, b)
            }
            _ => format!("((u32)({}) + {})", a, self.konst()),
        }
    }
    fn cond(&mut self) -> String {
        match self.r.below(5) {
            0 => {
                let t = self.r.pick(MTYPES);
                let op = self.r.pick(&["<", ">", "<=", ">=", "==", "!="]);
                format!("({})({}) {} ({})({})", t, self.expr(1), op, t, self.expr(1))
            }
            1 => format!("{} != 0", self.lv().text),
            2 => format!("q_pl {} &q_al[{}]", self.r.pick(&["==", "!="]), self.idx(4)),
            3 => format!("({} & {}) {} 0", self.lv().text, self.konst(), self.r.pick(&["==", "!="])),
            _ => format!("{} {} {}", self.lv().text, self.r.pick(&["==", "!=", "<", ">"]), self.konst()),
        }
    }
    fn compound(&mut self, l: &MLv) -> String {
        let signed = l.ty.starts_with('s');
        let mask = if l.bits { 3 } else { width(l.ty) - 1 };
        let e = if self.r.below(3) == 0 { self.konst() } else { self.expr(2) };
        let op = if signed { self.r.pick(&["&=", "|=", "^=", ">>=", "/=", "%="]) } else { self.r.pick(&["+=", "-=", "*=", "&=", "|=", "^=", "<<=", ">>=", "/=", "%="]) };
        let rhs = match op {
            "<<=" | ">>=" => format!("(u8)(({}) & {})", e, mask),
            "/=" | "%=" if signed => format!("({})(((u8)({}) & 31) + 1)", l.ty, e),
            "/=" | "%=" => format!("(({})({}) | 1)", l.ty, e),
            "*=" => format!("({})({})", if width(l.ty) == 32 { "u32" } else { "u16" }, e),
            _ => format!("({})({})", l.ty, e),
        };
        format!("{} {} {};", l.text, op, rhs)
    }
    fn aim(&mut self) -> String {
        match self.r.below(8) {
            0 => format!("q_pl = &q_al[{}];", self.idx(4)),
            1 => format!("q_pl = &q_m[{}][{}];", self.idx(2), self.idx(3)),
            2 => format!("q_ps = &q_sl[{}];", self.idx(4)),
            3 => format!("q_pw = &q_aw[{}];", self.idx(4)),
            4 => format!("q_pb = &q_ab[{}];", self.idx(8)),
            5 => format!("q_pin = &q_so.ins[{}];", self.idx(2)),
            6 => format!("q_pin = &q_ao[{}].ins[{}];", self.idx(2), self.idx(2)),
            _ => if self.r.below(2) == 0 { "q_po = &q_so;".into() } else { format!("q_po = &q_ao[{}];", self.idx(2)) },
        }
    }
    fn call(&mut self) -> String {
        match self.r.below(5) {
            0 => format!("h_out(&q_al[{}], (u8)({}));", self.idx(4), self.expr(2)),
            1 => format!("h_in(&{}, (u16)({}));", self.inner(), self.expr(2)),
            2 => {
                let v: Vec<String> = (0..7).map(|_| self.expr(1)).collect();
                format!("h_many((u8)({}), (u16)({}), (u8)({}), (u32)({}), (u8)({}), (u16)({}), (u32)({}), &q_m[{}][{}]);", v[0], v[1], v[2], v[3], v[4], v[5], v[6], self.idx(2), self.idx(3))
            }
            3 => format!("q_ft[{}](&q_al[{}], (u8)({}));", self.idx(2), self.idx(4), self.expr(2)),
            _ => format!("q_ft[{}](q_pl, (u8)h_val((u32)({}), (u8)({})));", self.idx(2), self.expr(1), self.expr(1)),
        }
    }
    fn block(&mut self, depth: u32, ind: &str, out: &mut String) {
        let inner = format!("{}  ", ind);
        for _ in 0..1 + self.r.below(3) {
            self.stmt(depth, &inner, out);
        }
    }
    fn stmt(&mut self, depth: u32, ind: &str, out: &mut String) {
        let k = self.r.below(if depth == 0 { 11 } else { 17 });
        let line = match k {
            0 => {
                let l = self.lv();
                format!("{} = ({})({});", l.text, l.ty, self.expr(3))
            }
            1 => {
                let l = self.lv();
                format!("{} = ({}){};", l.text, l.ty, self.konst())
            }
            2 | 3 | 4 => {
                let l = self.lv();
                self.compound(&l)
            }
            5 => {
                let l = self.lv();
                if l.ty.starts_with('s') {
                    self.compound(&l)
                } else {
                    let op = self.r.pick(&["++", "--"]);
                    self.n += 1;
                    match self.r.below(3) {
                        0 => format!("{}{};", op, l.text),
                        1 => format!("{{ u32 o{} = {}{}; q_gu.l ^= o{}; }}", self.n, l.text, op, self.n),
                        _ => format!("{{ u32 o{} = {}{}; g2 ^= o{}; }}", self.n, op, l.text, self.n),
                    }
                }
            }
            6 => self.aim(),
            7 => match self.r.below(3) {
                0 => {
                    let a = self.inner();
                    format!("{} = {};", a, self.inner())
                }
                1 => {
                    let a = self.outer();
                    format!("{} = {};", a, self.outer())
                }
                _ => format!("q_al[{}] = q_m[{}][{}] = {};", self.idx(4), self.idx(2), self.idx(3), self.konst()),
            },
            8 | 9 => self.call(),
            10 => {
                let l = self.lv();
                let v = format!("h_val((u32)({}), (u8)({}))", self.expr(2), self.expr(1));
                if l.ty.starts_with('s') || self.r.below(2) == 0 {
                    format!("{} = ({}){};", l.text, l.ty, v)
                } else {
                    format!("{} {} ({}){};", l.text, self.r.pick(&["+=", "^=", "|="]), l.ty, v)
                }
            }
            11 => {
                let c = self.cond();
                out.push_str(&format!("{}if ({}) {{\n", ind, c));
                self.block(depth - 1, ind, out);
                if self.r.below(2) == 0 {
                    out.push_str(&format!("{}}} else {{\n", ind));
                    self.block(depth - 1, ind, out);
                }
                out.push_str(&format!("{}}}\n", ind));
                return;
            }
            12 => {
                self.n += 1;
                let i = format!("i{}", self.n);
                out.push_str(&format!("{}{{ u8 {}; for ({} = 0; {} < {}; {}++) {{\n", ind, i, i, i, 2 + self.r.below(4), i));
                self.counters.push(i);
                self.block(depth - 1, ind, out);
                self.counters.pop();
                out.push_str(&format!("{}}} }}\n", ind));
                return;
            }
            13 => {
                let long = self.r.below(2) == 0;
                let e = self.expr(2);
                let (head, cases): (String, &[&str]) = if long {
                    (format!("(u32)({}) & 0x80010003UL", e), &["0UL", "1UL", "3UL", "0x10000UL", "0x80000000UL", "0x80010003UL"])
                } else {
                    (format!("(u16)(({}) & 0x100fUL)", e), &["0", "1", "2", "5", "15", "0x1000", "0x1001"])
                };
                out.push_str(&format!("{}switch ({}) {{\n", ind, head));
                for c in cases {
                    if self.r.below(3) != 0 {
                        out.push_str(&format!("{}case {}:\n", ind, c));
                        self.block(0, ind, out);
                        if self.r.below(4) != 0 {
                            out.push_str(&format!("{}  break;\n", ind));
                        }
                    }
                }
                out.push_str(&format!("{}default:\n", ind));
                self.block(0, ind, out);
                out.push_str(&format!("{}}}\n", ind));
                return;
            }
            14 => {
                self.n += 1;
                let n = self.n;
                let (a, b, c) = (self.konst(), self.expr(2), self.konst());
                let (d, e, f) = (self.expr(1), self.konst(), self.expr(1));
                out.push_str(&format!("{}{{ u32 t{}[3] = {{ {}, (u32)({}), {} }}; struct TIn ss{} = {{ (u8)({}), {}, (u16)({}) }}; u32 *r{} = &t{}[{}];\n", ind, n, a, b, c, n, d, e, f, n, n, self.idx(3)));
                let mark = self.locals.len();
                let at = self.idx(3);
                self.locals.push(mlv(format!("t{}[{}]", n, at), "u32"));
                self.locals.push(mlv(format!("ss{}.v", n), "u32"));
                self.locals.push(mlv(format!("ss{}.w", n), "u16"));
                self.locals.push(mlv(format!("ss{}.k", n), "u8"));
                self.locals.push(mlv(format!("(*r{})", n), "u32"));
                for _ in 0..2 + self.r.below(3) {
                    self.stmt(0, &format!("{}  ", ind), out);
                }
                self.locals.truncate(mark);
                out.push_str(&format!("{}  q_al[{}] = t{}[{}]; {} = ss{}; g2 ^= *r{}; }}\n", ind, self.idx(4), n, self.idx(3), self.inner(), n, n));
                return;
            }
            15 if self.funcs > 0 => {
                let f = self.r.below(self.funcs as u64);
                format!("qf{}((u8)({}), (u16)({}), (u32)({}), &{});", f, self.expr(1), self.expr(1), self.expr(1), self.inner())
            }
            _ => {
                let l = self.lv();
                format!("{} = ({})({});", l.text, l.ty, self.expr(2))
            }
        };
        out.push_str(&format!("{}{}\n", ind, line));
    }
    fn list(&mut self, n: u32) -> String {
        (0..n).map(|_| self.konst()).collect::<Vec<_>>().join(", ")
    }
    fn out_init(&mut self) -> String {
        let v: Vec<String> = (0..9).map(|_| self.konst()).collect();
        format!("{{ (u8){}, {{ {{ (u8){}, {}, (u16){} }}, {{ (u8){}, {}, (u16){} }} }}, (s32){}, 5, 100, -3, 1 }}", v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7])
    }
}

fn mem_program(seed: u64) -> String {
    let mut g = MemGen { r: Rng(seed.wrapping_mul(0xA24BAED4963EE407) | 1), scalars: Vec::new(), counters: Vec::new(), locals: Vec::new(), n: 0, funcs: 0 };
    for _ in 0..8 {
        g.r.next();
    }
    let mut s = String::from("#include \"t.h\"\nstruct TIn { u8 k; u32 v; u16 w; };\nstruct TOut { u8 tag; struct TIn ins[2]; s32 s; unsigned f : 3; unsigned g : 7; signed h : 5; unsigned i : 1; };\n");
    s.push_str(&format!("u32 q_al[4] = {{ {} }};\ns32 q_sl[4] = {{ {} }};\nu16 q_aw[4];\n", g.list(4), g.list(4)));
    s.push_str(&format!("u8 q_ab[8] = {{ 1, 2, 250, 4, 5 }};\nu32 q_m[2][3] = {{ {{ {} }}, {{ {} }} }};\n", g.list(3), g.list(3)));
    s.push_str(&format!("struct TOut q_so;\nstruct TOut q_ao[2] = {{ {}, {} }};\n", g.out_init(), g.out_init()));
    s.push_str("union { u32 l; u16 w[2]; u8 b[4]; } q_gu;\nu32 *q_pl = q_al;\ns32 *q_ps = q_sl;\nu16 *q_pw = q_aw;\nu8 *q_pb = q_ab;\nstruct TIn *q_pin = &q_so.ins[0];\nstruct TOut *q_po = &q_so;\n");
    s.push_str(&format!("const u32 q_ct[4] = {{ {} }};\nconst u16 q_cw[4] = {{ 0, 1, 0x7fff, 0xfffe }};\n", g.list(4)));
    for (name, ty) in [("g0", "u8"), ("g1", "u16"), ("g2", "u32"), ("g3", "s8"), ("g4", "s16"), ("g5", "s32")] {
        s.push_str(&format!("{} {} = ({}){};\n", ty, name, ty, g.konst()));
        g.scalars.push((name.into(), ty));
    }
    s.push_str("u16 q_hits;\nvoid h_out(u32 *p, u8 v) { *p += (u32)v * 3; }\nvoid h_out2(u32 *p, u8 v) { *p ^= (u32)v << 13; }\nu32 h_val(u32 a, u8 b) { q_hits++; return a * 5 + b + q_ct[b & 3]; }\nvoid h_in(struct TIn *s, u16 k) { s->v ^= k; s->w += 3; s->k++; }\nvoid h_many(u8 a, u16 b, u8 c, u32 d, u8 e, u16 f, u32 g, u32 *out) { *out = a + b * 2UL + c * 3UL + d + e * 5UL + f * 7UL + g; }\nvoid (*const q_ft[2])(u32 *, u8) = { h_out, h_out2 };\n");
    let globals = g.scalars.len();
    let nf = 3 + g.r.below(3) as u32;
    for f in 0..nf {
        g.scalars.truncate(globals);
        g.locals.clear();
        for (name, ty) in [("a", "u8"), ("b", "u16"), ("c", "u32"), ("l0", "u8"), ("l1", "u16"), ("l2", "u32"), ("l3", "s32")] {
            g.scalars.push((name.into(), ty));
        }
        g.locals.push(mlv("s->v".into(), "u32"));
        g.locals.push(mlv("s->w".into(), "u16"));
        g.locals.push(mlv("s->k".into(), "u8"));
        g.locals.push(mlv("(*lp)".into(), "u32"));
        let init = format!("  u8 l0 = (u8)(a + {});\n  u16 l1 = (u16)(b ^ {});\n  u32 l2 = c + {};\n  s32 l3 = (s32)(c ^ {});\n  u32 *lp = &q_al[a & 3];\n", g.konst(), g.konst(), g.konst(), g.konst());
        let mut body = String::new();
        for _ in 0..3 + g.r.below(5) {
            g.stmt(2, "  ", &mut body);
        }
        let st = if g.r.below(2) == 0 { "static " } else { "" };
        s.push_str(&format!("{}void qf{}(u8 a, u16 b, u32 c, struct TIn *s)\n{{\n{}{}  g2 ^= l2 + l1 + l0 + (u32)l3 + *lp;\n}}\n", st, f, init, body));
        g.funcs = f + 1;
    }
    s.push_str("static void dumpo(struct TOut *o)\n{\n  u8 i;\n  p8(o->tag);\n  for (i = 0; i < 2; i++) { p8(o->ins[i].k); p32(o->ins[i].v); p16(o->ins[i].w); }\n  p32((u32)o->s); p16(o->f); p16(o->g); p16((u16)o->h); p16(o->i);\n}\n");
    s.push_str("static void dump(void)\n{\n  u8 i;\n  for (i = 0; i < 4; i++) { p32(q_al[i]); p32((u32)q_sl[i]); p16(q_aw[i]); }\n  for (i = 0; i < 8; i++) p8(q_ab[i]);\n  for (i = 0; i < 6; i++) p32(q_m[i / 3][i % 3]);\n  dumpo(&q_so); dumpo(&q_ao[0]); dumpo(&q_ao[1]);\n  p32(q_gu.l); p8(g0); p16(g1); p32(g2); p8((u8)g3); p16((u16)g4); p32((u32)g5); p16(q_hits);\n  p32(*q_pl); p32((u32)*q_ps); p16(*q_pw); p8(*q_pb); p32(q_pin->v); p8(q_po->tag);\n  nl();\n}\nint main(void)\n{\n  dump();\n");
    for f in 0..nf {
        let (a, b, c) = (g.konst(), g.konst(), g.konst());
        s.push_str(&format!("  qf{}((u8){}, (u16){}, {}, &q_so.ins[{}]);\n  dump();\n", f, a, b, c, f % 2));
    }
    s.push_str("  done();\n  return 0;\n}\n");
    s
}
