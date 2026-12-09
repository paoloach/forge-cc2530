//! Lifetimes of the locals of a function, as intervals of statement positions, so that the
//! 32-bit operations on virtual-register areas (`gen.rs`, `long_area_op`) can borrow the
//! virtual registers of locals that are dead where the operation runs (`ICC_NOLONGAREA` off).
//!
//! Every statement of the function body gets a position, in source order (a pre-order walk).
//! A local's interval runs from the first to the last position that mentions it; parameters
//! are mentioned at position 0 (the prologue stores them). Without backward jumps control only
//! moves forward through the positions, so outside its interval a local is either not yet
//! written (any value it had is garbage) or never read again. Loops (and backward `goto`s)
//! are the backward jumps: a local whose interval meets a loop is extended over the whole
//! loop, until nothing changes. The expressions of a compound statement (conditions, `for`
//! steps, the switch selector) belong to its own position, which its loop range includes.
//! The body of an inlined call is walked where the call is, at the position of the statement
//! holding the call, so every local it mentions is live there; the generator does not change
//! its current position inside an inlined body (those statements are clones, not in `pos`).

use std::collections::HashMap;

use crate::ast::*;
use crate::inline::Inlined;

pub struct Lifetimes {
    /// Position of each statement of the body (by address; the body outlives the generation).
    pub pos: HashMap<*const Stmt, u32>,
    /// For each local, the positions where it may hold a value (`None`: never mentioned).
    pub live: Vec<Option<(u32, u32)>>,
    /// Positions of the expressions the caller's predicate selects (the 32-bit operations
    /// that need two areas).
    pub marks: Vec<u32>,
}

struct Walk<'p> {
    n: u32,
    in_plan: u32,
    pos: HashMap<*const Stmt, u32>,
    live: Vec<Option<(u32, u32)>>,
    loops: Vec<(u32, u32)>,
    labels: HashMap<String, u32>,
    gotos: Vec<(String, u32)>,
    plans: &'p HashMap<usize, Inlined>,
    walked: Vec<usize>,
    ok: bool,
    pred: &'p dyn Fn(&Expr) -> bool,
    marks: Vec<u32>,
}

impl Walk<'_> {
    fn mark(&mut self, i: usize, p: u32) {
        match self.live.get_mut(i) {
            Some(Some((lo, hi))) => {
                *lo = (*lo).min(p);
                *hi = (*hi).max(p);
            }
            Some(x) => *x = Some((p, p)),
            None => self.ok = false,
        }
    }

    fn expr(&mut self, e: &Expr, p: u32) {
        if (self.pred)(e) && self.marks.last() != Some(&p) {
            self.marks.push(p);
        }
        match &e.k {
            EK::Local(i) => self.mark(*i, p),
            EK::Unary(_, x) | EK::Deref(x) | EK::Addr(x) | EK::Cast(x) | EK::Member(x, ..) => self.expr(x, p),
            EK::IncDec { e: x, .. } => self.expr(x, p),
            EK::Bin(_, a, b) | EK::Assign(_, a, b) | EK::Comma(a, b) => {
                self.expr(a, p);
                self.expr(b, p);
            }
            EK::Cond(a, b, c) => {
                self.expr(a, p);
                self.expr(b, p);
                self.expr(c, p);
            }
            EK::Call(f, args) => {
                self.expr(f, p);
                for a in args {
                    self.expr(a, p);
                }
                // An inlined callee: its parameters and body belong to this position.
                if let EK::Addr(x) = &f.k {
                    if let EK::Global(g) = x.k {
                        if let Some(plan) = self.plans.get(&g) {
                            if self.walked.contains(&g) {
                                // Generated once per call site: two sites would be unusual.
                                self.ok = false;
                            }
                            self.walked.push(g);
                            for &q in &plan.params {
                                self.mark(q, p);
                            }
                            self.in_plan += 1;
                            self.stmt(&plan.body);
                            self.in_plan -= 1;
                        }
                    }
                }
            }
            EK::Intrinsic(_, args) => {
                for a in args {
                    self.expr(a, p);
                }
            }
            EK::Num(_) | EK::FNum(_) | EK::Str(_) | EK::Global(_) => {}
        }
    }

    fn stmt(&mut self, s: &Stmt) {
        let p = if self.in_plan == 0 {
            self.n += 1;
            self.pos.insert(s as *const Stmt, self.n);
            self.n
        } else {
            self.n
        };
        match s {
            Stmt::Expr(e) | Stmt::Return(Some(e)) => self.expr(e, p),
            Stmt::Block(v) => {
                for x in v {
                    self.stmt(x);
                }
            }
            Stmt::If(c, a, b) => {
                self.expr(c, p);
                self.stmt(a);
                if let Some(b) = b {
                    self.stmt(b);
                }
            }
            Stmt::While(c, b) | Stmt::DoWhile(b, c) => {
                self.expr(c, p);
                self.stmt(b);
                self.loops.push((p, self.n));
            }
            Stmt::For(a, b, c, d) => {
                for e in [a, b, c].into_iter().flatten() {
                    self.expr(e, p);
                }
                self.stmt(d);
                self.loops.push((p, self.n));
            }
            Stmt::Switch(e, b, ..) => {
                self.expr(e, p);
                self.stmt(b);
            }
            Stmt::Init(id, stores, _) => {
                self.mark(*id, p);
                for (_, e) in stores {
                    self.expr(e, p);
                }
            }
            Stmt::Label(l) => {
                if self.labels.insert(l.clone(), p).is_some() {
                    self.ok = false;
                }
            }
            Stmt::Goto(l) => self.gotos.push((l.clone(), p)),
            Stmt::Return(None) | Stmt::CaseLabel(_) | Stmt::Break | Stmt::Continue | Stmt::Line(_) | Stmt::Empty => {}
        }
    }
}

/// The lifetimes of the `nlocals` locals of a function body (with the bodies inlined into it);
/// `None` when they cannot be trusted (a `goto` to an unknown label, a label defined twice).
pub fn lifetimes(body: &Stmt, plans: &HashMap<usize, Inlined>, params: &[usize], nlocals: usize, pred: &dyn Fn(&Expr) -> bool) -> Option<Lifetimes> {
    let mut w = Walk {
        n: 0,
        in_plan: 0,
        pos: HashMap::new(),
        live: vec![None; nlocals],
        loops: Vec::new(),
        labels: HashMap::new(),
        gotos: Vec::new(),
        plans,
        walked: Vec::new(),
        ok: true,
        pred,
        marks: Vec::new(),
    };
    for &p in params {
        w.mark(p, 0);
    }
    w.stmt(body);
    for (l, g) in std::mem::take(&mut w.gotos) {
        match w.labels.get(&l) {
            // A backward jump closes a loop; forward jumps keep the order.
            Some(&at) if at <= g => w.loops.push((at, g)),
            Some(_) => {}
            None => w.ok = false,
        }
    }
    if !w.ok {
        return None;
    }
    loop {
        let mut changed = false;
        for &(ls, le) in &w.loops {
            for iv in w.live.iter_mut().flatten() {
                if iv.0 <= le && iv.1 >= ls && (iv.0 > ls || iv.1 < le) {
                    iv.0 = iv.0.min(ls);
                    iv.1 = iv.1.max(le);
                    changed = true;
                }
            }
        }
        if !changed {
            break;
        }
    }
    Some(Lifetimes { pos: w.pos, live: w.live, marks: w.marks })
}
