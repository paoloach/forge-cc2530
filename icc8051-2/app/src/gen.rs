//! Code generator for the 8051 large data model, banked code model and the xdata-reentrant
//! calling convention (the Z-Stack configuration), following the conventions of the original
//! (see MECHANICS.md): parameters in R1..R5, the rest on the xdata stack, return in R1 / R3:R2 /
//! R3:R2:R1 / R5:R4:R3:R2, ?BANKED_ENTER_XDATA / ?BANKED_LEAVE_XDATA frames, relays for banked
//! functions. Values are computed in R2..R5 (low byte first); temporaries use the virtual
//! registers ?V0..?V15, then the xdata frame.

use std::collections::{BTreeSet, HashMap};

use crate::ast::*;
use crate::diag::Diags;
use crate::emit::{Alu, Dir, Em, ACC, B, DPH, DPL};
use crate::lex::Loc;
use crate::obj::{Cond, FuncInfo, Item, Module, Part, RelKind, Reloc, Target};
use crate::parse::Unit;

pub struct Model {
    pub banked: bool,
    pub nr_vregs: u32,
    pub single_dptr: bool,
}

#[derive(Clone, Copy, Debug)]
enum LocPos {
    Frame(u32),
    Incoming(u32),
    /// Kept in virtual registers ?Vn..
    Vreg(u32),
}

/// Four virtual registers holding a 32-bit operand (`area_alloc`): `old_vtop` is the top of
/// the temporaries to restore when the area came from there.
#[derive(Clone, Copy, Debug)]
struct Area {
    v: u32,
    old_vtop: Option<u32>,
}

#[derive(Clone, Copy, Debug)]
struct Tmp {
    v: Option<u32>,
    f: u32,
    n: u32,
}

#[derive(Clone, Debug)]
enum Place {
    Dptr { code: bool },
    Direct(Dir),
    R0 { pdata: bool },
    Gen,
}

/// Where the value of an expression is wanted (see `gen_to`).
#[derive(Clone, Debug)]
#[allow(dead_code)]
enum Dst {
    /// The accumulator R2.. (what `gen` produces).
    Acc,
    /// A one-byte value in A.
    A,
    /// Specific registers, byte k in `regs[k]` (an argument slot, R1 for a return...).
    Regs(Vec<u8>),
    /// Virtual registers ?Vn.. (as many as the size of the expression).
    V(u32),
    /// A 16-bit address in DPL/DPH.
    Dptr,
}

#[derive(Clone, Copy)]
enum Opnd {
    R(u8),
    D(u32),
}

#[derive(Clone, Copy)]
enum Patch {
    Enter,
    Alloc,
    Dealloc,
    LeaveNv,
    Incoming(u32),
}

pub struct Gen<'a> {
    u: &'a Unit,
    m: &'a Model,
    pub d: &'a mut Diags,
    em: Em,
    fname: String,
    lab_n: u32,
    pos: Vec<LocPos>,
    locals_size: u32,
    ftop: u32,
    fmax: u32,
    vtop: u32,
    vmax: u32,
    push_depth: u32,
    breaks: Vec<String>,
    conts: Vec<String>,
    case_labels: Vec<HashMap<usize, String>>,
    user_labels: HashMap<String, String>,
    ret_label: String,
    /// Shared function ends used by this module: stub name -> (frees locals, saved, leave routine).
    leaves: std::collections::BTreeMap<String, (bool, u8, String)>,
    /// Static functions of this module that are inlined into their only caller.
    inline_set: std::collections::HashSet<usize>,
    /// The bodies inlined into the function being generated, by callee.
    plans: HashMap<usize, crate::inline::Inlined>,
    /// Last source line marker emitted (restored after an inlined body, for debug lines).
    last_line: Option<crate::lex::Loc>,
    /// Inlined regions so far (names their markers).
    inlined: u32,
    patches: Vec<(usize, Patch)>,
    near: bool,
    pub externs: BTreeSet<String>,
    calls: Vec<String>,
    pub strings: Vec<(usize, String)>,
    string_names: HashMap<usize, String>,
    cur_loc: Loc,
    cur_tys: Vec<Ty>,
    cur_volatile: Vec<bool>,
    direct_xstack_push: bool,
    runtime_copy: bool,
    isr: bool,
    /// Segments named by __segment_begin/__segment_end (must be declared in the assembler file).
    pub segments: Vec<String>,
    /// Shared 32-bit constants (`__Constant_<hex>`), PUBWEAK in XDATA_ROM_C.
    pub consts: std::collections::BTreeMap<String, u32>,
    /// Lifetimes of the locals (`lifetime.rs`) for the 32-bit areas (`ICC_NOLONGAREA` off).
    lifetimes: Option<crate::lifetime::Lifetimes>,
    /// Position of the statement being generated (`None`: every local counts as live).
    cur_pos: Option<u32>,
    /// Virtual registers taken by locals (?V0..); temporaries start here.
    vlocals: u32,
    /// Virtual registers of dead locals held by 32-bit areas (bit n: ?Vn).
    area_held: u32,
    /// Areas from the highest free registers above the temporaries (`area_alloc`).
    area_high: bool,
}

fn rr(k: u32) -> u8 {
    (2 + k) as u8
}

fn adjacent_case_labels(s: &Stmt) -> Vec<Vec<usize>> {
    fn flush(run: &mut Vec<usize>, runs: &mut Vec<Vec<usize>>) {
        if run.len() > 1 {
            runs.push(std::mem::take(run));
        } else {
            run.clear();
        }
    }
    fn walk(s: &Stmt, run: &mut Vec<usize>, runs: &mut Vec<Vec<usize>>) {
        match s {
            Stmt::CaseLabel(id) => run.push(*id),
            Stmt::Empty | Stmt::Line(_) => {}
            Stmt::Block(v) => {
                for s in v {
                    walk(s, run, runs);
                }
            }
            _ => flush(run, runs),
        }
    }
    let mut runs = Vec::new();
    let mut run = Vec::new();
    walk(s, &mut run, &mut runs);
    flush(&mut run, &mut runs);
    runs
}

fn switch_db(v: u8) -> Item {
    Item::Data { text: format!("DB {}", v), bytes: vec![v], relocs: vec![], mode: "DATA8" }
}

fn switch_dw(label: &str) -> Item {
    Item::Data {
        text: format!("DW {}", crate::emit::quote_sym(label)),
        bytes: vec![0, 0],
        relocs: vec![Reloc { at: 0, kind: RelKind::Data16, target: Target::Label(label.to_string()), addend: 0 }],
        mode: "DATA16",
    }
}

impl<'a> Gen<'a> {
    pub fn new(u: &'a Unit, m: &'a Model, d: &'a mut Diags) -> Self {
        Gen {
            u,
            m,
            d,
            em: Em::default(),
            fname: String::new(),
            lab_n: 0,
            pos: Vec::new(),
            locals_size: 0,
            ftop: 0,
            fmax: 0,
            vtop: 0,
            vmax: 0,
            push_depth: 0,
            breaks: Vec::new(),
            conts: Vec::new(),
            case_labels: Vec::new(),
            user_labels: HashMap::new(),
            ret_label: String::new(),
            leaves: Default::default(),
            inline_set: Default::default(),
            plans: Default::default(),
            last_line: None,
            inlined: 0,
            patches: Vec::new(),
            near: false,
            externs: BTreeSet::new(),
            calls: Vec::new(),
            strings: Vec::new(),
            string_names: HashMap::new(),
            cur_loc: Loc::default(),
            cur_tys: Vec::new(),
            cur_volatile: Vec::new(),
            direct_xstack_push: false,
            runtime_copy: false,
            isr: false,
            segments: Vec::new(),
            consts: std::collections::BTreeMap::new(),
            lifetimes: None,
            cur_pos: None,
            vlocals: 0,
            area_held: 0,
            area_high: false,
        }
    }

    fn size(&self, t: &Ty) -> u32 {
        self.u.types.size(t)
    }
    fn signed(&self, t: &Ty) -> bool {
        self.u.types.is_signed(t)
    }
    fn unsupported(&mut self, what: &str) {
        let loc = self.cur_loc;
        self.d.error(loc, "Ns001", format!("{} is not supported by this compiler", what));
    }
    fn new_label(&mut self) -> String {
        let l = format!("??{}_{}", self.fname, self.lab_n);
        self.lab_n += 1;
        l
    }
    fn ext(&mut self, s: &str) {
        self.externs.insert(s.to_string());
    }
    fn rt(&mut self, s: &str) {
        self.ext(s);
        self.em.lcall(s);
    }

    /// Symbol name of a global for the assembler.
    pub fn gname(&self, g: usize) -> String {
        self.u.globals[g].name.clone()
    }

    pub fn relay_name(name: &str) -> String {
        format!("??{}::?relay", name)
    }

    fn func_near(&self, g: usize) -> bool {
        matches!(&self.u.globals[g].ty, Ty::Func(f) if f.near) || !self.m.banked
    }

    /// `__root` and `#pragma required` of a definition, applied to its first part.
    fn attributes(&mut self, g: usize, part: &mut Part) {
        let gl = &self.u.globals[g];
        part.root |= gl.root;
        let mut required = gl.required.clone();
        if gl.name == "__low_level_init" {
            // Makes the startup code call it.
            required.push("__low_level_init_call".into());
        }
        let at = part.items.iter().position(|i| matches!(i, Item::Label(_))).map_or(0, |i| i + 1);
        for r in required {
            self.ext(&r);
            part.items.insert(at, Item::Dir(format!("REQUIRE {}", crate::emit::quote_sym(&r))));
        }
    }

    /// The label of a string literal (deduplicated by content).
    fn string_sym(&mut self, s: usize) -> String {
        if let Some(n) = self.string_names.get(&s) {
            return n.clone();
        }
        let bytes = &self.u.strings[s];
        // Reuse an identical literal.
        for (other, name) in self.strings.iter() {
            if &self.u.strings[*other] == bytes {
                let n = name.clone();
                self.string_names.insert(s, n.clone());
                return n;
            }
        }
        let mut text = String::new();
        for &b in &bytes[..bytes.len().saturating_sub(1)] {
            match b {
                b'"' => text.push_str("\\\""),
                b'\\' => text.push_str("\\\\"),
                0x20..=0x7e => text.push(b as char),
                _ => text.push_str(&format!("\\{:03o}", b)),
            }
        }
        let mut name = format!("?<Constant \"{}\">", text);
        if self.strings.iter().any(|(_, n)| *n == name) {
            name = format!("?<Constant \"{}\">_{}", text, self.strings.len());
        }
        self.strings.push((s, name.clone()));
        self.string_names.insert(s, name.clone());
        name
    }

    // ================================================================== frame and temps

    fn disp(&mut self, off: u32) {
        // DPTR = XSP + off
        if off > 255 {
            self.unsupported("a stack frame larger than 255 bytes");
        }
        self.em.mov_a_imm(off as i64);
        self.rt("?XSTACK_DISP0_8");
    }

    fn disp_local(&mut self, id: usize, extra: u32) {
        match self.pos[id] {
            LocPos::Frame(o) => {
                let off = o + extra + self.push_depth;
                self.disp(off);
            }
            LocPos::Incoming(o) => {
                let idx = self.em.items.len();
                self.em.mov_a_imm(0);
                self.patches.push((idx, Patch::Incoming(o + extra + self.push_depth)));
                self.rt("?XSTACK_DISP0_8");
            }
            LocPos::Vreg(_) => unreachable!("address of a register variable"),
        }
    }

    /// Whether a temporary of `n` bytes goes into virtual registers (`tmp_alloc`): room above
    /// the temporaries, and no 32-bit area held there (`area_alloc`).
    fn vreg_room(&self, n: u32) -> bool {
        self.vtop + n <= self.m.nr_vregs && !(self.vtop..self.vtop + n).any(|k| k < 32 && self.area_held & (1 << k) != 0)
    }

    fn tmp_alloc(&mut self, n: u32) -> Tmp {
        if self.vreg_room(n) {
            let t = Tmp { v: Some(self.vtop), f: 0, n };
            self.vtop += n;
            self.vmax = self.vmax.max(self.vtop);
            t
        } else {
            let t = Tmp { v: None, f: self.ftop, n };
            self.ftop += n;
            self.fmax = self.fmax.max(self.ftop);
            t
        }
    }

    fn tmp_free(&mut self, t: Tmp) {
        match t.v {
            Some(v) => self.vtop = v,
            None => self.ftop = t.f,
        }
    }

    fn tmp_frame_off(&self, t: &Tmp) -> u32 {
        self.locals_size + t.f + self.push_depth
    }

    /// Save the accumulator (n bytes) into a new temporary.
    fn tmp_save(&mut self, n: u32) -> Tmp {
        let t = self.tmp_alloc(n);
        match t.v {
            Some(v) => {
                for k in 0..n {
                    self.em.mov_dir_r(&Dir::V(v + k), rr(k));
                }
            }
            None => {
                let o = self.tmp_frame_off(&t);
                self.disp(o);
                for k in 0..n {
                    self.em.mov_a_r(rr(k));
                    self.em.movx_dptr_a();
                    if k + 1 < n {
                        self.em.inc_dptr();
                    }
                }
            }
        }
        t
    }

    fn tmp_load(&mut self, t: &Tmp) {
        match t.v {
            Some(v) => {
                for k in 0..t.n {
                    self.em.mov_r_dir(rr(k), &Dir::V(v + k));
                }
            }
            None => {
                let o = self.tmp_frame_off(t);
                self.disp(o);
                for k in 0..t.n {
                    self.em.movx_a_dptr();
                    self.em.mov_r_a(rr(k));
                    if k + 1 < t.n {
                        self.em.inc_dptr();
                    }
                }
            }
        }
    }

    /// Operands for the bytes of a temporary: virtual registers directly, or (frame temps)
    /// loaded into R0, R1, R6, R7 first.
    fn tmp_opnds(&mut self, t: &Tmp) -> Vec<Opnd> {
        match t.v {
            Some(v) => (0..t.n).map(|k| Opnd::D(v + k)).collect(),
            None => {
                let regs = [0u8, 1, 6, 7];
                let o = self.tmp_frame_off(t);
                self.disp(o);
                let mut out = Vec::new();
                for k in 0..t.n {
                    self.em.movx_a_dptr();
                    self.em.mov_r_a(regs[k as usize]);
                    if k + 1 < t.n {
                        self.em.inc_dptr();
                    }
                    out.push(Opnd::R(regs[k as usize]));
                }
                out
            }
        }
    }

    fn mov_a_op(&mut self, o: Opnd) {
        match o {
            Opnd::R(r) => self.em.mov_a_r(r),
            Opnd::D(v) => self.em.mov_a_dir(&Dir::V(v)),
        }
    }

    fn alu_op(&mut self, op: Alu, o: Opnd) {
        match o {
            Opnd::R(r) => self.em.alu_r(op, r),
            Opnd::D(v) => self.em.alu_dir(op, &Dir::V(v)),
        }
    }

    // ================================================================== functions

    pub fn function(&mut self, f: &Function) -> Part {
        let (mut expanded, mut plans) = crate::inline::expand(self.u, &self.inline_set, f);
        if f.opt.level >= 3 {
            crate::merge::optimize(self.u, &mut expanded, &mut plans);
        }
        self.plans = plans;
        let f = &expanded;
        let fo = f.opt;
        let g = f.global;
        let name = self.gname(g);
        self.fname = name.clone();
        self.lab_n = 0;
        self.em = Em::default();
        self.patches.clear();
        self.vtop = 0;
        self.vmax = 0;
        self.ftop = 0;
        self.fmax = 0;
        self.push_depth = 0;
        self.user_labels.clear();
        self.calls.clear();
        self.near = self.func_near(g);
        self.cur_tys = f.locals.iter().map(|l| l.ty.clone()).collect();
        self.cur_volatile = f.locals.iter().map(|l| l.is_volatile).collect();
        self.direct_xstack_push = self.m.single_dptr && fo.level > 0 && std::env::var_os("ICC_NOOPT").is_none()
            && std::env::var_os("ICC_NOPUSHXDATA").is_none();
        self.runtime_copy = self.m.single_dptr && fo.level > 0 && std::env::var_os("ICC_NOOPT").is_none()
            && std::env::var_os("ICC_NORUNTIMECOPY").is_none() && f.interrupt.is_none();
        self.cur_loc = self.u.globals[g].loc;
        self.isr = f.interrupt.is_some();
        if self.isr {
            self.near = true;
        }
        let ft = match &self.u.globals[g].ty {
            Ty::Func(ft) => ft.clone(),
            _ => unreachable!(),
        };
        // Parameter registers and incoming stack offsets.
        let ptys: Vec<Ty> = f.params.iter().map(|&p| f.locals[p].ty.clone()).collect();
        let slots = self.param_slots(&ptys, ft.variadic);
        // Frame: scalar locals whose address is never taken live in virtual registers
        // (like the original); the rest in the xdata frame (register params first).
        let mut uses = vec![0u32; f.locals.len()];
        let mut taken = vec![false; f.locals.len()];
        scan_stmt(&f.body, &mut uses, &mut taken);
        for p in self.plans.values() {
            scan_stmt(&p.body, &mut uses, &mut taken);
            for &i in &p.params {
                uses[i] += 1;
            }
        }
        // Four virtual registers stay for temporaries. In a function with a 32-bit multiply,
        // divide or remainder that needs two areas (`long_area_op`), the old scheme keeps eight
        // (`ICC_LONGVREG_RESERVE`). With the areas placed by lifetime (`ICC_NOLONGAREA` off,
        // optimized functions) the reserve stays four (`ICC_LONGAREA_RESERVE`): the locals live
        // at such an operation get at most nr_vregs - 8 bytes and come first, the others follow,
        // so the areas find the top registers and those of the dead locals (`area_alloc`).
        let two_areas = |e: &Expr| {
            let (op, b) = match &e.k {
                EK::Bin(op, _, b) | EK::Assign(Some(op), _, b) => (*op, b),
                _ => return false,
            };
            let c = const_of(b);
            self.size(&e.ty) == 4
                && self.u.types.is_integer(&e.ty)
                && matches!(op, BOp::Mul | BOp::Div | BOp::Mod)
                && !c.is_some_and(|c| c > 0 && c & (c - 1) == 0)
                && !(op == BOp::Mul && c.is_some_and(|c| (1..=255).contains(&c)))
        };
        let lifetimes = if long_area_on() && fo.level > 0 {
            crate::lifetime::lifetimes(&f.body, &self.plans, &f.params, f.locals.len(), &two_areas)
        } else {
            None
        };
        let mut reserve = 4;
        if std::env::var_os("ICC_NOLONGVREG").is_none() {
            let want: u32 = if lifetimes.is_some() {
                std::env::var("ICC_LONGAREA_RESERVE").ok().and_then(|v| v.parse().ok()).unwrap_or(4)
            } else {
                std::env::var("ICC_LONGVREG_RESERVE").ok().and_then(|v| v.parse().ok()).unwrap_or(8)
            };
            if any_expr_stmt(&f.body, &two_areas) || self.plans.values().any(|p| any_expr_stmt(&p.body, &two_areas)) {
                reserve = reserve.max(want);
            }
        }
        self.lifetimes = lifetimes;
        self.cur_pos = None;
        self.area_held = 0;
        self.area_high = false;
        let budget = self.m.nr_vregs.saturating_sub(reserve);
        let mut cands: Vec<usize> = (0..f.locals.len())
            .filter(|&i| {
                let t = &f.locals[i].ty;
                let sz = self.size(t);
                !taken[i]
                    && uses[i] > 0
                    && sz <= 4
                    && matches!(self.u.types.base(t), Ty::Int(..) | Ty::Bool | Ty::Ptr(..))
                    && !(f.locals[i].is_param && matches!(slots[f.params.iter().position(|&p| p == i).unwrap_or(0)], Slot::Stack(_)))
            })
            .collect();
        cands.sort_by(|a, b| uses[*b].cmp(&uses[*a]).then(a.cmp(b)));
        // Locals live at a two-area operation (all of them without lifetimes).
        let marks = self.lifetimes.as_ref().map_or(&[][..], |l| &l.marks[..]);
        let at_op: Vec<bool> = (0..f.locals.len())
            .map(|i| match self.lifetimes.as_ref().map(|l| l.live[i]) {
                Some(Some((lo, hi))) => marks.iter().any(|&p| lo <= p && p <= hi),
                Some(None) => true,
                None => false,
            })
            .collect();
        let op_cap = if marks.is_empty() {
            budget
        } else {
            let need: u32 = std::env::var("ICC_LONGAREA_NEED").ok().and_then(|v| v.parse().ok()).unwrap_or(8);
            self.m.nr_vregs.saturating_sub(need)
        };
        self.pos = vec![LocPos::Frame(0); f.locals.len()];
        let mut vused = 0u32;
        let mut op_used = 0u32;
        let mut in_vreg = vec![false; f.locals.len()];
        let mut chosen = Vec::new();
        for i in cands {
            let sz = self.size(&f.locals[i].ty);
            if vused + sz <= budget && (!at_op[i] || op_used + sz <= op_cap) {
                vused += sz;
                if at_op[i] {
                    op_used += sz;
                }
                in_vreg[i] = true;
                chosen.push(i);
            }
        }
        // The usual order (by uses) when it leaves two areas free at every two-area operation
        // (free registers above the locals or of dead ones); otherwise those live at the
        // operations first, so that the others and the top make one free block.
        let nr = self.m.nr_vregs;
        let fits = |order: &[usize]| {
            let mut at = 0u32;
            let mut place = Vec::new();
            for &i in order {
                let sz = self.size(&f.locals[i].ty);
                place.push((i, at, sz));
                at += sz;
            }
            marks.iter().all(|&p| {
                let mut blocked = 0u64;
                for &(i, v, sz) in &place {
                    let live = match self.lifetimes.as_ref().map(|l| l.live[i]) {
                        Some(Some((lo, hi))) => lo <= p && p <= hi,
                        _ => true,
                    };
                    if live {
                        blocked |= ((1u64 << sz) - 1) << v;
                    }
                }
                let mut areas = 0;
                let mut s = 0;
                while s + 4 <= nr {
                    if (s..s + 4).all(|k| blocked & (1 << k) == 0) {
                        areas += 1;
                        s += 4;
                    } else {
                        s += 1;
                    }
                }
                areas >= 2
            })
        };
        if !fits(&chosen) || std::env::var_os("ICC_LONGAREA_OPFIRST").is_some() {
            chosen.sort_by_key(|&i| !at_op[i]);
        }
        let mut at = 0u32;
        for i in chosen {
            self.pos[i] = LocPos::Vreg(at);
            at += self.size(&f.locals[i].ty);
        }
        // A local or register parameter that nothing refers to gets no place at all.
        let unused: Vec<bool> = (0..f.locals.len()).map(|i| uses[i] == 0 && !taken[i]).collect();
        let mut off = 0u32;
        for (i, &p) in f.params.iter().enumerate() {
            match &slots[i] {
                Slot::Stack(o) => self.pos[p] = LocPos::Incoming(*o),
                Slot::Reg(_) => {
                    if !in_vreg[p] && !unused[p] {
                        self.pos[p] = LocPos::Frame(off);
                        off += self.size(&f.locals[p].ty);
                    }
                }
            }
        }
        for (i, l) in f.locals.iter().enumerate() {
            if !l.is_param && !in_vreg[i] && !unused[i] {
                self.pos[i] = LocPos::Frame(off);
                off += self.size(&l.ty);
            }
        }
        self.vtop = vused;
        self.vmax = vused;
        self.vlocals = vused;
        self.locals_size = off;
        self.ret_label = self.new_label();

        // Prologue (sizes patched at the end).
        if self.isr {
            self.em.push(&ACC);
        }
        let enter_idx = self.em.items.len();
        self.em.mov_a_imm(0);
        self.patches.push((enter_idx, Patch::Enter));
        let enter = if self.isr { "?INTERRUPT_ENTER_XSP" } else if self.near { "?FUNC_ENTER_XDATA" } else { "?BANKED_ENTER_XDATA" };
        self.rt(enter);
        let alloc_idx = self.em.items.len();
        self.em.mov_a_imm(0);
        self.patches.push((alloc_idx, Patch::Alloc));
        self.ext("?ALLOC_XSTACK8");
        self.em.lcall("?ALLOC_XSTACK8");
        // Store register parameters into the frame.
        for (i, &p) in f.params.iter().enumerate() {
            if let Slot::Reg(regs) = &slots[i] {
                let regs = regs.clone();
                if let LocPos::Vreg(v) = self.pos[p] {
                    for (k, r) in regs.iter().enumerate() {
                        self.em.mov_dir_r(&Dir::V(v + k as u32), *r);
                    }
                    continue;
                }
                if unused[p] {
                    continue;
                }
                self.disp_local(p, 0);
                for (k, r) in regs.iter().enumerate() {
                    self.em.mov_a_r(*r);
                    self.em.movx_dptr_a();
                    if k + 1 < regs.len() {
                        self.em.inc_dptr();
                    }
                }
            }
        }
        let body_start = self.em.items.len();
        self.stmt(&f.body);
        if std::env::var("ICC_VSTAT").is_ok() {
            // locals in virtual registers (and whether they live across a call) / temporaries
            let calls = self.em.items[body_start..].iter().filter(|i| matches!(i, Item::Ins { mnem, ops, .. } if mnem == "LCALL" && (ops.contains("::?relay") || !ops.starts_with('?')))).count();
            eprintln!("VSTAT {} locals_v {} temps_v {} calls {}", name, vused, self.vmax.saturating_sub(vused), calls);
        }
        // A function that saves nothing needs no frame: no virtual registers, locals or
        // calls, and DPTR, R6, R7 untouched (the caller expects them kept).
        let leaf = !self.isr
            && self.vmax == 0
            && self.locals_size + self.fmax == 0
            && self.em.items[enter_idx..].iter().enumerate().all(|(k, it)| match it {
                _ if enter_idx + k < body_start => !matches!(it, Item::Ins { mnem, .. } if mnem == "MOVX"),
                Item::Ins { mnem, ops, bytes, .. } => {
                    mnem != "LCALL" && mnem != "MOVX" && mnem != "MOVC" && !ops.contains("DPTR") && !ops.contains("DPL") && !ops.contains("DPH")
                        && !ops.split(',').any(|o| o == "R6" || o == "R7") && !bytes.is_empty()
                }
                _ => true,
            });
        // Epilogue.
        let rl = self.ret_label.clone();
        self.em.label(&rl);
        if leaf {
            if self.near {
                self.em.ret();
            } else {
                self.ext("?BRET");
                self.em.ljmp("?BRET");
            }
            self.em.items.push(Item::Line(crate::lex::Loc { file: 0, line: f.end_line, col: 0 }));
            self.em.items.drain(enter_idx..body_start);
            self.patches.clear();
        } else {
        let dealloc_idx = self.em.items.len();
        self.em.mov_a_imm(0);
        self.patches.push((dealloc_idx, Patch::Dealloc));
        self.ext("?DEALLOC_XSTACK8");
        self.em.lcall("?DEALLOC_XSTACK8");
        let leave_idx = self.em.items.len();
        self.em.mov_r_imm(7, 0);
        self.patches.push((leave_idx, Patch::LeaveNv));
        let leave = if self.isr { "?INTERRUPT_LEAVE_XSP" } else if self.near { "?FUNC_LEAVE_XDATA" } else { "?BANKED_LEAVE_XDATA" };
        self.ext(leave);
        self.em.ljmp(leave);
        self.em.items.push(Item::Line(crate::lex::Loc { file: 0, line: f.end_line, col: 0 }));
        }

        // Apply the patches now that the frame is known. The passes below can leave virtual
        // registers unused: the others are then renumbered, and the function is patched and
        // optimized again with the smaller saved area.
        let raw = std::mem::take(&mut self.em.items);
        let allocated = if leaf { 0 } else { self.vmax.max(1) };
        let l = self.locals_size + self.fmax;
        if l > 255 {
            self.unsupported("a stack frame larger than 255 bytes");
        }
        // `#pragma optimize=none` (or -On): the code as generated, no optimization passes.
        let optimized = std::env::var("ICC_NOOPT").is_err() && fo.level > 0;
        // Cross call only at the high level (as the original) and without `no_cross_call`.
        let xcall_ok = fo.level >= 3 && !fo.no_cross_call;
        let mut renumber = !leaf && optimized && std::env::var("ICC_NORENUM").is_err();
        let mut nv = allocated;
        let mut tries = 0;
        // The exits read only the registers of the return value (G2).
        let ret_size = match &ft.ret {
            Ty::Void => Some(0),
            Ty::Struct(_) => None,
            t => Some(self.size(t)),
        };
        crate::opt::set_ret_size(ret_size);
        let (mut out, saved) = loop {
            let saved = if leaf { 0 } else { nv + if self.isr { 13 } else if self.near { 7 } else { 8 } };
            let mut items = raw.clone();
            for (idx, p) in self.patches.clone() {
                match p {
                    Patch::Enter => items[idx] = mov_a_neg(saved as i64),
                    Patch::Alloc => {
                        if l == 0 {
                            items[idx] = Item::Dir(String::new());
                            items[idx + 1] = Item::Dir(String::new());
                        } else {
                            items[idx] = mov_a_neg(l as i64);
                        }
                    }
                    Patch::Dealloc => {
                        if l == 0 {
                            items[idx] = Item::Dir(String::new());
                            items[idx + 1] = Item::Dir(String::new());
                        } else {
                            items[idx] = mov_a(l as i64);
                        }
                    }
                    Patch::LeaveNv => {
                        items[idx] = Item::Ins { mnem: "MOV".into(), ops: format!("R7,#0x{:x}", nv), bytes: vec![0x7F, nv as u8], relocs: vec![], comment: None }
                    }
                    Patch::Incoming(o) => items[idx] = mov_a((l + saved + o) as i64),
                }
            }
            // Comments like the original.
            let mut out = vec![Item::Label(name.clone())];
            out.extend((0..nv).map(|k| Item::Dir(format!("REQUIRE ?V{}", k))));
            let mut inserted = false;
            for it in items.into_iter() {
                let is_enter_call = matches!(&it, Item::Ins { mnem, ops, .. } if mnem == "LCALL" && (ops == "?BANKED_ENTER_XDATA" || ops == "?FUNC_ENTER_XDATA" || ops == "?INTERRUPT_ENTER_XSP"));
                out.push(it);
                if is_enter_call && !inserted {
                    out.push(Item::Comment(format!("; Saved register size: {}", saved)));
                    out.push(Item::Comment(format!("; Auto size: {}", l)));
                    inserted = true;
                }
            }
            out.retain(|i| !matches!(i, Item::Dir(s) if s.is_empty()));
            crate::opt::keep_dptr(&mut out);
            crate::obj::prune_unreachable(&mut out);
            crate::obj::peephole(&mut out);
            // Interrupt functions too: their frame helpers save every register used here.
            if !leaf && fo.level > 0 && std::env::var("ICC_NOR67").is_err() {
                crate::opt::use_r6_r7(&mut out);
            }
            if !leaf && !self.isr && fo.level >= 3 {
                crate::opt::vregs_to_regs(&mut out);
                if std::env::var("ICC_RECOLOR_EARLY").is_ok() {
                    crate::opt::recolor(&mut out);
                }
            }
            if optimized {
                for name in crate::opt::optimize(&mut out) {
                    self.ext(name);
                }
                crate::obj::peephole(&mut out);
                crate::outline::clear_a(&mut out);
                if std::env::var("ICC_NODPTR").is_err() {
                    crate::opt::dptr_step(&mut out);
                }
            }
            if renumber {
                tries += 1;
                match crate::opt::compact_vregs(&mut out, allocated).map(|n| n.max(1)) {
                    Some(n) if n == nv => {}
                    Some(n) if tries < 3 => {
                        nv = n;
                        continue;
                    }
                    _ => {
                        renumber = false;
                        nv = allocated;
                        continue;
                    }
                }
            }
            break (out, saved);
        };
        // Like the original: a function that in the end keeps nothing but DPTR (no virtual
        // registers, R6/R7 or frame) pushes and pops DPTR instead of the enter/leave helpers.
        let light = !leaf
            && optimized
            && !self.isr
            && l == 0
            && slots.iter().all(|s| !matches!(s, Slot::Stack(_)))
            && std::env::var("ICC_NOLIGHT").is_err()
            && light_frame(&mut out, self.near);
        let saved = if light {
            nv = 0;
            let stub = if self.near { "?ICC_POPDPTR_F" } else { "?ICC_POPDPTR_B" };
            self.leaves.insert(stub.to_string(), (false, 0, "POPDPTR".to_string()));
            0
        } else {
            saved
        };
        for k in 0..nv {
            self.externs.insert(format!("?V{}", k));
        }
        if optimized && std::env::var("ICC_NOXCALL").is_err() {
            crate::outline::tail_merge(&mut out, &name, 0);
            crate::obj::prune_unreachable(&mut out);
            crate::obj::peephole(&mut out);
            // Not in interrupt functions: every call adds latency and IDATA stack.
            // Banked functions are cross called together, once the module is generated.
            if xcall_ok && !self.isr && (self.near || !module_xcall()) {
                crate::outline::cross_call(&mut out, &name);
            }
        }
        let bare_isr = self.isr && l == 0 && std::env::var("ICC_NOLEAFISR").is_err() && crate::opt::leaf_isr(&mut out);
        crate::opt::set_ret_size(None);
        if optimized && !leaf && !self.isr && std::env::var("ICC_NOSHARE").is_err() {
            for (stub, frees, saved, leave) in crate::outline::share_leave(&mut out) {
                self.leaves.insert(stub, (frees, saved, leave));
            }
        }
        let istack = 0;
        // Only initialized function-scope locals and parameters whose
        // storage is known in the unoptimized CDB subset.
        let debug_locals = if matches!(ft.ret, Ty::Void) && !ft.variadic
            && fo.level == 0 && self.u.globals[g].loc.file == 0 && !self.isr {
            f.locals.iter().enumerate().filter_map(|(i, local)| {
                if unused[i] { return None; }
                let line = if local.is_param { f.start_line } else { local.debug_decl_line? };
                if f.locals.iter().filter(|other| other.name == local.name).count() != 1 { return None; }
                let code = match &local.ty {
                    Ty::Int(IntK::Char, false) => "SC:U",
                    Ty::Int(IntK::Char, true) => "SC:S",
                    Ty::Int(IntK::Short | IntK::Int, false) => "SI:U",
                    Ty::Int(IntK::Short | IntK::Int, true) => "SI:S",
                    Ty::Int(IntK::Long, false) => "SL:U",
                    Ty::Int(IntK::Long, true) => "SL:S",
                    _ => return None,
                };
                match self.pos[i] {
                    LocPos::Vreg(reg) => Some((local.name.clone(), code.to_string(), 'V', reg, line)),
                    LocPos::Frame(off) if off <= 255 => Some((local.name.clone(), code.to_string(), 'X', off, line)),
                    LocPos::Incoming(off) if l + saved + off <= 255 =>
                        Some((local.name.clone(), code.to_string(), 'X', l + saved + off, line)),
                    _ => None,
                }
            }).collect()
        } else { Vec::new() };
        let info = FuncInfo {
            name: name.clone(),
            public: self.u.globals[g].storage != Storage::Static,
            near: self.near,
            debug_file: self.u.globals[g].loc.file,
            // The first CDB subset is intentionally limited to unoptimized,
            // non-interrupt main-file void functions without varargs.
            debug_void_no_params: matches!(ft.ret, Ty::Void) && !ft.variadic
                && fo.level == 0 && self.u.globals[g].loc.file == 0 && !self.isr,
            debug_locals,
            istack,
            xstack: if bare_isr { 0 } else { saved + l },
            argframe: slots.iter().map(|s| if let Slot::Stack(_) = s { 1 } else { 0 }).sum::<u32>(),
            calls: self.calls.clone(),
        };
        Part {
            seg: if self.near { "NEAR_CODE".into() } else { "BANKED_CODE".into() },
            seg_type: if self.near { "CODE".into() } else { "HUGECODE".into() },
            reorder: false,
            root: false,
            items: out,
            line: f.start_line,
            name,
            func: Some(info),
            no_xcall: !xcall_ok,
            opt_comparisons: optimized && std::env::var_os("ICC_NOG7").is_none(),
            ..Default::default()
        }
    }

    /// Register/stack assignment of parameters (first free register rule).
    fn param_slots(&self, tys: &[Ty], variadic: bool) -> Vec<Slot> {
        let mut free = [true; 6]; // R0..R5, R0 unused
        let mut stack = 0u32;
        let mut out = Vec::new();
        for t in tys {
            let n = self.size(t);
            let is_struct = matches!(t, Ty::Struct(_) | Ty::Array(..));
            let mut regs: Option<Vec<u8>> = None;
            if !variadic && !is_struct {
                let cand: Vec<Vec<u8>> = match n {
                    1 => vec![vec![1], vec![2], vec![3], vec![4], vec![5]],
                    2 => vec![vec![2, 3], vec![4, 5]],
                    3 => vec![vec![1, 2, 3]],
                    4 => vec![vec![2, 3, 4, 5]],
                    _ => vec![],
                };
                for c in cand {
                    if c.iter().all(|&r| free[r as usize]) {
                        for &r in &c {
                            free[r as usize] = false;
                        }
                        regs = Some(c);
                        break;
                    }
                }
            }
            match regs {
                Some(r) => out.push(Slot::Reg(r)),
                None => {
                    out.push(Slot::Stack(stack));
                    stack += n;
                }
            }
        }
        out
    }

    // ================================================================== statements

    fn stmt(&mut self, s: &Stmt) {
        // The position of the statement for the lifetimes of the locals; inside it (and after
        // a nested statement) the enclosing statement's position holds again.
        let saved = self.cur_pos;
        if let Some(p) = self.lifetimes.as_ref().and_then(|l| l.pos.get(&(s as *const Stmt))) {
            self.cur_pos = Some(*p);
        }
        self.stmt_at(s);
        self.cur_pos = saved;
    }

    fn stmt_at(&mut self, s: &Stmt) {
        match s {
            Stmt::Empty => {}
            Stmt::Line(l) => {
                self.last_line = Some(*l);
                self.em.items.push(Item::Line(*l))
            }
            Stmt::Block(v) => {
                for x in v {
                    self.stmt(x);
                }
            }
            Stmt::Expr(e) => {
                self.cur_loc = e.loc;
                self.gen_void(e);
            }
            Stmt::If(c, a, b) => {
                self.cur_loc = c.loc;
                let lelse = self.new_label();
                self.branch(c, &lelse, false);
                self.stmt(a);
                if let Some(b) = b {
                    let lend = self.new_label();
                    self.em.branch(Cond::Always, &lend);
                    self.em.label(&lelse);
                    self.stmt(b);
                    self.em.label(&lend);
                } else {
                    self.em.label(&lelse);
                }
            }
            Stmt::While(c, body) => {
                let ltop = self.new_label();
                let lend = self.new_label();
                self.em.label(&ltop);
                self.branch(c, &lend, false);
                self.breaks.push(lend.clone());
                self.conts.push(ltop.clone());
                self.stmt(body);
                self.breaks.pop();
                self.conts.pop();
                self.em.branch(Cond::Always, &ltop);
                self.em.label(&lend);
            }
            Stmt::DoWhile(body, c) => {
                let ltop = self.new_label();
                let lcont = self.new_label();
                let lend = self.new_label();
                self.em.label(&ltop);
                self.breaks.push(lend.clone());
                self.conts.push(lcont.clone());
                self.stmt(body);
                self.breaks.pop();
                self.conts.pop();
                self.em.label(&lcont);
                self.branch(c, &ltop, true);
                self.em.label(&lend);
            }
            Stmt::For(init, cond, step, body) => {
                if let Some(e) = init {
                    self.gen_void(e);
                }
                let ltop = self.new_label();
                let lcont = self.new_label();
                let lend = self.new_label();
                self.em.label(&ltop);
                if let Some(c) = cond {
                    self.branch(c, &lend, false);
                }
                self.breaks.push(lend.clone());
                self.conts.push(lcont.clone());
                self.stmt(body);
                self.breaks.pop();
                self.conts.pop();
                self.em.label(&lcont);
                if let Some(e) = step {
                    self.gen_void(e);
                }
                self.em.branch(Cond::Always, &ltop);
                self.em.label(&lend);
            }
            Stmt::Switch(e, body, cases, def) => {
                self.cur_loc = e.loc;
                let lend = self.new_label();
                let mut labels = HashMap::new();
                // A promoted byte (`switch (u8)`): compare the byte itself; case values it
                // cannot hold never match.
                let src: Option<&Expr> = match &e.k {
                    EK::Cast(x) if self.u.types.is_integer(&x.ty) && self.size(&x.ty) == 1 && self.size(&e.ty) > 1 && std::env::var("ICC_NOSWITCH8").is_err() => Some(x),
                    _ if self.size(&e.ty) == 1 && std::env::var("ICC_NOSWITCH8").is_err() => Some(e),
                    _ => None,
                };
                if let Some(x) = src {
                    let signed = self.signed(&x.ty);
                    let fits = |v: i64| if signed { (-128..=127).contains(&v) } else { (0..=255).contains(&v) };
                    let mut sorted: Vec<(u8, usize)> = cases.iter().filter(|(v, _)| fits(*v)).map(|(v, id)| (*v as u8, *id)).collect();
                    sorted.sort_by_key(|&(v, _)| v);
                    for (_, id) in cases {
                        let l = self.new_label();
                        labels.insert(*id, l);
                    }
                    if let Some(d) = def {
                        let l = self.new_label();
                        labels.insert(*d, l);
                    }
                    for run in adjacent_case_labels(body) {
                        let shared = labels[&run[run.len() - 1]].clone();
                        for id in run {
                            labels.insert(id, shared.clone());
                        }
                    }
                    let default_label = def.map_or_else(|| lend.clone(), |d| labels[&d].clone());

                    let mut ranges: Vec<(u8, u8, String)> = Vec::new();
                    let mut singles: Vec<(u8, String)> = Vec::new();
                    let mut i = 0;
                    while i < sorted.len() {
                        let first = sorted[i].0;
                        let target = labels[&sorted[i].1].clone();
                        let mut last = first;
                        i += 1;
                        while i < sorted.len() && u16::from(sorted[i].0) == u16::from(last) + 1 && labels[&sorted[i].1] == target {
                            last = sorted[i].0;
                            i += 1;
                        }
                        if first == last {
                            singles.push((first, target));
                        } else {
                            ranges.push((first, last, target));
                        }
                    }
                    let mut chain_cost = 2usize;
                    let mut at = 0u8;
                    for &(v, _) in &sorted {
                        let d = v.wrapping_sub(at);
                        chain_cost += if d == 0 { 2 } else if d == 1 { 3 } else { 4 };
                        at = v;
                    }
                    let table_cost = 7 + 4 * ranges.len() + 3 * singles.len();
                    // `?UC_SWITCH_SPARSE` (iar_switch.s51) with its inline table: LCALL, range and
                    // single counts, {first, last, DW label}*, {value, DW label}*, DW default.
                    // The chain estimate counts every JZ short; the margin of 8 covers the frame a
                    // leaf function needs once the routine changes DPTR (measured on Z-Stack: 0
                    // gains 1 byte more, -4 loses on MyApp). The counts are bytes: 256 singles
                    // would wrap to 0.
                    let sparse = std::env::var_os("ICC_NOSWITCHSPARSE").is_none() && singles.len() < 256 && chain_cost >= table_cost + 8;

                    self.gen_to(x, &Dst::A);
                    if sparse {
                        self.rt("?UC_SWITCH_SPARSE");
                        self.em.items.push(switch_db(ranges.len() as u8));
                        for (first, last, target) in ranges {
                            self.em.items.push(switch_db(first));
                            self.em.items.push(switch_db(last));
                            self.em.items.push(switch_dw(&target));
                        }
                        self.em.items.push(switch_db(singles.len() as u8));
                        for (value, target) in singles {
                            self.em.items.push(switch_db(value));
                            self.em.items.push(switch_dw(&target));
                        }
                        self.em.items.push(switch_dw(&default_label));
                    } else {
                        // Cases in ascending byte order, A stepped from one value to the next
                        // (`DEC A` / `ADD A,#-d`) and tested with `JZ`.
                        let mut at = 0u8;
                        for (v, id) in sorted {
                            let d = v.wrapping_sub(at);
                            if d == 1 {
                                self.em.raw("DEC", "A".into(), vec![0x14], vec![]);
                            } else if d != 0 {
                                self.em.alu_imm(Alu::Add, (-i64::from(d)) & 0xff);
                            }
                            at = v;
                            let l = labels[&id].clone();
                            self.em.branch(Cond::Z, &l);
                        }
                        self.em.branch(Cond::Always, &default_label);
                    }
                    self.case_labels.push(labels);
                    self.breaks.push(lend.clone());
                    self.stmt(body);
                    self.breaks.pop();
                    self.case_labels.pop();
                    self.em.label(&lend);
                    return;
                }
                self.gen(e);
                let n = self.size(&e.ty);
                for (v, id) in cases {
                    let l = self.new_label();
                    labels.insert(*id, l.clone());
                    let skip = self.new_label();
                    for k in 0..n {
                        self.em.mov_a_r(rr(k));
                        let b = (v >> (8 * k)) & 0xff;
                        if b != 0 {
                            self.em.alu_imm(Alu::Xrl, b);
                        }
                        if k + 1 < n {
                            self.em.branch(Cond::NZ, &skip);
                        } else {
                            self.em.branch(Cond::Z, &l);
                        }
                    }
                    self.em.label(&skip);
                }
                if let Some(d) = def {
                    let l = self.new_label();
                    labels.insert(*d, l.clone());
                    self.em.branch(Cond::Always, &l);
                } else {
                    self.em.branch(Cond::Always, &lend);
                }
                self.case_labels.push(labels);
                self.breaks.push(lend.clone());
                self.stmt(body);
                self.breaks.pop();
                self.case_labels.pop();
                self.em.label(&lend);
            }
            Stmt::CaseLabel(id) => {
                if let Some(l) = self.case_labels.last().and_then(|m| m.get(id)).cloned() {
                    self.em.label(&l);
                }
            }
            Stmt::Break => {
                if let Some(l) = self.breaks.last().cloned() {
                    self.em.branch(Cond::Always, &l);
                }
            }
            Stmt::Continue => {
                if let Some(l) = self.conts.last().cloned() {
                    self.em.branch(Cond::Always, &l);
                }
            }
            Stmt::Return(e) => {
                if let Some(e) = e {
                    self.cur_loc = e.loc;
                    if matches!(e.ty, Ty::Struct(_)) {
                        self.unsupported("returning a struct");
                    } else if e.ty != Ty::Void {
                        let n = self.size(&e.ty);
                        self.gen_to(e, &Self::ret_dst(n));
                    } else {
                        self.gen_void(e);
                    }
                }
                let l = self.ret_label.clone();
                self.em.branch(Cond::Always, &l);
            }
            Stmt::Goto(l) => {
                let lab = self.user_label(l);
                self.em.branch(Cond::Always, &lab);
            }
            Stmt::Label(l) => {
                let lab = self.user_label(l);
                self.em.label(&lab);
            }
            Stmt::Init(id, stores, zero) => self.local_init(*id, stores, *zero),
        }
    }

    fn user_label(&mut self, l: &str) -> String {
        if let Some(x) = self.user_labels.get(l) {
            return x.clone();
        }
        let x = self.new_label();
        self.user_labels.insert(l.to_string(), x.clone());
        x
    }

    fn ret_to_acc(&mut self, n: u32) {
        match n {
            1 => {
                self.em.mov_a_r(1);
                self.em.mov_r_a(2);
            }
            3 => {
                self.em.mov_a_r(3);
                self.em.mov_r_a(4);
                self.em.mov_a_r(2);
                self.em.mov_r_a(3);
                self.em.mov_a_r(1);
                self.em.mov_r_a(2);
            }
            _ => {}
        }
    }

    fn local_init(&mut self, id: usize, stores: &[(u32, Expr)], zero: bool) {
        if let LocPos::Vreg(v) = self.pos[id] {
            for (off, e) in stores {
                self.cur_loc = e.loc;
                if *off == 0 {
                    let l = Expr { k: EK::Local(id), ty: self.cur_tys[id].clone(), loc: e.loc };
                    if self.long_area_assign(None, &l, e, false) {
                        continue;
                    }
                }
                self.gen_to(e, &Dst::V(v + off));
            }
            return;
        }
        let lty = match self.pos.get(id) {
            Some(_) => self.local_ty(id),
            None => return,
        };
        let total = self.size(&lty);
        if zero && total > 0 {
            self.disp_local(id, 0);
            self.zero_fill(total);
        }
        for (off, e) in stores {
            self.cur_loc = e.loc;
            if let (EK::Str(s), Ty::Array(_, Some(n))) = (&e.k, &e.ty) {
                let name = self.string_sym(*s);
                let len = (self.u.strings[*s].len() as u32).min(*n);
                self.em.mov_dptr_sym(&name, 0);
                self.em.mov_r_dir(4, &DPL);
                self.em.mov_r_dir(5, &DPH);
                self.disp_local(id, *off);
                self.em.mov_r_dir(2, &DPL);
                self.em.mov_r_dir(3, &DPH);
                self.copy_block(len, false);
                continue;
            }
            if matches!(e.ty, Ty::Struct(_)) {
                let (code, n) = self.struct_src_addr(e);
                self.em.mov_a_r(2);
                self.em.mov_r_a(4);
                self.em.mov_a_r(3);
                self.em.mov_r_a(5);
                self.disp_local(id, *off);
                self.em.mov_r_dir(2, &DPL);
                self.em.mov_r_dir(3, &DPH);
                self.copy_block(n, code);
                continue;
            }
            if zero {
                if let EK::Num(0) = e.k {
                    continue;
                }
            }
            self.gen(e);
            let n = self.size(&e.ty);
            self.disp_local(id, *off);
            self.store(&Place::Dptr { code: false }, n, false);
        }
    }

    fn local_ty(&self, id: usize) -> Ty {
        self.cur_tys.get(id).cloned().unwrap_or_else(int_t)
    }

    fn zero_fill(&mut self, n: u32) {
        // DPTR points to the area.
        let mut left = n;
        while left > 0 {
            let chunk = left.min(255);
            self.em.mov_r_imm(0, chunk as i64);
            self.em.clr_a();
            self.em.movx_dptr_a();
            self.em.inc_dptr();
            self.em.djnz_r0_back("$-2", 4);
            left -= chunk;
        }
    }

    /// Copy `n` bytes from R5:R4 (xdata, or code when `code`) to R3:R2 (xdata).
    fn copy_block(&mut self, n: u32, code: bool) {
        if n == 0 {
            return;
        }
        // All callers consume these address registers while copying. The runtime leaves
        // different final addresses in them, but no caller uses those values afterwards.
        if self.runtime_copy && !code && n <= 255 {
            self.em.mov_dir_r(&DPL, 4);
            self.em.mov_dir_r(&DPH, 5);
            self.em.mov_a_r(2);
            self.em.mov_r_a(4);
            self.em.mov_a_r(3);
            self.em.mov_r_a(5);
            self.em.mov_a_imm(n as i64);
            self.rt("?MOVE_LONG8_XDATA_XDATA");
            return;
        }
        let mut left = n;
        while left > 0 {
            let chunk = left.min(255);
            self.em.mov_r_imm(0, chunk as i64);
            let start = self.em.items.len();
            self.em.mov_dir_r(&DPL, 4);
            self.em.mov_dir_r(&DPH, 5);
            if code {
                self.em.clr_a();
                self.em.movc();
            } else {
                self.em.movx_a_dptr();
            }
            self.em.inc_dptr();
            self.em.mov_r_dir(4, &DPL);
            self.em.mov_r_dir(5, &DPH);
            self.em.mov_dir_r(&DPL, 2);
            self.em.mov_dir_r(&DPH, 3);
            self.em.movx_dptr_a();
            self.em.inc_dptr();
            self.em.mov_r_dir(2, &DPL);
            self.em.mov_r_dir(3, &DPH);
            let body: u32 = self.em.items[start..].iter().map(|i| if let Item::Ins { bytes, .. } = i { bytes.len() as u32 } else { 0 }).sum();
            self.em.djnz_r0_back(&format!("$-{}", body), (body + 2) as i64);
            left -= chunk;
        }
    }

    // ================================================================== conditions

    /// Jump to `target` when `e` is true (`when`) or false (!when).
    fn branch(&mut self, e: &Expr, target: &str, when: bool) {
        match &e.k {
            EK::Num(v) => {
                if (*v != 0) == when {
                    self.em.branch(Cond::Always, target);
                }
            }
            EK::Unary(UOp::Not, x) => self.branch(x, target, !when),
            EK::Bin(BOp::LAnd, a, b) => {
                if when {
                    let skip = self.new_label();
                    self.branch(a, &skip, false);
                    self.branch(b, target, true);
                    self.em.label(&skip);
                } else {
                    self.branch(a, target, false);
                    self.branch(b, target, false);
                }
            }
            EK::Bin(BOp::LOr, a, b) => {
                if when {
                    self.branch(a, target, true);
                    self.branch(b, target, true);
                } else {
                    let skip = self.new_label();
                    self.branch(a, &skip, true);
                    self.branch(b, target, false);
                    self.em.label(&skip);
                }
            }
            EK::Bin(op @ (BOp::Eq | BOp::Ne | BOp::Lt | BOp::Gt | BOp::Le | BOp::Ge), a, b) => {
                let c = self.compare(*op, a, b);
                let c = if when { c } else { invert(c) };
                self.em.branch(c, target);
            }
            _ if self.sfr_bit(e).is_some() => {
                let b = self.sfr_bit(e).unwrap();
                self.mov_c_bit(b);
                self.em.branch(if when { Cond::C } else { Cond::NC }, target);
            }
            _ if self.vreg_of(e).is_some() => {
                let v = self.vreg_of(e).unwrap();
                let n = self.size(&e.ty);
                self.em.mov_a_dir(&Dir::V(v));
                for k in 1..n {
                    self.em.alu_dir(Alu::Orl, &Dir::V(v + k));
                }
                self.em.branch(if when { Cond::NZ } else { Cond::Z }, target);
            }
            // `x & mask` with a byte on one side: only the low byte can be non-zero.
            EK::Bin(BOp::And, ..) if self.byte_and(e).is_some() => {
                let n = self.byte_and(e).unwrap();
                self.branch(&n, target, when);
            }
            _ => {
                self.gen(e);
                let n = self.size(&e.ty);
                self.em.mov_a_r(2);
                for k in 1..n {
                    self.em.alu_r(Alu::Orl, rr(k));
                }
                self.em.branch(if when { Cond::NZ } else { Cond::Z }, target);
            }
        }
    }

    /// Emit a comparison; returns the condition that is true when `a op b` holds.
    fn compare(&mut self, op: BOp, a: &Expr, b: &Expr) -> Cond {
        // Compare at the operands' own width when both were widened the same way.
        if let Some((na, nb)) = self.narrow_pair(a, b) {
            // A signed value widened to an unsigned type must be ordered as unsigned.
            let order_ok = matches!(op, BOp::Eq | BOp::Ne) || !self.signed(&na.ty) || self.signed(&a.ty);
            if order_ok && ((na.ty != a.ty) || (nb.ty != b.ty)) {
                return self.compare(op, &na, &nb);
            }
        }
        let n = self.size(&a.ty).max(self.size(&b.ty));
        // A 32-bit local in virtual registers against a constant or an xdata object: the
        // runtime comparisons (`?UL_GE_X`...), like the original.
        if n == 4 && const_of(b) != Some(0) {
            let swap = |op: BOp| match op {
                BOp::Lt => BOp::Gt,
                BOp::Gt => BOp::Lt,
                BOp::Le => BOp::Ge,
                BOp::Ge => BOp::Le,
                o => o,
            };
            let pick = if self.long_vreg(a).is_some() && self.long_operand_ok(b) {
                Some((a, b, op))
            } else if self.long_vreg(b).is_some() && self.long_operand_ok(a) {
                Some((b, a, swap(op)))
            } else {
                None
            };
            if let Some((x, y, op)) = pick {
                let signed = self.signed(&a.ty);
                let v = self.long_vreg(x).unwrap();
                self.long_operand(y);
                self.em.mov_r0_addr(&Dir::V(v));
                let (routine, cond) = match (op, signed) {
                    (BOp::Eq, _) => ("?L_EQ_X", Cond::Z),
                    (BOp::Ne, _) => ("?L_EQ_X", Cond::NZ),
                    (BOp::Ge, false) => ("?UL_GE_X", Cond::C),
                    (BOp::Lt, false) => ("?UL_GE_X", Cond::NC),
                    (BOp::Gt, false) => ("?UL_GT_X", Cond::C),
                    (BOp::Le, false) => ("?UL_GT_X", Cond::NC),
                    (BOp::Ge, true) => ("?SL_GE_X", Cond::C),
                    (BOp::Lt, true) => ("?SL_GE_X", Cond::NC),
                    (BOp::Gt, true) => ("?SL_GT_X", Cond::C),
                    // Le, signed (compare is only given relations)
                    _ => ("?SL_GT_X", Cond::NC),
                };
                self.rt(routine);
                return cond;
            }
        }
        match op {
            BOp::Eq | BOp::Ne => {
                if let (Some(v), Some(d), true) = (const_of(b), self.vreg_of(a), n < 4 || const_of(b) == Some(0)) {
                    for k in 0..n {
                        self.em.mov_a_dir(&Dir::V(d + k));
                        let byte = (v >> (8 * k)) & 0xff;
                        if byte != 0 {
                            self.em.alu_imm(Alu::Xrl, byte);
                        }
                        if k + 1 < n {
                            self.em.mov_r_a(rr(k));
                        }
                    }
                    for k in 0..n.saturating_sub(1) {
                        self.em.alu_r(Alu::Orl, rr(k));
                    }
                    return if op == BOp::Eq { Cond::Z } else { Cond::NZ };
                }
                if let Some(v) = const_of(b).filter(|v| n < 4 || *v == 0) {
                    self.gen(a);
                    if v == 0 {
                        self.em.mov_a_r(2);
                        for k in 1..n {
                            self.em.alu_r(Alu::Orl, rr(k));
                        }
                    } else {
                        for k in 0..n {
                            self.em.mov_a_r(rr(k));
                            let byte = (v >> (8 * k)) & 0xff;
                            if byte != 0 {
                                self.em.alu_imm(Alu::Xrl, byte);
                            }
                            if k + 1 < n {
                                self.em.mov_r_a(rr(k));
                            }
                        }
                        for k in 0..n.saturating_sub(1) {
                            self.em.alu_r(Alu::Orl, rr(k));
                        }
                    }
                } else if let Some(src) = self.direct_operand(b, n) {
                    self.gen(a);
                    for k in 0..n {
                        self.em.mov_a_r(rr(k));
                        self.alu_src(Alu::Xrl, &src, k);
                        if k + 1 < n {
                            self.em.mov_r_a(rr(k));
                        }
                    }
                    for k in 0..n.saturating_sub(1) {
                        self.em.alu_r(Alu::Orl, rr(k));
                    }
                } else {
                    self.gen(a);
                    let t = self.tmp_save(n);
                    self.gen(b);
                    let ops = self.tmp_opnds(&t);
                    for k in 0..n {
                        self.mov_a_op(ops[k as usize]);
                        self.em.alu_r(Alu::Xrl, rr(k));
                        if k + 1 < n {
                            self.em.mov_r_a(rr(k));
                        }
                    }
                    for k in 0..n.saturating_sub(1) {
                        self.em.alu_r(Alu::Orl, rr(k));
                    }
                    self.tmp_free(t);
                }
                if op == BOp::Eq { Cond::Z } else { Cond::NZ }
            }
            _ => {
                // l < r  <=>  borrow of l - r
                let (l, r, lt) = match op {
                    BOp::Lt => (a, b, true),
                    BOp::Ge => (a, b, false),
                    BOp::Gt => (b, a, true),
                    _ => (b, a, false), // Le: !(b < a)
                };
                let signed = self.signed(&a.ty);
                // l - r with a constant (or, unsigned, a register variable) on one side.
                let usable = |s: &Src| !signed || matches!(s, Src::Imm(_));
                if let Some(src) = self.direct_operand(r, n).filter(usable) {
                    self.gen(l);
                    if signed {
                        let top = rr(n - 1);
                        self.em.mov_a_r(top);
                        self.em.alu_imm(Alu::Xrl, 0x80);
                        self.em.mov_r_a(top);
                    }
                    self.em.clr_c();
                    for k in 0..n {
                        self.em.mov_a_r(rr(k));
                        match src {
                            Src::Imm(v) if signed && k + 1 == n => self.em.alu_imm(Alu::Subb, ((v >> (8 * k)) ^ 0x80) & 0xff),
                            _ => self.alu_src(Alu::Subb, &src, k),
                        }
                    }
                    return if lt { Cond::C } else { Cond::NC };
                }
                if let Some(src) = self.direct_operand(l, n).filter(usable) {
                    self.gen(r);
                    if signed {
                        let top = rr(n - 1);
                        self.em.mov_a_r(top);
                        self.em.alu_imm(Alu::Xrl, 0x80);
                        self.em.mov_r_a(top);
                    }
                    self.em.clr_c();
                    for k in 0..n {
                        match src {
                            Src::Imm(v) => {
                                let flip = if signed && k + 1 == n { 0x80 } else { 0 };
                                self.em.mov_a_imm(((v >> (8 * k)) ^ flip) & 0xff);
                            }
                            Src::V(v) => self.em.mov_a_dir(&Dir::V(v + k)),
                        }
                        self.em.alu_r(Alu::Subb, rr(k));
                    }
                    return if lt { Cond::C } else { Cond::NC };
                }
                self.gen(l);
                let t = self.tmp_save(n);
                self.gen(r);
                let ops = self.tmp_opnds(&t);
                if signed {
                    let top = rr(n - 1);
                    self.em.mov_a_r(top);
                    self.em.alu_imm(Alu::Xrl, 0x80);
                    self.em.mov_r_a(top);
                }
                self.em.clr_c();
                for k in 0..n {
                    self.mov_a_op(ops[k as usize]);
                    if signed && k + 1 == n {
                        self.em.alu_imm(Alu::Xrl, 0x80);
                    }
                    self.em.alu_r(Alu::Subb, rr(k));
                }
                self.tmp_free(t);
                if lt { Cond::C } else { Cond::NC }
            }
        }
    }

    // ================================================================== expressions

    fn gen_void(&mut self, e: &Expr) {
        match &e.k {
            EK::Assign(..) | EK::IncDec { .. } => self.gen_assign_like(e, false),
            EK::Call(..) => self.gen_call(e),
            EK::Comma(a, b) => {
                self.gen_void(a);
                self.gen_void(b);
            }
            EK::Cast(x) if e.ty == Ty::Void => self.gen_void(x),
            EK::Cond(c, a, b) => {
                let lelse = self.new_label();
                let lend = self.new_label();
                self.branch(c, &lelse, false);
                self.gen_void(a);
                self.em.branch(Cond::Always, &lend);
                self.em.label(&lelse);
                self.gen_void(b);
                self.em.label(&lend);
            }
            EK::Intrinsic(..) => self.gen(e),
            _ => {
                if e.ty != Ty::Void && !matches!(e.ty, Ty::Struct(_)) {
                    self.gen(e);
                }
            }
        }
    }

    /// Evaluate `e` into `dst`. This is the entry point that the destination-driven steps
    /// (G1..G8 in HANDOFF_OTTIMIZZAZIONI.md) specialise; for now it is `gen` into R2.. plus
    /// exactly the copy each caller used to emit, so the code is unchanged.
    fn gen_to(&mut self, e: &Expr, dst: &Dst) {
        if let Dst::Regs(regs) = dst {
            if regs.len() == 1 && self.byte_join_to(e, regs[0]) {
                return;
            }
            // G2: a call result already in the wanted registers (R1, R1..R3) is not moved.
            if g2_on() && matches!(e.k, EK::Call(..)) && matches!(Self::ret_dst(self.size(&e.ty)), Dst::Regs(r) if r == *regs) {
                self.gen_call_to(e, false);
                return;
            }
            // A three-byte `?:` into R1..R3: each arm there, no copy after the join.
            if let EK::Cond(c, a, b) = &e.k {
                if g2_on() && regs.len() == 3 && a.ty == e.ty && b.ty == e.ty {
                    let lelse = self.new_label();
                    let lend = self.new_label();
                    self.branch(c, &lelse, false);
                    self.gen_to(a, dst);
                    self.em.branch(Cond::Always, &lend);
                    self.em.label(&lelse);
                    self.gen_to(b, dst);
                    self.em.label(&lend);
                    return;
                }
            }
        }
        self.gen(e);
        match dst {
            Dst::Acc => {}
            Dst::A => self.em.mov_a_r(2),
            Dst::Regs(regs) => {
                // Ascending order: the slots never sit above their source byte in R2...
                for (k, r) in regs.iter().enumerate() {
                    let src = rr(k as u32);
                    if *r != src {
                        self.em.mov_a_r(src);
                        self.em.mov_r_a(*r);
                    }
                }
            }
            Dst::V(v) => {
                let n = self.size(&e.ty);
                self.store(&Place::Direct(Dir::V(*v)), n, false);
            }
            Dst::Dptr => {
                self.em.mov_dir_r(&DPL, 2);
                self.em.mov_dir_r(&DPH, 3);
            }
        }
    }

    /// G2: a one-byte value built on several paths (`?:`, a comparison, `&&`, `||`, `!`) is
    /// computed straight into register `r`, so that no copy follows the join (the straight-line
    /// copies are removed by `opt`). `false`: not such an expression, nothing emitted.
    fn byte_join_to(&mut self, e: &Expr, r: u8) -> bool {
        if !g2_on() || self.size(&e.ty) != 1 || !self.u.types.is_integer(&e.ty) {
            return false;
        }
        let bool_into = |g: &mut Self, c: Cond, first: i64| {
            let l1 = g.new_label();
            let lend = g.new_label();
            g.em.branch(c, &l1);
            g.em.mov_r_imm(r, first);
            g.em.branch(Cond::Always, &lend);
            g.em.label(&l1);
            g.em.mov_r_imm(r, 1 - first);
            g.em.label(&lend);
        };
        // A cast to one byte of a 0/1 value keeps it; a cast of `?:` goes into both arms.
        let mut e = e;
        while let EK::Cast(x) = &e.k {
            let int = self.u.types.is_integer(&x.ty);
            match &x.k {
                EK::Bin(BOp::LAnd | BOp::LOr | BOp::Eq | BOp::Ne | BOp::Lt | BOp::Gt | BOp::Le | BOp::Ge, ..) | EK::Unary(UOp::Not, _) if int => e = &**x,
                EK::Cond(c, a, b) if int => {
                    let arm = |y: &Expr| Expr { k: EK::Cast(Box::new(y.clone())), ty: e.ty.clone(), loc: y.loc };
                    let ce = Expr { k: EK::Cond(c.clone(), Box::new(arm(a)), Box::new(arm(b))), ty: e.ty.clone(), loc: e.loc };
                    return self.byte_join_to(&ce, r);
                }
                // A byte reinterpreted (not converted to bool, which tests it).
                EK::Cast(_) if int && self.size(&x.ty) == 1 && x.ty != Ty::Bool && e.ty != Ty::Bool => e = &**x,
                // Conversion to bool, like `convert`: 1 when any byte is non-zero.
                _ if e.ty == Ty::Bool && x.ty != Ty::Bool && (int || matches!(x.ty, Ty::Ptr(..))) => {
                    self.gen(x);
                    self.em.mov_a_r(2);
                    for k in 1..self.size(&x.ty) {
                        self.em.alu_r(Alu::Orl, rr(k));
                    }
                    bool_into(self, Cond::NZ, 0);
                    return true;
                }
                _ => return false,
            }
        }
        match &e.k {
            EK::Cond(c, a, b) => {
                let lelse = self.new_label();
                let lend = self.new_label();
                self.branch(c, &lelse, false);
                self.gen_to(a, &Dst::Regs(vec![r]));
                self.em.branch(Cond::Always, &lend);
                self.em.label(&lelse);
                self.gen_to(b, &Dst::Regs(vec![r]));
                self.em.label(&lend);
            }
            EK::Bin(op @ (BOp::Eq | BOp::Ne | BOp::Lt | BOp::Gt | BOp::Le | BOp::Ge), a, b) => {
                let c = self.compare(*op, a, b);
                bool_into(self, c, 0);
            }
            // Like `gen_bin`: false jumps, true falls through.
            EK::Bin(BOp::LAnd | BOp::LOr, ..) => {
                let lf = self.new_label();
                let lend = self.new_label();
                self.branch(e, &lf, false);
                self.em.mov_r_imm(r, 1);
                self.em.branch(Cond::Always, &lend);
                self.em.label(&lf);
                self.em.mov_r_imm(r, 0);
                self.em.label(&lend);
            }
            EK::Unary(UOp::Not, x) => {
                // Like `gen`: the operand in A, then 1 when it is zero.
                self.gen(x);
                let xn = self.size(&x.ty);
                self.em.mov_a_r(2);
                for k in 1..xn {
                    self.em.alu_r(Alu::Orl, rr(k));
                }
                bool_into(self, Cond::Z, 0);
            }
            _ => return false,
        }
        true
    }

    /// The registers a returned value of `n` bytes leaves in (R1 for a byte, R1..R3 for three
    /// bytes, R2.. otherwise).
    fn ret_dst(n: u32) -> Dst {
        match n {
            1 => Dst::Regs(vec![1]),
            3 => Dst::Regs(vec![1, 2, 3]),
            _ => Dst::Acc,
        }
    }

    /// Evaluate `e` into the accumulator R2.. (size of its type).
    fn gen(&mut self, e: &Expr) {
        let n = self.size(&e.ty);
        match &e.k {
            EK::Num(v) => {
                if n == 4 {
                    self.load_long_const(*v);
                    return;
                }
                for k in 0..n {
                    self.em.mov_r_imm(rr(k), (v >> (8 * k)) & 0xff);
                }
            }
            EK::FNum(_) => self.unsupported("floating point at run time"),
            EK::Str(s) => {
                let name = self.string_sym(*s);
                self.em.mov_dptr_sym(&name, 0);
                self.em.mov_r_dir(2, &DPL);
                self.em.mov_r_dir(3, &DPH);
            }
            EK::Member(_, _, Some(_)) if self.sfr_bit(e).is_some() => {
                let b = self.sfr_bit(e).unwrap();
                self.mov_c_bit(b);
                self.bool_from_carry(n);
            }
            EK::Global(_) | EK::Local(_) | EK::Deref(_) | EK::Member(..) => {
                if matches!(e.ty, Ty::Struct(_)) {
                    self.unsupported("a struct value in this context");
                    return;
                }
                let bits = if let EK::Member(_, _, Some(b)) = &e.k { Some(*b) } else { None };
                let p = self.place(e);
                match bits {
                    None => self.load(&p, n),
                    Some((bit, w)) => {
                        self.load(&p, n);
                        self.extract_bits(n, bit as u32, w as u32, self.signed(&e.ty));
                    }
                }
            }
            EK::Addr(x) => self.gen_addr(x, &e.ty),
            EK::Cast(x) => {
                if e.ty == Ty::Void {
                    self.gen_void(x);
                    return;
                }
                if matches!(x.ty, Ty::Float) || matches!(e.ty, Ty::Float) {
                    self.unsupported("floating point");
                    return;
                }
                if self.size(&e.ty) < self.size(&x.ty) && self.u.types.is_integer(&e.ty) {
                    if let Some(nx) = self.narrow(x, &e.ty) {
                        self.gen(&nx);
                        return;
                    }
                }
                self.gen(x);
                self.convert(&x.ty, &e.ty);
            }
            EK::Unary(op, x) => {
                self.gen(x);
                match op {
                    UOp::Neg => {
                        self.em.clr_c();
                        for k in 0..n {
                            self.em.clr_a();
                            self.em.alu_r(Alu::Subb, rr(k));
                            self.em.mov_r_a(rr(k));
                        }
                    }
                    UOp::BitNot => {
                        for k in 0..n {
                            self.em.mov_a_r(rr(k));
                            self.em.cpl_a();
                            self.em.mov_r_a(rr(k));
                        }
                    }
                    UOp::Not => {
                        let xn = self.size(&x.ty);
                        self.em.mov_a_r(2);
                        for k in 1..xn {
                            self.em.alu_r(Alu::Orl, rr(k));
                        }
                        // A==0 -> 1 else 0
                        self.bool_from_z(n, true);
                    }
                }
            }
            EK::Bin(op, a, b) => self.gen_bin(*op, a, b, &e.ty),
            EK::Assign(..) | EK::IncDec { .. } => self.gen_assign_like(e, true),
            EK::Cond(c, a, b) => {
                let lelse = self.new_label();
                let lend = self.new_label();
                self.branch(c, &lelse, false);
                self.gen(a);
                self.em.branch(Cond::Always, &lend);
                self.em.label(&lelse);
                self.gen(b);
                self.em.label(&lend);
            }
            EK::Call(..) => self.gen_call(e),
            EK::Comma(a, b) => {
                self.gen_void(a);
                self.gen(b);
            }
            EK::Intrinsic(name, _) if name.starts_with("asm:") => self.inline_asm(&name[4..]),
            EK::Intrinsic(name, _) if name.starts_with("sfb:") || name.starts_with("sfe:") => {
                let op = if name.starts_with("sfb") { "SFB" } else { "SFE" };
                let sym = format!("{}({})", op, &name[4..]);
                if !self.segments.iter().any(|s| s == &name[4..]) {
                    self.segments.push(name[4..].to_string());
                }
                let lo = Reloc { at: 1, kind: RelKind::Low8, target: Target::Sym(sym.clone()), addend: 0 };
                self.em.raw("MOV", format!("R2,#{} & 0xff", sym), vec![0x7A, 0], vec![lo.clone()]);
                self.em.raw("MOV", format!("R3,#({} >> 8) & 0xff", sym), vec![0x7B, 0], vec![lo]);
            }
            EK::Intrinsic(name, args) => match name.as_str() {
                "__disable_interrupt" => self.em.clr_ea(),
                "__enable_interrupt" => self.em.setb_ea(),
                "__no_operation" => self.em.nop(),
                "__get_interrupt_state" => {
                    self.em.mov_c_ea();
                    self.em.clr_a();
                    self.em.rlc();
                    self.em.mov_r_a(2);
                    for k in 1..n {
                        self.em.mov_r_imm(rr(k), 0);
                    }
                }
                "__set_interrupt_state" => {
                    if let Some(a) = args.first() {
                        self.gen_to(a, &Dst::A);
                        self.em.rrc();
                        self.em.mov_ea_c();
                    }
                }
                _ => {}
            },
        }
    }

    /// After A has been computed: produce 1/0 in an n-byte accumulator from the zero flag
    /// (`zero_is_true`: A==0 gives 1).
    fn bool_from_z(&mut self, n: u32, zero_is_true: bool) {
        let l1 = self.new_label();
        let lend = self.new_label();
        self.em.branch(if zero_is_true { Cond::Z } else { Cond::NZ }, &l1);
        self.em.mov_r_imm(2, 0);
        self.em.branch(Cond::Always, &lend);
        self.em.label(&l1);
        self.em.mov_r_imm(2, 1);
        self.em.label(&lend);
        for k in 1..n {
            self.em.mov_r_imm(rr(k), 0);
        }
    }

    fn bool_from_cond(&mut self, c: Cond, n: u32) {
        let l1 = self.new_label();
        let lend = self.new_label();
        self.em.branch(c, &l1);
        self.em.mov_r_imm(2, 0);
        self.em.branch(Cond::Always, &lend);
        self.em.label(&l1);
        self.em.mov_r_imm(2, 1);
        self.em.label(&lend);
        for k in 1..n {
            self.em.mov_r_imm(rr(k), 0);
        }
    }

    /// Convert the accumulator from type `from` to type `to`.
    fn convert(&mut self, from: &Ty, to: &Ty) {
        let fs = self.size(from);
        let ts = self.size(to);
        if matches!(to, Ty::Bool) && !matches!(from, Ty::Bool) {
            self.em.mov_a_r(2);
            for k in 1..fs {
                self.em.alu_r(Alu::Orl, rr(k));
            }
            self.bool_from_z(1, false);
            return;
        }
        // Pointer to generic pointer: add the memory tag.
        if let (Ty::Ptr(_, fm), Ty::Ptr(_, Mem::Generic)) = (from, to) {
            if *fm != Mem::Generic {
                if fs == 1 {
                    self.em.mov_r_imm(3, 0);
                }
                let tag = if matches!(&**match from { Ty::Ptr(t, _) => t, _ => unreachable!() }, Ty::Func(_)) { 0x80 } else { fm.generic_tag() as i64 };
                self.em.mov_r_imm(4, tag);
                return;
            }
        }
        if ts > fs {
            let sign = self.signed(from) && !matches!(from, Ty::Ptr(..));
            if sign {
                // C = sign bit; A = 0 - 0 - C = 0x00 or 0xFF
                self.em.mov_a_r(rr(fs - 1));
                self.em.rlc();
                self.em.clr_a();
                self.em.alu_imm(Alu::Subb, 0);
                for k in fs..ts {
                    self.em.mov_r_a(rr(k));
                }
            } else {
                for k in fs..ts {
                    self.em.mov_r_imm(rr(k), 0);
                }
            }
        }
    }

    fn extract_bits(&mut self, n: u32, bit: u32, w: u32, signed: bool) {
        // Shift right by `bit`, mask `w` bits, sign-extend when signed.
        self.shift_const(n, bit as i64, false, false);
        let mask: i64 = if w >= 32 { -1 } else { (1i64 << w) - 1 };
        for k in 0..n {
            let mb = (mask >> (8 * k)) & 0xff;
            if mb != 0xff {
                self.em.mov_a_r(rr(k));
                self.em.alu_imm(Alu::Anl, mb);
                self.em.mov_r_a(rr(k));
            }
        }
        if signed && w < 8 * n {
            // value ^ signbit - signbit
            let sb = 1i64 << (w - 1);
            for k in 0..n {
                let b = (sb >> (8 * k)) & 0xff;
                if b != 0 {
                    self.em.mov_a_r(rr(k));
                    self.em.alu_imm(Alu::Xrl, b);
                    self.em.mov_r_a(rr(k));
                }
            }
            self.em.clr_c();
            for k in 0..n {
                self.em.mov_a_r(rr(k));
                self.em.alu_imm(Alu::Subb, (sb >> (8 * k)) & 0xff);
                self.em.mov_r_a(rr(k));
            }
        }
    }

    fn gen_bin(&mut self, op: BOp, a: &Expr, b: &Expr, ty: &Ty) {
        let n = self.size(ty);
        match op {
            BOp::LAnd | BOp::LOr | BOp::Eq | BOp::Ne | BOp::Lt | BOp::Gt | BOp::Le | BOp::Ge => {
                let e = Expr { k: EK::Bin(op, Box::new(a.clone()), Box::new(b.clone())), ty: ty.clone(), loc: a.loc };
                match op {
                    BOp::LAnd | BOp::LOr => {
                        let lf = self.new_label();
                        let lend = self.new_label();
                        self.branch(&e, &lf, false);
                        self.em.mov_r_imm(2, 1);
                        self.em.branch(Cond::Always, &lend);
                        self.em.label(&lf);
                        self.em.mov_r_imm(2, 0);
                        self.em.label(&lend);
                        for k in 1..n {
                            self.em.mov_r_imm(rr(k), 0);
                        }
                    }
                    _ => {
                        let c = self.compare(op, a, b);
                        self.bool_from_cond(c, n);
                    }
                }
                return;
            }
            BOp::Shl | BOp::Shr => {
                if let EK::Num(c) = b.k {
                    self.gen(a);
                    self.shift_const(n, c, op == BOp::Shl, self.signed(ty));
                } else {
                    self.gen(a);
                    let t = self.tmp_save(n);
                    self.gen_to(b, &Dst::Regs(vec![0]));
                    self.tmp_load(&t);
                    self.tmp_free(t);
                    self.shift_var(n, op == BOp::Shl, self.signed(ty));
                }
                return;
            }
            _ => {}
        }
        // Pointer arithmetic works on the address bytes only (a generic pointer keeps its tag).
        let is_ptr = matches!(ty, Ty::Ptr(..));
        // A commutative operation with the constant on the left: put it on the right, where the
        // constant forms (immediates, shifts for powers of two) look for it.
        if matches!(op, BOp::Mul | BOp::Add | BOp::And | BOp::Or | BOp::Xor) && !is_ptr && matches!(a.k, EK::Num(_)) && !matches!(b.k, EK::Num(_)) && std::env::var("ICC_NOSWAP").is_err() {
            return self.gen_bin(op, b, a, ty);
        }
        let n = if is_ptr { n.min(2) } else { n };
        // Promoted unsigned-byte division and remainder have a byte-sized result. Compute it with
        // DIV AB and clear the bytes added by the promotion.
        if n > 1 && matches!(op, BOp::Div | BOp::Mod) && std::env::var_os("ICC_NONARROW").is_none() {
            if let Some((na, nb)) = self.narrow_arith_pair(a, b) {
                if self.size(&na.ty) == 1 && !self.signed(&na.ty) {
                    let nt = self.u.types.base(&na.ty).clone();
                    self.gen_bin(op, &na, &nb, &nt);
                    for k in 1..n {
                        self.em.mov_r_imm(rr(k), 0);
                    }
                    return;
                }
            }
        }
        // Unsigned remainder by a power of two: mask off the high bits.
        if let (EK::Num(c), BOp::Mod) = (&b.k, op) {
            if *c > 0 && (*c & (*c - 1)) == 0 && !self.signed(ty) && std::env::var_os("ICC_NONARROW").is_none() {
                let mask = Expr { k: EK::Num(c - 1), ty: ty.clone(), loc: b.loc };
                return self.gen_bin(BOp::And, a, &mask, ty);
            }
        }
        // Multiply / unsigned divide by a power of two: shifts.
        if let (EK::Num(c), BOp::Mul | BOp::Div) = (&b.k, op) {
            if *c > 0 && (*c & (*c - 1)) == 0 && (op == BOp::Mul || !self.signed(ty)) {
                let sh = c.trailing_zeros() as i64;
                self.gen(a);
                self.shift_const(n, sh, op == BOp::Mul, false);
                return;
            }
        }
        // 32-bit multiply, divide, remainder: the IDATA runtimes on virtual registers.
        if n == 4 && !is_ptr && self.long_area_op(op, a, b, self.signed(ty), None) {
            return;
        }
        // Constant right operand for add/sub/logic: operate with immediates (32-bit constants
        // go through a shared constant, like the original).
        if let (EK::Num(c), true) = (&b.k, matches!(op, BOp::Add | BOp::Sub | BOp::And | BOp::Or | BOp::Xor) && n < 4) {
            self.gen(a);
            let c = *c;
            match op {
                BOp::Add | BOp::Sub => {
                    for k in 0..n {
                        self.em.mov_a_r(rr(k));
                        let byte = (c >> (8 * k)) & 0xff;
                        let alu = match (op, k) {
                            (BOp::Add, 0) => Alu::Add,
                            (BOp::Add, _) => Alu::Addc,
                            (_, _) => Alu::Subb,
                        };
                        if op == BOp::Sub && k == 0 {
                            self.em.clr_c();
                        }
                        self.em.alu_imm(alu, byte);
                        self.em.mov_r_a(rr(k));
                    }
                }
                _ => {
                    let alu = match op {
                        BOp::And => Alu::Anl,
                        BOp::Or => Alu::Orl,
                        _ => Alu::Xrl,
                    };
                    for k in 0..n {
                        let byte = (c >> (8 * k)) & 0xff;
                        let skip = match op {
                            BOp::And => byte == 0xff,
                            _ => byte == 0,
                        };
                        if skip {
                            continue;
                        }
                        if op == BOp::And && byte == 0 {
                            self.em.mov_r_imm(rr(k), 0);
                            continue;
                        }
                        self.em.mov_a_r(rr(k));
                        self.em.alu_imm(alu, byte);
                        self.em.mov_r_a(rr(k));
                    }
                }
            }
            return;
        }
        // A constant or register variable operand needs no temporary.
        if matches!(op, BOp::Add | BOp::Sub | BOp::And | BOp::Or | BOp::Xor) && !(is_ptr && self.size(ty) == 3) {
            let (x, y) = if op != BOp::Sub && !is_ptr && self.direct_operand(b, n).is_none() && self.direct_operand(a, n).is_some() { (b, a) } else { (a, b) };
            if let Some(src) = self.direct_operand(y, n) {
                self.gen(x);
                if op == BOp::Sub {
                    self.em.clr_c();
                }
                for k in 0..n {
                    self.em.mov_a_r(rr(k));
                    let alu = match op {
                        BOp::Add => if k == 0 { Alu::Add } else { Alu::Addc },
                        BOp::Sub => Alu::Subb,
                        BOp::And => Alu::Anl,
                        BOp::Or => Alu::Orl,
                        _ => Alu::Xrl,
                    };
                    self.alu_src(alu, &src, k);
                    self.em.mov_r_a(rr(k));
                }
                return;
            }
        }
        self.gen(a);
        let full = self.size(&a.ty);
        // A byte or word loaded without overwriting R2/R3 can use R4/R5.
        // Evaluating it after `a` keeps the order of the original temporary path.
        if matches!(n, 1 | 2) && full == n && self.size(ty) == n && self.size(&b.ty) == n
            && matches!(op, BOp::Add | BOp::Sub | BOp::And | BOp::Or | BOp::Xor) && g4_on()
        {
            if let Some((source, width)) = self.rhs_load_source(b, n) {
                let place = self.place(source);
                self.load_to(&place, width, |k| 4 + k as u8);
                if width < n {
                    self.em.mov_r_imm(5, 0);
                }
                self.bin_alu(op, n, |k| Opnd::R(rr(k)), 4);
                return;
            }
        }
        let t = self.tmp_save(full.max(n));
        self.gen(b);
        self.bin_tmp_acc(op, &t, n, self.signed(ty));
        if is_ptr && full == 3 && self.size(ty) == 3 {
            // restore the generic pointer's memory tag
            let ops = self.tmp_opnds(&t);
            self.mov_a_op(ops[2]);
            self.em.mov_r_a(4);
        }
        self.tmp_free(t);
    }

    /// A right operand whose load preserves R2/R3, optionally widened from an unsigned byte.
    fn rhs_load_source<'e>(&self, e: &'e Expr, n: u32) -> Option<(&'e Expr, u32)> {
        if let EK::Cast(x) = &e.k {
            if n == 2 && self.size(&x.ty) == 1 && self.u.types.is_integer(&x.ty)
                && self.u.types.is_integer(&e.ty) && !self.signed(&x.ty)
            {
                return self.arg_load_source(x).map(|source| (source, 1));
            }
        }
        self.arg_load_source(e).map(|source| (source, n))
    }

    /// R2.. = left op right, with the right operand in consecutive registers.
    fn bin_alu(&mut self, op: BOp, n: u32, left: impl Fn(u32) -> Opnd, right: u8) {
        if op == BOp::Sub {
            self.em.clr_c();
        }
        for k in 0..n {
            self.mov_a_op(left(k));
            let alu = match op {
                BOp::Add => if k == 0 { Alu::Add } else { Alu::Addc },
                BOp::Sub => Alu::Subb,
                BOp::And => Alu::Anl,
                BOp::Or => Alu::Orl,
                _ => Alu::Xrl,
            };
            self.em.alu_r(alu, right + k as u8);
            self.em.mov_r_a(rr(k));
        }
    }

    /// acc = tmp op acc.
    fn bin_tmp_acc(&mut self, op: BOp, t: &Tmp, n: u32, signed: bool) {
        match op {
            BOp::Add | BOp::Sub | BOp::And | BOp::Or | BOp::Xor => {
                let ops = self.tmp_opnds(t);
                self.bin_alu(op, n, |k| ops[k as usize], 2);
            }
            BOp::Mul => match n {
                1 => {
                    let ops = self.tmp_opnds(t);
                    self.mov_a_op(ops[0]);
                    self.em.mov_dir_r(&B, 2);
                    self.em.mul_ab();
                    self.em.mov_r_a(2);
                }
                2 => {
                    let ops = self.tmp_opnds(t);
                    // a*b = a0*b0 + ((a0*b1 + a1*b0) << 8)
                    self.mov_a_op(ops[0]);
                    self.em.mov_dir_r(&B, 3);
                    self.em.mul_ab();
                    self.em.push(&ACC);
                    self.mov_a_op(ops[1]);
                    self.em.mov_dir_r(&B, 2);
                    self.em.mul_ab();
                    self.em.push(&ACC);
                    self.mov_a_op(ops[0]);
                    self.em.mov_dir_r(&B, 2);
                    self.em.mul_ab();
                    self.em.mov_r_a(2);
                    self.em.pop(&ACC);
                    self.em.alu_dir(Alu::Add, &B);
                    self.em.mov_dir_a(&B);
                    self.em.pop(&ACC);
                    self.em.alu_dir(Alu::Add, &B);
                    self.em.mov_r_a(3);
                }
                _ => self.long_lib(t, "?L_MUL", false),
            },
            BOp::Div | BOp::Mod => match n {
                1 | 2 => {
                    let ops = self.tmp_opnds(t);
                    if n == 1 {
                        self.mov_a_op(ops[0]);
                        if signed {
                            self.em.mov_dir_r(&B, 2);
                            self.rt("?SC_DIV_MOD");
                        } else {
                            self.em.mov_dir_r(&B, 2);
                            self.em.div_ab();
                        }
                        if op == BOp::Div {
                            self.em.mov_r_a(2);
                        } else {
                            self.em.mov_r_dir(2, &B);
                        }
                    } else {
                        // The high byte is saved around the load of R0: with virtual
                        // registers `opt::noops` drops the PUSH/POP pair. Loading R0 first and
                        // then R1 (always correct: ops[0] is R0 or a virtual register) was
                        // measured 2-3 bytes worse at link (cross calls).
                        self.mov_a_op(ops[1]);
                        self.em.push(&ACC);
                        self.mov_a_op(ops[0]);
                        self.em.mov_r_a(0);
                        self.em.pop(&ACC);
                        self.em.mov_r_a(1);
                        self.rt(if signed { "?S_DIV_MOD" } else { "?US_DIV_MOD" });
                        if op == BOp::Div {
                            self.em.mov_a_r(0);
                            self.em.mov_r_a(2);
                            self.em.mov_a_r(1);
                            self.em.mov_r_a(3);
                        }
                    }
                }
                _ => self.long_lib(t, if signed { "?L_DIV_MOD" } else { "?UL_DIV_MOD" }, op == BOp::Mod),
            },
            _ => {}
        }
    }

    /// 32-bit library operation on IDATA operands: tmp (left) op acc (right).
    fn long_lib(&mut self, t: &Tmp, routine: &str, take_remainder: bool) {
        // Fast path: both operands fit in virtual registers (IDATA).
        if let Some(left) = t.v {
            if self.vreg_room(4) {
                let right = self.tmp_save(4);
                let rv = right.v.unwrap();
                self.em.mov_r0_addr(&Dir::V(left));
                self.em.mov_r1_addr(&Dir::V(rv));
                self.rt(routine);
                let src = if take_remainder { rv } else { left };
                for k in 0..4 {
                    self.em.mov_r_dir(rr(k), &Dir::V(src + k));
                }
                self.tmp_free(right);
                return;
            }
        }
        // Otherwise put both operands on the IDATA stack: right (acc) then left.
        let sp = Dir::Sfr(0x81, "SP");
        for k in 0..4 {
            self.em.mov_a_r(rr(k));
            self.em.push(&ACC);
        }
        let ops = self.tmp_opnds(t);
        for k in 0..4 {
            self.mov_a_op(ops[k]);
            self.em.push(&ACC);
        }
        // left LSB at SP-3, right LSB at SP-7
        self.em.mov_a_dir(&sp);
        self.em.alu_imm(Alu::Add, 0xFD);
        self.em.mov_r_a(0);
        self.em.alu_imm(Alu::Add, 0xFC);
        self.em.mov_r_a(1);
        self.rt(routine);
        self.em.mov_a_dir(&sp);
        self.em.alu_imm(Alu::Add, if take_remainder { 0xF9 } else { 0xFD });
        self.em.mov_r_a(0);
        for k in 0..4 {
            self.em.mov_a_at_r0();
            self.em.mov_r_a(rr(k));
            if k < 3 {
                self.em.inc_r(0);
            }
        }
        self.em.mov_a_dir(&sp);
        self.em.alu_imm(Alu::Add, 0xF8);
        self.em.mov_dir_a(&sp);
    }

    fn shift_once(&mut self, n: u32, left: bool, signed: bool) {
        if left {
            self.em.clr_c();
            for k in 0..n {
                self.em.mov_a_r(rr(k));
                self.em.rlc();
                self.em.mov_r_a(rr(k));
            }
        } else {
            self.em.mov_a_r(rr(n - 1));
            if signed {
                self.em.mov_c_acc7();
            } else {
                self.em.clr_c();
            }
            for k in (0..n).rev() {
                self.em.mov_a_r(rr(k));
                self.em.rrc();
                self.em.mov_r_a(rr(k));
            }
        }
    }

    fn shift_const(&mut self, n: u32, c: i64, left: bool, signed: bool) {
        let mut c = c.max(0) as u32;
        if c >= 8 * n {
            if signed && !left {
                c = 8 * n - 1;
            } else {
                for k in 0..n {
                    self.em.mov_r_imm(rr(k), 0);
                }
                return;
            }
        }
        if n == 1 && c > 1 {
            self.em.mov_a_r(2);
            if !left && signed {
                for _ in 0..c {
                    self.em.mov_c_acc7();
                    self.em.rrc();
                }
            } else {
                // Rotate, then clear the bits that wrapped around.
                let mut k = c;
                if k >= 4 {
                    self.em.raw("SWAP", "A".into(), vec![0xC4], vec![]);
                    k -= 4;
                }
                for _ in 0..k {
                    if left {
                        self.em.raw("RL", "A".into(), vec![0x23], vec![]);
                    } else {
                        self.em.raw("RR", "A".into(), vec![0x03], vec![]);
                    }
                }
                let mask: i64 = if left { (0xff << c) & 0xff } else { 0xff >> c };
                self.em.alu_imm(Alu::Anl, mask);
            }
            self.em.mov_r_a(2);
            return;
        }
        // Whole-byte moves first.
        let bytes = c / 8;
        if bytes > 0 {
            if left {
                for k in (0..n).rev() {
                    if k >= bytes {
                        self.em.mov_a_r(rr(k - bytes));
                        self.em.mov_r_a(rr(k));
                    } else {
                        self.em.mov_r_imm(rr(k), 0);
                    }
                }
            } else {
                // fill value for the vacated high bytes
                if signed {
                    self.em.mov_a_r(rr(n - 1));
                    self.em.rlc();
                    self.em.clr_a();
                    self.em.alu_imm(Alu::Subb, 0);
                    self.em.mov_r_a(0);
                }
                for k in 0..n {
                    if k + bytes < n {
                        self.em.mov_a_r(rr(k + bytes));
                        self.em.mov_r_a(rr(k));
                    } else if signed {
                        self.em.mov_a_r(0);
                        self.em.mov_r_a(rr(k));
                    } else {
                        self.em.mov_r_imm(rr(k), 0);
                    }
                }
            }
        }
        for _ in 0..(c % 8) {
            self.shift_once(n, left, signed);
        }
    }

    /// Shift the accumulator by the count in R0.
    fn shift_var(&mut self, n: u32, left: bool, signed: bool) {
        let ldone = self.new_label();
        let lloop = self.new_label();
        self.em.mov_a_r(0);
        self.em.branch(Cond::Z, &ldone);
        self.em.label(&lloop);
        self.shift_once(n, left, signed);
        self.em.dec_r(0);
        self.em.mov_a_r(0);
        self.em.branch(Cond::NZ, &lloop);
        self.em.label(&ldone);
    }

    // ================================================================== addresses and places

    fn is_simple_lvalue(&self, e: &Expr) -> bool {
        match &e.k {
            EK::Global(_) | EK::Local(_) => true,
            EK::Member(x, _, _) => self.is_simple_lvalue(x),
            _ => false,
        }
    }

    /// Compute the place of an lvalue (may use the accumulator).
    fn place(&mut self, e: &Expr) -> Place {
        self.place_off(e, 0)
    }

    fn place_off(&mut self, e: &Expr, extra: u32) -> Place {
        match &e.k {
            EK::Global(g) => {
                let gl = &self.u.globals[*g];
                let name = self.gname(*g);
                if !gl.defined || gl.storage == Storage::Extern {
                    if gl.at.is_none() {
                        self.ext(&name);
                    }
                }
                match gl.mem {
                    Mem::Xdata | Mem::XdataRom | Mem::Ixdata | Mem::Generic => {
                        match gl.at {
                            Some(a) => self.em.mov_dptr_imm(a as i64 + extra as i64),
                            None => self.em.mov_dptr_sym(&name, extra as i64),
                        }
                        Place::Dptr { code: false }
                    }
                    Mem::Code => {
                        match gl.at {
                            Some(a) => self.em.mov_dptr_imm(a as i64 + extra as i64),
                            None => self.em.mov_dptr_sym(&name, extra as i64),
                        }
                        Place::Dptr { code: true }
                    }
                    Mem::Data | Mem::Bdata | Mem::Sfr | Mem::Bit => match gl.at {
                        Some(a) => Place::Direct(Dir::Abs(a + extra)),
                        None => Place::Direct(Dir::Sym(name, extra as i64)),
                    },
                    Mem::Idata | Mem::Pdata => {
                        let d = match gl.at {
                            Some(a) => Dir::Abs(a + extra),
                            None => Dir::Sym(name, extra as i64),
                        };
                        self.em.mov_r0_addr(&d);
                        Place::R0 { pdata: gl.mem == Mem::Pdata }
                    }
                }
            }
            EK::Local(id) => {
                if let LocPos::Vreg(v) = self.pos[*id] {
                    return Place::Direct(Dir::V(v + extra));
                }
                self.disp_local(*id, extra);
                Place::Dptr { code: false }
            }
            EK::Member(x, off, _) => self.place_off(x, extra + off),
            EK::Deref(p) => {
                let mem = match &p.ty {
                    Ty::Ptr(_, m) => *m,
                    _ => Mem::Xdata,
                };
                if let (Some(v), Mem::Xdata | Mem::XdataRom | Mem::Ixdata | Mem::Code) = (self.vreg_of(p), mem) {
                    // Pointer kept in virtual registers: load DPTR directly.
                    if extra <= 5 {
                        self.em.mov_dir_dir(&DPL, &Dir::V(v));
                        self.em.mov_dir_dir(&DPH, &Dir::V(v + 1));
                        for _ in 0..extra {
                            self.em.inc_dptr();
                        }
                    } else {
                        self.em.mov_a_dir(&Dir::V(v));
                        self.em.alu_imm(Alu::Add, (extra & 0xff) as i64);
                        self.em.mov_dir_a(&DPL);
                        self.em.mov_a_dir(&Dir::V(v + 1));
                        self.em.alu_imm(Alu::Addc, ((extra >> 8) & 0xff) as i64);
                        self.em.mov_dir_a(&DPH);
                    }
                    return Place::Dptr { code: mem == Mem::Code };
                }
                if extra <= 5 && matches!(mem, Mem::Xdata | Mem::XdataRom | Mem::Ixdata | Mem::Code) {
                    self.gen_to(p, &Dst::Dptr);
                    for _ in 0..extra {
                        self.em.inc_dptr();
                    }
                    return Place::Dptr { code: mem == Mem::Code };
                }
                self.gen(p);
                if extra > 0 {
                    let pn = self.size(&p.ty).min(2);
                    for k in 0..pn {
                        self.em.mov_a_r(rr(k));
                        self.em.alu_imm(if k == 0 { Alu::Add } else { Alu::Addc }, ((extra >> (8 * k)) & 0xff) as i64);
                        self.em.mov_r_a(rr(k));
                    }
                }
                match mem {
                    Mem::Xdata | Mem::XdataRom | Mem::Ixdata => {
                        self.em.mov_dir_r(&DPL, 2);
                        self.em.mov_dir_r(&DPH, 3);
                        Place::Dptr { code: false }
                    }
                    Mem::Code => {
                        self.em.mov_dir_r(&DPL, 2);
                        self.em.mov_dir_r(&DPH, 3);
                        Place::Dptr { code: true }
                    }
                    Mem::Generic => {
                        self.em.mov_dir_r(&DPL, 2);
                        self.em.mov_dir_r(&DPH, 3);
                        self.em.mov_dir_r(&B, 4);
                        Place::Gen
                    }
                    Mem::Data | Mem::Idata | Mem::Bdata | Mem::Sfr | Mem::Bit => {
                        self.em.mov_a_r(2);
                        self.em.mov_r_a(0);
                        Place::R0 { pdata: false }
                    }
                    Mem::Pdata => {
                        self.em.mov_a_r(2);
                        self.em.mov_r_a(0);
                        Place::R0 { pdata: true }
                    }
                }
            }
            _ => {
                self.unsupported("this lvalue");
                Place::Dptr { code: false }
            }
        }
    }

    fn load(&mut self, p: &Place, n: u32) {
        self.load_to(p, n, rr);
    }

    fn load_to(&mut self, p: &Place, n: u32, dst: impl Fn(u32) -> u8) {
        match p {
            // The four-byte call slot, like the default destination, is R2..R5.
            Place::Dptr { code: false } if n == 4 => self.rt("?XLOAD_R2345"),
            Place::Dptr { code } => {
                for k in 0..n {
                    if *code {
                        self.em.clr_a();
                        self.em.movc();
                    } else {
                        self.em.movx_a_dptr();
                    }
                    self.em.mov_r_a(dst(k));
                    if k + 1 < n {
                        self.em.inc_dptr();
                    }
                }
            }
            Place::Direct(d) => {
                for k in 0..n {
                    let dk = dir_add(d, k);
                    self.em.mov_r_dir(dst(k), &dk);
                }
            }
            Place::R0 { pdata } => {
                for k in 0..n {
                    if *pdata {
                        self.em.movx_a_at_r0();
                    } else {
                        self.em.mov_a_at_r0();
                    }
                    self.em.mov_r_a(dst(k));
                    if k + 1 < n {
                        self.em.inc_r(0);
                    }
                }
            }
            Place::Gen => {
                self.ext("?C_GPTR_LOAD");
                for k in 0..n {
                    self.em.mov_r_dir(1, &DPL);
                    self.em.mov_r_dir(2, &DPH);
                    self.em.mov_r_dir(3, &B);
                    self.em.lcall("?C_GPTR_LOAD");
                    self.em.push(&ACC);
                    if k + 1 < n {
                        self.em.inc_dptr();
                    }
                }
                for k in (0..n).rev() {
                    self.em.pop(&ACC);
                    self.em.mov_r_a(dst(k));
                }
            }
        }
    }

    /// Store the accumulator; the accumulator is kept unless the place is generic and
    /// `keep` is false.
    fn store(&mut self, p: &Place, n: u32, keep: bool) {
        match p {
            Place::Dptr { code: false } if n == 4 => self.rt("?XSTORE_R2345"),
            Place::Dptr { code } => {
                if *code {
                    self.unsupported("writing to __code memory");
                    return;
                }
                for k in 0..n {
                    self.em.mov_a_r(rr(k));
                    self.em.movx_dptr_a();
                    if k + 1 < n {
                        self.em.inc_dptr();
                    }
                }
            }
            Place::Direct(d) => {
                for k in 0..n {
                    let dk = dir_add(d, k);
                    self.em.mov_dir_r(&dk, rr(k));
                }
            }
            Place::R0 { pdata } => {
                for k in 0..n {
                    self.em.mov_a_r(rr(k));
                    if *pdata {
                        self.em.movx_at_r0_a();
                    } else {
                        self.em.mov_at_r0_a();
                    }
                    if k + 1 < n {
                        self.em.inc_r(0);
                    }
                }
            }
            Place::Gen => {
                self.ext("?C_GPTR_STORE");
                let t = if keep { Some(self.tmp_save(n)) } else { None };
                for k in (0..n).rev() {
                    self.em.mov_a_r(rr(k));
                    self.em.push(&ACC);
                }
                for k in 0..n {
                    self.em.pop(&ACC);
                    self.em.mov_r_dir(1, &DPL);
                    self.em.mov_r_dir(2, &DPH);
                    self.em.mov_r_dir(3, &B);
                    self.em.lcall("?C_GPTR_STORE");
                    if k + 1 < n {
                        self.em.inc_dptr();
                    }
                }
                if let Some(t) = t {
                    self.tmp_load(&t);
                    self.tmp_free(t);
                }
            }
        }
    }

    /// How to get the place back after loading from it: nothing to do (one byte: the pointer
    /// did not move), compute it again (no side effects, and shorter than 8 bytes of
    /// PUSH/POP), or keep it on the stack.
    fn keeping(&mut self, l: &Expr, p: &Place, n: u32, start: usize) -> Keep {
        if matches!(p, Place::Direct(_)) || (n == 1 && matches!(p, Place::Dptr { .. } | Place::R0 { .. })) {
            return Keep::Nothing;
        }
        let cost: usize = self.em.items[start..].iter().map(|i| if let Item::Ins { bytes, .. } = i { bytes.len() } else { 0 }).sum();
        if cost < 8 && (self.is_simple_lvalue(l) || self.vreg_deref(l)) {
            Keep::Again
        } else {
            Keep::Push
        }
    }

    fn reopen(&mut self, p: &Place, keep: Keep) {
        if keep == Keep::Push {
            self.save_place(p);
        }
    }

    fn restore(&mut self, l: &Expr, p: Place, keep: Keep) -> Place {
        match keep {
            Keep::Nothing => p,
            Keep::Again => self.place(l),
            Keep::Push => {
                self.restore_place(&p);
                p
            }
        }
    }

    fn save_place(&mut self, p: &Place) {
        match p {
            Place::Dptr { .. } => {
                self.em.push(&DPL);
                self.em.push(&DPH);
            }
            Place::Gen => {
                self.em.push(&DPL);
                self.em.push(&DPH);
                self.em.push(&B);
            }
            Place::R0 { .. } => {
                self.em.mov_a_r(0);
                self.em.push(&ACC);
            }
            Place::Direct(_) => {}
        }
    }

    fn restore_place(&mut self, p: &Place) {
        match p {
            Place::Dptr { .. } => {
                self.em.pop(&DPH);
                self.em.pop(&DPL);
            }
            Place::Gen => {
                self.em.pop(&B);
                self.em.pop(&DPH);
                self.em.pop(&DPL);
            }
            Place::R0 { .. } => {
                self.em.pop(&ACC);
                self.em.mov_r_a(0);
            }
            Place::Direct(_) => {}
        }
    }

    /// Address of an lvalue (or function) into the accumulator, as pointer type `pty`.
    fn gen_addr(&mut self, x: &Expr, pty: &Ty) {
        let target_mem = match pty {
            Ty::Ptr(_, m) => *m,
            _ => Mem::Xdata,
        };
        match &x.k {
            EK::Global(g) => {
                let gl = &self.u.globals[*g];
                let name = self.gname(*g);
                let sym = if matches!(gl.ty, Ty::Func(_)) {
                    if self.func_near(*g) {
                        name.clone()
                    } else {
                        Self::relay_name(&name)
                    }
                } else {
                    name.clone()
                };
                let defined_here = gl.func_defined || (gl.defined && gl.storage != Storage::Extern);
                if !defined_here {
                    self.ext(&sym);
                }
                match gl.at {
                    Some(a) => {
                        self.em.mov_r_imm(2, (a & 0xff) as i64);
                        self.em.mov_r_imm(3, ((a >> 8) & 0xff) as i64);
                    }
                    None => {
                        if matches!(gl.mem, Mem::Data | Mem::Idata | Mem::Bdata | Mem::Pdata) && !matches!(gl.ty, Ty::Func(_)) {
                            self.em.raw("MOV", format!("R2,#{}", crate::emit::quote_sym(&sym)), vec![0x7A, 0], vec![Reloc { at: 1, kind: RelKind::Low8, target: Target::Sym(sym.clone()), addend: 0 }]);
                            self.em.mov_r_imm(3, 0);
                        } else {
                            self.em.mov_dptr_sym(&sym, 0);
                            self.em.mov_r_dir(2, &DPL);
                            self.em.mov_r_dir(3, &DPH);
                        }
                    }
                }
                if target_mem == Mem::Generic {
                    let tag = if matches!(gl.ty, Ty::Func(_)) { 0x80 } else { gl.mem.generic_tag() as i64 };
                    self.em.mov_r_imm(4, tag);
                }
            }
            EK::Str(s) => {
                let name = self.string_sym(*s);
                self.em.mov_dptr_sym(&name, 0);
                self.em.mov_r_dir(2, &DPL);
                self.em.mov_r_dir(3, &DPH);
                if target_mem == Mem::Generic {
                    self.em.mov_r_imm(4, 0);
                }
            }
            EK::Local(id) => {
                self.disp_local(*id, 0);
                self.em.mov_r_dir(2, &DPL);
                self.em.mov_r_dir(3, &DPH);
                if target_mem == Mem::Generic {
                    self.em.mov_r_imm(4, 0);
                }
            }
            EK::Member(inner, off, _) => {
                let ity = Ty::Ptr(Box::new(inner.ty.clone()), target_mem);
                self.gen_addr(inner, &ity);
                if *off > 0 {
                    for k in 0..2u32 {
                        self.em.mov_a_r(rr(k));
                        self.em.alu_imm(if k == 0 { Alu::Add } else { Alu::Addc }, ((off >> (8 * k)) & 0xff) as i64);
                        self.em.mov_r_a(rr(k));
                    }
                }
            }
            EK::Deref(p) => {
                self.gen(p);
                self.convert(&p.ty, pty);
            }
            _ => {
                self.unsupported("taking this address");
            }
        }
    }

    /// Address of a struct-valued expression into R3:R2; returns (in code memory, size).
    fn struct_src_addr(&mut self, e: &Expr) -> (bool, u32) {
        let n = self.size(&e.ty);
        let mem = self.lvalue_mem(e);
        let pty = Ty::Ptr(Box::new(e.ty.clone()), Mem::Xdata);
        match &e.k {
            EK::Global(_) | EK::Local(_) | EK::Member(..) | EK::Deref(_) => {
                self.gen_addr(e, &pty);
                if mem == Mem::Generic {
                    self.unsupported("copying a struct through a generic pointer");
                }
            }
            EK::Assign(..) => {
                self.gen_assign_like(e, false);
                if let EK::Assign(_, l, _) = &e.k {
                    self.gen_addr(l, &pty);
                }
            }
            _ => self.unsupported("this struct expression"),
        }
        (mem == Mem::Code, n)
    }

    fn lvalue_mem(&self, e: &Expr) -> Mem {
        match &e.k {
            EK::Global(g) => self.u.globals[*g].mem,
            EK::Local(_) => Mem::Xdata,
            EK::Member(x, ..) => self.lvalue_mem(x),
            EK::Deref(p) => match &p.ty {
                Ty::Ptr(_, m) => *m,
                _ => Mem::Xdata,
            },
            _ => Mem::Xdata,
        }
    }

    // ================================================================== assignment

    fn gen_assign_like(&mut self, e: &Expr, want: bool) {
        match &e.k {
            EK::Assign(op, l, r) if self.long_area_assign(*op, l, r, want) => {}
            EK::Assign(None, l, r) => {
                let n = self.size(&l.ty);
                if matches!(l.ty, Ty::Struct(_)) {
                    // Struct copy.
                    let (code, sz) = self.struct_src_addr(r);
                    let t = self.tmp_save(2);
                    let pty = Ty::Ptr(Box::new(l.ty.clone()), Mem::Xdata);
                    self.gen_addr(l, &pty);
                    let ops = self.tmp_opnds(&t);
                    self.mov_a_op(ops[0]);
                    self.em.mov_r_a(4);
                    self.mov_a_op(ops[1]);
                    self.em.mov_r_a(5);
                    self.tmp_free(t);
                    self.copy_block(sz, code);
                    return;
                }
                if let Some(b) = self.sfr_bit(l) {
                    // A single bit of a bit-addressable SFR (EA...): bit instructions.
                    if let (Some(c), false) = (const_of(r), want) {
                        self.set_bit(b, c & 1 != 0);
                    } else {
                        self.gen_to(r, &Dst::A);
                        self.em.rrc();
                        self.mov_bit_c(b);
                        if want {
                            self.bool_from_carry(n);
                        }
                    }
                    return;
                }
                let bits = if let EK::Member(_, _, Some(b)) = &l.k { Some(*b) } else { None };
                if let (Some((bit, w)), Some(c)) = (bits, const_of(r)) {
                    if !self.lvalue_generic(l) {
                        self.store_bits_const(l, n, bit as u32, w as u32, c, want);
                        return;
                    }
                }
                if let Some((bit, w)) = bits {
                    self.gen(r);
                    let t = self.tmp_save(n);
                    let p = self.place(l);
                    self.store_bits(&p, n, bit as u32, w as u32, &t);
                    if want {
                        // the value of an assignment is what the field now holds
                        self.tmp_load(&t);
                        self.extract_bits(n, 0, w as u32, self.signed(&l.ty));
                    }
                    self.tmp_free(t);
                    return;
                }
                if let (Some(v), Some(c), false) = (self.vreg_of(l), const_of(r), want) {
                    for k in 0..n {
                        self.em.mov_dir_imm(&Dir::V(v + k), (c >> (8 * k)) & 0xff);
                    }
                } else if self.is_simple_lvalue(l) || self.vreg_deref(l) {
                    match self.vreg_of(l) {
                        // A local in virtual registers (the value also stays in R2..).
                        Some(v) if self.size(&r.ty) == n => self.gen_to(r, &Dst::V(v)),
                        _ => {
                            // Computing the place leaves the value in R2.. alone.
                            self.gen(r);
                            let p = self.place(l);
                            self.store(&p, n, want);
                        }
                    }
                } else if n <= 2 && const_of(r).is_none() && self.vreg_of(r).is_none() && self.vreg_room(n) {
                    // The order of the operands is unspecified: value first, kept in ?V.
                    self.gen(r);
                    let t = self.tmp_save(n);
                    let p = self.place(l);
                    self.tmp_load(&t);
                    self.tmp_free(t);
                    self.store(&p, n, want);
                } else if const_of(r).is_some() || self.vreg_of(r).is_some() {
                    // The value does not disturb DPTR or R0: no need to save the place.
                    let p = self.place(l);
                    self.gen(r);
                    self.store(&p, n, want);
                } else {
                    let p = self.place(l);
                    self.save_place(&p);
                    self.gen(r);
                    self.restore_place(&p);
                    self.store(&p, n, want);
                }
            }
            EK::Assign(Some(op), l, r) if !want && self.long_rt_op(*op, l, r) => {}
            EK::Assign(Some(op), l, r) if self.compound_fast(*op, l, r) => {
                // x op= value computed at the width of x.
                let n = self.size(&l.ty);
                let nr = self.narrow_to(r, &l.ty);
                if let Some(c) = const_of(&nr) {
                    let start = self.em.items.len();
                    let p = self.place(l);
                    let keep = self.keeping(l, &p, n, start);
                    self.reopen(&p, keep);
                    self.load(&p, n);
                    self.imm_op(*op, c, n);
                    let p = self.restore(l, p, keep);
                    self.store(&p, n, want);
                } else {
                    self.gen(&nr);
                    let t = self.tmp_save(n);
                    let start = self.em.items.len();
                    let p = self.place(l);
                    // A temporary in the frame is reached through DPTR.
                    let keep = if t.v.is_none() { Keep::Push } else { self.keeping(l, &p, n, start) };
                    self.reopen(&p, keep);
                    self.load(&p, n);
                    self.bin_tmp_acc(*op, &t, n, false);
                    self.tmp_free(t);
                    let p = self.restore(l, p, keep);
                    self.store(&p, n, want);
                }
            }
            EK::Assign(Some(op @ (BOp::Shl | BOp::Shr)), l, r)
                if std::env::var_os("ICC_NOSHIFTASSIGNCONST").is_none()
                    && const_of(r).is_some_and(|c| c >= 0 && c < 8 * self.size(&l.ty).max(self.size(&r.ty)) as i64) =>
            {
                let n = self.size(&l.ty);
                let rn = self.size(&r.ty);
                let op_ty = if n >= rn { l.ty.clone() } else { r.ty.clone() };
                let opn = self.size(&op_ty);
                let bits = if let EK::Member(_, _, Some(b)) = &l.k { Some(*b) } else { None };
                let p = self.place(l);
                self.save_place(&p);
                self.load(&p, n);
                if let Some((bit, w)) = bits {
                    self.extract_bits(n, bit as u32, w as u32, self.signed(&l.ty));
                }
                self.convert(&l.ty, &op_ty);
                self.shift_const(opn, const_of(r).unwrap(), *op == BOp::Shl, self.signed(&op_ty));
                self.convert(&op_ty, &l.ty);
                self.restore_place(&p);
                if let Some((bit, w)) = bits {
                    let t = self.tmp_save(n);
                    self.store_bits(&p, n, bit as u32, w as u32, &t);
                    if want {
                        self.tmp_load(&t);
                        self.extract_bits(n, 0, w as u32, self.signed(&l.ty));
                    }
                    self.tmp_free(t);
                } else {
                    self.store(&p, n, want);
                }
            }
            EK::Assign(Some(op), l, r) => {
                let n = self.size(&l.ty);
                let rty = r.ty.clone();
                let rn = self.size(&rty);
                let bits = if let EK::Member(_, _, Some(b)) = &l.k { Some(*b) } else { None };
                let p = self.place(l);
                self.save_place(&p);
                self.gen(r);
                let tr = self.tmp_save(rn);
                self.restore_place(&p);
                self.save_place(&p);
                self.load(&p, n);
                if let Some((bit, w)) = bits {
                    self.extract_bits(n, bit as u32, w as u32, self.signed(&l.ty));
                }
                // Left value in the operation's type. A shift works in the promoted type of its
                // left side (the count, in `r`, is an int).
                let shift = matches!(op, BOp::Shl | BOp::Shr);
                let op_ty = if matches!(l.ty, Ty::Ptr(..)) || (shift && n >= rn) { l.ty.clone() } else { rty.clone() };
                let opn = self.size(&op_ty);
                if !matches!(l.ty, Ty::Ptr(..)) {
                    self.convert(&l.ty, &op_ty);
                }
                let tl = self.tmp_save(opn);
                self.tmp_load(&tr);
                if matches!(l.ty, Ty::Ptr(..)) {
                    // pointer +/- int: the right side is an int (2 bytes)
                    if rn < opn {
                        for k in rn..opn {
                            self.em.mov_r_imm(rr(k), 0);
                        }
                    }
                }
                let signed = self.signed(&op_ty);
                match op {
                    BOp::Shl | BOp::Shr => {
                        self.em.mov_a_r(2);
                        self.em.mov_r_a(0);
                        self.tmp_load(&tl);
                        self.shift_var(opn, *op == BOp::Shl, signed);
                    }
                    _ => {
                        self.bin_tmp_acc(*op, &tl, if matches!(l.ty, Ty::Ptr(..)) { opn.min(2) } else { opn }, signed);
                        if matches!(l.ty, Ty::Ptr(..)) && opn == 3 {
                            // keep the generic pointer's memory tag
                            let ops = self.tmp_opnds(&tl);
                            self.mov_a_op(ops[2]);
                            self.em.mov_r_a(4);
                        }
                    }
                }
                self.tmp_free(tl);
                self.tmp_free(tr);
                if !matches!(l.ty, Ty::Ptr(..)) {
                    self.convert(&op_ty, &l.ty);
                }
                self.restore_place(&p);
                if let Some((bit, w)) = bits {
                    let t = self.tmp_save(n);
                    self.store_bits(&p, n, bit as u32, w as u32, &t);
                    if want {
                        self.tmp_load(&t);
                        self.extract_bits(n, 0, w as u32, self.signed(&l.ty));
                    }
                    self.tmp_free(t);
                } else {
                    self.store(&p, n, want);
                }
            }
            EK::IncDec { pre, inc, e: x, step } => {
                let n = self.size(&x.ty);
                if let (Some(v), 1, false, 1) = (self.vreg_of(x), n, want, *step) {
                    let d = Dir::V(v);
                    if *inc { self.em.inc_dir(&d) } else { self.em.dec_dir(&d) }
                    return;
                }
                // 32 bits in virtual registers, value unused: the runtime routine.
                if let (Some(_), 4, false) = (self.long_vreg(x), n, want) {
                    let c = Expr { k: EK::Num(*step), ty: x.ty.clone(), loc: x.loc };
                    if self.long_rt_op(if *inc { BOp::Add } else { BOp::Sub }, x, &c) {
                        return;
                    }
                }
                // 16 bits in virtual registers, value unused (like the original). Opt-in
                // (`ICC_INC16`): while cross calls share the long ADD/ADDC form as a 3-byte
                // LCALL, the branch form (and its label, which splits the block) costs more.
                // INC lo / MOV A,lo / JNZ l / INC hi / l:   and   MOV A,lo / JNZ l / DEC hi / l: / DEC lo
                if let (Some(v), 2, false, 1) = (self.vreg_of(x), n, want, *step) {
                    if !matches!(x.ty, Ty::Ptr(_, Mem::Generic)) && std::env::var("ICC_INC16").is_ok() {
                        let (lo, hi) = (Dir::V(v), Dir::V(v + 1));
                        let l = self.new_label();
                        if *inc {
                            self.em.inc_dir(&lo);
                            self.em.mov_a_dir(&lo);
                            self.em.branch(Cond::NZ, &l);
                            self.em.inc_dir(&hi);
                            self.em.label(&l);
                        } else {
                            self.em.mov_a_dir(&lo);
                            self.em.branch(Cond::NZ, &l);
                            self.em.dec_dir(&hi);
                            self.em.label(&l);
                            self.em.dec_dir(&lo);
                        }
                        return;
                    }
                }
                let bits = if let EK::Member(_, _, Some(b)) = &x.k { Some(*b) } else { None };
                let p = self.place(x);
                // One byte leaves the pointer where it is; the old value needs a free ?V.
                let unmoved = n == 1 && bits.is_none() && self.vreg_room(1) && matches!(p, Place::Dptr { .. } | Place::R0 { .. });
                if !unmoved {
                    self.save_place(&p);
                }
                self.load(&p, n);
                if let Some((bit, w)) = bits {
                    self.extract_bits(n, bit as u32, w as u32, self.signed(&x.ty));
                }
                let old = if want && !pre { Some(self.tmp_save(n)) } else { None };
                let an = if matches!(x.ty, Ty::Ptr(_, Mem::Generic)) { 2 } else { n };
                if n == 4 && !*inc && !matches!(x.ty, Ty::Ptr(..)) {
                    // 32-bit decrement: add the shared constant -step, like the original.
                    let t = self.tmp_save(4);
                    self.load_long_const(-*step);
                    self.bin_tmp_acc(BOp::Add, &t, 4, false);
                    self.tmp_free(t);
                } else {
                for k in 0..an {
                    self.em.mov_a_r(rr(k));
                    let byte = (step >> (8 * k)) & 0xff;
                    if *inc {
                        self.em.alu_imm(if k == 0 { Alu::Add } else { Alu::Addc }, byte);
                    } else {
                        if k == 0 {
                            self.em.clr_c();
                        }
                        self.em.alu_imm(Alu::Subb, byte);
                    }
                    self.em.mov_r_a(rr(k));
                }
                }
                if !unmoved {
                    self.restore_place(&p);
                }
                if let Some((bit, w)) = bits {
                    let t = self.tmp_save(n);
                    self.store_bits(&p, n, bit as u32, w as u32, &t);
                    if want && *pre {
                        self.tmp_load(&t);
                        self.extract_bits(n, 0, w as u32, self.signed(&x.ty));
                    }
                    self.tmp_free(t);
                } else {
                    self.store(&p, n, want && *pre);
                }
                if let Some(t) = old {
                    self.tmp_load(&t);
                    self.tmp_free(t);
                }
            }
            _ => {}
        }
    }

    /// True when the lvalue is reached through a generic pointer (runtime load/store routines).
    fn lvalue_generic(&self, e: &Expr) -> bool {
        match &e.k {
            EK::Member(x, ..) => self.lvalue_generic(x),
            EK::Deref(p) => matches!(p.ty, Ty::Ptr(_, Mem::Generic)),
            _ => false,
        }
    }

    /// A constant into a bit-field (like the original): only the bytes the field covers are
    /// touched, each with one read, `ANL`/`ORL` with the folded constants and one write; a
    /// byte the field fills completely is just written. The value of the assignment, when
    /// wanted, is the constant cut to the field.
    fn store_bits_const(&mut self, l: &Expr, n: u32, bit: u32, w: u32, c: i64, want: bool) {
        let all: i64 = if n >= 8 { -1 } else { (1i64 << (8 * n)) - 1 };
        let mask: i64 = (((1i64 << w) - 1) << bit) & all;
        let val = (c << bit) & mask;
        let touched: Vec<u32> = (0..n).filter(|k| (mask >> (8 * k)) & 0xff != 0).collect();
        let (first, last) = (touched[0], *touched.last().unwrap());
        let p = self.place_off(l, first);
        if matches!(p, Place::Dptr { code: true }) {
            self.unsupported("writing to __code memory");
            return;
        }
        for k in first..=last {
            if k > first {
                match &p {
                    Place::Dptr { .. } | Place::Gen => self.em.inc_dptr(),
                    Place::R0 { .. } => self.em.inc_r(0),
                    Place::Direct(_) => {}
                }
            }
            let mb = (mask >> (8 * k)) & 0xff;
            let vb = (val >> (8 * k)) & 0xff;
            if mb == 0 {
                continue;
            }
            if mb != 0xff {
                match &p {
                    Place::Dptr { .. } => self.em.movx_a_dptr(),
                    Place::Direct(d) => self.em.mov_a_dir(&dir_add(d, k - first)),
                    Place::R0 { pdata: true } => self.em.movx_a_at_r0(),
                    Place::R0 { pdata: false } => self.em.mov_a_at_r0(),
                    Place::Gen => unreachable!(),
                }
                self.em.alu_imm(Alu::Anl, (!mb) & 0xff);
                if vb != 0 {
                    self.em.alu_imm(Alu::Orl, vb);
                }
            } else {
                self.em.mov_a_imm(vb);
            }
            match &p {
                Place::Dptr { .. } => self.em.movx_dptr_a(),
                Place::Direct(d) => self.em.mov_dir_a(&dir_add(d, k - first)),
                Place::R0 { pdata: true } => self.em.movx_at_r0_a(),
                Place::R0 { pdata: false } => self.em.mov_at_r0_a(),
                Place::Gen => unreachable!(),
            }
        }
        if want {
            let mut fv = c & ((1i64 << w) - 1);
            if self.signed(&l.ty) && w > 0 && (fv >> (w - 1)) & 1 != 0 {
                fv -= 1i64 << w;
            }
            for k in 0..n {
                self.em.mov_r_imm(rr(k), (fv >> (8 * k)) & 0xff);
            }
        }
    }

    /// Read-modify-write of a bit-field: value in temp `t`, place computed.
    fn store_bits(&mut self, p: &Place, n: u32, bit: u32, w: u32, t: &Tmp) {
        self.save_place(p);
        self.load(p, n);
        let mask: i64 = (((1i64 << w) - 1) << bit) & ((1i64 << (8 * n)) - 1);
        // clear the field
        for k in 0..n {
            let mb = (mask >> (8 * k)) & 0xff;
            if mb != 0 {
                self.em.mov_a_r(rr(k));
                self.em.alu_imm(Alu::Anl, (!mb) & 0xff);
                self.em.mov_r_a(rr(k));
            }
        }
        let tu = self.tmp_save(n);
        self.tmp_load(t);
        self.shift_const(n, bit as i64, true, false);
        for k in 0..n {
            let mb = (mask >> (8 * k)) & 0xff;
            self.em.mov_a_r(rr(k));
            self.em.alu_imm(Alu::Anl, mb);
            self.em.mov_r_a(rr(k));
        }
        let ops = self.tmp_opnds(&tu);
        for k in 0..n {
            self.mov_a_op(ops[k as usize]);
            self.em.alu_r(Alu::Orl, rr(k));
            self.em.mov_r_a(rr(k));
        }
        self.tmp_free(tu);
        self.restore_place(p);
        self.store(p, n, false);
    }

    // ================================================================== calls

    fn gen_call(&mut self, e: &Expr) {
        self.gen_call_to(e, true);
    }

    /// Find a load that can write straight into its argument slot, through integer casts
    /// that preserve the stored bytes.
    fn arg_load_source<'e>(&self, e: &'e Expr) -> Option<&'e Expr> {
        let direct = match &e.k {
            EK::Local(_) => true,
            EK::Global(g) => {
                let global = &self.u.globals[*g];
                match global.mem {
                    Mem::Sfr | Mem::Bit => false,
                    // Absolute internal RAM objects can name the register banks themselves.
                    Mem::Data | Mem::Bdata | Mem::Idata => global.at.is_none(),
                    _ => true,
                }
            }
            EK::Member(base, _, None) => self.arg_load_source(base).is_some(),
            EK::Deref(p) => {
                self.vreg_of(p).is_some()
                    && matches!(p.ty, Ty::Ptr(_, Mem::Xdata | Mem::XdataRom | Mem::Ixdata | Mem::Code))
            }
            EK::Cast(x) if e.ty != Ty::Bool && self.u.types.is_integer(&e.ty)
                && self.u.types.is_integer(&x.ty) && self.size(&e.ty) == self.size(&x.ty) =>
            {
                return self.arg_load_source(x);
            }
            _ => false,
        };
        direct.then_some(e)
    }

    /// A call; `to_acc`: move the result into the accumulator R2.. (otherwise it stays where
    /// the callee leaves it: R1 for a byte, R1..R3 for three bytes, R2.. otherwise).
    fn gen_call_to(&mut self, e: &Expr, to_acc: bool) {
        let (f, args) = match &e.k {
            EK::Call(f, a) => (f, a),
            _ => return,
        };
        let ft = match &f.ty {
            Ty::Ptr(to, _) => match &**to {
                Ty::Func(ft) => ft.clone(),
                _ => return,
            },
            _ => return,
        };
        let direct = match &f.k {
            EK::Addr(x) => match &x.k {
                EK::Global(g) => Some(*g),
                _ => None,
            },
            _ => None,
        };
        if let Some(g) = direct {
            if self.plans.contains_key(&g) {
                self.inline_call(g, args, &ft, to_acc);
                return;
            }
        }
        let atys: Vec<Ty> = args.iter().map(|a| a.ty.clone()).collect();
        let ptys: Vec<Ty> = if ft.proto {
            let mut v = ft.params.clone();
            for a in atys.iter().skip(v.len()) {
                v.push(a.clone());
            }
            v
        } else {
            atys.clone()
        };
        let slots = self.param_slots(&ptys, ft.variadic);
        let fp_tmp = if direct.is_none() {
            self.gen(f);
            Some(self.tmp_save(2))
        } else {
            None
        };
        // Stack arguments, last first.
        let mut stack_total = 0;
        for (i, a) in args.iter().enumerate().rev() {
            if let Slot::Stack(_) = slots[i] {
                let n = self.size(&ptys[i]);
                self.cur_loc = a.loc;
                if matches!(a.ty, Ty::Struct(_)) {
                    let (code, sz) = self.struct_src_addr(a);
                    self.em.mov_a_r(2);
                    self.em.mov_r_a(4);
                    self.em.mov_a_r(3);
                    self.em.mov_r_a(5);
                    self.em.mov_a_negimm(sz as i64);
                    self.rt("?ALLOC_XSTACK8");
                    self.push_depth += sz;
                    self.disp(0);
                    self.em.mov_r_dir(2, &DPL);
                    self.em.mov_r_dir(3, &DPH);
                    self.copy_block(sz, code);
                    stack_total += sz;
                } else {
                    // Copy only ordinary named objects whose representation already matches the
                    // parameter. Arbitrary pointers may alias the newly allocated stack space.
                    let direct = match &a.k {
                        EK::Local(id) => !self.cur_volatile[*id]
                            && matches!(self.pos[*id], LocPos::Frame(_) | LocPos::Incoming(_)),
                        EK::Global(id) => {
                            let g = &self.u.globals[*id];
                            g.defined && g.storage != Storage::Extern && !g.is_volatile
                                && g.at.is_none() && g.segment.is_none() && !g.no_init
                                && matches!(g.mem, Mem::Xdata | Mem::Ixdata | Mem::XdataRom)
                        }
                        _ => false,
                    };
                    if self.direct_xstack_push && !self.isr && direct && a.ty == ptys[i]
                        && matches!(n, 2 | 4) {
                        self.place(a);
                        self.rt(if n == 2 { "?PUSH_XSTACK8_X_TWO" } else { "?PUSH_XSTACK8_X_FOUR" });
                        self.push_depth += n;
                        stack_total += n;
                        continue;
                    }
                    // The runtime pushes 1..4 bytes from IDATA: a register variable, or a copy in
                    // virtual registers (not R2.. itself: the routine counts in R2).
                    let helper = match n {
                        1 => Some("?PUSH_XSTACK_I_ONE"),
                        2 => Some("?PUSH_XSTACK_I_TWO"),
                        3 => Some("?PUSH_XSTACK_I_THREE"),
                        4 => Some("?PUSH_XSTACK_I_FOUR"),
                        _ => None,
                    };
                    let vreg = self.vreg_of(a).filter(|_| self.size(&a.ty) == n && !self.isr);
                    if vreg.is_none() {
                        match const_of(a) {
                            Some(v) if n == 4 => {
                                // Like the original: a shared constant copied onto the stack.
                                self.load_long_const(v);
                            }
                            _ => self.gen(a),
                        }
                    }
                    let fits = vreg.is_some() || self.vreg_room(n);
                    match helper.filter(|_| !self.isr && fits) {
                        Some(h) => {
                            match vreg {
                                Some(v) => self.em.mov_r0_addr(&Dir::V(v)),
                                None => {
                                    let t = self.tmp_save(n);
                                    let v = t.v.expect("virtual registers are free");
                                    self.em.mov_r0_addr(&Dir::V(v));
                                    self.tmp_free(t);
                                }
                            }
                            self.rt(h);
                            self.push_depth += n;
                        }
                        None => {
                            self.em.mov_a_negimm(n as i64);
                            self.rt("?ALLOC_XSTACK8");
                            self.push_depth += n;
                            self.disp(0);
                            self.store(&Place::Dptr { code: false }, n, false);
                        }
                    }
                    stack_total += n;
                }
            }
        }
        // Register arguments. Constants and register variables are loaded straight into their
        // registers at the end; the last other argument is computed directly, earlier ones
        // go through temporaries.
        let mut simple: Vec<(usize, Vec<u8>)> = Vec::new();
        let mut complex: Vec<(usize, Vec<u8>)> = Vec::new();
        for (i, a) in args.iter().enumerate() {
            if let Slot::Reg(regs) = &slots[i] {
                let n = regs.len() as u32;
                let same = self.size(&a.ty) == n;
                if same && ((const_of(a).is_some() && n != 4) || self.vreg_of(a).is_some()) && !(n == 3 && self.vreg_of(a).is_none()) {
                    simple.push((i, regs.clone()));
                } else {
                    complex.push((i, regs.clone()));
                }
            }
        }
        // A trailing load can write straight into its own slot. This lets the preceding
        // expression use its slot too, while keeping the original order of loads and calls.
        let mut direct_loads = Vec::new();
        if complex.len() > 1 && g1_on() {
            while let [_, .., (i, regs)] = complex.as_slice() {
                let a = &args[*i];
                let Some(source) = self.arg_load_source(a).filter(|_| self.size(&a.ty) == regs.len() as u32) else {
                    break;
                };
                let (_, regs) = complex.pop().unwrap();
                direct_loads.push((a.loc, source, regs));
            }
        }
        let mut reg_tmps: Vec<(Tmp, Vec<u8>)> = Vec::new();
        let last_complex = complex.pop();
        for (i, regs) in &complex {
            let a = &args[*i];
            self.cur_loc = a.loc;
            self.gen(a);
            let t = self.tmp_save(regs.len() as u32);
            reg_tmps.push((t, regs.clone()));
        }
        if let Some((i, regs)) = &last_complex {
            let a = &args[*i];
            self.cur_loc = a.loc;
            self.gen_to(a, &Dst::Regs(regs.clone()));
        }
        for (loc, source, regs) in direct_loads.into_iter().rev() {
            self.cur_loc = loc;
            let place = self.place(source);
            self.load_to(&place, regs.len() as u32, |k| regs[k as usize]);
        }
        for (t, regs) in reg_tmps.iter() {
            match t.v {
                Some(v) => {
                    for (k, r) in regs.iter().enumerate() {
                        self.em.mov_r_dir(*r, &Dir::V(v + k as u32));
                    }
                }
                None => {
                    let o = self.tmp_frame_off(t);
                    self.disp(o);
                    for (k, r) in regs.iter().enumerate() {
                        self.em.movx_a_dptr();
                        self.em.mov_r_a(*r);
                        if k + 1 < regs.len() {
                            self.em.inc_dptr();
                        }
                    }
                }
            }
        }
        for (i, regs) in &simple {
            let a = &args[*i];
            if let Some(v) = self.vreg_of(a) {
                for (k, r) in regs.iter().enumerate() {
                    self.em.mov_r_dir(*r, &Dir::V(v + k as u32));
                }
            } else if let Some(c) = const_of(a) {
                for (k, r) in regs.iter().enumerate() {
                    self.em.mov_r_imm(*r, (c >> (8 * k)) & 0xff);
                }
            }
        }
        if let Some(t) = &fp_tmp {
            match t.v {
                Some(v) => {
                    self.em.mov_dir_dir(&DPL, &Dir::V(v));
                    self.em.mov_dir_dir(&DPH, &Dir::V(v + 1));
                }
                None => {
                    let o = self.tmp_frame_off(t);
                    self.disp(o);
                    self.em.movx_a_dptr();
                    self.em.mov_dir_a(&B);
                    self.em.inc_dptr();
                    self.em.movx_a_dptr();
                    self.em.mov_dir_a(&DPH);
                    self.em.mov_dir_dir(&DPL, &B);
                }
            }
        }
        for (t, _) in reg_tmps.into_iter().rev() {
            self.tmp_free(t);
        }
        if let Some(t) = fp_tmp {
            self.tmp_free(t);
        }
        // The registers the call really passes, for the dataflow pass.
        let regs = if ft.proto && !ft.variadic {
            slots.iter().flat_map(|s| match s { Slot::Reg(r) => r.clone(), _ => Vec::new() }).fold(0u8, |m, r| m | (1 << r))
        } else {
            0x3E
        };
        match direct {
            Some(g) => {
                let name = self.gname(g);
                crate::opt::set_call_regs(&if self.func_near(g) { name.clone() } else { Self::relay_name(&name) }, regs);
                if !self.calls.contains(&name) {
                    self.calls.push(name.clone());
                }
                if self.func_near(g) {
                    if !self.u.globals[g].func_defined {
                        self.ext(&name);
                    }
                    self.em.lcall(&name);
                } else {
                    let relay = Self::relay_name(&name);
                    if !self.u.globals[g].func_defined {
                        self.ext(&relay);
                    }
                    self.em.lcall_c(&relay, format!("; Banked call to: {}", name));
                }
            }
            None => {
                self.rt("?CALL_IND");
            }
        }
        if stack_total > 0 {
            self.em.mov_a_imm(stack_total as i64);
            self.rt("?DEALLOC_XSTACK8");
            self.push_depth -= stack_total;
        }
        let rn = if ft.ret == Ty::Void { 0 } else { self.size(&ft.ret) };
        if matches!(ft.ret, Ty::Struct(_)) {
            self.unsupported("calling a function that returns a struct");
        }
        if to_acc {
            self.ret_to_acc(rn);
        }
    }

    /// The body of a function inlined here: its parameters are assigned like locals, and its
    /// `return` leaves the value where a call would, then jumps past the body.
    fn inline_call(&mut self, g: usize, args: &[Expr], ft: &FuncTy, to_acc: bool) {
        let plan = self.plans[&g].clone();
        for (&p, a) in plan.params.iter().zip(args) {
            let ty = self.cur_tys[p].clone();
            let value = if self.size(&a.ty) == self.size(&ty) { a.clone() } else { Expr { k: EK::Cast(Box::new(a.clone())), ty: ty.clone(), loc: a.loc } };
            let left = Expr { k: EK::Local(p), ty: ty.clone(), loc: a.loc };
            self.cur_loc = a.loc;
            self.gen_void(&Expr { k: EK::Assign(None, Box::new(left), Box::new(value)), ty, loc: a.loc });
        }
        let n = self.inlined;
        self.inlined += 1;
        self.em.comment(&format!("; icc-inline-begin {}", n));
        let end = self.new_label();
        let saved = std::mem::replace(&mut self.ret_label, end.clone());
        let caller_line = self.last_line;
        self.stmt(&plan.body);
        self.em.label(&end);
        self.ret_label = saved;
        // Best-effort debug lines: the code after the inlined body belongs to the caller again.
        if let (true, Some(l)) = (crate::inline::keep_lines(), caller_line) {
            self.last_line = Some(l);
            self.em.items.push(Item::Line(l));
        }
        self.em.comment(&format!("; icc-inline-end {}", n));
        let rn = if ft.ret == Ty::Void { 0 } else { self.size(&ft.ret) };
        if to_acc {
            self.ret_to_acc(rn);
        }
    }

    // ================================================================== data

    pub fn global_part(&mut self, g: usize) -> Vec<Part> {
        let gl = &self.u.globals[g];
        let name = self.gname(g);
        let size = self.size(&gl.ty);
        let mut parts = Vec::new();
        let (zseg, iseg, idseg, nseg, stype) = match gl.mem {
            Mem::Data => ("DATA_Z", "DATA_I", "DATA_ID", "DATA_N", "DATA"),
            Mem::Idata => ("IDATA_Z", "IDATA_I", "IDATA_ID", "IDATA_N", "IDATA"),
            Mem::Bdata => ("BDATA_Z", "BDATA_I", "BDATA_ID", "BDATA_N", "DATA"),
            Mem::Pdata => ("PDATA_Z", "PDATA_I", "PDATA_ID", "PDATA_N", "XDATA"),
            Mem::Ixdata => ("IXDATA_Z", "IXDATA_I", "IXDATA_ID", "IXDATA_N", "XDATA"),
            _ => ("XDATA_Z", "XDATA_I", "XDATA_ID", "XDATA_N", "XDATA"),
        };
        let mode = match size {
            1 => "DATA8",
            2 => "DATA16",
            3 => "DATA24",
            4 => "DATA32",
            _ => "DATA8",
        };
        let all_zero = match &gl.init {
            None => true,
            Some(items) => items.iter().all(|i| matches!(i, InitItem::Bytes(b) if b.iter().all(|&x| x == 0))),
        };
        let line = gl.loc.line;
        if let Some(seg) = gl.segment.clone() {
            // `#pragma location="SEG"`: the object goes into that segment (the linker file
            // places it), as the original does.
            let st = match gl.mem {
                Mem::Code => "CODE",
                Mem::Data => "DATA",
                Mem::Idata => "IDATA",
                _ => "XDATA",
            };
            let mut items = vec![Item::Label(name.clone())];
            if all_zero && !gl.is_const {
                items.push(Item::Space(size, mode));
            } else if gl.is_const || gl.mem == Mem::Code {
                items.extend(self.init_items(gl.init.as_deref().unwrap_or(&[]), size));
            } else {
                let loc = gl.loc;
                self.d.error(loc, "Ns001", "an initialized variable placed in a named segment is not supported by this compiler".to_string());
            }
            parts.push(Part { seg, seg_type: st.into(), reorder: true, root: false, items, line, name: name.clone(), func: None, ..Default::default() });
            return parts;
        }
        if gl.mem == Mem::Code || (gl.is_const && gl.mem == Mem::XdataRom) || (gl.is_const && matches!(gl.mem, Mem::Xdata) && !gl.no_init) {
            let seg = if gl.mem == Mem::Code { "CODE_C" } else { "XDATA_ROM_C" };
            let items = self.init_items(gl.init.as_deref().unwrap_or(&[]), size);
            let mut its = vec![Item::Label(name.clone())];
            its.extend(items);
            let st = if gl.mem == Mem::Code { "CODE" } else { "CONST" };
            parts.push(Part { seg: seg.into(), seg_type: st.into(), reorder: st == "CONST", root: false, items: its, line, name: name.clone(), func: None, ..Default::default() });
            return parts;
        }
        if gl.no_init {
            parts.push(Part {
                seg: nseg.into(),
                seg_type: stype.into(),
                reorder: false,
                root: false,
                items: vec![Item::Label(name.clone()), Item::Space(size, mode)],
                line,
                name,
                func: None,
                ..Default::default()
            });
            return parts;
        }
        if all_zero {
            self.ext(&format!("__INIT_{}", zseg));
            parts.push(Part {
                seg: zseg.into(),
                seg_type: stype.into(),
                reorder: false,
                root: false,
                items: vec![Item::Label(name.clone()), Item::Space(size, mode), Item::Dir(format!("REQUIRE __INIT_{}", zseg))],
                line,
                name,
                func: None,
                ..Default::default()
            });
            return parts;
        }
        let init_name = format!("?<Initializer for {}>", name);
        self.ext(&format!("__INIT_{}", iseg));
        parts.push(Part {
            seg: iseg.into(),
            seg_type: stype.into(),
            reorder: false,
            root: false,
            items: vec![
                Item::Label(name.clone()),
                Item::Space(size, mode),
                Item::Dir(format!("REQUIRE {}", crate::emit::quote_sym(&init_name))),
                Item::Dir(format!("REQUIRE __INIT_{}", iseg)),
            ],
            line,
            name: name.clone(),
            func: None,
            ..Default::default()
        });
        let items = self.init_items(gl.init.as_deref().unwrap_or(&[]), size);
        let mut its = vec![Item::Label(init_name.clone())];
        its.extend(items);
        parts.push(Part { seg: idseg.into(), seg_type: "CODE".into(), reorder: false, root: false, items: its, line: u32::MAX, name: init_name, func: None, ..Default::default() });
        parts
    }

    fn init_items(&mut self, init: &[InitItem], size: u32) -> Vec<Item> {
        let mut out = Vec::new();
        let mut total = 0u32;
        for it in init {
            match it {
                InitItem::Bytes(b) => {
                    for chunk in b.chunks(16) {
                        let text = chunk.iter().map(|x| format!("{}", x)).collect::<Vec<_>>().join(", ");
                        out.push(Item::Data { text: format!("DB {}", text), bytes: chunk.to_vec(), relocs: vec![], mode: "DATA8" });
                    }
                    total += b.len() as u32;
                }
                InitItem::Addr { target, offset, size, tag } => {
                    let sym = match target {
                        AddrTarget::Sym(g) => {
                            let n = self.gname(*g);
                            let gl = &self.u.globals[*g];
                            if !(gl.defined && gl.storage != Storage::Extern) && !gl.func_defined {
                                self.ext(&n);
                            }
                            n
                        }
                        AddrTarget::Str(s) => self.string_sym(*s),
                        AddrTarget::Relay(g) => {
                            let n = Self::relay_name(&self.gname(*g));
                            if !self.u.globals[*g].func_defined {
                                self.ext(&n);
                            }
                            n
                        }
                    };
                    let qs = crate::emit::quote_sym(&sym);
                    let expr = if *offset == 0 { qs.clone() } else { format!("{} + {}", qs, offset) };
                    let r = Reloc { at: 0, kind: RelKind::Data16, target: Target::Sym(sym.clone()), addend: *offset };
                    if *size == 3 {
                        out.push(Item::Data { text: format!("DW {}", expr), bytes: vec![0, 0], relocs: vec![r], mode: "DATA16" });
                        out.push(Item::Data { text: format!("DB {}", tag), bytes: vec![*tag], relocs: vec![], mode: "DATA8" });
                    } else if *size == 2 {
                        out.push(Item::Data { text: format!("DW {}", expr), bytes: vec![0, 0], relocs: vec![r], mode: "DATA16" });
                    } else {
                        let mut r1 = r;
                        r1.kind = RelKind::Low8;
                        out.push(Item::Data { text: format!("DB LOW({})", expr), bytes: vec![0], relocs: vec![r1], mode: "DATA8" });
                    }
                    total += size;
                }
            }
        }
        if total < size {
            out.push(Item::Data { text: format!("DS {}", size - total), bytes: vec![0; (size - total) as usize], relocs: vec![], mode: "DATA8" });
        }
        out
    }

    pub fn string_parts(&mut self) -> Vec<Part> {
        let mut parts = Vec::new();
        let list = self.strings.clone();
        for (s, name) in list {
            let bytes = self.u.strings[s].clone();
            let mut items = vec![Item::Label(name.clone())];
            for chunk in bytes.chunks(16) {
                let text = chunk.iter().map(|x| format!("{}", x)).collect::<Vec<_>>().join(", ");
                items.push(Item::Data { text: format!("DB {}", text), bytes: chunk.to_vec(), relocs: vec![], mode: "DATA8" });
            }
            parts.push(Part { seg: "XDATA_ROM_C".into(), seg_type: "CONST".into(), reorder: true, root: false, items, line: u32::MAX, name, func: None, ..Default::default() });
        }
        parts
    }

    /// One PUBWEAK part per shared function end: the linker keeps a single copy.
    pub fn leave_parts(&mut self) -> Vec<Part> {
        let mut parts = Vec::new();
        for (name, (frees, saved, leave)) in std::mem::take(&mut self.leaves) {
            let call = |mnem: &str, op: u8, target: &str| Item::Ins {
                mnem: mnem.into(),
                ops: target.into(),
                bytes: vec![op, 0, 0],
                relocs: vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(target.into()), addend: 0 }],
                comment: None,
            };
            let mut items = vec![Item::Label(name.clone())];
            if leave == "POPDPTR" {
                // the end of a function that kept only DPTR (`light_frame`)
                let mut em = Em::default();
                em.pop(&DPH);
                em.pop(&DPL);
                if name.ends_with("_F") {
                    em.ret();
                } else {
                    self.ext("?BRET");
                    em.ljmp("?BRET");
                }
                items.extend(em.items);
                parts.push(Part { seg: "NEAR_CODE".into(), seg_type: "CODE".into(), reorder: true, weak: true, items, line: u32::MAX, name, ..Default::default() });
                continue;
            }
            if frees {
                self.ext("?DEALLOC_XSTACK8");
                items.push(call("LCALL", 0x12, "?DEALLOC_XSTACK8"));
            }
            self.ext(&leave);
            items.push(Item::Ins { mnem: "MOV".into(), ops: format!("R7,#0x{:x}", saved), bytes: vec![0x7F, saved], relocs: vec![], comment: None });
            items.push(call("LJMP", 0x02, &leave));
            parts.push(Part { seg: "NEAR_CODE".into(), seg_type: "CODE".into(), reorder: true, weak: true, items, line: u32::MAX, name, ..Default::default() });
        }
        parts
    }

    pub fn relay_part(&mut self, name: &str) -> Part {
        self.ext("?BDISPATCH");
        let relay = Self::relay_name(name);
        let items = vec![
            Item::Label(relay.clone()),
            Item::Ins {
                mnem: "LCALL".into(),
                ops: "?BDISPATCH".into(),
                bytes: vec![0x12, 0, 0],
                relocs: vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym("?BDISPATCH".into()), addend: 0 }],
                comment: None,
            },
            Item::Data {
                text: format!("DC24    {}", crate::emit::quote_sym(name)),
                bytes: vec![0, 0, 0],
                relocs: vec![Reloc { at: 0, kind: RelKind::Data24, target: Target::Sym(name.to_string()), addend: 0 }],
                mode: "DATA24",
            },
        ];
        Part { seg: "BANK_RELAYS".into(), seg_type: "CODE".into(), reorder: true, root: false, items, line: u32::MAX, name: relay, func: None, ..Default::default() }
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Keep {
    Nothing,
    Again,
    Push,
}

#[derive(Clone, Debug)]
enum Slot {
    Reg(Vec<u8>),
    Stack(u32),
}

/// `e` seen as the same-sized type `to`. The signedness of a division, remainder or right
/// shift is part of the operation, so those keep their own type under a cast. So does a
/// bit-field: its declared signedness decides how it is extended when read.
fn retype(e: &Expr, to: &Ty) -> Expr {
    if matches!(e.k, EK::Bin(BOp::Div | BOp::Mod | BOp::Shr, ..) | EK::Member(_, _, Some(_))) {
        return Expr { k: EK::Cast(Box::new(e.clone())), ty: to.clone(), loc: e.loc };
    }
    let mut y = e.clone();
    y.ty = to.clone();
    y
}

fn invert(c: Cond) -> Cond {
    match c {
        Cond::Z => Cond::NZ,
        Cond::NZ => Cond::Z,
        Cond::C => Cond::NC,
        Cond::NC => Cond::C,
        Cond::Always => Cond::Always,
    }
}

fn dir_add(d: &Dir, k: u32) -> Dir {
    match d {
        Dir::Sym(s, a) => Dir::Sym(s.clone(), a + k as i64),
        Dir::Abs(a) => Dir::Abs(a + k),
        Dir::V(v) => Dir::V(v + k),
        other => other.clone(),
    }
}

fn mov_a(v: i64) -> Item {
    Item::Ins { mnem: "MOV".into(), ops: format!("A,#0x{:x}", v & 0xff), bytes: vec![0x74, v as u8], relocs: vec![], comment: None }
}

fn mov_a_neg(v: i64) -> Item {
    Item::Ins { mnem: "MOV".into(), ops: format!("A,#-0x{:x}", v), bytes: vec![0x74, (-v) as u8], relocs: vec![], comment: None }
}

/// Cross call across the functions of the module (as the original does); `ICC_NOMODXCALL`
/// keeps it inside each function.
/// Step G2 of the generator plan (return values) in the generator: `ICC_NOG2` turns all of
/// G2 off, `ICC_G2NOGEN` only this part (the exits' liveness in `opt` stays).
fn g2_on() -> bool {
    std::env::var_os("ICC_NOG2").is_none() && std::env::var_os("ICC_G2NOGEN").is_none()
}

fn g1_on() -> bool {
    std::env::var_os("ICC_NOG1").is_none() && std::env::var_os("ICC_NOOPT").is_none()
}

fn g4_on() -> bool {
    std::env::var_os("ICC_NOG4").is_none() && std::env::var_os("ICC_NOOPT").is_none()
}

fn module_xcall() -> bool {
    ["ICC_NOMODXCALL", "ICC_NOXCALL", "ICC_NOOPT"].iter().all(|v| std::env::var(v).is_err())
}

/// Recognize a complete, relocation-free leaf created by the module outliner. Each sequence
/// accesses DPTR and DPTR+1 in order, leaving DPTR at the high byte.
fn xdata16_helper(items: &[Item]) -> Option<&'static str> {
    let [Item::Label(_), body @ ..] = items else { return None };
    let mut opcodes = [0; 6];
    if body.len() != opcodes.len() {
        return None;
    }
    for (opcode, item) in opcodes.iter_mut().zip(body) {
        let Item::Ins { bytes, relocs, comment: None, .. } = item else { return None };
        let [byte] = bytes.as_slice() else { return None };
        if !relocs.is_empty() {
            return None;
        }
        *opcode = *byte;
    }
    match opcodes {
        // MOVX A,@DPTR / MOV R2,A / INC DPTR / MOVX A,@DPTR / MOV R3,A / RET
        [0xe0, 0xfa, 0xa3, 0xe0, 0xfb, 0x22] => Some("?ICC_XDATA_LOAD16_R23"),
        // MOV A,R2 / MOVX @DPTR,A / INC DPTR / MOV A,R3 / MOVX @DPTR,A / RET
        [0xea, 0xf0, 0xa3, 0xeb, 0xf0, 0x22] => Some("?ICC_XDATA_STORE16_R23"),
        _ => None,
    }
}

/// Give identical XDATA leaves a weak definition reachable from every bank. Only shared
/// parts just created by this outliner may become definitions or acquire a new name.
fn share_xdata16(parts: &mut [Part], eligible: &[usize], shared: &mut Vec<Part>) {
    let mut names = HashMap::new();
    let mut defined = BTreeSet::new();
    shared.retain_mut(|part| {
        let Some(name) = xdata16_helper(&part.items) else { return true };
        names.insert(std::mem::replace(&mut part.name, name.into()), name);
        if !defined.insert(name) {
            return false;
        }
        part.items[0] = Item::Label(name.into());
        part.seg = "NEAR_CODE".into();
        part.seg_type = "CODE".into();
        part.reorder = true;
        part.weak = true;
        true
    });
    if names.is_empty() {
        return;
    }
    let retarget = |part: &mut Part| {
        for item in &mut part.items {
            let Item::Ins { mnem, ops, relocs, comment: None, .. } = item else { continue };
            if mnem != "LCALL" && mnem != "LJMP" {
                continue;
            }
            let [Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(target), addend: 0 }] = relocs.as_mut_slice() else { continue };
            if let Some(&name) = names.get(target) {
                *target = name.into();
                *ops = name.into();
            }
        }
    };
    for &i in eligible {
        retarget(&mut parts[i]);
    }
    shared.iter_mut().for_each(retarget);
}

/// The banked functions of a module are in one code bank, so they can share subroutines. Each
/// shared one is a part of its own, dropped by the linker with its last user.
fn cross_call_module(parts: &mut Vec<Part>) {
    let eligible: Vec<usize> = (0..parts.len())
        .filter(|&i| {
            let p = &parts[i];
            p.func.as_ref().is_some_and(|f| !f.near) && p.seg == "BANKED_CODE" && !p.reorder && p.abs.is_none() && p.common.is_none() && !p.weak && !p.no_xcall
        })
        .collect();
    let Some(&last) = eligible.last() else { return };
    let mut units: Vec<crate::outline::Unit> = eligible.iter().map(|&i| crate::outline::Unit { fname: parts[i].name.clone(), items: std::mem::take(&mut parts[i].items) }).collect();
    crate::outline::cross_call_units(&mut units, 20000);
    let mut shared = Vec::new();
    for (k, unit) in units.into_iter().enumerate() {
        match eligible.get(k) {
            Some(&i) => {
                parts[i].items = unit.items;
            }
            None => {
                let Some(Item::Label(name)) = unit.items.first() else { continue };
                let name = name.clone();
                shared.push(Part { seg: "BANKED_CODE".into(), seg_type: "HUGECODE".into(), items: unit.items, line: u32::MAX, name, ..Default::default() });
            }
        }
    }
    if std::env::var_os("ICC_NOSHAREXDATA16").is_none() {
        share_xdata16(parts, &eligible, &mut shared);
    }
    parts.splice(last + 1..last + 1, shared);
}

/// Generate the whole module.
pub fn generate(u: &Unit, m: &Model, d: &mut Diags, name: &str) -> Module {
    let mut g = Gen::new(u, m, d);
    if std::env::var("ICC_NOINLINE").is_err() {
        g.inline_set = crate::inline::candidates(u);
    }
    let mut parts = Vec::new();
    let mut functions = Vec::new();
    let mut relays = Vec::new();
    let mut publics = Vec::new();
    for &gi in &u.order {
        let gl = &u.globals[gi];
        if gl.is_func {
            if let Some(f) = u.funcs.iter().find(|f| f.global == gi && !g.inline_set.contains(&gi)) {
                let mut p = g.function(f);
                if let Some(seg) = &gl.segment {
                    p.seg = seg.clone();
                }
                g.attributes(gi, &mut p);
                if let Some(info) = &p.func {
                    functions.push(info.clone());
                    if !info.near {
                        relays.push(info.name.clone());
                    }
                }
                if gl.storage != Storage::Static {
                    publics.push(gl.name.clone());
                }
                parts.push(p);
            }
        } else if gl.defined || gl.tentative {
            if gl.storage == Storage::Extern && gl.init.is_none() {
                continue;
            }
            if gl.at.is_some() {
                continue;
            }
            if gl.storage != Storage::Static && !gl.name.contains("::") {
                publics.push(gl.name.clone());
            }
            let mut data = g.global_part(gi);
            if let Some(first) = data.first_mut() {
                g.attributes(gi, first);
            }
            parts.extend(data);
        }
    }
    // Initializers (XDATA_ID...) go after the code, like the original.
    let (mut main, inits): (Vec<Part>, Vec<Part>) = parts.into_iter().partition(|p| p.line != u32::MAX);
    if module_xcall() {
        cross_call_module(&mut main);
    }
    // Interrupt vectors: COMMON INTVEC parts with an LJMP to the function (shared memory).
    for f in &u.funcs {
        if let Some(vecs) = &f.interrupt {
            let fname = g.gname(f.global);
            for &v in vecs {
                let label = format!("??{}::??INTVEC {}", fname, v);
                let items = vec![
                    Item::Label(label.clone()),
                    Item::Ins {
                        mnem: "LJMP".into(),
                        ops: format!(" ({})", crate::emit::quote_sym(&fname)),
                        bytes: vec![0x02, 0, 0],
                        relocs: vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(fname.clone()), addend: 0 }],
                        comment: None,
                    },
                ];
                main.push(Part { seg: "INTVEC".into(), seg_type: "CODE".into(), root: true, common: Some(v), items, line: u32::MAX, name: label, ..Default::default() });
            }
        }
    }
    // Shared 32-bit constants.
    for (name, v) in g.consts.clone() {
        let items = vec![
            Item::Label(name.clone()),
            Item::Data { text: format!("DD {}", v), bytes: v.to_le_bytes().to_vec(), relocs: vec![], mode: "DATA32" },
        ];
        main.push(Part { seg: "XDATA_ROM_C".into(), seg_type: "CONST".into(), reorder: true, weak: true, items, line: u32::MAX, name, ..Default::default() });
    }
    main.extend(g.leave_parts());
    main.extend(g.string_parts());
    main.extend(inits);
    for r in &relays {
        let p = g.relay_part(r);
        main.push(p);
    }
    for r in &relays {
        publics.push(Gen::relay_name(r));
    }
    // SFRs the code uses: absolute parts in SFR_AN (shared memory), sorted by address.
    let mut sfrs: Vec<&Global> = u.globals.iter().filter(|g| g.used && g.at.is_some() && matches!(g.mem, Mem::Sfr | Mem::Data | Mem::Bdata)).collect();
    sfrs.sort_by_key(|g| g.at.unwrap());
    let mut sfr_parts = Vec::new();
    for s in sfrs {
        let size = u.types.size(&s.ty);
        let note = format!("{} volatile __sfr {}", u.types.name(&s.ty), s.name).replace("union <unnamed>", "union <unnamed>");
        sfr_parts.push(Part {
            seg: "SFR_AN".into(),
            seg_type: "DATA".into(),
            abs: s.at,
            note: Some(note),
            items: vec![Item::Label(s.name.clone()), Item::Space(size, "DATA8")],
            line: 0,
            name: s.name.clone(),
            ..Default::default()
        });
    }
    sfr_parts.extend(main);
    let main = sfr_parts;
    // Externals: drop the ones defined here.
    let defined: BTreeSet<String> = main.iter().flat_map(|p| p.items.iter().filter_map(|i| if let Item::Label(l) = i { Some(l.clone()) } else { None })).collect();
    let externs: Vec<String> = g.externs.iter().filter(|e| !defined.contains(*e)).cloned().collect();
    Module { name: name.to_string(), parts: main, externs, publics, functions, relays }
}

fn const_of(e: &Expr) -> Option<i64> {
    match &e.k {
        EK::Num(v) => Some(*v),
        // An integer cast cuts the value to its type; other casts (enums, pointers) keep it.
        EK::Cast(x) => {
            let v = const_of(x)?;
            Some(match crate::merge::int_shape(&e.ty) {
                Some((n, s)) => crate::merge::cut(v, n, s),
                None => v,
            })
        }
        _ => None,
    }
}

/// Turn the enter/leave frame of a function into `PUSH DPL / PUSH DPH` ... `POP DPH /
/// POP DPL / LJMP ?BRET` (`RET` near) when nothing but DPTR needs keeping: no virtual
/// register, R6, R7 or VB is used (by name or by address), there is no frame, and every call
/// goes to a C function (its relay or its name), which keeps all of these itself. Runtime
/// routines are not trusted with R6/R7 or the virtual registers. False, with the items
/// unchanged, when the function does not qualify.
fn light_frame(items: &mut Vec<Item>, near: bool) -> bool {
    let enter = if near { "?FUNC_ENTER_XDATA" } else { "?BANKED_ENTER_XDATA" };
    let leave = if near { "?FUNC_LEAVE_XDATA" } else { "?BANKED_LEAVE_XDATA" };
    let kept = |o: &str| {
        let o = o.trim();
        matches!(o, "R6" | "R7" | "AR6" | "AR7" | "0x6" | "0x7" | "0x06" | "0x07" | "@R6" | "@R7") || o.contains("?V") || o.contains("VB")
    };
    let mut enter_at = None;
    let mut leaves = Vec::new();
    for (i, it) in items.iter().enumerate() {
        let Item::Ins { mnem, ops, .. } = it else { continue };
        if mnem == "LCALL" && ops == enter {
            if enter_at.is_some() {
                return false;
            }
            enter_at = Some(i);
            continue;
        }
        if mnem == "LJMP" && ops == leave {
            leaves.push(i);
            continue;
        }
        // the `MOV R7,#n` of the leave itself
        let before_leave = matches!(items.get(i + 1), Some(Item::Ins { mnem: m, ops: o, .. }) if m == "LJMP" && o == leave);
        if mnem == "MOV" && ops.starts_with("R7,#") && before_leave {
            continue;
        }
        if ops.split(',').any(kept) {
            return false;
        }
        if mnem == "LCALL" || mnem == "LJMP" || mnem == "ACALL" || mnem == "AJMP" {
            let t = ops.trim_matches('`');
            // `?UC_SWITCH_SPARSE` changes only A, PSW and DPTR (saved here) and restores R4.
            if t.starts_with('?') && !t.ends_with("::?relay") && t != "?BRET" && t != "?UC_SWITCH_SPARSE" {
                return false;
            }
        }
    }
    let Some(e) = enter_at else { return false };
    let is_ins = |it: &Item, m: &str, prefix: &str| matches!(it, Item::Ins { mnem, ops, .. } if mnem == m && ops.starts_with(prefix));
    if e == 0 || !is_ins(&items[e - 1], "MOV", "A,#") {
        return false;
    }
    if leaves.iter().any(|&i| i == 0 || !is_ins(&items[i - 1], "MOV", "R7,#")) {
        return false;
    }
    // The tail is shared by the functions of the module (`leave_parts`).
    let mut em = Em::default();
    em.ljmp(if near { "?ICC_POPDPTR_F" } else { "?ICC_POPDPTR_B" });
    let tail = em.items;
    for &i in leaves.iter().rev() {
        items.splice(i - 1..=i, tail.iter().cloned());
    }
    let mut em = Em::default();
    em.push(&DPL);
    em.push(&DPH);
    items.splice(e - 1..=e, em.items);
    items.retain(|it| !matches!(it, Item::Dir(s) if s.starts_with("REQUIRE ?V")));
    for it in items.iter_mut() {
        if let Item::Comment(c) = it {
            if c.starts_with("; Saved register size:") {
                *c = "; Saved register size: 2".into();
            }
        }
    }
    true
}

/// Count uses of each local and find the ones whose address is taken.
fn scan_stmt(s: &Stmt, uses: &mut Vec<u32>, taken: &mut Vec<bool>) {
    match s {
        Stmt::Expr(e) => scan_expr(e, uses, taken),
        Stmt::Block(v) => v.iter().for_each(|x| scan_stmt(x, uses, taken)),
        Stmt::If(c, a, b) => {
            scan_expr(c, uses, taken);
            scan_stmt(a, uses, taken);
            if let Some(b) = b {
                scan_stmt(b, uses, taken);
            }
        }
        Stmt::While(c, b) | Stmt::DoWhile(b, c) => {
            scan_expr(c, uses, taken);
            scan_stmt(b, uses, taken);
        }
        Stmt::For(a, b, c, d) => {
            for e in [a, b, c].into_iter().flatten() {
                scan_expr(e, uses, taken);
            }
            scan_stmt(d, uses, taken);
        }
        Stmt::Switch(e, b, ..) => {
            scan_expr(e, uses, taken);
            scan_stmt(b, uses, taken);
        }
        Stmt::Return(Some(e)) => scan_expr(e, uses, taken),
        Stmt::Init(id, stores, _) => {
            if let Some(u) = uses.get_mut(*id) {
                *u += 1;
            }
            for (_, e) in stores {
                scan_expr(e, uses, taken);
            }
        }
        _ => {}
    }
}

/// Whether `f` holds for an expression of `s` (at any depth).
fn any_expr_stmt(s: &Stmt, f: &dyn Fn(&Expr) -> bool) -> bool {
    match s {
        Stmt::Expr(e) | Stmt::Return(Some(e)) => any_expr(e, f),
        Stmt::Block(v) => v.iter().any(|x| any_expr_stmt(x, f)),
        Stmt::If(c, a, b) => any_expr(c, f) || any_expr_stmt(a, f) || b.as_ref().is_some_and(|b| any_expr_stmt(b, f)),
        Stmt::While(c, b) | Stmt::DoWhile(b, c) => any_expr(c, f) || any_expr_stmt(b, f),
        Stmt::For(a, b, c, d) => [a, b, c].into_iter().flatten().any(|e| any_expr(e, f)) || any_expr_stmt(d, f),
        Stmt::Switch(e, b, ..) => any_expr(e, f) || any_expr_stmt(b, f),
        Stmt::Init(_, stores, _) => stores.iter().any(|(_, e)| any_expr(e, f)),
        _ => false,
    }
}

fn any_expr(e: &Expr, f: &dyn Fn(&Expr) -> bool) -> bool {
    if f(e) {
        return true;
    }
    match &e.k {
        EK::Addr(x) | EK::Unary(_, x) | EK::Deref(x) | EK::Cast(x) | EK::Member(x, ..) | EK::IncDec { e: x, .. } => any_expr(x, f),
        EK::Bin(_, a, b) | EK::Assign(_, a, b) | EK::Comma(a, b) => any_expr(a, f) || any_expr(b, f),
        EK::Cond(a, b, c) => any_expr(a, f) || any_expr(b, f) || any_expr(c, f),
        EK::Call(g, args) => any_expr(g, f) || args.iter().any(|a| any_expr(a, f)),
        EK::Intrinsic(_, args) => args.iter().any(|a| any_expr(a, f)),
        _ => false,
    }
}

fn base_local(e: &Expr) -> Option<usize> {
    match &e.k {
        EK::Local(i) => Some(*i),
        EK::Member(x, ..) => base_local(x),
        _ => None,
    }
}

fn scan_expr(e: &Expr, uses: &mut Vec<u32>, taken: &mut Vec<bool>) {
    match &e.k {
        EK::Local(i) => {
            if let Some(u) = uses.get_mut(*i) {
                *u += 1;
            }
        }
        EK::Addr(x) => {
            if let Some(i) = base_local(x) {
                if let Some(t) = taken.get_mut(i) {
                    *t = true;
                }
            }
            scan_expr(x, uses, taken);
        }
        EK::Unary(_, x) | EK::Deref(x) | EK::Cast(x) => scan_expr(x, uses, taken),
        EK::Member(x, ..) => {
            // struct-valued locals are copied by address
            if let Some(i) = base_local(x) {
                if let Some(t) = taken.get_mut(i) {
                    *t = true;
                }
            }
            scan_expr(x, uses, taken);
        }
        EK::IncDec { e: x, .. } => scan_expr(x, uses, taken),
        EK::Bin(_, a, b) | EK::Assign(_, a, b) | EK::Comma(a, b) => {
            scan_expr(a, uses, taken);
            scan_expr(b, uses, taken);
        }
        EK::Cond(a, b, c) => {
            scan_expr(a, uses, taken);
            scan_expr(b, uses, taken);
            scan_expr(c, uses, taken);
        }
        EK::Call(f, args) => {
            scan_expr(f, uses, taken);
            for a in args {
                scan_expr(a, uses, taken);
            }
        }
        EK::Intrinsic(_, args) => {
            for a in args {
                scan_expr(a, uses, taken);
            }
        }
        _ => {}
    }
}

/// An ALU operand that needs no code: a constant or a register variable.
#[derive(Clone, Copy)]
enum Src {
    Imm(i64),
    V(u32),
}

impl<'a> Gen<'a> {
    fn direct_operand(&self, e: &Expr, n: u32) -> Option<Src> {
        if self.size(&e.ty) != n {
            return None;
        }
        if let EK::Num(v) = e.k {
            return Some(Src::Imm(v));
        }
        self.vreg_of(e).map(Src::V)
    }

    /// `op A,src` for byte `k` of the operand.
    fn alu_src(&mut self, op: Alu, src: &Src, k: u32) {
        match *src {
            Src::Imm(v) => self.em.alu_imm(op, (v >> (8 * k)) & 0xff),
            Src::V(v) => self.em.alu_dir(op, &Dir::V(v + k)),
        }
    }

    /// `*p` or `p->m` where `p` is a register variable pointing to xdata or code.
    fn vreg_deref(&self, e: &Expr) -> bool {
        match &e.k {
            EK::Member(x, _, None) => self.vreg_deref(x),
            EK::Deref(p) => self.vreg_of(p).is_some() && matches!(&p.ty, Ty::Ptr(_, Mem::Xdata | Mem::XdataRom | Mem::Ixdata)),
            _ => false,
        }
    }
}

impl<'a> Gen<'a> {
    /// The bit address of a one-bit field of a bit-addressable SFR (`EA` in IEN0...).
    fn sfr_bit(&self, e: &Expr) -> Option<u8> {
        let (mut x, mut off, bit) = match &e.k {
            EK::Member(x, off, Some((bit, 1))) if !self.signed(&e.ty) => (&**x, *off, *bit),
            _ => return None,
        };
        while let EK::Member(inner, o, None) = &x.k {
            off += *o;
            x = inner;
        }
        let EK::Global(g) = &x.k else { return None };
        let gl = &self.u.globals[*g];
        let addr = gl.at? + off + (bit / 8) as u32;
        if gl.mem != Mem::Sfr || addr < 0x80 || addr > 0xFF || addr % 8 != 0 {
            return None;
        }
        Some(addr as u8 + bit % 8)
    }

    fn bit_text(b: u8) -> String {
        format!("0x{:x}.{}", b & 0xF8, b & 7)
    }
    fn mov_c_bit(&mut self, b: u8) {
        self.em.raw("MOV", format!("C,{}", Self::bit_text(b)), vec![0xA2, b], vec![]);
    }
    fn mov_bit_c(&mut self, b: u8) {
        self.em.raw("MOV", format!("{},C", Self::bit_text(b)), vec![0x92, b], vec![]);
    }
    fn set_bit(&mut self, b: u8, v: bool) {
        let (m, op) = if v { ("SETB", 0xD2) } else { ("CLR", 0xC2) };
        self.em.raw(m, Self::bit_text(b), vec![op, b], vec![]);
    }
    /// The carry as 0/1 in an n-byte accumulator.
    fn bool_from_carry(&mut self, n: u32) {
        self.em.clr_a();
        self.em.rlc();
        self.em.mov_r_a(2);
        for k in 1..n {
            self.em.mov_r_imm(rr(k), 0);
        }
    }
}

impl<'a> Gen<'a> {
    /// The first virtual register of a local kept in registers (the expression is that local).
    fn vreg_of(&self, e: &Expr) -> Option<u32> {
        match &e.k {
            EK::Local(i) => match self.pos.get(*i) {
                Some(LocPos::Vreg(v)) => Some(*v),
                _ => None,
            },
            _ => None,
        }
    }
}

impl<'a> Gen<'a> {
    /// The type of an unsigned byte widened inside `e` that forces its other bytes to zero.
    fn byte_source(&self, e: &Expr) -> Option<Ty> {
        match &e.k {
            EK::Cast(x) if self.u.types.is_integer(&x.ty) && self.size(&x.ty) == 1 && !self.signed(&x.ty) => Some(x.ty.clone()),
            EK::Bin(BOp::And, a, b) => self.byte_source(a).or_else(|| self.byte_source(b)),
            _ => None,
        }
    }
    /// A wider `a & b` computed in one byte, when every other byte of it is zero.
    fn byte_and(&self, e: &Expr) -> Option<Expr> {
        if !matches!(e.k, EK::Bin(BOp::And, ..)) || self.size(&e.ty) < 2 {
            return None;
        }
        let t = self.byte_source(e)?;
        self.narrow(e, &t)
    }
}

impl<'a> Gen<'a> {
    /// An integer expression computing only the low bytes of `e` in type `to` (smaller), when
    /// that is the same as computing in the wider type and truncating: + - & | ^ ~ unary minus,
    /// constants, and widening casts. Multiplication of promoted unsigned bytes also keeps its
    /// low byte; their division and remainder are exact when the destination is unsigned.
    fn narrow(&self, e: &Expr, to: &Ty) -> Option<Expr> {
        // A conversion to bool tests the whole value: it is not a truncation.
        if matches!(to, Ty::Bool) {
            return None;
        }
        let ts = self.size(to);
        let mk = |k: EK| Expr { k, ty: to.clone(), loc: e.loc };
        match &e.k {
            EK::Num(v) => Some(mk(EK::Num(*v & ((1i64 << (8 * ts)) - 1)))),
            EK::Cast(x) if self.u.types.is_integer(&x.ty) && self.u.types.is_integer(&e.ty) => {
                let xs = self.size(&x.ty);
                if xs == ts {
                    if !matches!(x.ty, Ty::Bool) {
                        return Some(retype(x, to));
                    }
                    None
                } else if xs > ts {
                    self.narrow(x, to)
                } else {
                    None
                }
            }
            EK::Bin(op @ (BOp::Mul | BOp::Div | BOp::Mod), a, b)
                if ts == 1 && std::env::var_os("ICC_NONARROW").is_none() && (*op == BOp::Mul || !self.signed(to)) =>
            {
                let (na, nb) = self.narrow_arith_pair(a, b)?;
                if self.size(&na.ty) != 1 || self.signed(&na.ty) {
                    return None;
                }
                Some(mk(EK::Bin(*op, Box::new(na), Box::new(nb))))
            }
            EK::Bin(op @ (BOp::Add | BOp::Sub | BOp::And | BOp::Or | BOp::Xor), a, b) if self.u.types.is_integer(&e.ty) => {
                let na = self.narrow(a, to)?;
                let nb = self.narrow(b, to)?;
                Some(mk(EK::Bin(*op, Box::new(na), Box::new(nb))))
            }
            EK::Unary(op @ (UOp::Neg | UOp::BitNot), a) if self.u.types.is_integer(&e.ty) => {
                let na = self.narrow(a, to)?;
                Some(mk(EK::Unary(*op, Box::new(na))))
            }
            _ => {
                // An lvalue of exactly the target width (e.g. a char variable).
                if self.size(&e.ty) == ts && self.u.types.is_integer(&e.ty) {
                    let mut y = e.clone();
                    y.ty = to.clone();
                    if matches!(e.k, EK::Local(_) | EK::Global(_) | EK::Member(_, _, None) | EK::Deref(_)) {
                        return Some(y);
                    }
                }
                None
            }
        }
    }

    /// Operands of a comparison both widened from the same smaller type (or constants that fit
    /// it): compare them at that width.
    fn narrow_pair(&self, a: &Expr, b: &Expr) -> Option<(Expr, Expr)> {
        let inner = |e: &Expr| -> Option<Expr> {
            if let EK::Cast(x) = &e.k {
                if self.u.types.is_integer(&x.ty) && self.u.types.is_integer(&e.ty) && self.size(&x.ty) < self.size(&e.ty) && !matches!(x.ty, Ty::Bool) {
                    return Some((**x).clone());
                }
            }
            None
        };
        let ia = inner(a)?;
        let base = self.u.types.base(&ia.ty).clone();
        let sz = self.size(&base);
        let signed = self.signed(&base);
        let fits = |v: i64| if signed { v >= -(1i64 << (8 * sz - 1)) && v < (1i64 << (8 * sz - 1)) } else { v >= 0 && v < (1i64 << (8 * sz)) };
        let nb = match inner(b) {
            Some(ib) => {
                let bb = self.u.types.base(&ib.ty).clone();
                if self.size(&bb) != sz || self.signed(&bb) != signed {
                    return None;
                }
                ib
            }
            None => match const_of(b) {
                Some(v) if fits(v) => Expr { k: EK::Num(v), ty: base.clone(), loc: b.loc },
                _ => return None,
            },
        };
        let mut na = ia;
        na.ty = match &na.ty { Ty::Enum(_) => base.clone(), t => t.clone() };
        let mut nb = nb;
        nb.ty = match &nb.ty { Ty::Enum(_) => base.clone(), t => t.clone() };
        Some((na, nb))
    }

    /// The same narrowing for arithmetic, with a representable constant allowed on either side.
    fn narrow_arith_pair(&self, a: &Expr, b: &Expr) -> Option<(Expr, Expr)> {
        if let Some(pair) = self.narrow_pair(a, b) {
            return Some(pair);
        }
        if const_of(a).is_some() {
            let (nb, na) = self.narrow_pair(b, a)?;
            return Some((na, nb));
        }
        None
    }
}

impl<'a> Gen<'a> {
    /// `l op= r` can be done at the width of `l`: integer, not a bit-field, + - & | ^
    /// (− only with a constant, the generic path keeps operand order otherwise).
    fn compound_fast(&self, op: BOp, l: &Expr, r: &Expr) -> bool {
        if !self.u.types.is_integer(&l.ty) || matches!(l.k, EK::Member(_, _, Some(_))) {
            return false;
        }
        let ok_op = match op {
            BOp::Add | BOp::And | BOp::Or | BOp::Xor => true,
            BOp::Sub => const_of(r).is_some(),
            _ => false,
        };
        ok_op && (self.size(&r.ty) == self.size(&l.ty) || self.narrow(r, &l.ty).is_some())
    }

    fn narrow_to(&self, r: &Expr, to: &Ty) -> Expr {
        if self.size(&r.ty) == self.size(to) {
            if self.u.types.is_integer(&r.ty) {
                return retype(r, to);
            }
            return r.clone();
        }
        self.narrow(r, to).unwrap_or_else(|| r.clone())
    }

    /// acc op= constant, byte by byte.
    fn imm_op(&mut self, op: BOp, c: i64, n: u32) {
        for k in 0..n {
            let byte = (c >> (8 * k)) & 0xff;
            match op {
                BOp::Add | BOp::Sub => {
                    self.em.mov_a_r(rr(k));
                    if op == BOp::Sub && k == 0 {
                        self.em.clr_c();
                    }
                    let alu = match (op, k) {
                        (BOp::Add, 0) => Alu::Add,
                        (BOp::Add, _) => Alu::Addc,
                        _ => Alu::Subb,
                    };
                    self.em.alu_imm(alu, byte);
                    self.em.mov_r_a(rr(k));
                }
                _ => {
                    let (alu, skip) = match op {
                        BOp::And => (Alu::Anl, byte == 0xff),
                        BOp::Or => (Alu::Orl, byte == 0),
                        _ => (Alu::Xrl, byte == 0),
                    };
                    if skip {
                        continue;
                    }
                    self.em.mov_a_r(rr(k));
                    self.em.alu_imm(alu, byte);
                    self.em.mov_r_a(rr(k));
                }
            }
        }
    }
}

impl<'a> Gen<'a> {
    /// A 32-bit constant into R2..R5, as immediates: callers may be holding the address of
    /// the destination in DPTR, which loading a shared constant from memory would destroy.
    /// The shared 32-bit constant `v` in XDATA_ROM_C (the original's `__Constant_x`).
    fn long_const_sym(&mut self, v: i64) -> String {
        let v = v as u32;
        let name = format!("__Constant_{:x}", v);
        self.consts.insert(name.clone(), v);
        name
    }

    /// A 4-byte operand the long runtime routines can read through DPTR: a constant (shared)
    /// or a static object in xdata.
    fn long_operand_ok(&self, e: &Expr) -> bool {
        if std::env::var("ICC_NOLONGRT").is_err() && self.size(&e.ty) == 4 && self.u.types.is_integer(&e.ty) {
            if const_of(e).is_some() {
                return true;
            }
            fn chain(e: &Expr) -> Option<usize> {
                match &e.k {
                    EK::Global(g) => Some(*g),
                    EK::Member(x, _, None) => chain(x),
                    _ => None,
                }
            }
            if let Some(g) = chain(e) {
                let gl = &self.u.globals[g];
                return !gl.is_func && matches!(gl.mem, Mem::Xdata | Mem::XdataRom | Mem::Ixdata);
            }
        }
        false
    }

    /// DPTR := address of a `long_operand_ok` operand.
    fn long_operand(&mut self, e: &Expr) {
        if let Some(c) = const_of(e) {
            let name = self.long_const_sym(c);
            self.em.mov_dptr_sym(&name, 0);
        } else {
            let _ = self.place(e);
        }
    }

    /// A 32-bit local kept in virtual registers.
    fn long_vreg(&self, e: &Expr) -> Option<u32> {
        if self.size(&e.ty) == 4 && self.u.types.is_integer(&e.ty) {
            self.vreg_of(e)
        } else {
            None
        }
    }

    /// `x op= y` for a 32-bit local in virtual registers and a constant or xdata operand:
    /// the runtime routine on the registers in place (`?L_ADD_X`...), like the original.
    fn long_rt_op(&mut self, op: BOp, l: &Expr, r: &Expr) -> bool {
        let routine = match op {
            BOp::Add => "?L_ADD_X",
            BOp::Sub => "?L_SUB_X",
            BOp::And => "?L_AND_X",
            BOp::Or => "?L_IOR_X",
            BOp::Xor => "?L_XOR_X",
            _ => return false,
        };
        let Some(v) = self.long_vreg(l) else { return false };
        if !self.long_operand_ok(r) {
            return false;
        }
        self.long_operand(r);
        self.em.mov_r0_addr(&Dir::V(v));
        self.rt(routine);
        true
    }

    /// Virtual registers a 32-bit area may not take now (bit n: ?Vn): the temporaries above
    /// the locals, the areas already held, and the locals live at the current statement (all
    /// of them when there are no lifetimes).
    fn area_blocked(&self) -> u64 {
        let mut m: u64 = 0;
        for k in self.vlocals..self.vtop {
            m |= 1 << k;
        }
        m |= self.area_held as u64;
        for (i, p) in self.pos.iter().enumerate() {
            if let LocPos::Vreg(v) = p {
                let live = match (self.cur_pos, self.lifetimes.as_ref().and_then(|l| l.live.get(i).copied())) {
                    (Some(c), Some(Some((lo, hi)))) => lo <= c && c <= hi,
                    _ => true,
                };
                if live {
                    for k in 0..self.size(&self.cur_tys[i]) {
                        m |= 1 << (v + k);
                    }
                }
            }
        }
        m
    }

    /// Four consecutive virtual registers for a 32-bit area. Without `ICC_NOLONGAREA`: free
    /// registers above the temporaries first (they cost no code, only frame-entry saves), then
    /// registers of locals that are dead at the current statement (`lifetime.rs`). With it,
    /// the old stack of temporaries.
    fn area_alloc(&mut self) -> Option<Area> {
        let nr = self.m.nr_vregs;
        if !long_area_on() {
            if self.vtop + 4 > nr {
                return None;
            }
            let v = self.vtop;
            self.tmp_alloc(4);
            return Some(Area { v, old_vtop: Some(v) });
        }
        let blocked = self.area_blocked();
        let free = |s: u32| (s..s + 4).all(|k| blocked & (1u64 << k) == 0);
        let dead_first = std::env::var_os("ICC_LONGAREA_DEADFIRST").is_some();
        // On top of the temporaries (as before); when that leaves too little (`areas_fit`),
        // the highest free area instead, so that what is left below joins the registers of
        // dead locals (`tmp_alloc` steps around the areas held).
        let mut top = (self.vtop..nr.saturating_sub(3)).filter(|&s| free(s));
        let top = if self.area_high { top.next_back() } else { top.next() };
        let dead = (0..nr.saturating_sub(3)).find(|&s| s < self.vtop && free(s));
        let s = if dead_first { dead.or(top) } else { top.or(dead) }?;
        self.area_held |= 0xF << s;
        self.vmax = self.vmax.max(s + 4);
        let old_vtop = if !self.area_high && s >= self.vtop {
            let o = self.vtop;
            self.vtop = s + 4;
            Some(o)
        } else {
            None
        };
        Some(Area { v: s, old_vtop })
    }

    fn area_free(&mut self, a: Area) {
        if long_area_on() {
            self.area_held &= !(0xFu32 << a.v);
        }
        if let Some(o) = a.old_vtop {
            self.vtop = o;
        }
    }

    /// Whether `n` areas can be taken one after the other now (nothing is emitted). The
    /// allocation depends only on the state, which nested operations restore when they end,
    /// so the same areas are found when they are taken for real.
    fn areas_fit(&mut self, n: u32) -> bool {
        if self.areas_fit_now(n) {
            return true;
        }
        if !long_area_on() || self.area_high {
            return false;
        }
        // The callers restore `area_high` when the operation ends.
        self.area_high = true;
        if self.areas_fit_now(n) {
            return true;
        }
        self.area_high = false;
        false
    }

    fn areas_fit_now(&mut self, n: u32) -> bool {
        let vmax = self.vmax;
        let mut got = Vec::new();
        for _ in 0..n {
            match self.area_alloc() {
                Some(a) => got.push(a),
                None => break,
            }
        }
        let ok = got.len() == n as usize;
        while let Some(a) = got.pop() {
            self.area_free(a);
        }
        self.vmax = vmax;
        ok
    }

    /// `a op b` (`*`, `/`, `%`) on 32-bit integers with the IDATA runtimes working on virtual
    /// registers, like the original (`osal_ConvertUTCTime`, `_ltoa`): the left operand in one
    /// area of four virtual registers, the right one in another, `MOV R0,#left / MOV R1,#right /
    /// LCALL ?L_MUL` (`?UL_DIV_MOD`, `?L_DIV_MOD`). `?L_MUL` leaves the product in the left area
    /// and only reads the right one, so a 32-bit local in virtual registers serves as the right
    /// area as it is; the divisions leave the quotient in the left area and the remainder in
    /// the right one. Constants come from the shared `__Constant_x` through `?L_MOV_X`, as in the
    /// original. With `dest` (an area, and the 32-bit local in virtual registers it is, if any)
    /// the result area is that one: the left area for `*` and `/`, the right one for `%`; it is
    /// loaded last, after the operand in the other area has been read. Without it the result
    /// goes to R2..R5. False, with nothing emitted, when the temporary areas do not fit.
    fn long_area_op(&mut self, op: BOp, a: &Expr, b: &Expr, signed: bool, dest: Option<(u32, Option<usize>)>) -> bool {
        let high = self.area_high;
        let r = self.long_area_op_at(op, a, b, signed, dest);
        self.area_high = high;
        r
    }

    fn long_area_op_at(&mut self, op: BOp, a: &Expr, b: &Expr, signed: bool, dest: Option<(u32, Option<usize>)>) -> bool {
        if std::env::var_os("ICC_NOLONGVREG").is_some() || !matches!(op, BOp::Mul | BOp::Div | BOp::Mod) {
            return false;
        }
        let long_int = |g: &Self, e: &Expr| g.size(&e.ty) == 4 && g.u.types.is_integer(&e.ty);
        if !long_int(self, a) || !long_int(self, b) {
            return false;
        }
        let dv = dest.map(|d| d.0);
        let dl = dest.and_then(|d| d.1);
        let local = |e: &Expr| if let EK::Local(i) = e.k { Some(i) } else { None };
        // `e` is the destination local itself.
        let is_dest = |e: &Expr| dl.is_some() && local(e) == dl;
        let (mut a, mut b) = (a, b);
        let byte = |e: &Expr| const_of(e).filter(|c| (1..=255).contains(c));
        // The product: a local in virtual registers is best read where it is (right area).
        if op == BOp::Mul {
            let swap = if byte(b).is_some() {
                false
            } else if byte(a).is_some() {
                true
            } else if dl.is_some() {
                is_dest(b) && !is_dest(a)
            } else {
                self.long_vreg(a).is_some() && self.long_vreg(b).is_none()
            };
            if swap {
                std::mem::swap(&mut a, &mut b);
            }
            // By a byte constant: `?L_MUL8` (R0 = the long, R1 = the byte), a single area.
            if let (Some(c), false) = (byte(b), std::env::var_os("ICC_LONGVREG_NOMUL8").is_some()) {
                let t = match dv {
                    None => {
                        if !self.areas_fit(1) {
                            return false;
                        }
                        Some(self.long_temp_area(a))
                    }
                    Some(v) => {
                        if !is_dest(a) {
                            self.long_eval_area(v, dl, a);
                        }
                        None
                    }
                };
                let area = t.map_or_else(|| dv.unwrap(), |t| t.v);
                if std::env::var_os("ICC_LONGVREG_DBG").is_some() {
                    eprintln!("LONGVREG {} Mul8 area V{} dest {:?} pos {:?}", self.fname, area, dv, self.cur_pos);
                }
                self.em.mov_r0_addr(&Dir::V(area));
                self.em.mov_r_imm(1, c);
                self.rt("?L_MUL8");
                if dv.is_none() {
                    for k in 0..4 {
                        self.em.mov_r_dir(rr(k), &Dir::V(area + k));
                    }
                }
                if let Some(t) = t {
                    self.area_free(t);
                }
                return true;
            }
        }
        // The areas: the destination, a 32-bit local already holding the operand (`ready`), or
        // new temporaries.
        let left_dest = dv.is_some() && op != BOp::Mod;
        let right_dest = dv.is_some() && op == BOp::Mod;
        let left_ready = left_dest && is_dest(a);
        let right_ready = (right_dest && is_dest(b)) || (op == BOp::Mul && self.long_vreg(b).is_some() && !(left_dest && is_dest(b)));
        let temps = (!left_dest) as u32 + (!right_dest && !right_ready) as u32;
        // Room also for what the operands computed in their areas need, when there is.
        let extra = if !left_dest { self.long_need(a) } else { 0 }.max(if !right_dest && !right_ready { self.long_need(b) } else { 0 });
        if !(extra > 0 && self.areas_fit(temps + extra)) && !self.areas_fit(temps) {
            if std::env::var_os("ICC_LONGVREG_DBG").is_some() {
                eprintln!("LONGVREG {} {:?} no room (vtop {}, temps {}, pos {:?})", self.fname, op, self.vtop, temps, self.cur_pos);
            }
            return false;
        }
        let routine = match (op, signed) {
            (BOp::Mul, _) => "?L_MUL",
            (_, true) => "?L_DIV_MOD",
            (_, false) => "?UL_DIV_MOD",
        };
        // The temporary areas first (each operand evaluated before its area is taken, so that
        // a nested operation finds room), then the destination. A destination the right
        // operand does not read is loaded first instead, in the order of the plain expression
        // (more alike for the cross calls).
        let dest_first = left_dest
            && !left_ready
            && long_area_on()
            && std::env::var_os("ICC_LONGAREA_DESTLAST").is_none()
            && dl.map_or(true, |x| !mentions_local(b, x));
        let mut tmps = Vec::new();
        let left = if left_dest {
            if dest_first {
                self.long_eval_area(dv.unwrap(), dl, a);
            }
            dv.unwrap()
        } else {
            let t = self.long_temp_area(a);
            tmps.push(t);
            t.v
        };
        let right = if right_ready {
            if right_dest { dv.unwrap() } else { self.long_vreg(b).unwrap() }
        } else if right_dest {
            self.long_eval_area(dv.unwrap(), dl, b);
            dv.unwrap()
        } else {
            let t = self.long_temp_area(b);
            tmps.push(t);
            t.v
        };
        if left_dest && !left_ready && !dest_first {
            self.long_eval_area(left, dl, a);
        }
        if std::env::var_os("ICC_LONGVREG_DBG").is_some() {
            eprintln!("LONGVREG {} {:?} left V{} right V{} dest {:?} pos {:?}", self.fname, op, left, right, dv, self.cur_pos);
        }
        self.em.mov_r0_addr(&Dir::V(left));
        self.em.mov_r1_addr(&Dir::V(right));
        self.rt(routine);
        let res = if op == BOp::Mod { right } else { left };
        if dv.is_none() {
            for k in 0..4 {
                self.em.mov_r_dir(rr(k), &Dir::V(res + k));
            }
        }
        while let Some(t) = tmps.pop() {
            self.area_free(t);
        }
        true
    }

    /// `x = a op b` and `x op= b` (`*`, `/`, `%`) for a 32-bit local `x` in virtual registers:
    /// `long_area_op` with `x` as the area of the result. With `?L_ADD`/`?L_SUB` on areas
    /// (`ICC_NOLONGADD` off) also `x = e` for a sum or difference holding such an operation
    /// (`long_eval_area`) and `x += e` / `x -= e` (`long_add_assign`).
    fn long_area_assign(&mut self, op: Option<BOp>, l: &Expr, r: &Expr, want: bool) -> bool {
        let EK::Local(x) = l.k else { return false };
        let Some(xv) = self.long_vreg(l) else { return false };
        if let Some(op @ (BOp::Add | BOp::Sub)) = op {
            if !self.long_add_assign(op, x, xv, l, r) {
                return false;
            }
        } else {
            if self.size(&r.ty) != 4 {
                return false;
            }
            let (op, a, b, signed) = match op {
                Some(op) => (op, l, r, self.signed(&r.ty)),
                None => {
                    let r = strip_long_casts(self, r);
                    match &r.k {
                        EK::Bin(BOp::Add | BOp::Sub, ..) if long_add_on() && self.long_chain(r) && !mentions_local(r, x) => {
                            self.long_eval_area(xv, Some(x), r);
                            if want {
                                for k in 0..4 {
                                    self.em.mov_r_dir(rr(k), &Dir::V(xv + k));
                                }
                            }
                            return true;
                        }
                        EK::Bin(op, a, b) => (*op, &**a, &**b, self.signed(&r.ty)),
                        _ => return false,
                    }
                }
            };
            // Powers of two and promoted bytes have shorter forms in `gen_bin`.
            if !self.long_area_kind(op, a, b) || !self.long_area_op(op, a, b, signed, Some((xv, Some(x)))) {
                return false;
            }
        }
        if want {
            for k in 0..4 {
                self.em.mov_r_dir(rr(k), &Dir::V(xv + k));
            }
        }
        true
    }

    /// `x += e` / `x -= e` for a 32-bit local `x` in virtual registers (`ICC_NOLONGADD` off):
    /// `e` in an area (where an operation in it already leaves it), then `MOV R0,#x /
    /// MOV R1,#area / LCALL ?L_ADD` (`?L_SUB`). Constants and xdata objects keep `?L_ADD_X`.
    fn long_add_assign(&mut self, op: BOp, x: usize, xv: u32, l: &Expr, r: &Expr) -> bool {
        let high = self.area_high;
        let ok = self.long_add_assign_at(op, x, xv, l, r);
        self.area_high = high;
        ok
    }

    fn long_add_assign_at(&mut self, op: BOp, x: usize, xv: u32, l: &Expr, r: &Expr) -> bool {
        if !long_add_on() || !self.u.types.is_integer(&r.ty) || self.size(&r.ty) > 4 {
            return false;
        }
        // Modulo 2^32 the sum is the same with `e` converted to the type of `x`.
        let r = if self.size(&r.ty) == 4 { r.clone() } else { Expr { k: EK::Cast(Box::new(r.clone())), ty: l.ty.clone(), loc: r.loc } };
        if self.long_operand_ok(&r) {
            return false;
        }
        let all = std::env::var_os("ICC_LONGADD_ALL").is_some();
        let src = self.long_vreg(&r).filter(|_| local_of(&r) != Some(x));
        if src.is_none() && !self.long_chain(&r) && !all {
            return false;
        }
        let t = match src {
            Some(_) => None,
            None => {
                if !self.areas_fit(1 + self.long_need(&r)) && !self.areas_fit(1) {
                    return false;
                }
                Some(self.long_temp_area(&r))
            }
        };
        let v = src.unwrap_or_else(|| t.unwrap().v);
        self.em.mov_r0_addr(&Dir::V(xv));
        self.em.mov_r1_addr(&Dir::V(v));
        self.rt(if op == BOp::Add { "?L_ADD" } else { "?L_SUB" });
        if let Some(t) = t {
            self.area_free(t);
        }
        true
    }

    /// `a op b` takes the area path of `gen_bin`/`long_area_assign`: a 32-bit `*`, `/` or `%`
    /// that is not by a power of two nor between promoted bytes.
    fn long_area_kind(&self, op: BOp, a: &Expr, b: &Expr) -> bool {
        matches!(op, BOp::Mul | BOp::Div | BOp::Mod)
            && !const_of(b).is_some_and(|c| c > 0 && c & (c - 1) == 0)
            && !(matches!(op, BOp::Div | BOp::Mod) && self.narrow_arith_pair(a, b).is_some())
    }

    /// A 32-bit integer expression whose value an area operation leaves in an area: such an
    /// operation, or a sum or difference with one on a side (`?L_ADD`/`?L_SUB` keep it there).
    fn long_chain(&self, e: &Expr) -> bool {
        let e = strip_long_casts(self, e);
        if self.size(&e.ty) != 4 || !self.u.types.is_integer(&e.ty) {
            return false;
        }
        match &e.k {
            EK::Bin(op @ (BOp::Mul | BOp::Div | BOp::Mod), a, b) => {
                self.size(&a.ty) == 4 && self.size(&b.ty) == 4 && self.long_area_kind(*op, a, b)
            }
            EK::Bin(BOp::Add | BOp::Sub, a, b) => long_add_on() && (self.long_chain(a) || self.long_chain(b)),
            _ => false,
        }
    }

    /// How many more areas computing the 32-bit `e` in an area takes (`long_eval_area`), at
    /// most: 0 for what is only loaded there.
    fn long_need(&self, e: &Expr) -> u32 {
        if !long_add_on() || !self.long_chain(e) {
            return 0;
        }
        let e = strip_long_casts(self, e);
        let simple = |g: &Self, x: &Expr| g.long_vreg(x).is_some() || g.long_operand_ok(x);
        match &e.k {
            EK::Bin(BOp::Mul, a, b) if [a, b].iter().any(|x| const_of(x).is_some_and(|c| (1..=255).contains(&c))) => self.long_need(a).max(self.long_need(b)),
            EK::Bin(_, a, b) => {
                let (a, b) = if self.long_chain(a) { (a, b) } else { (b, a) };
                let other = if simple(self, b) { 0 } else { 1 + self.long_need(b) };
                self.long_need(a).max(other)
            }
            _ => 0,
        }
    }

    /// The area `area` := the 32-bit integer `e`; `dl` is the local the area is, if any.
    /// With `?L_ADD` on areas, an operation is computed there directly and a sum or difference
    /// with one on a side stays there (`?L_ADD`, `?L_SUB`, `?L_ADD_X`, `?L_SUB_X`), when `e`
    /// does not read `dl`; anything else goes through `long_load_area`.
    fn long_eval_area(&mut self, area: u32, dl: Option<usize>, e: &Expr) {
        let high = self.area_high;
        self.long_eval_area_at(area, dl, e);
        self.area_high = high;
    }

    fn long_eval_area_at(&mut self, area: u32, dl: Option<usize>, e: &Expr) {
        if !long_add_on() {
            return self.long_load_area(area, e);
        }
        let e = strip_long_casts(self, e);
        if dl.is_some() && local_of(e) == dl {
            return;
        }
        if dl.map_or(true, |x| !mentions_local(e, x)) {
            match &e.k {
                EK::Bin(op @ (BOp::Mul | BOp::Div | BOp::Mod), a, b) if self.long_chain(e) => {
                    if self.long_area_op(*op, a, b, self.signed(&e.ty), Some((area, dl))) {
                        return;
                    }
                }
                EK::Bin(op @ (BOp::Add | BOp::Sub), a, b) if self.long_chain(e) => {
                    let (a, b) = if *op == BOp::Add && !self.long_chain(a) { (&**b, &**a) } else { (&**a, &**b) };
                    let vsrc = self.long_vreg(b).is_some();
                    if vsrc || self.long_operand_ok(b) || self.areas_fit(1 + self.long_need(b)) || self.areas_fit(1) {
                        self.long_eval_area(area, dl, a);
                        self.long_add_area(*op, area, b);
                        return;
                    }
                }
                _ => {}
            }
        }
        self.long_load_area(area, e);
    }

    /// The area `area` += / -= the 32-bit integer `b`, which does not read the area.
    fn long_add_area(&mut self, op: BOp, area: u32, b: &Expr) {
        if self.long_operand_ok(b) {
            self.long_operand(b);
            self.em.mov_r0_addr(&Dir::V(area));
            self.rt(if op == BOp::Add { "?L_ADD_X" } else { "?L_SUB_X" });
            return;
        }
        let t = match self.long_vreg(b) {
            Some(_) => None,
            None => Some(self.long_temp_area(b)),
        };
        let v = self.long_vreg(b).unwrap_or_else(|| t.unwrap().v);
        self.em.mov_r0_addr(&Dir::V(area));
        self.em.mov_r1_addr(&Dir::V(v));
        self.rt(if op == BOp::Add { "?L_ADD" } else { "?L_SUB" });
        if let Some(t) = t {
            self.area_free(t);
        }
    }

    /// A new area holding the 32-bit integer `e`. The caller has checked that an area is free
    /// (`areas_fit`); `e` is evaluated first, unless it is loaded or computed in the area.
    fn long_temp_area(&mut self, e: &Expr) -> Area {
        let simple = (const_of(e).is_some() && std::env::var_os("ICC_LONGVREG_IMM").is_some())
            || self.long_vreg(e).is_some()
            || self.long_operand_ok(e)
            || (long_add_on() && (self.long_chain(e) || self.zero_extended(e).is_some()));
        if !simple {
            self.gen(e);
            let t = self.area_alloc().expect("long area checked by areas_fit");
            for k in 0..4 {
                self.em.mov_dir_r(&Dir::V(t.v + k), rr(k));
            }
            return t;
        }
        let t = self.area_alloc().expect("long area checked by areas_fit");
        self.long_eval_area(t.v, None, e);
        t
    }

    /// The unsigned byte or word that the 32-bit `e` widens.
    fn zero_extended<'e>(&self, e: &'e Expr) -> Option<&'e Expr> {
        match &e.k {
            EK::Cast(x) if self.size(&e.ty) == 4 && self.u.types.is_integer(&x.ty) && !self.signed(&x.ty) && matches!(self.size(&x.ty), 1 | 2) => Some(x),
            _ => None,
        }
    }

    /// Four virtual registers from `area` := the 32-bit integer `e`.
    fn long_load_area(&mut self, area: u32, e: &Expr) {
        if let Some(c) = const_of(e) {
            if std::env::var_os("ICC_LONGVREG_IMM").is_some() {
                let mut a_zero = false;
                for k in 0..4u32 {
                    let byte = (c >> (8 * k)) & 0xff;
                    if byte == 0 {
                        if !a_zero {
                            self.em.clr_a();
                            a_zero = true;
                        }
                        self.em.mov_dir_a(&Dir::V(area + k));
                    } else {
                        self.em.mov_dir_imm(&Dir::V(area + k), byte);
                    }
                }
                return;
            }
        }
        if let Some(v) = self.long_vreg(e) {
            if v != area {
                for k in 0..4 {
                    self.em.mov_dir_dir(&Dir::V(area + k), &Dir::V(v + k));
                }
            }
            return;
        }
        if self.long_operand_ok(e) {
            self.long_operand(e);
            self.em.mov_r0_addr(&Dir::V(area));
            self.rt("?L_MOV_X");
            return;
        }
        // An unsigned byte or word widened: its bytes, then `CLR A` and A into the rest, as
        // the original does (`?L_ADD` on areas only, to keep the old path as it was).
        if let (Some(x), true) = (self.zero_extended(e), long_add_on()) {
            let m = self.size(&x.ty);
            {
                self.gen(x);
                for k in 0..m {
                    self.em.mov_dir_r(&Dir::V(area + k), rr(k));
                }
                self.em.clr_a();
                for k in m..4 {
                    self.em.mov_dir_a(&Dir::V(area + k));
                }
                return;
            }
        }
        self.gen(e);
        for k in 0..4 {
            self.em.mov_dir_r(&Dir::V(area + k), rr(k));
        }
    }

    fn load_long_const(&mut self, v: i64) {
        for k in 0..4u32 {
            self.em.mov_r_imm(rr(k), (v >> (8 * k)) & 0xff);
        }
    }
}

impl<'a> Gen<'a> {
    /// `asm("...")`: emit the instruction as written. Only the forms used by Z-Stack are
    /// encoded; anything else is an error rather than silently dropped.
    fn inline_asm(&mut self, text: &str) {
        for line in text.split('\n').map(str::trim).filter(|l| !l.is_empty()) {
            let mut parts = line.splitn(2, char::is_whitespace);
            let mnem = parts.next().unwrap_or("").to_ascii_uppercase();
            let arg = parts.next().unwrap_or("").trim().to_string();
            let number = |a: &str| -> Option<i64> {
                let a = a.trim();
                if let Some(h) = a.strip_prefix("0x").or_else(|| a.strip_prefix("0X")) {
                    i64::from_str_radix(h, 16).ok()
                } else {
                    a.parse().ok()
                }
            };
            let bytes: Option<Vec<u8>> = match (mnem.as_str(), arg.as_str()) {
                ("NOP", "") => Some(vec![0x00]),
                ("RET", "") => Some(vec![0x22]),
                ("RETI", "") => Some(vec![0x32]),
                ("LJMP", a) => number(a).map(|v| vec![0x02, (v >> 8) as u8, v as u8]),
                ("LCALL", a) => number(a).map(|v| vec![0x12, (v >> 8) as u8, v as u8]),
                _ => None,
            };
            match bytes {
                Some(b) => self.em.items.push(Item::Ins { mnem, ops: arg, bytes: b, relocs: vec![], comment: Some(String::new()) }),
                None => self.unsupported(&format!("the inline assembly instruction \"{}\"", line)),
            }
        }
    }
}

/// 32-bit areas placed by the lifetimes of the locals (`ICC_NOLONGAREA` disables it).
fn long_area_on() -> bool {
    std::env::var_os("ICC_NOLONGAREA").is_none() && std::env::var_os("ICC_NOLONGVREG").is_none()
}

/// `?L_ADD`/`?L_SUB` on 32-bit areas (`ICC_NOLONGADD` disables it).
fn long_add_on() -> bool {
    std::env::var_os("ICC_NOLONGADD").is_none() && std::env::var_os("ICC_NOLONGVREG").is_none()
}

/// `e` without the casts between 32-bit integer types around it.
fn strip_long_casts<'e>(g: &Gen, mut e: &'e Expr) -> &'e Expr {
    while let EK::Cast(y) = &e.k {
        if g.size(&y.ty) != 4 || g.size(&e.ty) != 4 || !g.u.types.is_integer(&y.ty) || !g.u.types.is_integer(&e.ty) {
            break;
        }
        e = y;
    }
    e
}

fn local_of(e: &Expr) -> Option<usize> {
    if let EK::Local(i) = e.k { Some(i) } else { None }
}

/// Whether `e` reads or writes the local `x`.
fn mentions_local(e: &Expr, x: usize) -> bool {
    any_expr(e, &|y: &Expr| matches!(y.k, EK::Local(i) if i == x))
}
