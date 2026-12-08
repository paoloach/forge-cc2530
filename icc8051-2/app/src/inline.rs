//! Inlining of static functions called from one place: the callee's locals join the caller's
//! frame, its body is generated where the call was and the callee itself is not emitted.

use std::collections::{HashMap, HashSet};

use crate::ast::*;
use crate::parse::Unit;

/// Most bytes of locals a function may reach with what is inlined into it (frames hold 255).
const MAX_LOCALS: u32 = 96;

#[derive(Clone)]
pub struct Inlined {
    /// The callee's parameters, as locals of the caller.
    pub params: Vec<usize>,
    pub body: Stmt,
}

fn walk(e: &Expr, f: &mut dyn FnMut(&Expr)) {
    f(e);
    match &e.k {
        EK::Unary(_, x) | EK::Deref(x) | EK::Addr(x) | EK::Cast(x) | EK::Member(x, ..) => walk(x, f),
        EK::IncDec { e: x, .. } => walk(x, f),
        EK::Bin(_, a, b) | EK::Assign(_, a, b) | EK::Comma(a, b) => {
            walk(a, f);
            walk(b, f);
        }
        EK::Cond(a, b, c) => {
            walk(a, f);
            walk(b, f);
            walk(c, f);
        }
        EK::Call(g, args) => {
            walk(g, f);
            args.iter().for_each(|a| walk(a, f));
        }
        EK::Intrinsic(_, args) => args.iter().for_each(|a| walk(a, f)),
        EK::Num(_) | EK::FNum(_) | EK::Str(_) | EK::Global(_) | EK::Local(_) => {}
    }
}

/// Every expression of a statement; false when it has a `goto` or a label.
fn exprs(s: &Stmt, f: &mut dyn FnMut(&Expr)) -> bool {
    let mut plain = true;
    match s {
        Stmt::Expr(e) | Stmt::Return(Some(e)) => walk(e, f),
        Stmt::Block(v) => {
            for x in v {
                plain &= exprs(x, f);
            }
        }
        Stmt::If(c, a, b) => {
            walk(c, f);
            plain &= exprs(a, f);
            if let Some(b) = b {
                plain &= exprs(b, f);
            }
        }
        Stmt::While(c, b) | Stmt::DoWhile(b, c) | Stmt::Switch(c, b, ..) => {
            walk(c, f);
            plain &= exprs(b, f);
        }
        Stmt::For(a, b, c, d) => {
            for e in [a, b, c].into_iter().flatten() {
                walk(e, f);
            }
            plain &= exprs(d, f);
        }
        Stmt::Init(_, stores, _) => stores.iter().for_each(|(_, e)| walk(e, f)),
        Stmt::Goto(_) | Stmt::Label(_) => plain = false,
        Stmt::Return(None) | Stmt::CaseLabel(_) | Stmt::Break | Stmt::Continue | Stmt::Line(_) | Stmt::Empty => {}
    }
    plain
}

/// The function a call names directly.
fn direct(e: &Expr) -> Option<usize> {
    let EK::Call(f, _) = &e.k else { return None };
    let EK::Addr(x) = &f.k else { return None };
    let EK::Global(g) = x.k else { return None };
    Some(g)
}

fn own_locals(u: &Unit, f: &Function) -> u32 {
    f.locals.iter().filter(|l| l.global.is_none()).map(|l| u.types.size(&l.ty)).sum()
}

/// A deliberately simple source-level cost, not a prediction of the generated instructions.
#[derive(Default)]
struct BodyCost {
    units: u32,
    reason: Option<&'static str>,
}

impl BodyCost {
    fn add(&mut self, n: u32) {
        self.units = self.units.saturating_add(n);
    }

    fn reject(&mut self, reason: &'static str) {
        if self.reason.is_none() {
            self.reason = Some(reason);
        }
    }

    fn expr(&mut self, e: &Expr) {
        walk(e, &mut |e| {
            self.add(match &e.k {
                EK::Num(_) | EK::FNum(_) => 0,
                EK::Str(_) | EK::Global(_) | EK::Local(_) => 1,
                EK::Unary(..) | EK::Addr(_) | EK::Cast(_) | EK::Member(..) | EK::Comma(..) => 1,
                EK::Deref(_) | EK::Assign(..) | EK::IncDec { .. } => 2,
                EK::Bin(op, ..) => match op {
                    BOp::Mul | BOp::Div | BOp::Mod => 4,
                    BOp::LAnd | BOp::LOr => 3,
                    _ => 2,
                },
                EK::Cond(..) => 3,
                EK::Call(..) => 6,
                EK::Intrinsic(..) => 2,
            });
        });
    }

    fn stmt(&mut self, s: &Stmt) {
        self.add(match s {
            Stmt::If(..) => 4,
            Stmt::While(..) | Stmt::DoWhile(..) | Stmt::For(..) => 8,
            Stmt::Switch(..) => 6,
            Stmt::Return(_) | Stmt::Break | Stmt::Continue => 1,
            _ => 0,
        });
        match s {
            Stmt::Expr(e) | Stmt::Return(Some(e)) => self.expr(e),
            Stmt::Block(v) => {
                for s in v {
                    self.stmt(s);
                }
            }
            Stmt::If(c, a, b) => {
                self.expr(c);
                self.stmt(a);
                if let Some(b) = b {
                    self.stmt(b);
                }
            }
            Stmt::While(c, b) | Stmt::DoWhile(b, c) => {
                self.reject("loop");
                self.expr(c);
                self.stmt(b);
            }
            Stmt::For(a, b, c, d) => {
                self.reject("loop");
                for e in [a, b, c].into_iter().flatten() {
                    self.expr(e);
                }
                self.stmt(d);
            }
            Stmt::Switch(c, b, ..) => {
                self.reject("switch");
                self.expr(c);
                self.stmt(b);
            }
            Stmt::Init(_, stores, zero) => {
                if *zero {
                    self.add(1);
                }
                for (_, e) in stores {
                    self.add(1);
                    self.expr(e);
                }
            }
            Stmt::CaseLabel(_) => self.reject("switch"),
            Stmt::Break | Stmt::Continue => self.reject("break/continue"),
            Stmt::Goto(_) | Stmt::Label(_) => self.reject("goto/label"),
            Stmt::Return(None) | Stmt::Line(_) | Stmt::Empty => {}
        }
    }
}

fn body_cost(body: &Stmt) -> BodyCost {
    let mut cost = BodyCost::default();
    cost.stmt(body);
    cost
}

/// The functions to inline: static, one call and no other use, nothing about them that needs
/// a function of their own.
pub fn candidates(u: &Unit) -> HashSet<usize> {
    const DEFAULT_MAX_COST: u32 = 96;
    const MAX_CALLEE_LOCALS: u32 = 24;

    let inline_all = std::env::var_os("ICC_INLINE_ALL").is_some();
    let max_cost = std::env::var("ICC_INLINE_MAX").ok().and_then(|v| v.trim().parse::<u32>().ok()).unwrap_or(DEFAULT_MAX_COST);
    let debug = std::env::var_os("ICC_INLINE_DBG").is_some();
    let mut refs: HashMap<usize, u32> = HashMap::new();
    let mut calls: HashMap<usize, Vec<usize>> = HashMap::new();
    for f in &u.funcs {
        exprs(&f.body, &mut |e| {
            if let EK::Global(g) = e.k {
                *refs.entry(g).or_insert(0) += 1;
            }
            if let Some(g) = direct(e) {
                calls.entry(g).or_default().push(f.global);
            }
        });
    }
    for gl in &u.globals {
        for item in gl.init.iter().flatten() {
            if let InitItem::Addr { target: AddrTarget::Sym(g) | AddrTarget::Relay(g), .. } = item {
                *refs.entry(*g).or_insert(0) += 2;
            }
        }
    }
    let funcs: HashMap<usize, &Function> = u.funcs.iter().map(|f| (f.global, f)).collect();
    let mut total: HashMap<usize, u32> = u.funcs.iter().map(|f| (f.global, own_locals(u, f))).collect();
    let mut parent: HashMap<usize, usize> = HashMap::new();
    for f in &u.funcs {
        let g = f.global;
        let gl = &u.globals[g];
        if gl.storage != Storage::Static || gl.root || gl.segment.is_some() || !gl.required.is_empty() || gl.at.is_some() || f.interrupt.is_some() {
            continue;
        }
        let Ty::Func(ft) = &gl.ty else { continue };
        let aggregate = |t: &Ty| matches!(t, Ty::Struct(_) | Ty::Array(..));
        if !ft.proto || ft.variadic || matches!(ft.ret, Ty::Struct(_)) || f.params.iter().any(|&p| aggregate(&f.locals[p].ty)) {
            continue;
        }
        if f.opt.level < 3 || f.opt.no_inline {
            continue;
        }
        let (Some(1), Some([caller])) = (refs.get(&g), calls.get(&g).map(|v| &v[..])) else { continue };
        if funcs.get(caller).map_or(true, |cf| cf.opt.level < 3 || cf.opt.no_inline) {
            continue;
        }
        let mut asm = false;
        let plain = exprs(&f.body, &mut |e| asm |= matches!(&e.k, EK::Intrinsic(n, _) if n.starts_with("asm:")));
        if asm || !plain || !funcs.contains_key(caller) {
            continue;
        }
        let locals = own_locals(u, f);
        let cost = body_cost(&f.body);
        let report = |accepted: bool, reason: &str| {
            if debug {
                eprintln!("INLINE {} {} cost={} locals={} reason={}", gl.name, if accepted { "accepted" } else { "rejected" }, cost.units, locals, reason);
            }
        };
        if !inline_all {
            let reason = if let Some(reason) = cost.reason {
                Some(reason)
            } else if locals > MAX_CALLEE_LOCALS {
                Some("callee-locals")
            } else if cost.units > max_cost {
                Some("cost")
            } else {
                None
            };
            if let Some(reason) = reason {
                report(false, reason);
                continue;
            }
        }
        // The function the body finally lands in must not be `g` itself, nor grow too big.
        let mut root = *caller;
        while let Some(&p) = parent.get(&root) {
            root = p;
        }
        if root == g || total[&root] + total[&g] > MAX_LOCALS {
            report(false, if root == g { "recursive" } else { "combined-locals" });
            continue;
        }
        parent.insert(g, *caller);
        let add = total[&g];
        let mut x = Some(*caller);
        while let Some(c) = x {
            *total.get_mut(&c).unwrap() += add;
            x = parent.get(&c).copied();
        }
        report(true, if inline_all { "inline-all" } else { "ok" });
    }
    parent.into_keys().collect()
}

fn shift_expr(e: &mut Expr, off: usize) {
    match &mut e.k {
        EK::Local(i) => *i += off,
        EK::Unary(_, x) | EK::Deref(x) | EK::Addr(x) | EK::Cast(x) | EK::Member(x, ..) => shift_expr(x, off),
        EK::IncDec { e: x, .. } => shift_expr(x, off),
        EK::Bin(_, a, b) | EK::Assign(_, a, b) | EK::Comma(a, b) => {
            shift_expr(a, off);
            shift_expr(b, off);
        }
        EK::Cond(a, b, c) => {
            shift_expr(a, off);
            shift_expr(b, off);
            shift_expr(c, off);
        }
        EK::Call(g, args) => {
            shift_expr(g, off);
            args.iter_mut().for_each(|a| shift_expr(a, off));
        }
        EK::Intrinsic(_, args) => args.iter_mut().for_each(|a| shift_expr(a, off)),
        EK::Num(_) | EK::FNum(_) | EK::Str(_) | EK::Global(_) => {}
    }
}

static KEEP_LINES: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// With `--debug` the source line marks of inlined bodies are kept (best-effort lines).
pub fn set_keep_lines(on: bool) {
    KEEP_LINES.store(on, std::sync::atomic::Ordering::Relaxed);
}

pub fn keep_lines() -> bool {
    KEEP_LINES.load(std::sync::atomic::Ordering::Relaxed)
}

/// Renumber the locals of a copied body and, unless debugging, drop its source line marks.
fn shift_stmt(s: &mut Stmt, off: usize) {
    match s {
        Stmt::Expr(e) | Stmt::Return(Some(e)) => shift_expr(e, off),
        Stmt::Block(v) => v.iter_mut().for_each(|x| shift_stmt(x, off)),
        Stmt::If(c, a, b) => {
            shift_expr(c, off);
            shift_stmt(a, off);
            if let Some(b) = b {
                shift_stmt(b, off);
            }
        }
        Stmt::While(c, b) | Stmt::DoWhile(b, c) | Stmt::Switch(c, b, ..) => {
            shift_expr(c, off);
            shift_stmt(b, off);
        }
        Stmt::For(a, b, c, d) => {
            for e in [a, b, c].into_iter().flatten() {
                shift_expr(e, off);
            }
            shift_stmt(d, off);
        }
        Stmt::Init(id, stores, _) => {
            *id += off;
            stores.iter_mut().for_each(|(_, e)| shift_expr(e, off));
        }
        Stmt::Line(_) => if !keep_lines() { *s = Stmt::Empty },
        Stmt::Return(None) | Stmt::CaseLabel(_) | Stmt::Break | Stmt::Continue | Stmt::Goto(_) | Stmt::Label(_) | Stmt::Empty => {}
    }
}

/// The caller with the locals of everything inlined into it, and the bodies by callee.
pub fn expand(u: &Unit, set: &HashSet<usize>, f: &Function) -> (Function, HashMap<usize, Inlined>) {
    let mut out = f.clone();
    let mut plans: HashMap<usize, Inlined> = HashMap::new();
    let mut work = vec![f.body.clone()];
    while let Some(body) = work.pop() {
        let mut found = Vec::new();
        exprs(&body, &mut |e| {
            if let Some(g) = direct(e) {
                if set.contains(&g) && g != f.global {
                    found.push(g);
                }
            }
        });
        for g in found {
            if plans.contains_key(&g) {
                continue;
            }
            let Some(callee) = u.funcs.iter().find(|c| c.global == g) else { continue };
            let off = out.locals.len();
            out.locals.extend(callee.locals.iter().map(|l| Local { is_param: false, ..l.clone() }));
            let mut body = callee.body.clone();
            shift_stmt(&mut body, off);
            work.push(callee.body.clone());
            plans.insert(g, Inlined { params: callee.params.iter().map(|&p| p + off).collect(), body });
        }
    }
    (out, plans)
}
