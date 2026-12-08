//! Rewrites of a function's syntax tree before code generation, done the way the original's
//! output shows them:
//!
//! - **Constant locals.** A scalar local initialised with a constant (a number or the address
//!   of a static object) and never changed, never address-taken and not volatile is replaced
//!   by that constant everywhere (`halDMADesc_t *ch = &dmaCh0;` → `dmaCh0.field`).
//! - **Constant addresses.** `*(&x + k)` — a constant array index or constant pointer
//!   arithmetic on an object — becomes the byte-offset member `x + k`, so the place is a
//!   constant address (`MOV DPTR,#x + k`) instead of an address computed at run time.
//! - **Merged read-modify-writes.** Consecutive statements that only store into bytes of
//!   non-volatile static objects — `x = c`, `x &= c`, `x |= c`, `x = e`, `x |= e` (`e` reading
//!   no memory) and constants into bit-fields — are combined into one statement per byte:
//!   `x = (x & A) | O`, or a plain `x = O` when every bit is known. `do { } while (0)` macro
//!   bodies (Z-Stack `st()`) are opened so that the statements of successive macros meet.
//!   Writes to different bytes of non-volatile objects may be reordered; a statement that is
//!   not such a store (a call, a label, anything else) ends the run.

use std::collections::{HashMap, HashSet};

use crate::ast::*;
use crate::inline::Inlined;
use crate::lex::Loc;
use crate::parse::Unit;

pub fn optimize(u: &Unit, f: &mut Function, plans: &mut HashMap<usize, Inlined>) {
    if std::env::var("ICC_NOMERGE").is_ok() {
        return;
    }
    const_locals(u, f, plans);
    if std::env::var("ICC_NOCPROP").is_err() {
        prop_locals(u, f, plans);
    }
    let mut bodies: Vec<&mut Stmt> = vec![&mut f.body];
    for p in plans.values_mut() {
        bodies.push(&mut p.body);
    }
    for b in bodies {
        stmt_exprs_mut(b, &mut |e| walk_mut(e, &mut fold_addr));
        if std::env::var("ICC_NOCONSTREAD").is_err() {
            stmt_exprs_mut(b, &mut |e| fold_reads(u, e, false));
        }
        stmt_exprs_mut(b, &mut |e| walk_mut(e, &mut |x| fold_consts(u, x)));
        merge_stmt(u, b);
    }
}

// ------------------------------------------------------------------ tree walking

fn walk_mut(e: &mut Expr, f: &mut dyn FnMut(&mut Expr)) {
    match &mut e.k {
        EK::Unary(_, x) | EK::Deref(x) | EK::Addr(x) | EK::Cast(x) | EK::Member(x, ..) => walk_mut(x, f),
        EK::IncDec { e: x, .. } => walk_mut(x, f),
        EK::Bin(_, a, b) | EK::Assign(_, a, b) | EK::Comma(a, b) => {
            walk_mut(a, f);
            walk_mut(b, f);
        }
        EK::Cond(a, b, c) => {
            walk_mut(a, f);
            walk_mut(b, f);
            walk_mut(c, f);
        }
        EK::Call(g, args) => {
            walk_mut(g, f);
            args.iter_mut().for_each(|a| walk_mut(a, f));
        }
        EK::Intrinsic(_, args) => args.iter_mut().for_each(|a| walk_mut(a, f)),
        EK::Num(_) | EK::FNum(_) | EK::Str(_) | EK::Global(_) | EK::Local(_) => {}
    }
    // children first: a rewritten child can make its parent foldable
    f(e);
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

/// Every top-level expression of a statement (and of the statements inside it).
fn stmt_exprs_mut(s: &mut Stmt, f: &mut dyn FnMut(&mut Expr)) {
    match s {
        Stmt::Expr(e) | Stmt::Return(Some(e)) => f(e),
        Stmt::Block(v) => v.iter_mut().for_each(|x| stmt_exprs_mut(x, f)),
        Stmt::If(c, a, b) => {
            f(c);
            stmt_exprs_mut(a, f);
            if let Some(b) = b {
                stmt_exprs_mut(b, f);
            }
        }
        Stmt::While(c, b) | Stmt::DoWhile(b, c) | Stmt::Switch(c, b, ..) => {
            f(c);
            stmt_exprs_mut(b, f);
        }
        Stmt::For(i, c, st, b) => {
            for x in [i, c, st].into_iter().flatten() {
                f(x);
            }
            stmt_exprs_mut(b, f);
        }
        Stmt::Init(_, stores, _) => stores.iter_mut().for_each(|(_, e)| f(e)),
        _ => {}
    }
}

fn stmt_exprs(s: &Stmt, f: &mut dyn FnMut(&Expr)) {
    match s {
        Stmt::Expr(e) | Stmt::Return(Some(e)) => f(e),
        Stmt::Block(v) => v.iter().for_each(|x| stmt_exprs(x, f)),
        Stmt::If(c, a, b) => {
            f(c);
            stmt_exprs(a, f);
            if let Some(b) = b {
                stmt_exprs(b, f);
            }
        }
        Stmt::While(c, b) | Stmt::DoWhile(b, c) | Stmt::Switch(c, b, ..) => {
            f(c);
            stmt_exprs(b, f);
        }
        Stmt::For(i, c, st, b) => {
            for x in [i, c, st].into_iter().flatten() {
                f(x);
            }
            stmt_exprs(b, f);
        }
        Stmt::Init(_, stores, _) => stores.iter().for_each(|(_, e)| f(e)),
        _ => {}
    }
}

fn for_each_stmt_mut(s: &mut Stmt, f: &mut dyn FnMut(&mut Stmt)) {
    f(s);
    match s {
        Stmt::Block(v) => v.iter_mut().for_each(|x| for_each_stmt_mut(x, f)),
        Stmt::If(_, a, b) => {
            for_each_stmt_mut(a, f);
            if let Some(b) = b {
                for_each_stmt_mut(b, f);
            }
        }
        Stmt::While(_, b) | Stmt::DoWhile(b, _) | Stmt::Switch(_, b, ..) | Stmt::For(_, _, _, b) => for_each_stmt_mut(b, f),
        _ => {}
    }
}

fn for_each_stmt(s: &Stmt, f: &mut dyn FnMut(&Stmt)) {
    f(s);
    match s {
        Stmt::Block(v) => v.iter().for_each(|x| for_each_stmt(x, f)),
        Stmt::If(_, a, b) => {
            for_each_stmt(a, f);
            if let Some(b) = b {
                for_each_stmt(b, f);
            }
        }
        Stmt::While(_, b) | Stmt::DoWhile(b, _) | Stmt::Switch(_, b, ..) | Stmt::For(_, _, _, b) => for_each_stmt(b, f),
        _ => {}
    }
}

/// Size and signedness of an integer type (enums excluded: their size needs the types).
pub fn int_shape(t: &Ty) -> Option<(u32, bool)> {
    match t {
        Ty::Int(k, s) => Some((
            match k {
                IntK::Char => 1,
                IntK::Short | IntK::Int => 2,
                IntK::Long | IntK::LongLong => 4,
            },
            *s,
        )),
        _ => None,
    }
}

/// `v` as held by an integer of `n` bytes, signed or not.
pub fn cut(v: i64, n: u32, signed: bool) -> i64 {
    if n >= 8 {
        return v;
    }
    let m = v & ((1i64 << (8 * n)) - 1);
    if signed && (m >> (8 * n - 1)) & 1 != 0 {
        m - (1i64 << (8 * n))
    } else {
        m
    }
}

/// Value of an integer constant, through integer casts (cut to each cast's type).
fn cnum(e: &Expr) -> Option<i64> {
    match &e.k {
        EK::Num(v) => Some(*v),
        EK::Cast(x) => {
            let (n, s) = int_shape(&e.ty)?;
            Some(cut(cnum(x)?, n, s))
        }
        _ => None,
    }
}

/// Fold operations on constants (after other rewrites put numbers where variables were).
fn fold_consts(u: &Unit, e: &mut Expr) {
    let shape = |t: &Ty| -> Option<(u32, bool)> {
        match t {
            Ty::Int(..) => int_shape(t),
            Ty::Enum(_) => Some((u.types.size(t), u.types.is_signed(t))),
            _ => None,
        }
    };
    let v = match &e.k {
        EK::Cast(x) => match (&e.ty, cnum_any(x)) {
            (Ty::Bool, Some(c)) => Some((c != 0) as i64),
            (t, Some(c)) => shape(t).map(|(n, s)| cut(c, n, s)),
            _ => None,
        },
        EK::Unary(op, x) => cnum_any(x).and_then(|c| {
            let (n, s) = shape(&e.ty)?;
            Some(cut(
                match op {
                    UOp::Neg => c.wrapping_neg(),
                    UOp::BitNot => !c,
                    UOp::Not => (c == 0) as i64,
                },
                n,
                s,
            ))
        }),
        EK::Bin(op, a, b) => match (cnum_any(a), cnum_any(b), shape(&e.ty), shape(&a.ty)) {
            (Some(x), Some(y), Some((n, s)), Some((_, sa))) => {
                // each operand as its own type holds it
                let x = match shape(&a.ty) {
                    Some((an, as_)) => cut(x, an, as_),
                    None => x,
                };
                let y = match shape(&b.ty) {
                    Some((bn, bs)) => cut(y, bn, bs),
                    None => y,
                };
                if matches!(op, BOp::Lt | BOp::Gt | BOp::Le | BOp::Ge | BOp::Div | BOp::Mod | BOp::Shr) && shape(&a.ty) != shape(&b.ty) && !matches!(op, BOp::Shr) {
                    return;
                }
                let r = match op {
                    BOp::Add => Some(x.wrapping_add(y)),
                    BOp::Sub => Some(x.wrapping_sub(y)),
                    BOp::Mul => Some(x.wrapping_mul(y)),
                    BOp::Div if y != 0 => Some(x / y),
                    BOp::Mod if y != 0 => Some(x % y),
                    BOp::And => Some(x & y),
                    BOp::Or => Some(x | y),
                    BOp::Xor => Some(x ^ y),
                    BOp::Shl if (0..32).contains(&y) => Some(x.wrapping_shl(y as u32)),
                    BOp::Shr if (0..32).contains(&y) => Some(x >> y),
                    BOp::Eq => Some((x == y) as i64),
                    BOp::Ne => Some((x != y) as i64),
                    BOp::Lt => Some((x < y) as i64),
                    BOp::Gt => Some((x > y) as i64),
                    BOp::Le => Some((x <= y) as i64),
                    BOp::Ge => Some((x >= y) as i64),
                    BOp::LAnd => Some((x != 0 && y != 0) as i64),
                    BOp::LOr => Some((x != 0 || y != 0) as i64),
                    _ => None,
                };
                // operands are normalized to their own type: the signed/unsigned reading of
                // comparisons, divisions and right shifts is right as long as both agree
                let _ = sa;
                r.map(|r| cut(r, n, s))
            }
            _ => None,
        },
        _ => None,
    };
    if let Some(v) = v {
        e.k = EK::Num(v);
    }
}

/// A number, or a cast of one (already normalized by `fold_consts` bottom-up).
fn cnum_any(e: &Expr) -> Option<i64> {
    match &e.k {
        EK::Num(v) => Some(*v),
        _ => None,
    }
}

// ------------------------------------------------------------------ constant addresses

/// `p` as (object, byte offset) when it is the address of an lvalue plus a constant.
/// Pointer casts are not looked through: the type does not record a `volatile` they may add
/// (`*(volatile u8 *)&x`), and such an access must stay as written.
fn addr_parts(p: &Expr) -> Option<(Expr, i64)> {
    match &p.k {
        EK::Addr(x) if lvalue_path(x) => Some(((**x).clone(), 0)),
        // A local is never hardware: a pointer cast on its address (`(u8 *)&ticks`) can go.
        EK::Cast(x) if matches!(p.ty, Ty::Ptr(..)) && matches!(x.ty, Ty::Ptr(..)) => {
            let (o, off) = addr_parts(x)?;
            if matches!(root_of(&o).k, EK::Local(_)) {
                Some((o, off))
            } else {
                None
            }
        }
        EK::Bin(BOp::Add, a, b) if matches!(p.ty, Ty::Ptr(..)) => {
            let (x, o) = addr_parts(a)?;
            Some((x, o + cnum(b)?))
        }
        EK::Bin(BOp::Sub, a, b) if matches!(p.ty, Ty::Ptr(..)) => {
            let (x, o) = addr_parts(a)?;
            Some((x, o - cnum(b)?))
        }
        _ => None,
    }
}

fn root_of(e: &Expr) -> &Expr {
    match &e.k {
        EK::Member(x, ..) => root_of(x),
        _ => e,
    }
}

/// An object designator: a variable, a member of one, or anything reached through a pointer.
fn lvalue_path(e: &Expr) -> bool {
    match &e.k {
        EK::Global(_) | EK::Local(_) | EK::Deref(_) => !matches!(e.ty, Ty::Func(_)),
        EK::Member(x, _, None) => lvalue_path(x),
        _ => false,
    }
}

fn member(x: Expr, off: u32, ty: Ty) -> Expr {
    let loc = x.loc;
    if off == 0 && x.ty == ty {
        return x;
    }
    match x.k {
        EK::Member(inner, o, None) => Expr { k: EK::Member(inner, o + off, None), ty, loc },
        k => Expr { k: EK::Member(Box::new(Expr { k, ty: x.ty, loc }), off, None), ty, loc },
    }
}

fn fold_addr(e: &mut Expr) {
    if matches!(e.ty, Ty::Array(..) | Ty::Func(_) | Ty::Void) {
        return;
    }
    if let EK::Deref(p) = &e.k {
        if let Some((x, off)) = addr_parts(p) {
            if (0..0x10000).contains(&off) {
                *e = member(x, off as u32, e.ty.clone());
            }
            return;
        }
        // `p[k]`, `*(p + k)` through any pointer: the place `*p` at offset k (reached with
        // INC DPTR or one addition, instead of computing p + k first).
        if std::env::var("ICC_NOPTROFF").is_ok() {
            return;
        }
        if let EK::Bin(BOp::Add, q, k) = &p.k {
            if let (Some(k), Ty::Ptr(..)) = (cnum(k), &q.ty) {
                if (0..0x100).contains(&k) {
                    let base = Expr { k: EK::Deref(q.clone()), ty: e.ty.clone(), loc: e.loc };
                    *e = if k == 0 { base } else { Expr { k: EK::Member(Box::new(base), k as u32, None), ty: e.ty.clone(), loc: e.loc } };
                }
            }
        }
    }
}

// ------------------------------------------------------------------ constant objects

/// The initial bytes of a global (None for bytes that hold an address).
fn init_bytes(u: &Unit, g: usize) -> Option<Vec<Option<u8>>> {
    let gl = &u.globals[g];
    let init = gl.init.as_ref()?;
    let size = u.types.size(&gl.ty) as usize;
    let mut out: Vec<Option<u8>> = Vec::with_capacity(size);
    for it in init {
        match it {
            InitItem::Bytes(b) => out.extend(b.iter().map(|&x| Some(x))),
            InitItem::Addr { size, .. } => out.extend(std::iter::repeat(None).take(*size as usize)),
        }
    }
    if out.len() < size {
        out.resize(size, Some(0));
    }
    Some(out)
}

/// The value of a read of a `const` object whose initializer is known here (the original
/// uses it instead of reading memory): an integer member/element at a constant offset of a
/// const, non-volatile, initialised variable whose own type is not a pointer (`const char *p`
/// is not a constant object).
fn const_read(u: &Unit, e: &Expr) -> Option<i64> {
    if !matches!(e.ty, Ty::Int(..) | Ty::Enum(_)) {
        return None;
    }
    fn chain(e: &Expr) -> Option<(usize, u32)> {
        match &e.k {
            EK::Global(g) => Some((*g, 0)),
            EK::Member(x, off, None) => chain(x).map(|(g, o)| (g, o + off)),
            _ => None,
        }
    }
    let (g, off) = chain(e)?;
    let gl = &u.globals[g];
    let mut base = &gl.ty;
    while let Ty::Array(el, _) = base {
        base = el;
    }
    if !gl.is_const || gl.is_volatile || gl.is_func || gl.no_init || gl.at.is_some() || u.types.has_volatile(&gl.ty) || matches!(base, Ty::Ptr(..) | Ty::Func(_)) {
        return None;
    }
    let bytes = init_bytes(u, g)?;
    let n = u.types.size(&e.ty) as usize;
    let off = off as usize;
    if n == 0 || n > 4 || off + n > bytes.len() {
        return None;
    }
    let mut v: i64 = 0;
    for k in (0..n).rev() {
        v = (v << 8) | bytes[off + k]? as i64;
    }
    if u.types.is_signed(&e.ty) && (v >> (8 * n - 1)) & 1 != 0 {
        v -= 1i64 << (8 * n);
    }
    Some(v)
}

/// Replace reads of constant objects by their values (not where the object is an lvalue:
/// its address, the left of an assignment, `++`).
fn fold_reads(u: &Unit, e: &mut Expr, lvalue: bool) {
    if !lvalue {
        if let Some(v) = const_read(u, e) {
            *e = num(v, e.ty.clone(), e.loc);
            return;
        }
    }
    match &mut e.k {
        EK::Addr(x) => fold_reads(u, x, true),
        EK::Assign(_, l, r) => {
            fold_reads(u, l, true);
            fold_reads(u, r, false);
        }
        EK::IncDec { e: x, .. } => fold_reads(u, x, true),
        EK::Member(x, ..) => fold_reads(u, x, true),
        EK::Deref(p) => fold_reads(u, p, false),
        EK::Unary(_, x) | EK::Cast(x) => fold_reads(u, x, false),
        EK::Bin(_, a, b) | EK::Comma(a, b) => {
            fold_reads(u, a, false);
            fold_reads(u, b, false);
        }
        EK::Cond(a, b, c) => {
            fold_reads(u, a, false);
            fold_reads(u, b, false);
            fold_reads(u, c, false);
        }
        EK::Call(f, args) => {
            fold_reads(u, f, false);
            args.iter_mut().for_each(|a| fold_reads(u, a, false));
        }
        EK::Intrinsic(_, args) => args.iter_mut().for_each(|a| fold_reads(u, a, false)),
        EK::Num(_) | EK::FNum(_) | EK::Str(_) | EK::Global(_) | EK::Local(_) => {}
    }
}

// ------------------------------------------------------------------ constant locals

/// The local an lvalue is part of (`x`, `x.m`), if any.
fn root_local(e: &Expr) -> Option<usize> {
    match &e.k {
        EK::Local(id) => Some(*id),
        EK::Member(x, ..) => root_local(x),
        _ => None,
    }
}

/// A constant fit to stand for a local: a number, or the address of a static object (plus a
/// constant).
fn is_const_value(e: &Expr) -> bool {
    if cnum(e).is_some() {
        return true;
    }
    match addr_parts(e) {
        Some((x, _)) => static_object(&x),
        None => false,
    }
}

fn static_object(e: &Expr) -> bool {
    match &e.k {
        EK::Global(_) => !matches!(e.ty, Ty::Func(_)),
        EK::Member(x, _, None) => static_object(x),
        _ => false,
    }
}

fn const_locals(u: &Unit, f: &mut Function, plans: &mut HashMap<usize, Inlined>) {
    let n = f.locals.len();
    let mut inits = vec![0u32; n];
    let mut value: Vec<Option<Expr>> = vec![None; n];
    let mut bad = vec![false; n];
    for (i, l) in f.locals.iter().enumerate() {
        bad[i] = l.is_param || l.is_volatile || !matches!(l.ty, Ty::Int(..) | Ty::Ptr(..) | Ty::Enum(_));
    }
    for p in plans.values() {
        for &i in &p.params {
            bad[i] = true;
        }
    }
    let mut scan = |s: &Stmt| {
        for_each_stmt(s, &mut |st| {
            if let Stmt::Init(id, stores, zero) = st {
                inits[*id] += 1;
                match (stores.as_slice(), zero) {
                    ([(0, e)], false) if is_const_value(e) => value[*id] = Some(e.clone()),
                    _ => bad[*id] = true,
                }
            }
        });
        stmt_exprs(s, &mut |e| {
            walk(e, &mut |x| match &x.k {
                EK::Assign(_, l, _) | EK::IncDec { e: l, .. } => {
                    if let Some(id) = root_local(l) {
                        bad[id] = true;
                    }
                }
                EK::Addr(l) => {
                    if let Some(id) = root_local(l) {
                        bad[id] = true;
                    }
                }
                _ => {}
            })
        });
    };
    scan(&f.body);
    for p in plans.values() {
        scan(&p.body);
    }
    let subst: Vec<Option<Expr>> = (0..n)
        .map(|i| if !bad[i] && inits[i] == 1 { value[i].clone() } else { None })
        .collect();
    if subst.iter().all(|s| s.is_none()) {
        return;
    }
    let tys: Vec<Ty> = f.locals.iter().map(|l| l.ty.clone()).collect();
    let rewrite = |s: &mut Stmt| {
        for_each_stmt_mut(s, &mut |st| {
            if let Stmt::Init(id, ..) = st {
                if subst[*id].is_some() {
                    *st = Stmt::Empty;
                }
            }
        });
        stmt_exprs_mut(s, &mut |e| {
            walk_mut(e, &mut |x| {
                if let EK::Local(id) = x.k {
                    if let Some(v) = &subst[id] {
                        let loc = x.loc;
                        // A number is what the local would have held: cut to its size.
                        if let (Some(c), Ty::Int(..) | Ty::Enum(_)) = (cnum(v), &tys[id]) {
                            let n = u.types.size(&tys[id]).min(8);
                            let mut c = if n >= 8 { c } else { c & ((1i64 << (8 * n)) - 1) };
                            if u.types.is_signed(&tys[id]) && n < 8 && (c >> (8 * n - 1)) & 1 != 0 {
                                c -= 1i64 << (8 * n);
                            }
                            *x = num(c, tys[id].clone(), loc);
                            return;
                        }
                        *x = if v.ty == tys[id] {
                            Expr { loc, ..v.clone() }
                        } else {
                            Expr { k: EK::Cast(Box::new(v.clone())), ty: tys[id].clone(), loc }
                        };
                    }
                }
            })
        });
    };
    rewrite(&mut f.body);
    for p in plans.values_mut() {
        rewrite(&mut p.body);
    }
}

// ------------------------------------------------------------------ propagated local values

/// Locals assigned or stepped (directly) somewhere in `e`.
fn modified_in(e: &Expr, out: &mut Vec<usize>) {
    walk(e, &mut |x| match &x.k {
        EK::Assign(_, l, _) | EK::IncDec { e: l, .. } => {
            if let EK::Local(id) = l.k {
                out.push(id);
            }
        }
        _ => {}
    });
}

fn modified_in_stmt(s: &Stmt, out: &mut Vec<usize>) {
    for_each_stmt(s, &mut |st| {
        if let Stmt::Init(id, ..) = st {
            out.push(*id);
        }
    });
    stmt_exprs(s, &mut |e| modified_in(e, out));
}

struct Prop<'a> {
    u: &'a Unit,
    tys: Vec<Ty>,
    /// Locals whose values may be followed: integers, not volatile, address never taken.
    ok: Vec<bool>,
}

type Known = HashMap<usize, i64>;

impl Prop<'_> {
    /// A value as the local holds it (cut to its size, sign-extended).
    fn norm(&self, id: usize, v: i64) -> i64 {
        let n = self.u.types.size(&self.tys[id]).min(8);
        let mut c = if n >= 8 { v } else { v & ((1i64 << (8 * n)) - 1) };
        if self.u.types.is_signed(&self.tys[id]) && n < 8 && (c >> (8 * n - 1)) & 1 != 0 {
            c -= 1i64 << (8 * n);
        }
        c
    }

    fn local_num(&self, id: usize, v: i64, loc: Loc) -> Expr {
        num(self.norm(id, v), self.tys[id].clone(), loc)
    }

    /// Replace reads of known locals (not in `skip`) in rvalue positions.
    fn subst(&self, e: &mut Expr, known: &Known, skip: &[usize], lvalue: bool) {
        if !lvalue {
            if let EK::Local(id) = e.k {
                if let (Some(&v), false) = (known.get(&id), skip.contains(&id)) {
                    *e = self.local_num(id, v, e.loc);
                }
                return;
            }
        }
        match &mut e.k {
            EK::Addr(x) | EK::IncDec { e: x, .. } => self.subst(x, known, skip, true),
            EK::Assign(_, l, r) => {
                self.subst(l, known, skip, true);
                self.subst(r, known, skip, false);
            }
            EK::Member(x, ..) => self.subst(x, known, skip, lvalue),
            EK::Deref(p) => self.subst(p, known, skip, false),
            EK::Unary(_, x) | EK::Cast(x) => self.subst(x, known, skip, false),
            EK::Bin(_, a, b) | EK::Comma(a, b) => {
                self.subst(a, known, skip, false);
                self.subst(b, known, skip, false);
            }
            EK::Cond(a, b, c) => {
                self.subst(a, known, skip, false);
                self.subst(b, known, skip, false);
                self.subst(c, known, skip, false);
            }
            EK::Call(f, args) => {
                self.subst(f, known, skip, false);
                args.iter_mut().for_each(|a| self.subst(a, known, skip, false));
            }
            EK::Intrinsic(_, args) => args.iter_mut().for_each(|a| self.subst(a, known, skip, false)),
            _ => {}
        }
    }

    fn count_local(e: &Expr, id: usize) -> usize {
        let mut n = 0;
        walk(e, &mut |x| {
            if matches!(x.k, EK::Local(i) if i == id) {
                n += 1;
            }
        });
        n
    }

    /// An expression statement; returns statements to add after it.
    fn expr_stmt(&self, e: &mut Expr, known: &mut Known) -> Vec<Stmt> {
        let mut mods = Vec::new();
        modified_in(e, &mut mods);
        self.subst(e, known, &mods, false);
        let mut after = Vec::new();
        let mut set: Vec<usize> = Vec::new();
        let loc = e.loc;
        match &mut e.k {
            EK::Assign(None, l, r) if matches!(l.k, EK::Local(x) if self.ok[x]) => {
                let EK::Local(x) = l.k else { unreachable!() };
                if mods.iter().filter(|&&m| m == x).count() == 1 && Self::count_local(r, x) == 0 {
                    if let Some(c) = cnum(r) {
                        known.insert(x, self.norm(x, c));
                        set.push(x);
                    }
                }
            }
            EK::Assign(Some(op), l, r) if matches!(l.k, EK::Local(x) if self.ok[x] && known.contains_key(&x)) => {
                let EK::Local(x) = l.k else { unreachable!() };
                if let (Some(c), 1, 0) = (cnum(r), mods.iter().filter(|&&m| m == x).count(), Self::count_local(r, x)) {
                    let old = known[&x];
                    let new = match op {
                        BOp::Add => Some(old.wrapping_add(c)),
                        BOp::Sub => Some(old.wrapping_sub(c)),
                        BOp::And => Some(old & c),
                        BOp::Or => Some(old | c),
                        BOp::Xor => Some(old ^ c),
                        _ => None,
                    };
                    if let Some(v) = new {
                        let v = self.norm(x, v);
                        let lv = (**l).clone();
                        *e = Expr { k: EK::Assign(None, Box::new(lv), Box::new(self.local_num(x, v, loc))), ty: self.tys[x].clone(), loc };
                        known.insert(x, v);
                        set.push(x);
                    }
                }
            }
            EK::IncDec { e: l, inc, step, .. } if matches!(l.k, EK::Local(x) if self.ok[x] && known.contains_key(&x)) => {
                let EK::Local(x) = l.k else { unreachable!() };
                if mods.iter().filter(|&&m| m == x).count() == 1 {
                    let old = known[&x];
                    let v = self.norm(x, if *inc { old.wrapping_add(*step) } else { old.wrapping_sub(*step) });
                    let lv = (**l).clone();
                    *e = Expr { k: EK::Assign(None, Box::new(lv), Box::new(self.local_num(x, v, loc))), ty: self.tys[x].clone(), loc };
                    known.insert(x, v);
                    set.push(x);
                }
            }
            _ => {
                // `f(x++)`: the value used is known, the store of the new one follows.
                for &x in mods.iter() {
                    if !self.ok[x] || !known.contains_key(&x) || mods.iter().filter(|&&m| m == x).count() != 1 || Self::count_local(e, x) != 1 {
                        continue;
                    }
                    let old = known[&x];
                    let mut done = None;
                    walk_mut(e, &mut |y| {
                        if done.is_some() {
                            return;
                        }
                        if let EK::IncDec { pre, inc, e: l, step } = &y.k {
                            if matches!(l.k, EK::Local(i) if i == x) {
                                let new = if *inc { old.wrapping_add(*step) } else { old.wrapping_sub(*step) };
                                let val = if *pre { new } else { old };
                                done = Some(new);
                                let ty = y.ty.clone();
                                *y = num(val, ty, y.loc);
                            }
                        }
                    });
                    if let Some(new) = done {
                        let v = self.norm(x, new);
                        let lv = Expr { k: EK::Local(x), ty: self.tys[x].clone(), loc };
                        after.push(Stmt::Expr(Expr { k: EK::Assign(None, Box::new(lv), Box::new(self.local_num(x, v, loc))), ty: self.tys[x].clone(), loc }));
                        known.insert(x, v);
                        set.push(x);
                    }
                }
            }
        }
        for m in mods {
            if !set.contains(&m) {
                known.remove(&m);
            }
        }
        after
    }

    fn stmts(&self, v: &mut Vec<Stmt>, known: &mut Known) {
        let mut i = 0;
        while i < v.len() {
            let after = self.stmt(&mut v[i], known);
            let k = after.len();
            for (j, s) in after.into_iter().enumerate() {
                v.insert(i + 1 + j, s);
            }
            i += 1 + k;
        }
    }

    fn stmt(&self, s: &mut Stmt, known: &mut Known) -> Vec<Stmt> {
        match s {
            Stmt::Expr(e) => return self.expr_stmt(e, known),
            Stmt::Block(v) => self.stmts(v, known),
            Stmt::Label(_) | Stmt::CaseLabel(_) => known.clear(),
            Stmt::Init(id, stores, zero) => {
                let mut mods = Vec::new();
                for (_, e) in stores.iter_mut() {
                    modified_in(e, &mut mods);
                    self.subst(e, known, &mods, false);
                }
                for m in mods {
                    known.remove(&m);
                }
                let id = *id;
                match (stores.as_slice(), *zero) {
                    ([(0, e)], false) if self.ok[id] && cnum(e).is_some() => {
                        known.insert(id, self.norm(id, cnum(e).unwrap()));
                    }
                    _ => {
                        known.remove(&id);
                    }
                }
            }
            Stmt::Return(Some(e)) => {
                let mut mods = Vec::new();
                modified_in(e, &mut mods);
                self.subst(e, known, &mods, false);
            }
            Stmt::If(c, a, b) => {
                let mut mods = Vec::new();
                modified_in(c, &mut mods);
                self.subst(c, known, &mods, false);
                for m in mods {
                    known.remove(&m);
                }
                let mut ka = known.clone();
                let after_a = self.stmt(a, &mut ka);
                Self::append(a, after_a);
                let mut kb = known.clone();
                if let Some(b) = b {
                    let after_b = self.stmt(b, &mut kb);
                    Self::append(b, after_b);
                }
                known.retain(|_, _| false);
                for (k, v) in ka {
                    if kb.get(&k) == Some(&v) {
                        known.insert(k, v);
                    }
                }
            }
            Stmt::While(..) | Stmt::DoWhile(..) | Stmt::For(..) | Stmt::Switch(..) => {
                if let Stmt::For(Some(init), ..) = s {
                    let after = self.expr_stmt(init, known);
                    if !after.is_empty() {
                        // keep it simple: the init stays as it is, its effects unknown
                        let mut mods = Vec::new();
                        modified_in(init, &mut mods);
                        for m in mods {
                            known.remove(&m);
                        }
                        for a in after {
                            if let Stmt::Expr(x) = a {
                                let EK::Assign(_, l, _) = &x.k else { continue };
                                if let EK::Local(id) = l.k {
                                    known.remove(&id);
                                }
                                let i2 = std::mem::replace(init, x.clone());
                                *init = Expr { k: EK::Comma(Box::new(i2), Box::new(x)), ty: init.ty.clone(), loc: init.loc };
                            }
                        }
                    }
                }
                // Whatever the loop (or switch) changes is unknown in all of it.
                let mut mods = Vec::new();
                match s {
                    Stmt::While(c, b) | Stmt::DoWhile(b, c) | Stmt::Switch(c, b, ..) => {
                        modified_in(c, &mut mods);
                        modified_in_stmt(b, &mut mods);
                    }
                    Stmt::For(_, c, st, b) => {
                        for x in [c, st].into_iter().flatten() {
                            modified_in(x, &mut mods);
                        }
                        modified_in_stmt(b, &mut mods);
                    }
                    _ => {}
                }
                for m in &mods {
                    known.remove(m);
                }
                match s {
                    Stmt::While(c, b) | Stmt::DoWhile(b, c) | Stmt::Switch(c, b, ..) => {
                        self.subst(c, known, &mods, false);
                        let mut kb = known.clone();
                        let after = self.stmt(b, &mut kb);
                        Self::append(b, after);
                    }
                    Stmt::For(_, c, st, b) => {
                        for x in [c, st].into_iter().flatten() {
                            self.subst(x, known, &mods, false);
                        }
                        let mut kb = known.clone();
                        let after = self.stmt(b, &mut kb);
                        Self::append(b, after);
                    }
                    _ => {}
                }
            }
            _ => {}
        }
        Vec::new()
    }

    /// Statements produced after a lone statement (a branch body): make it a block.
    fn append(s: &mut Box<Stmt>, after: Vec<Stmt>) {
        if after.is_empty() {
            return;
        }
        let first = std::mem::replace(&mut **s, Stmt::Empty);
        let mut v = vec![first];
        v.extend(after);
        **s = Stmt::Block(v);
    }
}

/// Values of integer locals followed through straight code, as the original does
/// (`taskID = 0; f(taskID++); g(taskID++);` passes 0 and 1): a read of a local whose value
/// is known there becomes the constant, `x++` / `x op= c` / `f(x++)` store constants. Values
/// are forgotten at labels, for everything a loop or switch changes, and after an `if` unless
/// both branches agree. Stores into a local that nothing reads any more are then dropped.
fn prop_locals(u: &Unit, f: &mut Function, plans: &mut HashMap<usize, Inlined>) {
    let n = f.locals.len();
    let mut ok: Vec<bool> = f.locals.iter().map(|l| !l.is_volatile && matches!(l.ty, Ty::Int(..) | Ty::Enum(_))).collect();
    let mut mark = |s: &Stmt| {
        stmt_exprs(s, &mut |e| {
            walk(e, &mut |x| {
                if let EK::Addr(l) = &x.k {
                    if let Some(id) = root_local(l) {
                        ok[id] = false;
                    }
                }
                if let EK::Member(l, ..) = &x.k {
                    if let Some(id) = root_local(l) {
                        ok[id] = false;
                    }
                }
            })
        });
    };
    mark(&f.body);
    for p in plans.values() {
        mark(&p.body);
    }
    // parameters of an inlined call are set by the call itself
    for p in plans.values() {
        for &i in &p.params {
            ok[i] = false;
        }
    }
    let _ = n;
    let pr = Prop { u, tys: f.locals.iter().map(|l| l.ty.clone()).collect(), ok };
    let mut known = Known::new();
    let after = pr.stmt(&mut f.body, &mut known);
    if let Stmt::Block(v) = &mut f.body {
        v.extend(after);
    }
    for p in plans.values_mut() {
        let mut known = Known::new();
        let after = pr.stmt(&mut p.body, &mut known);
        if let Stmt::Block(v) = &mut p.body {
            v.extend(after);
        }
    }
    drop_dead_stores(&pr.ok, f, plans);
}

/// Stores into candidate locals that are never read: gone (their value computed only when it
/// has side effects).
fn drop_dead_stores(ok: &[bool], f: &mut Function, plans: &mut HashMap<usize, Inlined>) {
    let n = f.locals.len();
    let mut read = vec![false; n];
    // Reads: every occurrence but the target of a statement-level store.
    fn reads(e: &Expr, top: bool, read: &mut Vec<bool>) {
        match &e.k {
            EK::Local(id) => read[*id] = true,
            EK::Assign(op, l, r) => {
                // The target of a store is not read; a compound store reads it when its value
                // is used.
                if !matches!(l.k, EK::Local(_)) || (op.is_some() && !top) {
                    reads(l, false, read);
                }
                reads(r, false, read);
            }
            EK::IncDec { e: l, .. } => {
                if !(top && matches!(l.k, EK::Local(_))) {
                    reads(l, false, read);
                }
            }
            EK::Comma(a, b) => {
                reads(a, top, read);
                reads(b, top, read);
            }
            _ => {
                match &e.k {
                    EK::Unary(_, x) | EK::Deref(x) | EK::Addr(x) | EK::Cast(x) | EK::Member(x, ..) => reads(x, false, read),
                    EK::Bin(_, a, b) => {
                        reads(a, false, read);
                        reads(b, false, read);
                    }
                    EK::Cond(a, b, c) => {
                        reads(a, false, read);
                        reads(b, false, read);
                        reads(c, false, read);
                    }
                    EK::Call(g, args) => {
                        reads(g, false, read);
                        args.iter().for_each(|a| reads(a, false, read));
                    }
                    EK::Intrinsic(_, args) => args.iter().for_each(|a| reads(a, false, read)),
                    _ => {}
                }
            }
        }
    }
    let mut scan = |s: &Stmt| {
        for_each_stmt(s, &mut |st| match st {
            Stmt::Expr(e) => reads(e, true, &mut read),
            Stmt::For(i, c, step, _) => {
                if let Some(i) = i {
                    reads(i, true, &mut read);
                }
                if let Some(c) = c {
                    reads(c, false, &mut read);
                }
                if let Some(st) = step {
                    reads(st, true, &mut read);
                }
            }
            Stmt::If(c, ..) | Stmt::While(c, _) | Stmt::DoWhile(_, c) | Stmt::Switch(c, ..) | Stmt::Return(Some(c)) => reads(c, false, &mut read),
            Stmt::Init(_, stores, _) => stores.iter().for_each(|(_, e)| reads(e, false, &mut read)),
            _ => {}
        });
    };
    scan(&f.body);
    for p in plans.values() {
        scan(&p.body);
    }
    for p in plans.values() {
        for &i in &p.params {
            read[i] = true;
        }
    }
    let dead: Vec<bool> = (0..n).map(|i| ok[i] && !read[i] && !f.locals[i].is_param).collect();
    if !dead.iter().any(|&d| d) {
        return;
    }
    let drop_expr = |e: &Expr| -> Option<Option<Expr>> {
        // Some(None): drop; Some(Some(x)): keep only x; None: not a dead store
        match &e.k {
            EK::Assign(_, l, r) => match l.k {
                EK::Local(id) if dead[id] => Some(if pure_expr(r) { None } else { Some((**r).clone()) }),
                _ => None,
            },
            EK::IncDec { e: l, .. } => match l.k {
                EK::Local(id) if dead[id] => Some(None),
                _ => None,
            },
            _ => None,
        }
    };
    let mut fix = |s: &mut Stmt| {
        for_each_stmt_mut(s, &mut |st| match st {
            Stmt::Expr(e) => {
                if let Some(r) = drop_expr(e) {
                    *st = match r {
                        None => Stmt::Empty,
                        Some(x) => Stmt::Expr(x),
                    };
                }
            }
            Stmt::Init(id, stores, _) if dead[*id] && stores.iter().all(|(_, e)| pure_expr(e)) => *st = Stmt::Empty,
            _ => {}
        });
    };
    fix(&mut f.body);
    for p in plans.values_mut() {
        fix(&mut p.body);
    }
}

/// No side effects and no memory read (constants and locals only).
fn pure_expr(e: &Expr) -> bool {
    let mut ok = true;
    walk(e, &mut |x| match &x.k {
        EK::Num(_) | EK::Cast(_) | EK::Unary(..) | EK::Bin(..) | EK::Cond(..) | EK::Local(_) => {}
        _ => ok = false,
    });
    ok
}

// ------------------------------------------------------------------ merged read-modify-writes

/// A byte of a static object: (global, byte offset).
type Key = (usize, u32);

/// What one statement does to one byte.
#[derive(Clone)]
enum ByteOp {
    /// new = (old & and) | or
    Bits { and: u8, or: u8 },
    /// new = e (`e` an int expression, cut to the byte)
    Store(Expr),
    /// new = old | e
    OrExpr(Expr),
}

/// The combined effect on a byte: new = (old & and) | or | v.
#[derive(Clone)]
struct State {
    and: u8,
    or: u8,
    v: Option<Expr>,
    first: usize,
    last: usize,
    count: u32,
    loc: Loc,
}

fn int_ty() -> Ty {
    Ty::Int(IntK::Int, true)
}
fn uchar_ty() -> Ty {
    Ty::Int(IntK::Char, false)
}
fn num(v: i64, ty: Ty, loc: Loc) -> Expr {
    Expr { k: EK::Num(v), ty, loc }
}
fn cast(e: Expr, ty: Ty) -> Expr {
    if e.ty == ty {
        return e;
    }
    let loc = e.loc;
    if let Some(v) = cnum(&e) {
        return num(v, ty, loc);
    }
    Expr { k: EK::Cast(Box::new(e)), ty, loc }
}
fn bin(op: BOp, a: Expr, b: Expr) -> Expr {
    let loc = a.loc;
    Expr { k: EK::Bin(op, Box::new(a), Box::new(b)), ty: int_ty(), loc }
}

impl State {
    fn apply(&mut self, op: &ByteOp) {
        match op {
            ByteOp::Bits { and, or } => {
                self.and &= and;
                self.or = (self.or & and) | or;
                if *and != 0xff {
                    if let Some(v) = self.v.take() {
                        let loc = v.loc;
                        self.v = Some(bin(BOp::And, v, num(*and as i64, int_ty(), loc)));
                    }
                }
                if *and == 0 {
                    self.v = None;
                }
            }
            ByteOp::Store(e) => {
                self.and = 0;
                self.or = 0;
                self.v = Some(e.clone());
            }
            ByteOp::OrExpr(e) => {
                self.v = Some(match self.v.take() {
                    Some(v) => bin(BOp::Or, v, e.clone()),
                    None => e.clone(),
                });
            }
        }
    }

    /// The statement that does it all to the byte `lv`; None when it changes nothing.
    fn statement(&self, lv: Expr) -> Option<Stmt> {
        let loc = self.loc;
        let a = |op, l: Expr, r: Expr| Stmt::Expr(Expr { k: EK::Assign(op, Box::new(l), Box::new(r)), ty: uchar_ty(), loc });
        let promote = |e: Expr| cast(e, int_ty());
        match (&self.v, self.and, self.or) {
            (None, 0xff, 0) => None,
            (None, 0, o) => Some(a(None, lv, num(o as i64, uchar_ty(), loc))),
            (None, 0xff, o) => Some(a(Some(BOp::Or), lv, num(o as i64, int_ty(), loc))),
            (None, m, 0) => Some(a(Some(BOp::And), lv, num(m as i64, int_ty(), loc))),
            (v, m, o) => {
                let mut r: Option<Expr> = None;
                if m == 0xff {
                    r = Some(promote(lv.clone()));
                } else if m != 0 {
                    r = Some(bin(BOp::And, promote(lv.clone()), num(m as i64, int_ty(), loc)));
                }
                if o != 0 {
                    let c = num(o as i64, int_ty(), loc);
                    r = Some(match r {
                        Some(x) => bin(BOp::Or, x, c),
                        None => c,
                    });
                }
                if let Some(v) = v {
                    r = Some(match r {
                        Some(x) => bin(BOp::Or, x, v.clone()),
                        None => v.clone(),
                    });
                }
                Some(a(None, lv, cast(r.unwrap_or_else(|| num(0, int_ty(), loc)), uchar_ty())))
            }
        }
    }
}

/// The static object and byte offset an lvalue designates, when the object may have its
/// stores combined: a non-volatile, initialisable variable of ordinary data memory.
fn static_byte(u: &Unit, e: &Expr) -> Option<Key> {
    match &e.k {
        EK::Global(g) => {
            let gl = &u.globals[*g];
            let ok = !gl.is_func
                && !gl.is_volatile
                && !gl.is_const
                && !gl.no_init
                && gl.at.is_none()
                && !u.types.has_volatile(&gl.ty)
                && matches!(gl.mem, Mem::Xdata | Mem::Ixdata | Mem::Data | Mem::Idata);
            if ok {
                Some((*g, 0))
            } else {
                None
            }
        }
        EK::Member(x, off, None) => static_byte(u, x).map(|(g, o)| (g, o + off)),
        _ => None,
    }
}

/// An expression that reads no memory and has no side effects (only constants and locals).
fn pure(u: &Unit, e: &Expr) -> bool {
    let mut ok = true;
    walk(e, &mut |x| match &x.k {
        EK::Num(_) | EK::Cast(_) | EK::Unary(..) | EK::Bin(..) | EK::Cond(..) => {}
        EK::Local(_) => {}
        _ => ok = false,
    });
    let _ = u;
    ok
}

/// The byte operations of an expression statement, when it is a combinable store.
fn byte_ops(u: &Unit, e: &Expr) -> Option<Vec<(Key, ByteOp)>> {
    let (op, l, r) = match &e.k {
        EK::Assign(op, l, r) => (*op, &**l, &**r),
        _ => return None,
    };
    if !matches!(l.ty, Ty::Int(..) | Ty::Enum(_)) {
        return None;
    }
    let n = u.types.size(&l.ty);
    if let EK::Member(x, off, Some((bit, w))) = &l.k {
        // A constant into a bit-field: clear its bits, set the value's.
        let c = cnum(r)?;
        if op.is_some() {
            return None;
        }
        let (g, o) = static_byte(u, x)?;
        let all: i64 = (1i64 << (8 * n)) - 1;
        let mask = (((1i64 << *w) - 1) << *bit) & all;
        let val = (c << *bit) & mask;
        let mut v = Vec::new();
        for k in 0..n {
            let mb = ((mask >> (8 * k)) & 0xff) as u8;
            if mb != 0 {
                v.push(((g, o + off + k), ByteOp::Bits { and: !mb, or: ((val >> (8 * k)) & 0xff) as u8 }));
            }
        }
        return Some(v);
    }
    let (g, o) = static_byte(u, l)?;
    if n > 4 {
        return None;
    }
    if let Some(c) = cnum(r) {
        let mut v = Vec::new();
        for k in 0..n {
            let b = ((c >> (8 * k)) & 0xff) as u8;
            let bop = match op {
                None => ByteOp::Bits { and: 0, or: b },
                Some(BOp::And) => ByteOp::Bits { and: b, or: 0 },
                Some(BOp::Or) => ByteOp::Bits { and: 0xff, or: b },
                _ => return None,
            };
            v.push(((g, o + k), bop));
        }
        return Some(v);
    }
    // A computed value: one byte only, from an expression that reads no memory.
    if n != 1 || !pure(u, r) {
        return None;
    }
    let ri = cast(r.clone(), int_ty());
    match op {
        None => Some(vec![((g, o), ByteOp::Store(ri))]),
        Some(BOp::Or) => Some(vec![((g, o), ByteOp::OrExpr(ri))]),
        _ => None,
    }
}

/// True when the statement holds a `break`/`continue` for an enclosing loop or switch at
/// this level, or a label (something may jump into it).
fn exits_or_labels(s: &Stmt, in_loop: bool, in_switch: bool) -> bool {
    match s {
        Stmt::Break => !in_loop && !in_switch,
        Stmt::Continue => !in_loop,
        Stmt::Label(_) | Stmt::CaseLabel(_) | Stmt::Goto(_) => true,
        Stmt::Block(v) => v.iter().any(|x| exits_or_labels(x, in_loop, in_switch)),
        Stmt::If(_, a, b) => exits_or_labels(a, in_loop, in_switch) || b.as_ref().is_some_and(|b| exits_or_labels(b, in_loop, in_switch)),
        Stmt::While(_, b) | Stmt::DoWhile(b, _) | Stmt::For(_, _, _, b) => exits_or_labels(b, true, true),
        Stmt::Switch(_, b, ..) => exits_or_labels(b, in_loop, true),
        _ => false,
    }
}

/// Truth value of a constant condition.
fn cond_value(e: &Expr) -> Option<bool> {
    if let Some(v) = cnum(e) {
        return Some(v != 0);
    }
    match &e.k {
        EK::Bin(BOp::LAnd, a, b) => Some(cond_value(a)? && cond_value(b)?),
        EK::Bin(BOp::LOr, a, b) => Some(cond_value(a)? || cond_value(b)?),
        EK::Unary(UOp::Not, x) => Some(!cond_value(x)?),
        _ => None,
    }
}

fn has_labels(s: &Stmt) -> bool {
    match s {
        Stmt::Label(_) | Stmt::CaseLabel(_) => true,
        Stmt::Block(v) => v.iter().any(has_labels),
        Stmt::If(_, a, b) => has_labels(a) || b.as_ref().is_some_and(|b| has_labels(b)),
        Stmt::While(_, b) | Stmt::DoWhile(b, _) | Stmt::For(_, _, _, b) | Stmt::Switch(_, b, ..) => has_labels(b),
        _ => false,
    }
}

fn splice(s: Stmt, out: &mut Vec<Stmt>) {
    match s {
        Stmt::Block(inner) => flatten(inner, out),
        other => flatten(vec![other], out),
    }
}

/// Statements of a list with nested blocks, `do { } while (0)` bodies and the live branch of
/// `if (constant)` opened (a dead branch is dropped unless something may jump into it).
fn flatten(v: Vec<Stmt>, out: &mut Vec<Stmt>) {
    for s in v {
        match s {
            Stmt::Block(inner) => flatten(inner, out),
            Stmt::DoWhile(body, c) if cnum(&c) == Some(0) && !exits_or_labels(&body, false, false) => splice(*body, out),
            Stmt::If(c, a, b) if cond_value(&c).is_some() => {
                let live = cond_value(&c).unwrap();
                let (keep, dead) = if live { (Some(*a), b.map(|b| *b)) } else { (b.map(|b| *b), Some(*a)) };
                if dead.as_ref().is_some_and(has_labels) {
                    let (a, b) = if live { (keep.unwrap(), dead) } else { (dead.unwrap(), keep) };
                    out.push(Stmt::If(c, Box::new(a), b.map(Box::new)));
                } else if let Some(k) = keep {
                    splice(k, out);
                }
            }
            other => out.push(other),
        }
    }
}

fn merge_stmt(u: &Unit, s: &mut Stmt) {
    match s {
        Stmt::Block(v) => {
            let mut flat = Vec::new();
            flatten(std::mem::take(v), &mut flat);
            for x in flat.iter_mut() {
                merge_stmt(u, x);
            }
            *v = merge_list(u, flat);
        }
        Stmt::If(_, a, b) => {
            merge_stmt(u, a);
            if let Some(b) = b {
                merge_stmt(u, b);
            }
        }
        Stmt::While(_, b) | Stmt::DoWhile(b, _) | Stmt::Switch(_, b, ..) | Stmt::For(_, _, _, b) => merge_stmt(u, b),
        _ => {}
    }
}

fn byte_lvalue(u: &Unit, (g, off): Key, loc: Loc) -> Expr {
    let base = Expr { k: EK::Global(g), ty: u.globals[g].ty.clone(), loc };
    member(base, off, uchar_ty())
}

fn merge_list(u: &Unit, v: Vec<Stmt>) -> Vec<Stmt> {
    let mut out = Vec::with_capacity(v.len());
    let mut i = 0;
    while i < v.len() {
        // A run: combinable stores, with line marks and empty statements between them.
        let mut j = i;
        let mut ops: Vec<(usize, Vec<(Key, ByteOp)>)> = Vec::new();
        while j < v.len() {
            match &v[j] {
                Stmt::Line(_) | Stmt::Empty => {}
                Stmt::Expr(e) => match byte_ops(u, e) {
                    Some(o) => ops.push((j, o)),
                    None => break,
                },
                _ => break,
            }
            j += 1;
        }
        if ops.is_empty() {
            // Not a store: copy up to and including the statement that ended the run.
            let end = (j + 1).min(v.len());
            out.extend(v[i..end].iter().cloned());
            i = end;
            continue;
        }
        let mut states: HashMap<Key, State> = HashMap::new();
        let mut order: Vec<Key> = Vec::new();
        for (idx, list) in &ops {
            let loc = if let Stmt::Expr(e) = &v[*idx] { e.loc } else { Loc::default() };
            for (k, op) in list {
                let st = states.entry(*k).or_insert_with(|| {
                    order.push(*k);
                    State { and: 0xff, or: 0, v: None, first: *idx, last: *idx, count: 0, loc }
                });
                st.apply(op);
                st.last = *idx;
                st.count += 1;
                st.loc = loc;
            }
        }
        if states.values().all(|s| s.count == 1) {
            out.extend(v[i..j].iter().cloned());
        } else {
            let stmt_idx: HashSet<usize> = ops.iter().map(|(x, _)| *x).collect();
            for idx in i..j {
                if !stmt_idx.contains(&idx) {
                    out.push(v[idx].clone());
                    continue;
                }
                let mut here: Vec<Key> = order.iter().copied().filter(|k| states[k].last == idx).collect();
                here.sort_by_key(|k| (states[k].first, k.1));
                for k in here {
                    let st = &states[&k];
                    if let Some(s) = st.statement(byte_lvalue(u, k, st.loc)) {
                        out.push(s);
                    }
                }
            }
        }
        i = j;
    }
    out
}
