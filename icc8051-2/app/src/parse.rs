//! C parser with type checking: builds the typed tree (ast.rs) from preprocessed tokens.

use std::collections::HashMap;
use std::rc::Rc;

use crate::ast::*;
use crate::diag::Diags;
use crate::lex::{char_value, parse_int, unescape, Loc, Tok, TK};

#[derive(Clone)]
enum Bind {
    Typedef(Ty, Option<Mem>, bool),
    Global(usize),
    Local(usize),
    Enum(i64, Ty),
    /// Member of an anonymous struct/union object declared at file scope (IAR extension used by
    /// the SFR headers): global, byte offset, bit-field, type.
    AnonMember(usize, u32, Option<(u8, u8)>, Ty),
}

#[derive(Clone, Copy)]
enum Tag {
    Struct(usize),
    Enum(usize),
}

#[derive(Clone, Default)]
struct Spec {
    ty: Option<Ty>,
    storage: Option<Storage>,
    is_const: bool,
    is_volatile: bool,
    mem: Option<Mem>,
    near: bool,
    interrupt: bool,
    no_init: bool,
    root: bool,
    intrinsic: bool,
    signed: Option<bool>,
    short: bool,
    long: u8,
    base: Option<&'static str>,
}

#[derive(Clone, Debug)]
enum Deriv {
    Ptr(Option<Mem>, bool),
    Array(Option<u32>),
    Func(Vec<(Option<String>, Ty)>, bool, bool),
}

pub struct Unit {
    pub types: Types,
    pub globals: Vec<Global>,
    pub funcs: Vec<Function>,
    pub strings: Vec<Vec<u8>>,
    pub order: Vec<usize>,
}

pub struct Parser<'d> {
    t: Vec<Tok>,
    p: usize,
    pub d: &'d mut Diags,
    scopes: Vec<HashMap<String, Bind>>,
    tags: Vec<HashMap<String, Tag>>,
    pub types: Types,
    pub globals: Vec<Global>,
    gmap: HashMap<String, usize>,
    pub funcs: Vec<Function>,
    pub strings: Vec<Vec<u8>>,
    pub order: Vec<usize>,
    locals: Vec<Local>,
    cur_func: Option<String>,
    switch_stack: Vec<(Vec<(i64, usize)>, Option<usize>, usize)>,
    pending_vector: Option<Vec<u32>>,
    pending_location: Option<u32>,
    pending_segment: Option<String>,
    pending_required: Vec<String>,
    pending_opt: Option<(FuncOpt, Loc, Option<String>)>,
    pub default_opt: FuncOpt,
    pub char_signed: bool,
    pub const_in_code: bool,
    /// Preserve source positions in included files for debug builds.
    pub debug_includes: bool,
    /// Set by `declarator` when a `* volatile` qualifier is seen; read and cleared by callers.
    decl_vol: bool,
    /// Typedef names whose type is volatile.
    vol_typedefs: std::collections::HashSet<String>,
}

pub fn is_mem_kw(s: &str) -> Option<Mem> {
    Some(match s {
        "__data" => Mem::Data,
        "__idata" => Mem::Idata,
        "__bdata" => Mem::Bdata,
        "__pdata" => Mem::Pdata,
        "__xdata" => Mem::Xdata,
        "__ixdata" => Mem::Ixdata,
        "__xdata_rom" => Mem::XdataRom,
        "__generic" => Mem::Generic,
        "__code" => Mem::Code,
        "__sfr" => Mem::Sfr,
        "__bit" => Mem::Bit,
        _ => return None,
    })
}

impl<'d> Parser<'d> {
    pub fn new(toks: Vec<Tok>, d: &'d mut Diags) -> Self {
        Parser {
            t: toks,
            p: 0,
            d,
            scopes: vec![HashMap::new()],
            tags: vec![HashMap::new()],
            types: Types { structs: Vec::new(), enums: Vec::new(), def_mem: Mem::Xdata },
            globals: Vec::new(),
            gmap: HashMap::new(),
            funcs: Vec::new(),
            strings: Vec::new(),
            order: Vec::new(),
            locals: Vec::new(),
            cur_func: None,
            switch_stack: Vec::new(),
            pending_vector: None,
            pending_location: None,
            pending_segment: None,
            pending_required: Vec::new(),
            decl_vol: false,
            vol_typedefs: std::collections::HashSet::new(),
            pending_opt: None,
            default_opt: FuncOpt::default(),
            char_signed: false,
            const_in_code: false,
            debug_includes: false,
        }
    }

    pub fn finish(self) -> Unit {
        Unit { types: self.types, globals: self.globals, funcs: self.funcs, strings: self.strings, order: self.order }
    }

    // ------------------------------------------------------------------ token helpers

    fn peek(&self) -> &Tok {
        &self.t[self.p.min(self.t.len() - 1)]
    }
    fn peek_at(&self, k: usize) -> &Tok {
        &self.t[(self.p + k).min(self.t.len() - 1)]
    }
    fn at_eof(&self) -> bool {
        self.peek().kind == TK::Eof
    }
    fn next(&mut self) -> Tok {
        let t = self.peek().clone();
        if self.p < self.t.len() - 1 {
            self.p += 1;
        }
        t
    }
    fn is(&self, s: &str) -> bool {
        let t = self.peek();
        (t.kind == TK::Punct || t.kind == TK::Ident) && &*t.text == s
    }
    fn eat(&mut self, s: &str) -> bool {
        if self.is(s) {
            self.next();
            true
        } else {
            false
        }
    }
    fn loc(&self) -> Loc {
        self.peek().loc
    }
    fn is_pragma(&self) -> bool {
        self.peek().kind == TK::Other && &*self.peek().text == "#pragma"
    }
    fn expect(&mut self, s: &str) {
        if !self.eat(s) {
            let loc = self.loc();
            let tag = match s {
                ";" => "Pe065",
                ")" => "Pe018",
                "(" => "Pe125",
                "]" => "Pe017",
                "}" => "Pe067",
                _ => "Pe000",
            };
            self.d.error(loc, tag, format!("expected a \"{}\"", s));
        }
    }

    fn lookup(&self, name: &str) -> Option<&Bind> {
        for s in self.scopes.iter().rev() {
            if let Some(b) = s.get(name) {
                return Some(b);
            }
        }
        None
    }
    fn lookup_tag(&self, name: &str) -> Option<Tag> {
        for s in self.tags.iter().rev() {
            if let Some(b) = s.get(name) {
                return Some(*b);
            }
        }
        None
    }
    fn is_typedef_name(&self, name: &str) -> bool {
        matches!(self.lookup(name), Some(Bind::Typedef(..)))
    }

    fn is_type_start(&self, n: &str) -> bool {
        matches!(
            n,
            "void" | "char" | "short" | "int" | "long" | "float" | "double" | "signed" | "unsigned"
                | "_Bool" | "struct" | "union" | "enum" | "const" | "volatile"
        ) || is_mem_kw(n).is_some()
            || self.is_typedef_name(n)
    }

    fn starts_decl(&self) -> bool {
        let t = self.peek();
        if t.kind != TK::Ident {
            return false;
        }
        let s = &*t.text;
        self.is_type_start(s)
            || matches!(
                s,
                "typedef" | "extern" | "static" | "auto" | "register" | "restrict" | "inline" | "__inline"
                    | "__near_func" | "__banked_func" | "__far_func" | "__tiny_func" | "__interrupt"
                    | "__monitor" | "__task" | "__root" | "__no_init" | "__intrinsic" | "__noreturn"
                    | "__overlay_near_func" | "__nounwind" | "__ramfunc" | "_Noreturn" | "__packed"
            )
    }

    // ------------------------------------------------------------------ top level

    pub fn translation_unit(&mut self) {
        while !self.at_eof() {
            if self.is_pragma() {
                self.pragma();
                continue;
            }
            if self.eat(";") {
                continue;
            }
            let before = self.p;
            self.external_decl();
            if self.p == before {
                self.next();
            }
        }
        if let Some((_, ploc, _)) = self.pending_opt.take() {
            self.d.warning(ploc, "Pe606", "this pragma must immediately precede a declaration");
        }
    }

    fn pragma(&mut self) {
        self.next();
        let mut toks = Vec::new();
        while !self.at_eof() && !(self.peek().kind == TK::Other && &*self.peek().text == "#pragma_end") {
            toks.push(self.next());
        }
        self.next();
        if toks.is_empty() {
            return;
        }
        let name = toks[0].text.to_string();
        let nums: Vec<u32> = toks
            .iter()
            .filter(|t| t.kind == TK::Num)
            .filter_map(|t| parse_int(&t.text).map(|v| v.0 as u32))
            .collect();
        match name.as_str() {
            "vector" => self.pending_vector = Some(nums),
            "location" => {
                self.pending_location = nums.first().copied();
                // location="SEGMENT"
                self.pending_segment = toks.iter().find(|t| t.kind == TK::Str).map(|t| t.text.trim_matches('"').to_string());
            }
            "required" => self.pending_required.extend(toks.iter().skip(1).filter(|t| t.kind == TK::Ident).map(|t| t.text.to_string())),
            "optimize" => self.pragma_optimize(&toks),
            _ => {}
        }
    }

    fn pragma_optimize(&mut self, toks: &[Tok]) {
        if self.cur_func.is_some() {
            self.d.warning(toks[0].loc, "Pe606", "this pragma must immediately precede a declaration");
            return;
        }
        let mut opt = self.pending_opt.as_ref().map(|x| x.0).unwrap_or(self.default_opt);
        let mut prev_lvl = self.pending_opt.as_ref().and_then(|x| x.2.clone());
        let mut start = 1;
        if toks.get(1).is_some_and(|t| &*t.text == "=") {
            start = 2;
        }
        for t in &toks[start..] {
            let s = &*t.text;
            let mut set_lvl = |lv: u8, label: &str| {
                if let Some(prev) = &prev_lvl {
                    self.d.warning(toks[0].loc, "Go022", format!("Conflicting optimization flags: \"{}\" and \"{}\"", prev, label));
                }
                prev_lvl = Some(label.to_string());
                if lv > self.default_opt.level {
                    self.d.warning(toks[0].loc, "Go003", "Optimization can only be lowered from the default, not raised.");
                } else {
                    opt.level = lv;
                }
            };
            match s {
                "none" | "0" => set_lvl(0, s),
                "low" | "1" => set_lvl(1, s),
                "medium" | "2" => set_lvl(2, s),
                "high" | "3" => set_lvl(3, s),
                // Goals only: the original accepts `z` at -Om without Go003.
                "z" | "s" | "size" | "speed" | "balanced" => {}
                "no_inline" => opt.no_inline = true,
                "no_cross_call" => opt.no_cross_call = true,
                "no_cse" | "no_unroll" | "no_code_motion" | "no_tbaa" => {}
                _ => self.d.warning(toks[0].loc, "Go001", format!("Unknown token \"{}\" encountered in #pragma optimize, discarded", s)),
            }
        }
        self.pending_opt = Some((opt, toks[0].loc, prev_lvl));
    }

    fn skip_to_semi(&mut self) {
        let mut depth = 0;
        while !self.at_eof() {
            if self.is("{") {
                depth += 1;
            } else if self.is("}") {
                if depth == 0 {
                    return;
                }
                depth -= 1;
                if depth == 0 {
                    self.next();
                    return;
                }
            } else if self.is(";") && depth == 0 {
                self.next();
                return;
            }
            self.next();
        }
    }

    fn default_obj_mem(&self, spec: &Spec) -> Mem {
        if spec.is_const && self.const_in_code {
            Mem::Code
        } else {
            Mem::Xdata
        }
    }

    fn external_decl(&mut self) {
        let loc = self.loc();
        let spec = match self.decl_spec() {
            Some(s) => s,
            None => {
                let t = self.peek().clone();
                self.d.error(t.loc, "Pe077", "this declaration has no storage class or type specifier");
                self.skip_to_semi();
                return;
            }
        };
        if self.eat(";") {
            if let Some((_, ploc, _)) = self.pending_opt.take() {
                self.d.warning(ploc, "Pe609", "this kind of pragma may not be used here");
            }
            return;
        }
        loop {
            let dloc = self.loc();
            self.decl_vol = false;
            let (name, derivs) = self.declarator();
            let (ty, obj_mem) = self.build_type(&spec, &derivs);
            let vol = spec.is_volatile || std::mem::take(&mut self.decl_vol) || self.types.has_volatile(&ty);
            if name.is_none() && derivs.is_empty() && self.is("@") {
                if let Some(Ty::Struct(si)) = spec.ty.clone() {
                    // `union { ... } @ addr;`: an anonymous object whose members are visible
                    // directly (ioCC2530.h SFRBIT).
                    self.next();
                    let e = self.assign_expr();
                    let at = self.const_value(&e).map(|v| v as u32);
                    let mem = spec.mem.unwrap_or(Mem::Xdata);
                    let hidden = format!("_A_{}", self.types.structs[si].members.first().map(|m| m.name.clone()).unwrap_or_default());
                    let g = self.declare_global(&hidden, Ty::Struct(si), &spec, mem, dloc, false);
                    self.globals[g].at = at;
                    self.globals[g].storage = Storage::Extern;
                    let members = self.types.structs[si].members.clone();
                    for m in members {
                        self.scopes[0].insert(m.name.clone(), Bind::AnonMember(g, m.off, m.bits, m.ty.clone()));
                    }
                    if let Some((_, ploc, _)) = self.pending_opt.take() {
                        self.d.warning(ploc, "Pe609", "this kind of pragma may not be used here");
                    }
                    self.expect(";");
                    return;
                }
            }
            let name = match name {
                Some(n) => n,
                None => {
                    self.d.error(dloc, "Pe040", "expected an identifier");
                    self.skip_to_semi();
                    return;
                }
            };
            let mut at = self.pending_location.take();
            let segment = self.pending_segment.take();
            if self.eat("@") {
                let e = self.assign_expr();
                at = self.const_value(&e).map(|v| v as u32);
            }
            if spec.storage == Some(Storage::Typedef) {
                if vol {
                    self.vol_typedefs.insert(name.clone());
                }
                self.scopes[0].insert(name, Bind::Typedef(ty, obj_mem, spec.is_const));
            } else if let Ty::Func(_) = &ty {
                let g = self.declare_global(&name, ty.clone(), &spec, Mem::Code, dloc, true);
                if segment.is_some() {
                    self.globals[g].segment = segment;
                }
                if self.is("{") {
                    let required = std::mem::take(&mut self.pending_required);
                    self.require(g, required);
                    let params = match derivs.iter().rev().find(|d| matches!(d, Deriv::Func(..))) {
                        Some(Deriv::Func(p, ..)) => p.clone(),
                        _ => Vec::new(),
                    };
                    self.function_body(g, params, &spec, loc);
                    return;
                }
            } else {
                let mem = obj_mem.unwrap_or(self.default_obj_mem(&spec));
                let g = self.declare_global(&name, ty.clone(), &spec, mem, dloc, false);
                self.globals[g].is_volatile |= vol;
                if at.is_some() {
                    self.globals[g].at = at;
                }
                if segment.is_some() {
                    self.globals[g].segment = segment;
                }
                // `required` applies to the next definition.
                if spec.storage != Some(Storage::Extern) || self.is("=") {
                    let required = std::mem::take(&mut self.pending_required);
                    self.require(g, required);
                }
                if self.eat("=") {
                    let gty = self.globals[g].ty.clone();
                    let (init, fixed_ty) = self.global_initializer(&gty);
                    self.globals[g].ty = fixed_ty;
                    self.globals[g].init = Some(init);
                    self.globals[g].defined = true;
                    self.globals[g].tentative = false;
                    self.globals[g].loc = dloc;
                    if !self.order.contains(&g) {
                        self.order.push(g);
                    }
                } else if spec.storage != Some(Storage::Extern) && at.is_none() {
                    if !self.globals[g].defined {
                        self.globals[g].tentative = true;
                        self.globals[g].loc = dloc;
                    }
                    if !self.order.contains(&g) {
                        self.order.push(g);
                    }
                }
            }
            if self.eat(",") {
                continue;
            }
            break;
        }
        if let Some((_, ploc, _)) = self.pending_opt.take() {
            self.d.warning(ploc, "Pe609", "this kind of pragma may not be used here");
        }
        self.expect(";");
    }

    fn require(&mut self, g: usize, names: Vec<String>) {
        for n in names {
            if let Some(&r) = self.gmap.get(&n) {
                self.globals[r].used = true;
            }
            self.globals[g].required.push(n);
        }
    }

    fn declare_global(&mut self, name: &str, ty: Ty, spec: &Spec, mem: Mem, loc: Loc, is_func: bool) -> usize {
        if let Some(&g) = self.gmap.get(name) {
            let gl = &mut self.globals[g];
            if let (Ty::Array(_, None), Ty::Array(_, Some(_))) = (&gl.ty, &ty) {
                gl.ty = ty;
            } else if let (Ty::Func(a), Ty::Func(b)) = (&gl.ty, &ty) {
                let near = a.near || b.near;
                let mut nf = if !a.proto && b.proto { (**b).clone() } else { (**a).clone() };
                nf.near = near;
                gl.ty = Ty::Func(Rc::new(nf));
            }
            match spec.storage {
                Some(Storage::Static) => gl.storage = Storage::Static,
                None | Some(Storage::Auto) | Some(Storage::Register) if gl.storage == Storage::Extern => gl.storage = Storage::None,
                _ => {}
            }
            if spec.no_init {
                gl.no_init = true;
            }
            if spec.root {
                gl.root = true;
            }
            self.scopes[0].insert(name.to_string(), Bind::Global(g));
            return g;
        }
        let g = self.globals.len();
        self.globals.push(Global {
            name: name.to_string(),
            ty,
            storage: spec.storage.unwrap_or(Storage::None),
            mem,
            is_const: spec.is_const,
            is_volatile: spec.is_volatile,
            defined: false,
            tentative: false,
            init: None,
            used: false,
            at: None,
            no_init: spec.no_init,
            segment: None,
            root: spec.root,
            required: Vec::new(),
            is_func,
            func_defined: false,
            loc,
            decl_order: g,
        });
        self.gmap.insert(name.to_string(), g);
        self.scopes[0].insert(name.to_string(), Bind::Global(g));
        g
    }

    // ------------------------------------------------------------------ declarations

    fn decl_spec(&mut self) -> Option<Spec> {
        let mut s = Spec::default();
        let mut any = false;
        loop {
            if self.is_pragma() {
                self.pragma();
                continue;
            }
            let t = self.peek().clone();
            if t.kind != TK::Ident {
                break;
            }
            let w = &*t.text;
            match w {
                "typedef" => s.storage = Some(Storage::Typedef),
                "extern" => s.storage = Some(Storage::Extern),
                "static" => s.storage = Some(Storage::Static),
                "auto" => s.storage = Some(Storage::Auto),
                "register" => s.storage = Some(Storage::Register),
                "const" => s.is_const = true,
                "volatile" | "__volatile__" => s.is_volatile = true,
                "restrict" | "inline" | "__inline" | "__monitor" | "__task"
                | "__noreturn" | "_Noreturn" | "__nounwind" | "__banked_func" | "__far_func"
                | "__ramfunc" | "__packed" | "__overlay_near_func" | "__tiny_func" => {}
                "__near_func" => s.near = true,
                "__interrupt" => s.interrupt = true,
                "__no_init" => s.no_init = true,
                "__root" => s.root = true,
                "__intrinsic" => s.intrinsic = true,
                "signed" => s.signed = Some(true),
                "unsigned" => s.signed = Some(false),
                "short" => s.short = true,
                "long" => s.long += 1,
                "void" | "char" | "int" | "float" | "double" | "_Bool" => {
                    if s.base.is_some() || s.ty.is_some() {
                        break;
                    }
                    s.base = Some(match w {
                        "void" => "void",
                        "char" => "char",
                        "int" => "int",
                        "float" => "float",
                        "double" => "double",
                        _ => "_Bool",
                    });
                }
                "struct" | "union" => {
                    if s.base.is_some() || s.ty.is_some() {
                        break;
                    }
                    self.next();
                    s.ty = Some(self.struct_spec(w == "union"));
                    any = true;
                    continue;
                }
                "enum" => {
                    if s.base.is_some() || s.ty.is_some() {
                        break;
                    }
                    self.next();
                    s.ty = Some(self.enum_spec());
                    any = true;
                    continue;
                }
                _ => {
                    if let Some(m) = is_mem_kw(w) {
                        s.mem = Some(m);
                    } else if s.base.is_none() && s.ty.is_none() && s.signed.is_none() && !s.short && s.long == 0 {
                        if let Some(Bind::Typedef(ty, m, c)) = self.lookup(w).cloned() {
                            s.ty = Some(ty);
                            if m.is_some() && s.mem.is_none() {
                                s.mem = m;
                            }
                            if c {
                                s.is_const = true;
                            }
                            if self.vol_typedefs.contains(w) {
                                s.is_volatile = true;
                            }
                        } else {
                            break;
                        }
                    } else {
                        break;
                    }
                }
            }
            any = true;
            self.next();
        }
        if !any {
            return None;
        }
        if s.ty.is_none() {
            let signed = s.signed.unwrap_or(true);
            s.ty = Some(match s.base {
                Some("void") => Ty::Void,
                Some("_Bool") => Ty::Bool,
                Some("float") | Some("double") => Ty::Float,
                Some("char") => Ty::Int(IntK::Char, s.signed.unwrap_or(self.char_signed)),
                _ => {
                    if s.short {
                        Ty::Int(IntK::Short, signed)
                    } else if s.long >= 2 {
                        Ty::Int(IntK::LongLong, signed)
                    } else if s.long == 1 {
                        Ty::Int(IntK::Long, signed)
                    } else {
                        Ty::Int(IntK::Int, signed)
                    }
                }
            });
        }
        Some(s)
    }

    fn struct_spec(&mut self, is_union: bool) -> Ty {
        let tag = if self.peek().kind == TK::Ident { Some(self.next().text.to_string()) } else { None };
        let defining = self.is("{");
        let idx = match &tag {
            Some(tn) => {
                let in_cur = self.tags.last().unwrap().get(tn).copied();
                match (in_cur, self.lookup_tag(tn), defining) {
                    (Some(Tag::Struct(i)), _, _) => i,
                    (None, Some(Tag::Struct(i)), false) => i,
                    _ => self.new_struct(tag.clone(), is_union),
                }
            }
            None => self.new_struct(None, is_union),
        };
        if self.eat("{") {
            let mut members = Vec::new();
            let mut off: u32 = 0;
            let mut size: u32 = 0;
            // bit-field unit: (unit offset, unit size, next free bit)
            let mut bf: Option<(u32, u32, u32)> = None;
            let mut has_vol = false;
            while !self.is("}") && !self.at_eof() {
                if self.is_pragma() {
                    self.pragma();
                    continue;
                }
                let spec = match self.decl_spec() {
                    Some(s) => s,
                    None => {
                        let l = self.loc();
                        self.d.error(l, "Pe079", "expected a type specifier");
                        self.skip_to_semi();
                        continue;
                    }
                };
                if self.eat(";") {
                    // anonymous struct/union member
                    if let Some(Ty::Struct(si)) = &spec.ty {
                        has_vol |= spec.is_volatile || self.types.structs[*si].has_volatile;
                        let inner = self.types.structs[*si].members.clone();
                        let isz = self.types.structs[*si].size;
                        let moff = if is_union { 0 } else { off };
                        for mut m in inner {
                            m.off += moff;
                            members.push(m);
                        }
                        if is_union {
                            size = size.max(isz);
                        } else {
                            off += isz;
                            size = off;
                        }
                    }
                    continue;
                }
                loop {
                    self.decl_vol = false;
                    let (name, derivs) = if self.is(":") { (None, Vec::new()) } else { self.declarator() };
                    let (mty, _) = self.build_type(&spec, &derivs);
                    has_vol |= spec.is_volatile || std::mem::take(&mut self.decl_vol) || self.types.has_volatile(&mty);
                    if self.eat(":") {
                        let e = self.cond_expr();
                        let width = self.const_value(&e).unwrap_or(1) as u32;
                        let usz = self.types.size(&mty).max(1);
                        let need_new = match bf {
                            Some((_, us, nb)) => us != usz || nb + width > usz * 8 || width == 0,
                            None => true,
                        };
                        if need_new {
                            if width == 0 {
                                bf = None;
                            } else {
                                let uoff = if is_union { 0 } else { off };
                                bf = Some((uoff, usz, 0));
                                if !is_union {
                                    off += usz;
                                }
                                size = size.max(uoff + usz);
                            }
                        }
                        if let Some((uo, _, nb)) = bf.as_mut() {
                            if let Some(n) = name {
                                members.push(Member { name: n, ty: mty.clone(), off: *uo, bits: Some((*nb as u8, width as u8)) });
                            }
                            *nb += width;
                        }
                    } else {
                        bf = None;
                        let msz = self.types.size(&mty);
                        let moff = if is_union { 0 } else { off };
                        if let Some(n) = name {
                            members.push(Member { name: n, ty: mty.clone(), off: moff, bits: None });
                        }
                        if is_union {
                            size = size.max(msz);
                        } else {
                            off += msz;
                            size = off;
                        }
                    }
                    if !self.eat(",") {
                        break;
                    }
                }
                self.expect(";");
            }
            self.expect("}");
            let sd = &mut self.types.structs[idx];
            sd.members = members;
            sd.size = size;
            sd.complete = true;
            sd.has_volatile = has_vol;
        }
        Ty::Struct(idx)
    }

    fn new_struct(&mut self, tag: Option<String>, is_union: bool) -> usize {
        let i = self.types.structs.len();
        self.types.structs.push(StructDef { tag: tag.clone(), is_union, members: Vec::new(), size: 0, complete: false, has_volatile: false });
        if let Some(t) = tag {
            self.tags.last_mut().unwrap().insert(t, Tag::Struct(i));
        }
        i
    }

    fn enum_spec(&mut self) -> Ty {
        let tag = if self.peek().kind == TK::Ident { Some(self.next().text.to_string()) } else { None };
        if !self.is("{") {
            if let Some(tn) = &tag {
                if let Some(Tag::Enum(i)) = self.lookup_tag(tn) {
                    return Ty::Enum(i);
                }
            }
        }
        let idx = self.types.enums.len();
        self.types.enums.push(EnumDef { tag: tag.clone(), base: Ty::Int(IntK::Char, true), complete: false });
        if let Some(t) = &tag {
            self.tags.last_mut().unwrap().insert(t.clone(), Tag::Enum(idx));
        }
        if self.eat("{") {
            let mut v: i64 = 0;
            let mut names = Vec::new();
            let (mut lo, mut hi) = (0i64, 0i64);
            while !self.is("}") && !self.at_eof() {
                let name = self.next().text.to_string();
                if self.eat("=") {
                    let e = self.cond_expr();
                    v = self.const_value(&e).unwrap_or(0);
                }
                lo = lo.min(v);
                hi = hi.max(v);
                names.push((name.clone(), v));
                // Visible immediately for later enumerators.
                self.scopes.last_mut().unwrap().insert(name, Bind::Enum(v, int_t()));
                v += 1;
                if !self.eat(",") {
                    break;
                }
            }
            self.expect("}");
            let base = if lo >= -128 && hi <= 127 {
                Ty::Int(IntK::Char, true)
            } else if lo >= 0 && hi <= 255 {
                Ty::Int(IntK::Char, false)
            } else if lo >= -32768 && hi <= 32767 {
                Ty::Int(IntK::Int, true)
            } else if lo >= 0 && hi <= 65535 {
                Ty::Int(IntK::Int, false)
            } else if lo >= i32::MIN as i64 && hi <= i32::MAX as i64 {
                Ty::Int(IntK::Long, true)
            } else {
                Ty::Int(IntK::Long, false)
            };
            self.types.enums[idx].base = base;
            self.types.enums[idx].complete = true;
            for (n, val) in names {
                let cty = if (-32768..=32767).contains(&val) {
                    int_t()
                } else if (0..=65535).contains(&val) {
                    uint_t()
                } else {
                    Ty::Int(IntK::Long, val <= i32::MAX as i64)
                };
                self.scopes.last_mut().unwrap().insert(n, Bind::Enum(val, cty));
            }
        }
        Ty::Enum(idx)
    }

    fn is_qual_kw(&self, s: &str) -> bool {
        matches!(s, "const" | "volatile" | "restrict" | "__restrict") || is_mem_kw(s).is_some()
    }

    /// Parse a (possibly abstract) declarator. Returns the name and derivations in application order.
    fn declarator(&mut self) -> (Option<String>, Vec<Deriv>) {
        // Leading function/memory attributes (e.g. `__near_func`) are ignored here.
        while self.peek().kind == TK::Ident && matches!(&*self.peek().text, "__near_func" | "__banked_func" | "__far_func" | "__monitor" | "__interrupt") {
            self.next();
        }
        let mut ptrs = Vec::new();
        while self.is("*") {
            self.next();
            let mut m = None;
            let mut c = false;
            while self.peek().kind == TK::Ident {
                let w = self.peek().text.to_string();
                if let Some(mm) = is_mem_kw(&w) {
                    m = Some(mm);
                } else if w == "const" {
                    c = true;
                } else if w == "volatile" {
                    self.decl_vol = true;
                } else if !self.is_qual_kw(&w) {
                    break;
                }
                self.next();
            }
            ptrs.push(Deriv::Ptr(m, c));
        }
        let mut name = None;
        let mut inner = Vec::new();
        let paren_decl = self.is("(") && {
            let n = self.peek_at(1);
            n.is("*")
                || n.is("(")
                || (n.kind == TK::Ident && is_mem_kw(&n.text).is_some() && self.peek_at(2).is("*"))
                || (n.kind == TK::Ident && matches!(&*n.text, "__near_func" | "__banked_func"))
                || (n.kind == TK::Ident && !self.is_type_start(&n.text) && !self.starts_decl_word(&n.text))
        };
        if paren_decl {
            self.next();
            while self.peek().kind == TK::Ident && (is_mem_kw(&self.peek().text).is_some() || matches!(&*self.peek().text, "__near_func" | "__banked_func")) {
                self.next();
            }
            let (n, d) = self.declarator();
            name = n;
            inner = d;
            self.expect(")");
        } else if self.peek().kind == TK::Ident && !self.is_qual_kw(&self.peek().text.to_string()) && !self.is_typedef_name_decl() {
            name = Some(self.next().text.to_string());
        }
        let mut suffixes = Vec::new();
        loop {
            if self.eat("[") {
                if self.eat("]") {
                    suffixes.push(Deriv::Array(None));
                } else {
                    let e = self.assign_expr();
                    let n = self.const_value(&e).map(|v| v as u32);
                    if n.is_none() {
                        self.d.error(e.loc, "Pe028", "expression must have a constant value");
                    }
                    self.expect("]");
                    suffixes.push(Deriv::Array(Some(n.unwrap_or(1))));
                }
            } else if self.is("(") {
                self.next();
                let (params, variadic, proto) = self.param_list();
                suffixes.push(Deriv::Func(params, variadic, proto));
            } else {
                break;
            }
        }
        let mut out = ptrs;
        out.extend(suffixes.into_iter().rev());
        out.extend(inner);
        (name, out)
    }

    fn starts_decl_word(&self, s: &str) -> bool {
        matches!(s, "typedef" | "extern" | "static" | "register" | "auto")
    }

    /// In a declarator, an identifier that names a typedef is still the declared name
    /// (it can be redeclared in an inner scope); only treat it as not-a-name in parameter lists
    /// where the next token makes it a type.
    fn is_typedef_name_decl(&self) -> bool {
        false
    }

    fn param_list(&mut self) -> (Vec<(Option<String>, Ty)>, bool, bool) {
        let mut params = Vec::new();
        let mut variadic = false;
        if self.eat(")") {
            return (params, false, false);
        }
        if self.is("void") && self.peek_at(1).is(")") {
            self.next();
            self.next();
            return (params, false, true);
        }
        self.scopes.push(HashMap::new());
        loop {
            if self.eat("...") {
                variadic = true;
                break;
            }
            let spec = match self.decl_spec() {
                Some(s) => s,
                None => {
                    if self.peek().kind == TK::Ident {
                        let n = self.next().text.to_string();
                        params.push((Some(n), int_t()));
                        if self.eat(",") {
                            continue;
                        }
                        break;
                    }
                    let l = self.loc();
                    self.d.error(l, "Pe079", "expected a type specifier");
                    break;
                }
            };
            let (name, derivs) = self.declarator();
            let (mut ty, _) = self.build_type(&spec, &derivs);
            ty = match ty {
                Ty::Array(e, _) => Ty::Ptr(e, spec.mem.unwrap_or(self.types.def_mem)),
                Ty::Func(_) => Ty::Ptr(Box::new(ty), Mem::Code),
                t => t,
            };
            params.push((name, ty));
            if !self.eat(",") {
                break;
            }
        }
        self.scopes.pop();
        self.expect(")");
        (params, variadic, true)
    }

    /// Apply derivations to the specifier type. Returns (type, object memory).
    fn build_type(&mut self, spec: &Spec, derivs: &[Deriv]) -> (Ty, Option<Mem>) {
        let mut ty = spec.ty.clone().unwrap_or(int_t());
        let mut cur_mem = spec.mem;
        let n = derivs.len();
        for (k, d) in derivs.iter().enumerate() {
            match d {
                Deriv::Ptr(m, _) => {
                    let pm = if matches!(ty, Ty::Func(_)) { Mem::Code } else { cur_mem.unwrap_or(self.types.def_mem) };
                    ty = Ty::Ptr(Box::new(ty), pm);
                    cur_mem = *m;
                }
                Deriv::Array(len) => ty = Ty::Array(Box::new(ty), *len),
                Deriv::Func(params, variadic, proto) => {
                    // `__near_func` in the specifiers applies to the declared function itself.
                    let near = spec.near && k + 1 == n;
                    ty = Ty::Func(Rc::new(FuncTy {
                        ret: ty,
                        params: params.iter().map(|p| p.1.clone()).collect(),
                        variadic: *variadic,
                        proto: *proto,
                        near,
                    }));
                    cur_mem = None;
                }
            }
        }
        (ty, cur_mem)
    }

    fn type_name(&mut self) -> Ty {
        let spec = self.decl_spec().unwrap_or_default();
        let (_, derivs) = self.declarator();
        self.build_type(&spec, &derivs).0
    }

    // ------------------------------------------------------------------ initializers

    fn string_bytes(&self, tok_text: &str) -> Vec<u8> {
        let t = tok_text.trim_start_matches(['L', 'u', 'U', '8']);
        let body = &t[1..t.len() - 1];
        unescape(body).into_iter().map(|v| v as u8).collect()
    }

    /// Parse a global initializer into bytes and address items.
    fn global_initializer(&mut self, ty: &Ty) -> (Vec<InitItem>, Ty) {
        let mut ty = ty.clone();
        let mut flat: Vec<(u32, Expr, u32)> = Vec::new();
        let mut size_out = 0;
        self.init_into(&ty, 0, &mut flat, &mut size_out);
        if let Ty::Array(e, None) = &ty {
            let es = self.types.size(e).max(1);
            ty = Ty::Array(e.clone(), Some((size_out + es - 1) / es));
        }
        let total = self.types.size(&ty) as usize;
        let mut bytes = vec![0u8; total];
        let mut addrs: Vec<(u32, InitItem)> = Vec::new();
        for (off, e, sz) in flat {
            if let EK::Str(si) = &e.k {
                if matches!(e.ty, Ty::Array(..)) {
                    let s = self.strings[*si].clone();
                    for (k, b) in s.iter().enumerate() {
                        if (k as u32) < sz && (off as usize + k) < total {
                            bytes[off as usize + k] = *b;
                        }
                    }
                    continue;
                }
            }
            let esz = self.types.size(&e.ty);
            if let Some(v) = self.const_value(&e) {
                for k in 0..esz {
                    if ((off + k) as usize) < total {
                        bytes[(off + k) as usize] |= (v >> (8 * k)) as u8;
                    }
                }
            } else if let Some((target, ofs)) = self.addr_const(&e) {
                let tag = match &target {
                    AddrTarget::Sym(g) => self.globals[*g].mem.generic_tag(),
                    AddrTarget::Str(_) => Mem::Xdata.generic_tag(),
                    AddrTarget::Relay(_) => Mem::Code.generic_tag(),
                };
                addrs.push((off, InitItem::Addr { target, offset: ofs, size: esz, tag }));
            } else {
                self.d.error(e.loc, "Pe028", "expression must have a constant value");
            }
        }
        addrs.sort_by_key(|a| a.0);
        let mut items = Vec::new();
        let mut pos = 0usize;
        for (off, it) in addrs {
            let off = off as usize;
            if off > pos {
                items.push(InitItem::Bytes(bytes[pos..off].to_vec()));
            }
            let sz = if let InitItem::Addr { size, .. } = &it { *size as usize } else { 0 };
            items.push(it);
            pos = off + sz;
        }
        if pos < total {
            items.push(InitItem::Bytes(bytes[pos..].to_vec()));
        }
        (items, ty)
    }

    /// Collect (offset, expression, size) triples for an initializer of `ty` at `base`.
    /// Bit-field values are merged into one constant per unit (size u32::MAX marks them).
    fn init_into(&mut self, ty: &Ty, base: u32, out: &mut Vec<(u32, Expr, u32)>, size_out: &mut u32) {
        match ty.clone() {
            Ty::Array(elem, n) => {
                let es = self.types.size(&elem).max(1);
                let is_char = matches!(*elem, Ty::Int(IntK::Char, _));
                if is_char && (self.peek().kind == TK::Str || (self.is("{") && self.peek_at(1).kind == TK::Str)) {
                    let braced = self.eat("{");
                    let e = self.primary();
                    if braced {
                        self.eat(",");
                        self.expect("}");
                    }
                    if let EK::Str(si) = &e.k {
                        let len = self.strings[*si].len() as u32;
                        let lim = n.unwrap_or(len);
                        let mut se = e.clone();
                        se.ty = Ty::Array(elem.clone(), Some(lim));
                        out.push((base, se, lim));
                        *size_out = (*size_out).max(base + lim);
                    }
                    return;
                }
                if !self.is("{") {
                    // Brace elision inside an aggregate.
                    let mut i = 0;
                    loop {
                        self.init_into(&elem, base + i * es, out, size_out);
                        i += 1;
                        if n.map_or(true, |n| i >= n) || !self.is(",") || self.peek_at(1).is("}") {
                            break;
                        }
                        self.next();
                    }
                    return;
                }
                self.next();
                let mut i: u32 = 0;
                while !self.is("}") && !self.at_eof() {
                    if self.eat("[") {
                        let e = self.cond_expr();
                        i = self.const_value(&e).unwrap_or(0) as u32;
                        self.expect("]");
                        self.expect("=");
                    }
                    self.init_into(&elem, base + i * es, out, size_out);
                    i += 1;
                    *size_out = (*size_out).max(base + i * es);
                    if !self.eat(",") {
                        break;
                    }
                }
                self.expect("}");
            }
            Ty::Struct(si) => {
                let members = self.types.structs[si].members.clone();
                let is_union = self.types.structs[si].is_union;
                let braced = self.is("{");
                if !braced {
                    let save = self.p;
                    let save_n = self.strings.len();
                    let e = self.assign_expr();
                    if matches!(e.ty, Ty::Struct(_)) {
                        out.push((base, e, 0));
                        return;
                    }
                    self.p = save;
                    self.strings.truncate(save_n);
                } else {
                    self.next();
                }
                let mut k = 0;
                while !self.is("}") && !self.at_eof() {
                    if braced && self.eat(".") {
                        let name = self.next().text.to_string();
                        if let Some(pos) = members.iter().position(|m| m.name == name) {
                            k = pos;
                        }
                        self.expect("=");
                    }
                    if k >= members.len() {
                        if braced {
                            self.assign_expr();
                        } else {
                            break;
                        }
                    } else {
                        let m = members[k].clone();
                        if let Some((bit, w)) = m.bits {
                            let e = self.assign_expr();
                            let v = self.const_value(&e).unwrap_or(0) & ((1i64 << w) - 1);
                            let at = base + m.off;
                            if let Some(prev) = out.iter_mut().rev().find(|x| x.0 == at && x.2 == u32::MAX) {
                                if let EK::Num(pv) = prev.1.k {
                                    prev.1.k = EK::Num(pv | (v << bit));
                                }
                            } else {
                                let ne = Expr { k: EK::Num(v << bit), ty: m.ty.clone(), loc: e.loc };
                                out.push((at, ne, u32::MAX));
                            }
                        } else {
                            self.init_into(&m.ty, base + m.off, out, size_out);
                        }
                    }
                    k += 1;
                    if is_union && !braced {
                        break;
                    }
                    if !self.is(",") || self.peek_at(1).is("}") && !braced {
                        if braced {
                            self.eat(",");
                        }
                        break;
                    }
                    if !braced && k >= members.len() {
                        break;
                    }
                    self.next();
                }
                if braced {
                    self.expect("}");
                }
                *size_out = (*size_out).max(base + self.types.structs[si].size);
            }
            _ => {
                let braced = self.eat("{");
                let e = self.assign_expr();
                let e = self.convert(e, ty);
                if braced {
                    self.eat(",");
                    self.expect("}");
                }
                let sz = self.types.size(ty);
                out.push((base, e, sz));
                *size_out = (*size_out).max(base + sz);
            }
        }
    }

    /// Address constant: &global (+k), array/function name, string literal.
    fn addr_const(&self, e: &Expr) -> Option<(AddrTarget, i64)> {
        match &e.k {
            EK::Cast(x) => self.addr_const(x),
            EK::Addr(x) => self.lvalue_addr(x),
            EK::Str(s) => Some((AddrTarget::Str(*s), 0)),
            EK::Bin(BOp::Add, a, b) => {
                let (t, o) = self.addr_const(a)?;
                let k = self.const_value(b)?;
                Some((t, o + k))
            }
            EK::Bin(BOp::Sub, a, b) => {
                let (t, o) = self.addr_const(a)?;
                let k = self.const_value(b)?;
                Some((t, o - k))
            }
            _ => None,
        }
    }

    fn lvalue_addr(&self, e: &Expr) -> Option<(AddrTarget, i64)> {
        match &e.k {
            EK::Global(g) => {
                if matches!(self.globals[*g].ty, Ty::Func(_)) && !self.func_is_near(*g) {
                    Some((AddrTarget::Relay(*g), 0))
                } else {
                    Some((AddrTarget::Sym(*g), 0))
                }
            }
            EK::Str(s) => Some((AddrTarget::Str(*s), 0)),
            EK::Member(x, off, None) => {
                let (t, o) = self.lvalue_addr(x)?;
                Some((t, o + *off as i64))
            }
            EK::Deref(p) => self.addr_const(p),
            _ => None,
        }
    }

    pub fn func_is_near(&self, g: usize) -> bool {
        matches!(&self.globals[g].ty, Ty::Func(f) if f.near)
    }

    // ------------------------------------------------------------------ functions

    fn function_body(&mut self, g: usize, params: Vec<(Option<String>, Ty)>, spec: &Spec, loc: Loc) {
        self.globals[g].func_defined = true;
        self.globals[g].defined = true;
        self.globals[g].loc = loc;
        if spec.storage == Some(Storage::Static) {
            self.globals[g].storage = Storage::Static;
        }
        if !self.order.contains(&g) {
            self.order.push(g);
        }
        let interrupt = if spec.interrupt { Some(self.pending_vector.take().unwrap_or_default()) } else { None };
        let opt = self.pending_opt.take().map(|x| x.0).unwrap_or(self.default_opt);
        self.locals.clear();
        self.cur_func = Some(self.globals[g].name.clone());
        self.scopes.push(HashMap::new());
        self.tags.push(HashMap::new());
        let ft = match &self.globals[g].ty {
            Ty::Func(f) => f.clone(),
            _ => unreachable!(),
        };
        let mut pids = Vec::new();
        for (i, (name, ty)) in params.iter().enumerate() {
            let ty = ft.params.get(i).cloned().unwrap_or(ty.clone());
            let id = self.locals.len();
            self.locals.push(Local { name: name.clone().unwrap_or_default(), ty, is_param: true, is_volatile: false, global: None, debug_decl_line: None });
            if let Some(n) = name {
                self.scopes.last_mut().unwrap().insert(n.clone(), Bind::Local(id));
            }
            pids.push(id);
        }
        let start_line = loc.line;
        self.expect("{");
        let body = self.block_items();
        let end_line = self.peek().loc.line;
        self.expect("}");
        self.scopes.pop();
        self.tags.pop();
        self.funcs.push(Function {
            global: g,
            params: pids,
            locals: std::mem::take(&mut self.locals),
            body: Stmt::Block(body),
            start_line,
            end_line,
            is_static: self.globals[g].storage == Storage::Static,
            interrupt,
            opt,
        });
        self.cur_func = None;
    }

    fn block_items(&mut self) -> Vec<Stmt> {
        let mut v = Vec::new();
        while !self.is("}") && !self.at_eof() {
            let before = self.p;
            if self.is_pragma() {
                self.pragma();
                continue;
            }
            let label_like = self.peek_at(1).is(":") && !self.is_type_start(&self.peek().text.to_string());
            if self.starts_decl() && !label_like {
                self.local_decl(&mut v);
            } else {
                let s = self.statement();
                v.push(s);
            }
            if self.p == before {
                self.next();
            }
        }
        v
    }

    fn line_of(&self, loc: Loc) -> Stmt {
        if loc.file == 0 || self.debug_includes {
            Stmt::Line(loc)
        } else {
            Stmt::Empty
        }
    }

    fn local_decl(&mut self, out: &mut Vec<Stmt>) {
        let loc = self.loc();
        out.push(self.line_of(loc));
        let spec = match self.decl_spec() {
            Some(s) => s,
            None => return,
        };
        if self.eat(";") {
            if let Some((_, ploc, _)) = self.pending_opt.take() {
                self.d.warning(ploc, "Pe609", "this kind of pragma may not be used here");
            }
            return;
        }
        loop {
            self.decl_vol = false;
            let (name, derivs) = self.declarator();
            let (ty, obj_mem) = self.build_type(&spec, &derivs);
            let vol = spec.is_volatile || std::mem::take(&mut self.decl_vol) || self.types.has_volatile(&ty);
            let name = name.unwrap_or_default();
            if spec.storage == Some(Storage::Typedef) {
                if vol {
                    self.vol_typedefs.insert(name.clone());
                }
                self.scopes.last_mut().unwrap().insert(name, Bind::Typedef(ty, obj_mem, spec.is_const));
            } else if matches!(ty, Ty::Func(_)) || spec.storage == Some(Storage::Extern) {
                let is_f = matches!(ty, Ty::Func(_));
                let mem = if is_f { Mem::Code } else { obj_mem.unwrap_or(self.default_obj_mem(&spec)) };
                let g = self.declare_global(&name, ty.clone(), &spec, mem, loc, is_f);
                self.globals[g].is_volatile |= vol;
                self.scopes.last_mut().unwrap().insert(name, Bind::Global(g));
            } else if spec.storage == Some(Storage::Static) {
                let gname = format!("{}::{}", self.cur_func.clone().unwrap_or_default(), name);
                let mem = obj_mem.unwrap_or(self.default_obj_mem(&spec));
                let g = self.declare_global(&gname, ty.clone(), &spec, mem, loc, false);
                self.globals[g].is_volatile |= vol;
                self.globals[g].storage = Storage::Static;
                self.globals[g].defined = true;
                if self.eat("=") {
                    let (init, fty) = self.global_initializer(&ty);
                    self.globals[g].ty = fty;
                    self.globals[g].init = Some(init);
                } else {
                    self.globals[g].tentative = true;
                }
                if !self.order.contains(&g) {
                    self.order.push(g);
                }
                self.scopes[0].remove(&gname);
                self.scopes.last_mut().unwrap().insert(name, Bind::Global(g));
            } else {
                let id = self.locals.len();
                self.locals.push(Local { name: name.clone(), ty: ty.clone(), is_param: false, is_volatile: vol, global: None, debug_decl_line: None });
                self.scopes.last_mut().unwrap().insert(name, Bind::Local(id));
                if self.eat("=") {
                    if self.scopes.len() == 2 && loc.file == 0 { self.locals[id].debug_decl_line = Some(loc.line); }
                    let mut flat = Vec::new();
                    let mut size_out = 0;
                    self.init_into(&ty, 0, &mut flat, &mut size_out);
                    if let Ty::Array(e, None) = &ty {
                        let es = self.types.size(e).max(1);
                        self.locals[id].ty = Ty::Array(e.clone(), Some((size_out + es - 1) / es));
                    }
                    let lty = self.locals[id].ty.clone();
                    let aggregate = matches!(lty, Ty::Array(..) | Ty::Struct(_));
                    let stores: Vec<(u32, Expr)> = flat.into_iter().map(|(o, e, _)| (o, e)).collect();
                    out.push(Stmt::Init(id, stores, aggregate));
                }
            }
            if !self.eat(",") {
                break;
            }
        }
        self.expect(";");
    }

    fn statement(&mut self) -> Stmt {
        let loc = self.loc();
        let line = self.line_of(loc);
        let s = self.statement_inner();
        match line {
            Stmt::Line(_) => Stmt::Block(vec![line, s]),
            _ => s,
        }
    }

    fn statement_inner(&mut self) -> Stmt {
        let loc = self.loc();
        let t = self.peek().clone();
        if t.kind == TK::Ident && self.peek_at(1).is(":") && !matches!(&*t.text, "default" | "case") {
            self.next();
            self.next();
            let s = if self.is("}") { Stmt::Empty } else { self.statement() };
            return Stmt::Block(vec![Stmt::Label(t.text.to_string()), s]);
        }
        if t.kind == TK::Ident {
            match &*t.text {
                "if" => {
                    self.next();
                    self.expect("(");
                    let c = self.expr();
                    let c = self.to_cond(c);
                    self.expect(")");
                    let a = self.statement();
                    let b = if self.eat("else") { Some(Box::new(self.statement())) } else { None };
                    return Stmt::If(c, Box::new(a), b);
                }
                "while" => {
                    self.next();
                    self.expect("(");
                    let c = self.expr();
                    let c = self.to_cond(c);
                    self.expect(")");
                    let b = self.statement();
                    return Stmt::While(c, Box::new(b));
                }
                "do" => {
                    self.next();
                    let b = self.statement();
                    if !self.eat("while") {
                        let l = self.loc();
                        self.d.error(l, "Pe130", "expected a \"while\"");
                    }
                    self.expect("(");
                    let c = self.expr();
                    let c = self.to_cond(c);
                    self.expect(")");
                    self.expect(";");
                    return Stmt::DoWhile(Box::new(b), c);
                }
                "for" => {
                    self.next();
                    self.expect("(");
                    self.scopes.push(HashMap::new());
                    let mut pre = Vec::new();
                    let init = if self.eat(";") {
                        None
                    } else if self.starts_decl() {
                        self.local_decl(&mut pre);
                        None
                    } else {
                        let e = self.expr();
                        self.expect(";");
                        Some(e)
                    };
                    let cond = if self.is(";") {
                        None
                    } else {
                        let c = self.expr();
                        Some(self.to_cond(c))
                    };
                    self.expect(";");
                    let step = if self.is(")") { None } else { Some(self.expr()) };
                    self.expect(")");
                    let body = self.statement();
                    self.scopes.pop();
                    let f = Stmt::For(init, cond, step, Box::new(body));
                    if pre.is_empty() {
                        return f;
                    }
                    pre.push(f);
                    return Stmt::Block(pre);
                }
                "switch" => {
                    self.next();
                    self.expect("(");
                    let e = self.expr();
                    let e = self.promote(e);
                    self.expect(")");
                    self.switch_stack.push((Vec::new(), None, 0));
                    let body = self.statement();
                    let (cases, def, _) = self.switch_stack.pop().unwrap();
                    return Stmt::Switch(e, Box::new(body), cases, def);
                }
                "case" => {
                    self.next();
                    let e = self.cond_expr();
                    let v = self.const_value(&e).unwrap_or(0);
                    self.expect(":");
                    let id = match self.switch_stack.last_mut() {
                        Some(sw) => {
                            let id = sw.2;
                            sw.2 += 1;
                            sw.0.push((v, id));
                            id
                        }
                        None => {
                            self.d.error(loc, "Pe000", "a case label may only be used within a switch");
                            0
                        }
                    };
                    let s = if self.is("}") { Stmt::Empty } else { self.statement() };
                    return Stmt::Block(vec![Stmt::CaseLabel(id), s]);
                }
                "default" => {
                    self.next();
                    self.expect(":");
                    let id = match self.switch_stack.last_mut() {
                        Some(sw) => {
                            let id = sw.2;
                            sw.2 += 1;
                            sw.1 = Some(id);
                            id
                        }
                        None => 0,
                    };
                    let s = if self.is("}") { Stmt::Empty } else { self.statement() };
                    return Stmt::Block(vec![Stmt::CaseLabel(id), s]);
                }
                "break" => {
                    self.next();
                    self.expect(";");
                    return Stmt::Break;
                }
                "continue" => {
                    self.next();
                    self.expect(";");
                    return Stmt::Continue;
                }
                "return" => {
                    self.next();
                    if self.eat(";") {
                        return Stmt::Return(None);
                    }
                    let e = self.expr();
                    self.expect(";");
                    let rt = self.cur_ret_type();
                    let e = if rt == Ty::Void { e } else { self.convert(e, &rt) };
                    return Stmt::Return(Some(e));
                }
                "goto" => {
                    self.next();
                    let l = self.next().text.to_string();
                    self.expect(";");
                    return Stmt::Goto(l);
                }
                "asm" | "__asm" => {
                    self.next();
                    while self.eat("volatile") || self.eat("__volatile__") {}
                    self.expect("(");
                    let mut text = String::new();
                    while self.peek().kind == TK::Str {
                        let t = self.next();
                        let b = self.string_bytes(&t.text);
                        text.push_str(&String::from_utf8_lossy(&b));
                    }
                    self.expect(")");
                    self.expect(";");
                    let e = self.mk(EK::Intrinsic(format!("asm:{}", text), Vec::new()), Ty::Void, loc);
                    return Stmt::Expr(e);
                }
                _ => {}
            }
        }
        if self.eat("{") {
            self.scopes.push(HashMap::new());
            self.tags.push(HashMap::new());
            let v = self.block_items();
            self.expect("}");
            self.scopes.pop();
            self.tags.pop();
            return Stmt::Block(v);
        }
        if self.eat(";") {
            return Stmt::Empty;
        }
        let e = self.expr();
        self.expect(";");
        Stmt::Expr(e)
    }

    fn cur_ret_type(&self) -> Ty {
        let name = self.cur_func.clone().unwrap_or_default();
        match self.gmap.get(&name).map(|g| &self.globals[*g].ty) {
            Some(Ty::Func(f)) => f.ret.clone(),
            _ => int_t(),
        }
    }

    // ------------------------------------------------------------------ expressions

    fn mk(&self, k: EK, ty: Ty, loc: Loc) -> Expr {
        Expr { k, ty, loc }
    }

    pub fn expr(&mut self) -> Expr {
        let mut e = self.assign_expr();
        while self.is(",") {
            self.next();
            let r = self.assign_expr();
            let r = self.rvalue(r);
            let loc = e.loc;
            let ty = r.ty.clone();
            e = self.mk(EK::Comma(Box::new(e), Box::new(r)), ty, loc);
        }
        e
    }

    fn assign_expr(&mut self) -> Expr {
        let l = self.cond_expr();
        if self.peek().kind != TK::Punct {
            return l;
        }
        let op = match &*self.peek().text {
            "=" => None,
            "+=" => Some(BOp::Add),
            "-=" => Some(BOp::Sub),
            "*=" => Some(BOp::Mul),
            "/=" => Some(BOp::Div),
            "%=" => Some(BOp::Mod),
            "<<=" => Some(BOp::Shl),
            ">>=" => Some(BOp::Shr),
            "&=" => Some(BOp::And),
            "|=" => Some(BOp::Or),
            "^=" => Some(BOp::Xor),
            _ => return l,
        };
        let loc = self.loc();
        self.next();
        let r = self.assign_expr();
        let r = self.rvalue(r);
        if !self.is_lvalue(&l) {
            self.d.error(l.loc, "Pe137", "expression must be a modifiable lvalue");
        }
        let lty = l.ty.clone();
        let r = match op {
            None => self.convert(r, &lty),
            Some(BOp::Add) | Some(BOp::Sub) if matches!(lty, Ty::Ptr(..)) => {
                let es = self.elem_size(&lty);
                let r = self.convert(r, &int_t());
                self.scale(r, es)
            }
            Some(BOp::Shl) | Some(BOp::Shr) => {
                let r = self.promote(r);
                self.convert(r, &int_t())
            }
            Some(_) => {
                let common = self.common_type(&lty, &r.ty.clone());
                self.convert(r, &common)
            }
        };
        self.mk(EK::Assign(op, Box::new(l), Box::new(r)), lty, loc)
    }

    fn is_lvalue(&self, e: &Expr) -> bool {
        matches!(e.k, EK::Global(_) | EK::Local(_) | EK::Deref(_) | EK::Member(..))
    }

    fn cond_expr(&mut self) -> Expr {
        let c = self.binary(1);
        if !self.is("?") {
            return c;
        }
        let loc = self.loc();
        self.next();
        let a = self.expr();
        self.expect(":");
        let b = self.cond_expr();
        let c = self.to_cond(c);
        let a = self.rvalue(a);
        let b = self.rvalue(b);
        let ty = if self.types.is_arith(&a.ty) && self.types.is_arith(&b.ty) {
            self.common_type(&a.ty, &b.ty)
        } else if let (Ty::Ptr(_, ma), Ty::Ptr(_, mb)) = (&a.ty, &b.ty) {
            if *mb == Mem::Generic && *ma != Mem::Generic { b.ty.clone() } else { a.ty.clone() }
        } else if matches!(a.ty, Ty::Ptr(..)) {
            a.ty.clone()
        } else if matches!(b.ty, Ty::Ptr(..)) {
            b.ty.clone()
        } else {
            a.ty.clone()
        };
        let a = if ty == Ty::Void { a } else { self.convert(a, &ty) };
        let b = if ty == Ty::Void { b } else { self.convert(b, &ty) };
        let e = self.mk(EK::Cond(Box::new(c), Box::new(a), Box::new(b)), ty, loc);
        self.fold(e)
    }

    fn bin_prec(&self) -> Option<(i32, BOp)> {
        let t = self.peek();
        if t.kind != TK::Punct {
            return None;
        }
        Some(match &*t.text {
            "||" => (1, BOp::LOr),
            "&&" => (2, BOp::LAnd),
            "|" => (3, BOp::Or),
            "^" => (4, BOp::Xor),
            "&" => (5, BOp::And),
            "==" => (6, BOp::Eq),
            "!=" => (6, BOp::Ne),
            "<" => (7, BOp::Lt),
            ">" => (7, BOp::Gt),
            "<=" => (7, BOp::Le),
            ">=" => (7, BOp::Ge),
            "<<" => (8, BOp::Shl),
            ">>" => (8, BOp::Shr),
            "+" => (9, BOp::Add),
            "-" => (9, BOp::Sub),
            "*" => (10, BOp::Mul),
            "/" => (10, BOp::Div),
            "%" => (10, BOp::Mod),
            _ => return None,
        })
    }

    fn binary(&mut self, min: i32) -> Expr {
        let mut l = self.cast_expr();
        loop {
            let (p, op) = match self.bin_prec() {
                Some(x) if x.0 >= min => x,
                _ => return l,
            };
            let loc = self.loc();
            self.next();
            let r = self.binary(p + 1);
            l = self.make_bin(op, l, r, loc);
        }
    }

    pub fn make_bin(&mut self, op: BOp, l: Expr, r: Expr, loc: Loc) -> Expr {
        let l = self.rvalue(l);
        let r = self.rvalue(r);
        let lp = matches!(l.ty, Ty::Ptr(..));
        let rp = matches!(r.ty, Ty::Ptr(..));
        let e = match op {
            BOp::LAnd | BOp::LOr => {
                let l = self.to_cond(l);
                let r = self.to_cond(r);
                self.mk(EK::Bin(op, Box::new(l), Box::new(r)), int_t(), loc)
            }
            BOp::Sub if lp && rp => {
                let es = self.elem_size(&l.ty) as i64;
                let lt = l.ty.clone();
                let r = self.convert(r, &lt);
                let d = self.mk(EK::Bin(BOp::Sub, Box::new(l), Box::new(r)), lt, loc);
                let d = self.mk(EK::Cast(Box::new(d)), int_t(), loc);
                if es == 1 {
                    d
                } else {
                    let k = self.mk(EK::Num(es), int_t(), loc);
                    self.mk(EK::Bin(BOp::Div, Box::new(d), Box::new(k)), int_t(), loc)
                }
            }
            BOp::Add | BOp::Sub if lp || rp => {
                let (p, i) = if lp { (l, r) } else { (r, l) };
                let es = self.elem_size(&p.ty);
                let i = self.convert(i, &int_t());
                let i = self.scale(i, es);
                let ty = p.ty.clone();
                self.mk(EK::Bin(op, Box::new(p), Box::new(i)), ty, loc)
            }
            BOp::Shl | BOp::Shr => {
                let l = self.promote(l);
                let r = self.promote(r);
                let r = self.convert(r, &int_t());
                let ty = l.ty.clone();
                self.mk(EK::Bin(op, Box::new(l), Box::new(r)), ty, loc)
            }
            BOp::Eq | BOp::Ne | BOp::Lt | BOp::Gt | BOp::Le | BOp::Ge => {
                let (l, r) = if lp || rp {
                    let pty = if lp && rp {
                        if matches!(r.ty, Ty::Ptr(_, Mem::Generic)) { r.ty.clone() } else { l.ty.clone() }
                    } else if lp {
                        l.ty.clone()
                    } else {
                        r.ty.clone()
                    };
                    (self.convert(l, &pty), self.convert(r, &pty))
                } else {
                    let c = self.common_type(&l.ty, &r.ty);
                    (self.convert(l, &c), self.convert(r, &c))
                };
                self.mk(EK::Bin(op, Box::new(l), Box::new(r)), int_t(), loc)
            }
            _ => {
                if !self.types.is_arith(&l.ty) || !self.types.is_arith(&r.ty) {
                    self.d.error(loc, "Pe031", "expression must have integral type");
                }
                let c = self.common_type(&l.ty, &r.ty);
                let l = self.convert(l, &c);
                let r = self.convert(r, &c);
                self.mk(EK::Bin(op, Box::new(l), Box::new(r)), c, loc)
            }
        };
        self.fold(e)
    }

    fn elem_size(&self, t: &Ty) -> u32 {
        match t {
            Ty::Ptr(to, _) => match &**to {
                Ty::Void => 1,
                x => self.types.size(x).max(1),
            },
            _ => 1,
        }
    }

    fn scale(&mut self, i: Expr, es: u32) -> Expr {
        if es == 1 {
            return i;
        }
        let loc = i.loc;
        let k = self.mk(EK::Num(es as i64), int_t(), loc);
        let e = self.mk(EK::Bin(BOp::Mul, Box::new(i), Box::new(k)), int_t(), loc);
        self.fold(e)
    }

    fn cast_expr(&mut self) -> Expr {
        if self.is("(") && self.peek_at(1).kind == TK::Ident && {
            let n = self.peek_at(1).text.to_string();
            self.is_type_start(&n)
        } {
            let loc = self.loc();
            self.next();
            let ty = self.type_name();
            self.expect(")");
            if self.is("{") {
                self.d.error(loc, "Ns001", "compound literals are not supported");
                self.skip_to_semi();
                return self.mk(EK::Num(0), ty, loc);
            }
            let e = self.cast_expr();
            let e = self.rvalue(e);
            if ty == Ty::Void {
                return self.mk(EK::Cast(Box::new(e)), Ty::Void, loc);
            }
            let mut r = self.convert(e, &ty);
            if !matches!(r.k, EK::Cast(_)) && r.ty == ty {
                // same type: keep as is
            }
            r.loc = loc;
            return r;
        }
        self.unary()
    }

    fn unary(&mut self) -> Expr {
        let loc = self.loc();
        let t = self.peek().clone();
        if t.kind == TK::Punct {
            match &*t.text {
                "++" | "--" => {
                    self.next();
                    let e = self.unary();
                    return self.incdec(e, true, &*t.text == "++", loc);
                }
                "&" => {
                    self.next();
                    let e = self.cast_expr();
                    return self.addr_of(e, loc);
                }
                "*" => {
                    self.next();
                    let e = self.cast_expr();
                    return self.deref(e, loc);
                }
                "+" => {
                    self.next();
                    let e = self.cast_expr();
                    return self.promote(e);
                }
                "-" | "~" => {
                    self.next();
                    let e = self.cast_expr();
                    let e = self.promote(e);
                    let ty = e.ty.clone();
                    let op = if &*t.text == "-" { UOp::Neg } else { UOp::BitNot };
                    let r = self.mk(EK::Unary(op, Box::new(e)), ty, loc);
                    return self.fold(r);
                }
                "!" => {
                    self.next();
                    let e = self.cast_expr();
                    let e = self.to_cond(e);
                    let r = self.mk(EK::Unary(UOp::Not, Box::new(e)), int_t(), loc);
                    return self.fold(r);
                }
                _ => {}
            }
        }
        if t.kind == TK::Ident && (&*t.text == "sizeof" || &*t.text == "__sizeof__") {
            self.next();
            let size = if self.is("(") && self.peek_at(1).kind == TK::Ident && {
                let n = self.peek_at(1).text.to_string();
                self.is_type_start(&n)
            } {
                self.next();
                let ty = self.type_name();
                self.expect(")");
                self.types.size(&ty)
            } else {
                let save_strings = self.strings.len();
                let e = self.unary();
                self.strings.truncate(save_strings);
                self.types.size(&e.ty)
            };
            return self.mk(EK::Num(size as i64), uint_t(), loc);
        }
        self.postfix()
    }

    fn incdec(&mut self, e: Expr, pre: bool, inc: bool, loc: Loc) -> Expr {
        if !self.is_lvalue(&e) {
            self.d.error(e.loc, "Pe137", "expression must be a modifiable lvalue");
        }
        if let EK::Global(g) = &e.k {
            self.globals[*g].used = true;
        }
        let step = if matches!(e.ty, Ty::Ptr(..)) { self.elem_size(&e.ty) as i64 } else { 1 };
        let ty = e.ty.clone();
        self.mk(EK::IncDec { pre, inc, e: Box::new(e), step }, ty, loc)
    }

    fn addr_of(&mut self, e: Expr, loc: Loc) -> Expr {
        if let EK::Deref(p) = &e.k {
            return (**p).clone();
        }
        if let EK::Global(g) = &e.k {
            self.globals[*g].used = true;
        }
        let mem = if matches!(e.ty, Ty::Func(_)) { Mem::Code } else { self.expr_mem(&e) };
        let ty = Ty::Ptr(Box::new(e.ty.clone()), mem);
        self.mk(EK::Addr(Box::new(e)), ty, loc)
    }

    /// Memory an lvalue lives in.
    pub fn expr_mem(&self, e: &Expr) -> Mem {
        match &e.k {
            EK::Global(g) => match self.globals[*g].mem {
                Mem::XdataRom => Mem::Xdata,
                m => m,
            },
            EK::Local(_) | EK::Str(_) => Mem::Xdata,
            EK::Deref(p) => match &p.ty {
                Ty::Ptr(_, m) => *m,
                _ => Mem::Xdata,
            },
            EK::Member(x, ..) => self.expr_mem(x),
            _ => Mem::Xdata,
        }
    }

    fn deref(&mut self, e: Expr, loc: Loc) -> Expr {
        let e = self.rvalue(e);
        match e.ty.clone() {
            Ty::Ptr(to, _) => {
                if matches!(*to, Ty::Func(_)) {
                    return e;
                }
                self.mk(EK::Deref(Box::new(e)), *to, loc)
            }
            _ => {
                self.d.error(loc, "Pe075", "operand of \"*\" must be a pointer");
                e
            }
        }
    }

    fn postfix(&mut self) -> Expr {
        let mut e = self.primary();
        loop {
            let loc = self.loc();
            if self.eat("[") {
                let i = self.expr();
                self.expect("]");
                let sum = self.make_bin(BOp::Add, e, i, loc);
                e = self.deref(sum, loc);
            } else if self.eat("(") {
                let mut args = Vec::new();
                if !self.is(")") {
                    loop {
                        args.push(self.assign_expr());
                        if !self.eat(",") {
                            break;
                        }
                    }
                }
                self.expect(")");
                e = self.call(e, args, loc);
            } else if self.is(".") || self.is("->") {
                let arrow = self.is("->");
                self.next();
                let name = self.next().text.to_string();
                let base = if arrow { self.deref(e, loc) } else { e };
                e = self.member(base, &name, loc);
            } else if self.is("++") || self.is("--") {
                let inc = self.is("++");
                self.next();
                e = self.incdec(e, false, inc, loc);
            } else {
                return e;
            }
        }
    }

    fn member(&mut self, base: Expr, name: &str, loc: Loc) -> Expr {
        let si = match &base.ty {
            Ty::Struct(i) => *i,
            _ => {
                self.d.error(loc, "Pe153", "expression must have struct or union type");
                return base;
            }
        };
        let m = self.types.structs[si].members.iter().find(|m| m.name == name).cloned();
        match m {
            Some(m) => {
                if let EK::Member(inner, off, None) = &base.k {
                    let inner = inner.clone();
                    let off = *off;
                    return self.mk(EK::Member(inner, off + m.off, m.bits), m.ty, loc);
                }
                self.mk(EK::Member(Box::new(base), m.off, m.bits), m.ty, loc)
            }
            None => {
                let sn = self.types.name(&base.ty);
                self.d.error(loc, "Pe136", format!("{} has no field \"{}\"", sn, name));
                base
            }
        }
    }

    fn call(&mut self, f: Expr, args: Vec<Expr>, loc: Loc) -> Expr {
        if let EK::Global(g) = &f.k {
            let name = self.globals[*g].name.clone();
            if !self.globals[*g].func_defined
                && matches!(name.as_str(), "__disable_interrupt" | "__enable_interrupt" | "__no_operation" | "__get_interrupt_state" | "__set_interrupt_state")
            {
                let ret = match &self.globals[*g].ty {
                    Ty::Func(ft) => ft.ret.clone(),
                    _ => Ty::Void,
                };
                let args: Vec<Expr> = args.into_iter().map(|a| self.rvalue(a)).collect();
                return self.mk(EK::Intrinsic(name, args), ret, loc);
            }
        }
        let f = self.rvalue(f);
        let ft = match &f.ty {
            Ty::Ptr(to, _) => match &**to {
                Ty::Func(ft) => ft.clone(),
                _ => {
                    self.d.error(loc, "Pe109", "expression preceding parentheses of apparent call must have (pointer-to-) function type");
                    return f;
                }
            },
            _ => {
                self.d.error(loc, "Pe109", "expression preceding parentheses of apparent call must have (pointer-to-) function type");
                return f;
            }
        };
        if ft.proto && args.len() < ft.params.len() {
            self.d.error(loc, "Pe165", "too few arguments in function call");
        } else if ft.proto && !ft.variadic && args.len() > ft.params.len() {
            self.d.error(loc, "Pe140", "too many arguments in function call");
        }
        let mut cargs = Vec::new();
        for (i, a) in args.into_iter().enumerate() {
            let a = match ft.params.get(i) {
                Some(pt) => self.convert(a, pt),
                None => self.promote(a),
            };
            cargs.push(a);
        }
        let ret = ft.ret.clone();
        self.mk(EK::Call(Box::new(f), cargs), ret, loc)
    }

    fn primary(&mut self) -> Expr {
        // `_Pragma(...)` may appear inside an expression.
        while self.is_pragma() {
            self.pragma();
        }
        let t = self.next();
        let loc = t.loc;
        match t.kind {
            TK::Num => {
                let is_hex = t.text.starts_with("0x") || t.text.starts_with("0X");
                if !is_hex && (t.text.contains('.') || t.text.contains('e') || t.text.contains('E')) {
                    let v: f64 = t.text.trim_end_matches(['f', 'F', 'l', 'L']).parse().unwrap_or(0.0);
                    return self.mk(EK::FNum(v), Ty::Float, loc);
                }
                match parse_int(&t.text) {
                    Some((v, u, l)) => {
                        let nondec = is_hex || (t.text.len() > 1 && t.text.starts_with('0'));
                        let ty = if !l && !u && v <= 32767 {
                            int_t()
                        } else if !l && (u || nondec) && v <= 65535 {
                            uint_t()
                        } else if !u && v <= 0x7fff_ffff {
                            Ty::Int(IntK::Long, true)
                        } else {
                            Ty::Int(IntK::Long, false)
                        };
                        self.mk(EK::Num(v as i64), ty, loc)
                    }
                    None => {
                        self.d.error(loc, "Pe000", "invalid number");
                        self.mk(EK::Num(0), int_t(), loc)
                    }
                }
            }
            TK::Char => {
                let v = char_value(&t.text);
                let v = if self.char_signed { v as i8 as i64 } else { v & 0xff };
                self.mk(EK::Num(v), int_t(), loc)
            }
            TK::Str => {
                let mut bytes = self.string_bytes(&t.text);
                while self.peek().kind == TK::Str {
                    let n = self.next();
                    bytes.extend(self.string_bytes(&n.text));
                }
                bytes.push(0);
                let n = bytes.len() as u32;
                let id = self.strings.len();
                self.strings.push(bytes);
                self.mk(EK::Str(id), Ty::Array(Box::new(Ty::Int(IntK::Char, self.char_signed)), Some(n)), loc)
            }
            TK::Ident => {
                let name = t.text.to_string();
                if name == "__func__" || name == "__FUNCTION__" || name == "__PRETTY_FUNCTION__" {
                    let mut bytes = self.cur_func.clone().unwrap_or_default().into_bytes();
                    bytes.push(0);
                    let n = bytes.len() as u32;
                    let id = self.strings.len();
                    self.strings.push(bytes);
                    return self.mk(EK::Str(id), Ty::Array(Box::new(Ty::Int(IntK::Char, false)), Some(n)), loc);
                }
                if matches!(name.as_str(), "__segment_begin" | "__segment_end" | "__sfb" | "__sfe") && self.is("(") {
                    self.next();
                    let t = self.next();
                    let seg = if t.kind == TK::Str { String::from_utf8_lossy(&self.string_bytes(&t.text)).trim_end_matches(' ').to_string() } else { t.text.to_string() };
                    self.expect(")");
                    let op = if name == "__segment_begin" || name == "__sfb" { "sfb" } else { "sfe" };
                    let ty = Ty::Ptr(Box::new(Ty::Void), Mem::Xdata);
                    return self.mk(EK::Intrinsic(format!("{}:{}", op, seg), Vec::new()), ty, loc);
                }
                if name == "__INTADDR__" && self.is("(") {
                    // IAR builtin used by offsetof: the integer value of a constant address.
                    self.next();
                    let e = self.expr();
                    let e = self.rvalue(e);
                    self.expect(")");
                    let v = self.addr_value(&e).or_else(|| self.const_value(&e));
                    if v.is_none() {
                        self.d.error(loc, "Pe028", "expression must have a constant value");
                    }
                    return self.mk(EK::Num(v.unwrap_or(0)), uint_t(), loc);
                }
                match self.lookup(&name).cloned() {
                    Some(Bind::Local(i)) => {
                        let ty = self.locals[i].ty.clone();
                        self.mk(EK::Local(i), ty, loc)
                    }
                    Some(Bind::Global(g)) => {
                        self.globals[g].used = true;
                        let ty = self.globals[g].ty.clone();
                        self.mk(EK::Global(g), ty, loc)
                    }
                    Some(Bind::Enum(v, ty)) => self.mk(EK::Num(v), ty, loc),
                    Some(Bind::AnonMember(g, off, bits, ty)) => {
                        self.globals[g].used = true;
                        let gty = self.globals[g].ty.clone();
                        let base = self.mk(EK::Global(g), gty, loc);
                        self.mk(EK::Member(Box::new(base), off, bits), ty, loc)
                    }
                    _ => {
                        if self.is("(") {
                            let ft = Ty::Func(Rc::new(FuncTy { ret: int_t(), params: Vec::new(), variadic: false, proto: false, near: false }));
                            self.d.warning(loc, "Pe223", format!("function \"{}\" declared implicitly", name));
                            let spec = Spec { storage: Some(Storage::Extern), ..Default::default() };
                            let g = self.declare_global(&name, ft.clone(), &spec, Mem::Code, loc, true);
                            return self.mk(EK::Global(g), ft, loc);
                        }
                        self.d.error(loc, "Pe020", format!("identifier \"{}\" is undefined", name));
                        self.mk(EK::Num(0), int_t(), loc)
                    }
                }
            }
            TK::Punct if &*t.text == "(" => {
                let e = self.expr();
                self.expect(")");
                e
            }
            _ => {
                self.d.error(loc, "Pe029", "expected an expression");
                self.mk(EK::Num(0), int_t(), loc)
            }
        }
    }

    // ------------------------------------------------------------------ conversions

    /// Array/function to pointer decay; marks globals as used.
    pub fn rvalue(&mut self, e: Expr) -> Expr {
        if let EK::Global(g) = &e.k {
            self.globals[*g].used = true;
        }
        match &e.ty {
            Ty::Array(el, _) => {
                let mem = self.expr_mem(&e);
                let ty = Ty::Ptr(el.clone(), mem);
                let loc = e.loc;
                self.mk(EK::Addr(Box::new(e)), ty, loc)
            }
            Ty::Func(_) => {
                let ty = Ty::Ptr(Box::new(e.ty.clone()), Mem::Code);
                let loc = e.loc;
                self.mk(EK::Addr(Box::new(e)), ty, loc)
            }
            _ => e,
        }
    }

    pub fn promote(&mut self, e: Expr) -> Expr {
        let e = self.rvalue(e);
        match self.types.base(&e.ty).clone() {
            Ty::Int(IntK::Char, _) | Ty::Bool | Ty::Int(IntK::Short, true) => self.convert(e, &int_t()),
            Ty::Int(IntK::Short, false) => self.convert(e, &uint_t()),
            Ty::Int(k, s) if matches!(e.ty, Ty::Enum(_)) => self.convert(e, &Ty::Int(k, s)),
            _ => e,
        }
    }

    fn rank(&self, t: &Ty) -> (u32, bool) {
        match self.types.base(t) {
            Ty::Int(k, s) => (
                match k {
                    IntK::Char => 1,
                    IntK::Short | IntK::Int => 2,
                    IntK::Long | IntK::LongLong => 4,
                },
                *s,
            ),
            Ty::Bool => (1, false),
            Ty::Float => (8, true),
            Ty::Ptr(..) => (2, false),
            _ => (2, true),
        }
    }

    fn common_type(&self, a: &Ty, b: &Ty) -> Ty {
        let (ra0, sa0) = self.rank(a);
        let (rb0, sb0) = self.rank(b);
        if ra0 == 8 || rb0 == 8 {
            return Ty::Float;
        }
        // Integer promotion: smaller than int becomes (signed) int.
        let (ra, sa) = if ra0 < 2 { (2, true) } else { (ra0, sa0) };
        let (rb, sb) = if rb0 < 2 { (2, true) } else { (rb0, sb0) };
        let r = ra.max(rb);
        let s = if ra == rb { sa && sb } else if ra > rb { sa } else { sb };
        if r == 4 {
            Ty::Int(IntK::Long, s)
        } else {
            Ty::Int(IntK::Int, s)
        }
    }

    pub fn to_cond(&mut self, e: Expr) -> Expr {
        let e = self.rvalue(e);
        if matches!(e.ty, Ty::Struct(_)) {
            self.d.error(e.loc, "Pe711", "expression must have scalar type");
        }
        e
    }

    /// Convert an rvalue to type `to` (inserting a cast when the type changes).
    pub fn convert(&mut self, e: Expr, to: &Ty) -> Expr {
        let e = self.rvalue(e);
        if &e.ty == to || matches!(to, Ty::Struct(_) | Ty::Void | Ty::Array(..)) {
            return e;
        }
        let loc = e.loc;
        let r = self.mk(EK::Cast(Box::new(e)), to.clone(), loc);
        self.fold(r)
    }

    // ------------------------------------------------------------------ constant folding

    pub fn const_value(&self, e: &Expr) -> Option<i64> {
        let v = match &e.k {
            EK::Num(v) => *v,
            EK::Cast(x) => {
                if matches!(x.ty, Ty::Ptr(..)) && !matches!(e.ty, Ty::Ptr(..)) {
                    // (size_t)&((type *)0)->member
                    return self.addr_value(x).map(|v| self.truncate(v, &e.ty));
                }
                if matches!(x.ty, Ty::Float) && !matches!(e.ty, Ty::Float) {
                    // float constant converted to an integer: truncate toward zero
                    let f = self.fconst(x)?;
                    return Some(self.truncate(f.trunc() as i64, &e.ty));
                }
                if matches!(e.ty, Ty::Float) {
                    return None;
                }
                let v = self.const_value(x)?;
                return Some(self.truncate(v, &e.ty));
            }
            EK::Unary(op, x) => {
                let v = self.const_value(x)?;
                match op {
                    UOp::Neg => v.wrapping_neg(),
                    UOp::Not => (v == 0) as i64,
                    UOp::BitNot => !v,
                }
            }
            EK::Bin(op, a, b) => {
                let x = self.const_value(a)?;
                let y = self.const_value(b)?;
                let uns = (self.types.is_integer(&a.ty) && !self.types.is_signed(&a.ty)) || matches!(a.ty, Ty::Ptr(..));
                let xs = self.truncate(x, &a.ty);
                let ys = self.truncate(y, &b.ty);
                let ux = xs as u64 & mask(self.types.size(&a.ty));
                let uy = ys as u64 & mask(self.types.size(&b.ty));
                match op {
                    BOp::Add => x.wrapping_add(y),
                    BOp::Sub => x.wrapping_sub(y),
                    BOp::Mul => x.wrapping_mul(y),
                    BOp::Div => {
                        if y == 0 {
                            return None;
                        }
                        if uns { (ux / uy.max(1)) as i64 } else { xs.wrapping_div(ys) }
                    }
                    BOp::Mod => {
                        if y == 0 {
                            return None;
                        }
                        if uns { (ux % uy.max(1)) as i64 } else { xs.wrapping_rem(ys) }
                    }
                    BOp::Shl => x.wrapping_shl(y as u32),
                    BOp::Shr => {
                        if uns { (ux >> (y as u32 & 63)) as i64 } else { xs >> (y as u32 & 63) }
                    }
                    BOp::And => x & y,
                    BOp::Or => x | y,
                    BOp::Xor => x ^ y,
                    BOp::Eq => (xs == ys) as i64,
                    BOp::Ne => (xs != ys) as i64,
                    BOp::Lt => if uns { (ux < uy) as i64 } else { (xs < ys) as i64 },
                    BOp::Gt => if uns { (ux > uy) as i64 } else { (xs > ys) as i64 },
                    BOp::Le => if uns { (ux <= uy) as i64 } else { (xs <= ys) as i64 },
                    BOp::Ge => if uns { (ux >= uy) as i64 } else { (xs >= ys) as i64 },
                    BOp::LAnd => ((x != 0) && (y != 0)) as i64,
                    BOp::LOr => ((x != 0) || (y != 0)) as i64,
                }
            }
            EK::Cond(c, a, b) => {
                let c = self.const_value(c)?;
                if c != 0 { self.const_value(a)? } else { self.const_value(b)? }
            }
            EK::Comma(_, b) => self.const_value(b)?,
            _ => return None,
        };
        Some(self.truncate(v, &e.ty))
    }

    pub fn truncate(&self, v: i64, t: &Ty) -> i64 {
        match self.types.base(t) {
            Ty::Int(k, s) => {
                let bits = match k {
                    IntK::Char => 8,
                    IntK::Short | IntK::Int => 16,
                    _ => 32,
                };
                let m = (1i64 << bits) - 1;
                let u = v & m;
                if *s && (u >> (bits - 1)) & 1 == 1 {
                    u - (1i64 << bits)
                } else {
                    u
                }
            }
            Ty::Bool => (v != 0) as i64,
            Ty::Ptr(_, m) => v & ((1i64 << (8 * m.ptr_size())) - 1),
            _ => v,
        }
    }

    fn fold(&mut self, e: Expr) -> Expr {
        if matches!(e.k, EK::Num(_)) || !self.types.is_integer(&e.ty) {
            return e;
        }
        match self.const_value(&e) {
            Some(v) => Expr { k: EK::Num(v), ty: e.ty, loc: e.loc },
            None => e,
        }
    }
}

fn mask(size: u32) -> u64 {
    if size >= 8 {
        u64::MAX
    } else {
        (1u64 << (8 * size)) - 1
    }
}

impl<'d> Parser<'d> {
    /// Value of a constant expression evaluated in floating point.
    pub fn fconst(&self, e: &Expr) -> Option<f64> {
        match &e.k {
            EK::FNum(v) => Some(*v),
            EK::Num(v) => Some(if self.types.is_signed(&e.ty) { *v as f64 } else { (*v as u64) as f64 }),
            EK::Cast(x) => {
                if matches!(e.ty, Ty::Float) {
                    self.fconst(x)
                } else {
                    self.const_value(e).map(|v| v as f64)
                }
            }
            EK::Unary(UOp::Neg, x) => self.fconst(x).map(|v| -v),
            EK::Bin(op, a, b) => {
                let x = self.fconst(a)?;
                let y = self.fconst(b)?;
                match op {
                    BOp::Add => Some(x + y),
                    BOp::Sub => Some(x - y),
                    BOp::Mul => Some(x * y),
                    BOp::Div => Some(x / y),
                    _ => None,
                }
            }
            EK::Cond(c, a, b) => {
                let c = self.const_value(c)?;
                if c != 0 { self.fconst(a) } else { self.fconst(b) }
            }
            _ => None,
        }
    }
}

impl<'d> Parser<'d> {
    /// The numeric value of an address built from a constant pointer, such as
    /// `&((type *)0)->member`; `None` for addresses of real objects.
    pub fn addr_value(&self, e: &Expr) -> Option<i64> {
        match &e.k {
            EK::Num(v) => Some(*v),
            EK::Cast(x) => self.addr_value(x),
            EK::Addr(x) => self.lvalue_value(x),
            EK::Bin(BOp::Add, a, b) => Some(self.addr_value(a)? + self.const_value(b)?),
            EK::Bin(BOp::Sub, a, b) => Some(self.addr_value(a)? - self.const_value(b)?),
            _ => None,
        }
    }

    fn lvalue_value(&self, e: &Expr) -> Option<i64> {
        match &e.k {
            EK::Member(x, off, None) => Some(self.lvalue_value(x)? + *off as i64),
            EK::Deref(p) => self.addr_value(p),
            _ => None,
        }
    }
}
