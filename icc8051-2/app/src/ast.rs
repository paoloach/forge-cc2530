//! Types, symbols and the typed syntax tree.

use std::rc::Rc;

use crate::lex::Loc;

/// Memory attribute of an object or of what a pointer points to.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Mem {
    Data,
    Idata,
    Bdata,
    Pdata,
    Xdata,
    Ixdata,
    XdataRom,
    Generic,
    Code,
    Sfr,
    Bit,
}

impl Mem {
    /// Size of a pointer into this memory.
    pub fn ptr_size(self) -> u32 {
        match self {
            Mem::Data | Mem::Idata | Mem::Bdata | Mem::Pdata | Mem::Sfr | Mem::Bit => 1,
            Mem::Xdata | Mem::Ixdata | Mem::XdataRom | Mem::Code => 2,
            Mem::Generic => 3,
        }
    }
    /// Type byte of a generic pointer that points into this memory.
    pub fn generic_tag(self) -> u8 {
        match self {
            Mem::Data | Mem::Idata | Mem::Bdata | Mem::Sfr | Mem::Bit => 0x01,
            Mem::Code => 0x80,
            _ => 0x00,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum IntK {
    Char,
    Short,
    Int,
    Long,
    LongLong,
}

#[derive(Clone, Debug, PartialEq)]
pub struct FuncTy {
    pub ret: Ty,
    pub params: Vec<Ty>,
    pub variadic: bool,
    pub proto: bool,
    pub near: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Ty {
    Void,
    Bool,
    Int(IntK, bool),
    Float,
    Ptr(Box<Ty>, Mem),
    Array(Box<Ty>, Option<u32>),
    Func(Rc<FuncTy>),
    Struct(usize),
    Enum(usize),
}

#[derive(Clone, Debug)]
pub struct Member {
    pub name: String,
    pub ty: Ty,
    pub off: u32,
    /// Bit-field: (first bit, width).
    pub bits: Option<(u8, u8)>,
}

#[derive(Clone, Debug)]
pub struct StructDef {
    pub tag: Option<String>,
    pub is_union: bool,
    pub members: Vec<Member>,
    pub size: u32,
    pub complete: bool,
    /// A member is volatile (or holds a struct with a volatile member).
    pub has_volatile: bool,
}

#[derive(Clone, Debug)]
pub struct EnumDef {
    pub tag: Option<String>,
    pub base: Ty,
    pub complete: bool,
}

pub struct Types {
    pub structs: Vec<StructDef>,
    pub enums: Vec<EnumDef>,
    pub def_mem: Mem,
}

impl Types {
    pub fn size(&self, t: &Ty) -> u32 {
        match t {
            Ty::Void => 1,
            Ty::Bool => 1,
            Ty::Int(k, _) => match k {
                IntK::Char => 1,
                IntK::Short | IntK::Int => 2,
                IntK::Long | IntK::LongLong => 4,
            },
            Ty::Float => 4,
            Ty::Ptr(to, m) => {
                if matches!(**to, Ty::Func(_)) {
                    2
                } else {
                    m.ptr_size()
                }
            }
            Ty::Array(e, n) => self.size(e) * n.unwrap_or(0),
            Ty::Func(_) => 1,
            Ty::Struct(i) => self.structs[*i].size,
            Ty::Enum(i) => self.size(&self.enums[*i].base),
        }
    }
    /// The integer type an enum is stored as; other types unchanged.
    pub fn base<'a>(&'a self, t: &'a Ty) -> &'a Ty {
        match t {
            Ty::Enum(i) => &self.enums[*i].base,
            _ => t,
        }
    }
    pub fn is_signed(&self, t: &Ty) -> bool {
        matches!(self.base(t), Ty::Int(_, true) | Ty::Float)
    }
    pub fn is_integer(&self, t: &Ty) -> bool {
        matches!(self.base(t), Ty::Int(..) | Ty::Bool)
    }
    /// True when an object of type `t` holds something volatile (a volatile struct member).
    pub fn has_volatile(&self, t: &Ty) -> bool {
        match t {
            Ty::Struct(i) => self.structs[*i].has_volatile,
            Ty::Array(e, _) => self.has_volatile(e),
            _ => false,
        }
    }
    pub fn is_arith(&self, t: &Ty) -> bool {
        matches!(self.base(t), Ty::Int(..) | Ty::Bool | Ty::Float)
    }
    pub fn is_scalar(&self, t: &Ty) -> bool {
        matches!(self.base(t), Ty::Int(..) | Ty::Bool | Ty::Float | Ty::Ptr(..))
    }
    pub fn name(&self, t: &Ty) -> String {
        match t {
            Ty::Void => "void".into(),
            Ty::Bool => "_Bool".into(),
            Ty::Int(k, s) => {
                let b = match k {
                    IntK::Char => "char",
                    IntK::Short => "short",
                    IntK::Int => "int",
                    IntK::Long => "long",
                    IntK::LongLong => "long long",
                };
                if *s {
                    if *k == IntK::Char { "signed char".into() } else { b.into() }
                } else {
                    format!("unsigned {}", b)
                }
            }
            Ty::Float => "float".into(),
            Ty::Ptr(to, _) => format!("{} *", self.name(to)),
            Ty::Array(e, _) => format!("{}[]", self.name(e)),
            Ty::Func(_) => "function".into(),
            Ty::Struct(i) => {
                let s = &self.structs[*i];
                format!("{} {}", if s.is_union { "union" } else { "struct" }, s.tag.clone().unwrap_or_else(|| "<unnamed>".into()))
            }
            Ty::Enum(i) => format!("enum {}", self.enums[*i].tag.clone().unwrap_or_else(|| "<unnamed>".into())),
        }
    }
}

pub fn int_t() -> Ty {
    Ty::Int(IntK::Int, true)
}
pub fn uint_t() -> Ty {
    Ty::Int(IntK::Int, false)
}
pub fn uchar_t() -> Ty {
    Ty::Int(IntK::Char, false)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Storage {
    None,
    Extern,
    Static,
    Typedef,
    Auto,
    Register,
}

#[derive(Clone, Debug)]
pub enum InitItem {
    Bytes(Vec<u8>),
    /// Address of a global symbol or string literal (+offset), `size` bytes, generic tag when 3.
    Addr { target: AddrTarget, offset: i64, size: u32, tag: u8 },
}

#[derive(Clone, Debug, PartialEq)]
pub enum AddrTarget {
    Sym(usize),
    Str(usize),
    /// Address of a banked function: points to its relay.
    Relay(usize),
}

#[derive(Clone, Debug)]
pub struct Global {
    pub name: String,
    pub ty: Ty,
    pub storage: Storage,
    pub mem: Mem,
    pub is_const: bool,
    /// Declared volatile (the object itself, its type, or a member of its struct type).
    pub is_volatile: bool,
    pub defined: bool,
    pub tentative: bool,
    pub init: Option<Vec<InitItem>>,
    pub used: bool,
    pub at: Option<u32>,
    pub no_init: bool,
    /// `#pragma location="NAME"`: the segment the object or function goes into.
    pub segment: Option<String>,
    /// `__root`: linked even when nothing refers to it.
    pub root: bool,
    /// `#pragma required=x`: symbols linked together with this one.
    pub required: Vec<String>,
    pub is_func: bool,
    pub func_defined: bool,
    pub loc: Loc,
    pub decl_order: usize,
}

#[derive(Clone, Debug)]
pub struct Local {
    pub name: String,
    pub ty: Ty,
    pub is_param: bool,
    /// Declared volatile.
    pub is_volatile: bool,
    /// For `static` locals: the global that holds it.
    pub global: Option<usize>,
    /// Top-level initialized local declaration eligible for conservative debugging.
    pub debug_decl_line: Option<u32>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BOp {
    Add,
    Sub,
    Mul,
    Div,
    Mod,
    Shl,
    Shr,
    And,
    Or,
    Xor,
    Eq,
    Ne,
    Lt,
    Gt,
    Le,
    Ge,
    LAnd,
    LOr,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UOp {
    Neg,
    Not,
    BitNot,
}

#[derive(Clone, Debug)]
pub struct Expr {
    pub k: EK,
    pub ty: Ty,
    pub loc: Loc,
}

#[derive(Clone, Debug)]
pub enum EK {
    Num(i64),
    /// Floating-point constant (folded at compile time; no run-time floating point).
    FNum(f64),
    Str(usize),
    Global(usize),
    Local(usize),
    Unary(UOp, Box<Expr>),
    Bin(BOp, Box<Expr>, Box<Expr>),
    Assign(Option<BOp>, Box<Expr>, Box<Expr>),
    IncDec { pre: bool, inc: bool, e: Box<Expr>, step: i64 },
    Cond(Box<Expr>, Box<Expr>, Box<Expr>),
    Call(Box<Expr>, Vec<Expr>),
    Deref(Box<Expr>),
    Addr(Box<Expr>),
    /// Member of a struct lvalue: (struct expr, byte offset, bit-field).
    Member(Box<Expr>, u32, Option<(u8, u8)>),
    Cast(Box<Expr>),
    Comma(Box<Expr>, Box<Expr>),
    /// Statement-free intrinsic (`__no_operation`, `__disable_interrupt`...).
    Intrinsic(String, Vec<Expr>),
}

#[derive(Clone, Debug)]
pub enum Stmt {
    Expr(Expr),
    Block(Vec<Stmt>),
    If(Expr, Box<Stmt>, Option<Box<Stmt>>),
    While(Expr, Box<Stmt>),
    DoWhile(Box<Stmt>, Expr),
    For(Option<Expr>, Option<Expr>, Option<Expr>, Box<Stmt>),
    Switch(Expr, Box<Stmt>, Vec<(i64, usize)>, Option<usize>),
    /// Case/default label with its id in the enclosing switch.
    CaseLabel(usize),
    Break,
    Continue,
    Return(Option<Expr>),
    Goto(String),
    Label(String),
    /// A local declaration with an initializer list of (byte offset, expr) stores; `zero`
    /// clears the object first.
    Init(usize, Vec<(u32, Expr)>, bool),
    /// Marks the start of a source line, including its preprocessor file ID.
    Line(Loc),
    Empty,
}

#[derive(Clone, Copy, Debug)]
pub struct FuncOpt {
    pub level: u8,
    pub no_inline: bool,
    pub no_cross_call: bool,
}

impl Default for FuncOpt {
    fn default() -> Self {
        FuncOpt { level: 3, no_inline: false, no_cross_call: false }
    }
}

#[derive(Clone, Debug)]
pub struct Function {
    pub global: usize,
    pub params: Vec<usize>,
    pub locals: Vec<Local>,
    pub body: Stmt,
    pub start_line: u32,
    pub end_line: u32,
    pub is_static: bool,
    /// Interrupt vectors from `#pragma vector=...` (`__interrupt`).
    pub interrupt: Option<Vec<u32>>,
    pub opt: FuncOpt,
}
