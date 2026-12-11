//! Dataflow clean-up of one function's instructions: liveness over the whole function, then
//! dead definitions, redundant copies and copies through a temporary that dies. Only A, B, C,
//! DPTR, R0..R7 and the virtual registers are tracked. Memory reads and writes are never
//! removed or reordered; anything not understood reads and writes everything.

use std::collections::HashMap;

use crate::obj::{Cond, Item, RelKind, Reloc, Target};

type Set = u64;

const A: Set = 1 << 0;
const B: Set = 1 << 1;
const C: Set = 1 << 2;
const DPL: Set = 1 << 3;
const DPH: Set = 1 << 4;
const DPTR: Set = DPL | DPH;
const ALL: Set = !0;

const fn reg(n: u8) -> Set {
    1 << (5 + n)
}
const REGS: Set = 0xFF << 5;
const VREGS: Set = 0xFFFF_FFFF << 13;
fn vreg(n: u32) -> Set {
    if n < 32 { 1 << (13 + n) } else { 0 }
}

#[derive(Clone, PartialEq)]
enum Kind {
    A,
    R(u8),
    /// A tracked direct location: virtual register, B, DPL or DPH.
    Dir(Set),
    /// Any other direct address (SFR, variable in DATA): memory.
    Mem,
    Imm,
}

#[derive(Clone)]
struct Op {
    kind: Kind,
    text: String,
    byte: u8,
    reloc: Option<Reloc>,
}

impl Op {
    fn set(&self) -> Set {
        match self.kind {
            Kind::A => A,
            Kind::R(n) => reg(n),
            Kind::Dir(s) => s,
            Kind::Mem | Kind::Imm => 0,
        }
    }
    fn acc() -> Op {
        Op { kind: Kind::A, text: "A".into(), byte: 0xE0, reloc: None }
    }
    fn r(n: u8) -> Op {
        Op { kind: Kind::R(n), text: format!("R{}", n), byte: n, reloc: None }
    }
    /// Same location or same constant.
    fn key(&self) -> (u8, String) {
        match &self.kind {
            Kind::Imm => (0, self.text.clone()),
            _ => (1, self.text.clone()),
        }
    }
}

fn reloc_at(r: &Option<Reloc>, at: usize) -> Vec<Reloc> {
    r.iter().map(|r| Reloc { at, ..r.clone() }).collect()
}

/// The direct operand at byte position `at` of an instruction.
fn direct(bytes: &[u8], relocs: &[Reloc], at: usize, text: &str) -> Op {
    let reloc = relocs.iter().find(|r| r.at == at).cloned();
    let byte = bytes[at];
    // The registers of bank 0 written as direct addresses.
    if reloc.is_none() && byte < 8 {
        return Op { kind: Kind::R(byte), text: format!("R{}", byte), byte, reloc };
    }
    let kind = match &reloc {
        Some(r) => match &r.target {
            Target::Sym(s) if s.starts_with("?V") && s[2..].parse::<u32>().is_ok() => {
                let n = s[2..].parse::<u32>().unwrap() + r.addend as u32;
                if n < 32 { Kind::Dir(vreg(n)) } else { Kind::Mem }
            }
            _ => Kind::Mem,
        },
        None => match byte {
            0xE0 => Kind::A,
            0xF0 => Kind::Dir(B),
            0x82 => Kind::Dir(DPL),
            0x83 => Kind::Dir(DPH),
            _ => Kind::Mem,
        },
    };
    Op { kind, text: text.to_string(), byte, reloc }
}

fn immediate(bytes: &[u8], relocs: &[Reloc], at: usize, text: &str) -> Op {
    Op { kind: Kind::Imm, text: text.to_string(), byte: bytes[at], reloc: relocs.iter().find(|r| r.at == at).cloned() }
}

fn split(ops: &str) -> (&str, &str) {
    ops.split_once(',').unwrap_or((ops, ""))
}

/// `MOV dst,src` between tracked locations, memory directs and immediates.
fn as_mov(it: &Item) -> Option<(Op, Op)> {
    let Item::Ins { mnem, ops, bytes, relocs, comment: None } = it else { return None };
    if mnem != "MOV" {
        return None;
    }
    let (d, s) = split(ops);
    let o = bytes[0];
    Some(match o {
        0x74 => (Op::acc(), immediate(bytes, relocs, 1, s)),
        0xE8..=0xEF => (Op::acc(), Op::r(o & 7)),
        0xE5 => (Op::acc(), direct(bytes, relocs, 1, s)),
        0xF8..=0xFF => (Op::r(o & 7), Op::acc()),
        0x78..=0x7F => (Op::r(o & 7), immediate(bytes, relocs, 1, s)),
        0xA8..=0xAF => (Op::r(o & 7), direct(bytes, relocs, 1, s)),
        0xF5 => (direct(bytes, relocs, 1, d), Op::acc()),
        0x88..=0x8F => (direct(bytes, relocs, 1, d), Op::r(o & 7)),
        0x75 => (direct(bytes, relocs, 1, d), immediate(bytes, relocs, 2, s)),
        0x85 => (direct(bytes, relocs, 2, d), direct(bytes, relocs, 1, s)),
        _ => return None,
    })
}

fn ins(mnem: &str, ops: String, bytes: Vec<u8>, relocs: Vec<Reloc>) -> Item {
    Item::Ins { mnem: mnem.into(), ops, bytes, relocs, comment: None }
}

fn build_mov(d: &Op, s: &Op) -> Option<Item> {
    let text = format!("{},{}", d.text, s.text);
    let (bytes, relocs): (Vec<u8>, Vec<Reloc>) = match (&d.kind, &s.kind) {
        (Kind::A, Kind::Imm) => (vec![0x74, s.byte], reloc_at(&s.reloc, 1)),
        (Kind::A, Kind::R(n)) => (vec![0xE8 + n], vec![]),
        (Kind::A, Kind::Dir(_) | Kind::Mem) => (vec![0xE5, s.byte], reloc_at(&s.reloc, 1)),
        (Kind::R(m), Kind::A) => (vec![0xF8 + m], vec![]),
        (Kind::R(m), Kind::Imm) => (vec![0x78 + m, s.byte], reloc_at(&s.reloc, 1)),
        (Kind::R(m), Kind::Dir(_) | Kind::Mem) => (vec![0xA8 + m, s.byte], reloc_at(&s.reloc, 1)),
        (Kind::Dir(_) | Kind::Mem, Kind::A) => (vec![0xF5, d.byte], reloc_at(&d.reloc, 1)),
        (Kind::Dir(_) | Kind::Mem, Kind::R(n)) => (vec![0x88 + n, d.byte], reloc_at(&d.reloc, 1)),
        (Kind::Dir(_) | Kind::Mem, Kind::Imm) => {
            let mut r = reloc_at(&d.reloc, 1);
            r.extend(reloc_at(&s.reloc, 2));
            (vec![0x75, d.byte, s.byte], r)
        }
        (Kind::Dir(_) | Kind::Mem, Kind::Dir(_) | Kind::Mem) => {
            let mut r = reloc_at(&s.reloc, 1);
            r.extend(reloc_at(&d.reloc, 2));
            (vec![0x85, s.byte, d.byte], r)
        }
        _ => return None,
    };
    Some(ins("MOV", text, bytes, relocs))
}

/// `ADD/ADDC/SUBB/ORL/ANL/XRL A,src`: (opcode row, source).
fn as_alu(it: &Item) -> Option<(u8, String, Op)> {
    let Item::Ins { mnem, ops, bytes, relocs, comment: None } = it else { return None };
    let o = bytes[0];
    let row = o & 0xF0;
    if !matches!(row, 0x20 | 0x30 | 0x40 | 0x50 | 0x60 | 0x90) {
        return None;
    }
    let (d, s) = split(ops);
    if d != "A" {
        return None;
    }
    let src = match o & 0x0F {
        4 => immediate(bytes, relocs, 1, s),
        5 => direct(bytes, relocs, 1, s),
        8..=15 => Op::r(o & 7),
        _ => return None,
    };
    Some((row, mnem.clone(), src))
}

fn build_alu(row: u8, mnem: &str, s: &Op) -> Option<Item> {
    let text = format!("A,{}", s.text);
    Some(match s.kind {
        Kind::Imm => ins(mnem, text, vec![row | 4, s.byte], reloc_at(&s.reloc, 1)),
        Kind::R(n) => ins(mnem, text, vec![row | 8 | n], vec![]),
        Kind::Dir(_) => ins(mnem, text, vec![row | 5, s.byte], reloc_at(&s.reloc, 1)),
        _ => return None,
    })
}

#[derive(Clone, Copy, Default)]
struct Info {
    uses: Set,
    /// Overwritten for sure.
    defs: Set,
    /// Possibly changed (includes `defs`).
    clob: Set,
    /// No effect besides writing `defs`.
    pure: bool,
    /// Execution does not continue at the next instruction.
    stop: bool,
}

const OPAQUE: Info = Info { uses: ALL, defs: 0, clob: ALL, pure: false, stop: false };

thread_local!(static CALL_REGS: std::cell::RefCell<HashMap<String, Set>> = Default::default());

/// Record the parameter registers a direct call to `target` passes (bit n of `regs` is Rn).
pub fn set_call_regs(target: &str, regs: u8) {
    let set = (1..=5).filter(|n| regs & (1 << n) != 0).fold(0, |s, n| s | reg(n));
    CALL_REGS.with(|m| *m.borrow_mut().entry(target.to_string()).or_insert(0) |= set);
}

fn is_user_call(target: &str) -> bool {
    !target.starts_with('?') || (target.starts_with("??") && target.ends_with("::?relay"))
}

fn call_info(target: &str) -> Info {
    let params: Set = reg(1) | reg(2) | reg(3) | reg(4) | reg(5);
    let scratch: Set = A | B | C | reg(0) | params;
    if is_user_call(target) {
        // Callees read R1..R5 (and the xdata stack) and keep DPTR, R6, R7 and ?V: DPTR is
        // not read by the call, and stays live across it when used afterwards. (Calls through
        // a pointer take DPTR but go through ?CALL_IND, which is opaque.)
        let read = CALL_REGS.with(|m| m.borrow().get(target).copied()).unwrap_or(params);
        return Info { uses: read, defs: scratch, clob: scratch | DPTR, pure: false, stop: false };
    }
    match target {
        "?XSTACK_DISP0_8" | "?ALLOC_XSTACK8" => Info { uses: A, defs: A | DPTR | C, clob: A | DPTR | C, pure: false, stop: false },
        "?XSTACK_DISP100_8" => Info { uses: A, defs: A | C | reg(0) | reg(1), clob: A | C | reg(0) | reg(1), pure: false, stop: false },
        "?XSTACK_DISP101_8" => Info { uses: A, defs: A | C | reg(2) | reg(3), clob: A | C | reg(2) | reg(3), pure: false, stop: false },
        "?XSTACK_DISP102_8" => Info { uses: A, defs: A | C | reg(4) | reg(5), clob: A | C | reg(4) | reg(5), pure: false, stop: false },
        "?DEALLOC_XSTACK8" => Info { uses: A, defs: A, clob: A | C | DPTR | reg(0), pure: false, stop: false },
        "?XSTORE_R2345" => Info { uses: DPTR | reg(2) | reg(3) | reg(4) | reg(5), defs: 0, clob: A | C | DPTR, pure: false, stop: false },
        "?XLOAD_R2345" => Info { uses: DPTR, defs: reg(2) | reg(3) | reg(4) | reg(5), clob: reg(2) | reg(3) | reg(4) | reg(5) | A | C | DPTR, pure: false, stop: false },
        "?MOVE_LONG8_XDATA_XDATA" => {
            let d = A | DPTR | reg(4) | reg(5);
            Info { uses: A | DPTR | reg(4) | reg(5), defs: d, clob: d, pure: false, stop: false }
        }
        // The table follows the call; the routine restores R4 and returns to a case label.
        "?UC_SWITCH_SPARSE" => {
            let d = A | C | DPTR;
            Info { uses: A, defs: d, clob: d, pure: false, stop: true }
        }
        "?PUSH_XSTACK8_X_TWO" | "?PUSH_XSTACK8_X_FOUR" => {
            let d = A | C | DPTR;
            Info { uses: DPTR, defs: d, clob: d, pure: false, stop: false }
        }
        // From the runtime sources (8051/src/lib). The frame entry saves R6, R7 and the
        // virtual registers for the caller (read, so that no write to them moves above it)
        // and leaves R1..R5 alone; A = R7, R0, R6, DPTR and the carry change.
        "?BANKED_ENTER_XDATA" | "?FUNC_ENTER_XDATA" => {
            let d = A | C | reg(0) | reg(6) | DPTR;
            Info { uses: A | reg(6) | reg(7) | VREGS, defs: d, clob: d, pure: false, stop: false }
        }
        // Push A bytes from IDATA at R0 (virtual registers) onto the xdata stack.
        "?PUSH_XSTACK_I_ONE" | "?PUSH_XSTACK_I_TWO" | "?PUSH_XSTACK_I_THREE" | "?PUSH_XSTACK_I_FOUR" => {
            let d = A | C | reg(0) | DPTR;
            Info { uses: reg(0) | VREGS, defs: d, clob: d, pure: false, stop: false }
        }
        // R1:R0 / R3:R2: quotient in R1:R0, remainder in R3:R2; A, B and the carry change.
        "?US_DIV_MOD" | "?S_DIV_MOD" => {
            let d = A | B | C | reg(0) | reg(1) | reg(2) | reg(3);
            Info { uses: reg(0) | reg(1) | reg(2) | reg(3), defs: d, clob: d, pure: false, stop: false }
        }
        // R0/R1 point to two IDATA longs. The operations preserve R2..R5 (and R6/R7), but
        // their exact IDATA operands are not encoded in the call: conservatively read and
        // overwrite all virtual registers instead of making the whole call opaque.
        "?UL_DIV_MOD" | "?L_DIV_MOD" | "?L_MUL" if extended_r67_runtime(target) => {
            let d = A | B | C | reg(0) | reg(1) | VREGS;
            Info { uses: reg(0) | reg(1) | VREGS, defs: d, clob: d, pure: false, stop: false }
        }
        // Copy four bytes from XDATA at DPTR to IDATA at R0 (`iar_long.s51`): A, R0 and DPTR
        // change, nothing else. The IDATA bytes are not encoded in the call: conservatively
        // read and overwrite all virtual registers, like the routines above.
        "?L_MOV_X" if long_vreg_runtime() => {
            let d = A | reg(0) | DPTR | VREGS;
            Info { uses: reg(0) | DPTR | VREGS, defs: d, clob: d, pure: false, stop: false }
        }
        // Multiply the IDATA long at R0 by the byte in R1 (`iar_long.s51`): A, B, the carry
        // and R0 change; R1..R7 do not.
        "?L_MUL8" if long_vreg_runtime() => {
            let d = A | B | C | reg(0) | VREGS;
            Info { uses: reg(0) | reg(1) | VREGS, defs: d, clob: d, pure: false, stop: false }
        }
        // Add or subtract the IDATA long at R1 to/from the one at R0 (`iar_long.s51`): A, the
        // carry, R0 and R1 change (both end 3 bytes further); R2..R7, B and DPTR do not.
        "?L_ADD" | "?L_SUB" if long_add_runtime() => {
            let d = A | C | reg(0) | reg(1) | VREGS;
            Info { uses: reg(0) | reg(1) | VREGS, defs: d, clob: d, pure: false, stop: false }
        }
        // The IDATA long at R0 op= the XDATA long at DPTR (`iar_long.s51`): A, the carry
        // (unchanged by AND/IOR/XOR, listed anyway), R0 and DPTR change; R1..R7 and B do not.
        "?L_ADD_X" | "?L_SUB_X" | "?L_AND_X" | "?L_IOR_X" | "?L_XOR_X" if long_x_runtime() => {
            let d = A | C | reg(0) | DPTR | VREGS;
            Info { uses: reg(0) | DPTR | VREGS, defs: d, clob: d, pure: false, stop: false }
        }
        // A call through DPTR: like a call of a C function.
        "?CALL_IND" => Info { uses: params | DPTR, defs: scratch, clob: scratch | DPTR, pure: false, stop: false },
        _ => OPAQUE,
    }
}

thread_local!(static RET_REGS: std::cell::Cell<Option<Set>> = const { std::cell::Cell::new(None) });

const RET_ALL: Set = reg(1) | reg(2) | reg(3) | reg(4) | reg(5);

/// The registers the return value of the function being optimized leaves in, from its size
/// in bytes (0 for void; `None`: unknown, R1..R5). Set by the generator around the passes of
/// each function; `ICC_NOG2` keeps R1..R5 (G2 in HANDOFF_OTTIMIZZAZIONI.md).
pub fn set_ret_size(n: Option<u32>) {
    let set = match n {
        _ if std::env::var_os("ICC_NOG2").is_some() => None,
        Some(0) => Some(0),
        Some(1) => Some(reg(1)),
        Some(2) => Some(reg(2) | reg(3)),
        Some(3) => Some(reg(1) | reg(2) | reg(3)),
        Some(4) => Some(reg(2) | reg(3) | reg(4) | reg(5)),
        _ => None,
    };
    RET_REGS.with(|r| r.set(set));
}

/// Registers read by the function exit (the return value).
fn ret_regs() -> Set {
    RET_REGS.with(|r| r.get()).unwrap_or(RET_ALL)
}

fn info(it: &Item) -> Info {
    let none = Info { uses: 0, defs: 0, clob: 0, pure: false, stop: false };
    let (mnem, ops, bytes, comment) = match it {
        Item::Branch { cond, .. } => {
            let uses = match cond {
                Cond::Z | Cond::NZ => A,
                Cond::C | Cond::NC => C,
                Cond::Always => 0,
            };
            return Info { uses, stop: *cond == Cond::Always, ..none };
        }
        Item::Ins { mnem, ops, bytes, comment, .. } => (mnem.as_str(), ops.as_str(), bytes, comment),
        _ => return none,
    };
    if let Some(c) = comment {
        // A commented instruction is a banked call; an empty comment marks inline assembly.
        if c.is_empty() || mnem != "LCALL" {
            return OPAQUE;
        }
    }
    let o = bytes[0];
    if let Some((d, s)) = as_mov(it) {
        let memory = d.kind == Kind::Mem || s.kind == Kind::Mem;
        return Info { uses: s.set(), defs: d.set(), clob: d.set(), pure: !memory, stop: false };
    }
    if let Some((row, _, s)) = as_alu(it) {
        let carry_in = matches!(row, 0x30 | 0x90);
        let carry_out = matches!(row, 0x20 | 0x30 | 0x90);
        let defs = A | if carry_out { C } else { 0 };
        return Info { uses: A | s.set() | if carry_in { C } else { 0 }, defs, clob: defs, pure: s.kind != Kind::Mem, stop: false };
    }
    let unary = |uses: Set, defs: Set| Info { uses, defs, clob: defs, pure: true, stop: false };
    match (mnem, o) {
        ("MOVX", 0xE0) => Info { uses: DPTR, defs: A, clob: A, pure: false, stop: false },
        ("MOVX", 0xF0) => Info { uses: A | DPTR, ..none },
        ("MOVC", 0x93) => unary(A | DPTR, A),
        ("INC", 0xA3) => unary(DPTR, DPTR),
        ("MOV", 0x90) => unary(0, DPTR),
        ("CLR", 0xE4) => unary(0, A),
        ("SWAP", 0xC4) | ("RR", 0x03) | ("RL", 0x23) => unary(A, A),
        ("CPL", 0xF4) => unary(A, A),
        ("RLC", 0x33) | ("RRC", 0x13) => unary(A | C, A | C),
        ("CLR", 0xC3) | ("SETB", 0xD3) => unary(0, C),
        ("CPL", 0xB3) => unary(C, C),
        ("INC", 0x04) | ("DEC", 0x14) => unary(A, A),
        ("INC" | "DEC", 0x08..=0x0F | 0x18..=0x1F) => unary(reg(o & 7), reg(o & 7)),
        ("INC" | "DEC", 0x05 | 0x15) => {
            let relocs = match it { Item::Ins { relocs, .. } => relocs.as_slice(), _ => &[] };
            let d = direct(bytes, relocs, 1, ops);
            Info { uses: d.set(), defs: d.set(), clob: d.set(), pure: d.kind != Kind::Mem, stop: false }
        }
        ("MUL", 0xA4) | ("DIV", 0x84) => unary(A | B, A | B | C),
        ("XCH", 0xC8..=0xCF) => unary(A | reg(o & 7), A | reg(o & 7)),
        ("PUSH", 0xC0) | ("POP", 0xD0) => {
            let relocs = match it { Item::Ins { relocs, .. } => relocs.as_slice(), _ => &[] };
            let d = direct(bytes, relocs, 1, ops);
            if o == 0xC0 {
                Info { uses: d.set(), ..none }
            } else {
                Info { defs: d.set(), clob: d.set(), ..none }
            }
        }
        ("LCALL", 0x12) => match it {
            Item::Ins { relocs, .. } => match relocs.first().map(|r| &r.target) {
                Some(Target::Sym(s)) => call_info(s),
                _ => OPAQUE,
            },
            _ => OPAQUE,
        },
        // The epilogue: the return value (R1..R5, or only its registers: `set_ret_size`) and
        // the count of saved registers (R7).
        ("LJMP", _) if ops == "?BANKED_LEAVE_XDATA" || ops == "?FUNC_LEAVE_XDATA" => Info { uses: ret_regs() | reg(7), stop: true, ..none },
        // End of an interrupt function: every register is restored from the frame, so only
        // the count of saved virtual registers (R7) is read.
        ("LJMP", _) if ops == "?INTERRUPT_LEAVE_XSP" => Info { uses: reg(7), stop: true, ..none },
        // Return of a function without frame.
        ("LJMP", _) if ops == "?BRET" => Info { uses: ret_regs() | DPTR, stop: true, ..none },
        ("RET", _) => Info { uses: ret_regs() | DPTR, stop: true, ..none },
        ("LJMP" | "RET" | "RETI", _) => Info { uses: ALL, stop: true, ..none },
        // Bit operations on SFRs (EA...) and into/out of the carry. Bits of B (and writes to
        // bits of A) are not tracked one by one.
        ("MOV" | "SETB" | "CLR", 0xA2 | 0x92 | 0xD2 | 0xC2) if bytes[1] & 0xF8 == 0xF0 => OPAQUE,
        ("MOV" | "SETB" | "CLR", 0x92 | 0xD2 | 0xC2) if bytes[1] & 0xF8 == 0xE0 => OPAQUE,
        ("MOV", 0xA2) => {
            if bytes[1] >= 0xE0 && bytes[1] <= 0xE7 {
                unary(A, C)
            } else {
                Info { defs: C, clob: C, ..none }
            }
        }
        ("MOV", 0x92) => Info { uses: C, ..none },
        ("SETB", 0xD2) | ("CLR", 0xC2) => none,
        ("NOP", 0x00) => none,
        _ => OPAQUE,
    }
}

struct Flow {
    info: Vec<Info>,
    live_out: Vec<Set>,
    /// A basic block starts at this item.
    leader: Vec<bool>,
}

fn analyze(items: &[Item]) -> Flow {
    analyze_with(items, false)
}

fn analyze_with(items: &[Item], for_compare: bool) -> Flow {
    let n = items.len();
    let mut labels = HashMap::new();
    let mut leader = vec![false; n + 1];
    for (i, it) in items.iter().enumerate() {
        if let Item::Label(l) = it {
            labels.insert(l.as_str(), i);
            leader[i] = true;
        }
    }
    let info: Vec<Info> = items.iter().map(if for_compare { compare_info } else { info }).collect();
    for (i, it) in items.iter().enumerate() {
        if matches!(it, Item::Branch { .. }) || info[i].stop {
            leader[i + 1] = true;
        }
        // `DJNZ R0,$-n` jumps back n bytes inside straight code.
        if let Item::Ins { mnem, bytes, .. } = it {
            if mnem == "DJNZ" {
                let mut back = -(bytes[1] as i8) as i64 - 2;
                let mut j = i;
                while back > 0 && j > 0 {
                    j -= 1;
                    if let Item::Ins { bytes, .. } = &items[j] {
                        back -= bytes.len() as i64;
                    }
                }
                leader[j] = true;
                leader[i + 1] = true;
            }
        }
    }
    // `RRC A` + `MOV bit,C` with A dead afterwards uses A only: the carry it shifts into
    // A.7 goes nowhere. Index of the `MOV bit,C`.
    let to_bit: Vec<Option<usize>> = (0..n)
        .map(|i| {
            if for_compare || !matches!(&items[i], Item::Ins { bytes, .. } if bytes[..] == [0x13]) {
                return None;
            }
            let j = (i + 1..n).find(|&j| !matches!(items[j], Item::Line(_) | Item::Comment(_)))?;
            matches!(&items[j], Item::Ins { bytes, .. } if bytes.len() == 2 && bytes[0] == 0x92).then_some(j)
        })
        .collect();
    let mut live_in = vec![0 as Set; n + 1];
    let mut live_out = vec![0 as Set; n];
    loop {
        let mut changed = false;
        for i in (0..n).rev() {
            let x = &info[i];
            let mut out = if x.stop { 0 } else { live_in[i + 1] };
            if let Item::Branch { target, .. } = &items[i] {
                out |= labels.get(target.as_str()).map_or(ALL, |&t| live_in[t]);
            }
            for target in crate::obj::switch_sparse_targets(items, i) {
                out |= labels.get(target).map_or(ALL, |&t| live_in[t]);
            }
            let mut uses = x.uses;
            if to_bit[i].is_some_and(|j| live_out[j] & A == 0) {
                uses &= !C;
            }
            let inn = uses | (out & !x.defs);
            if out != live_out[i] || inn != live_in[i] {
                live_out[i] = out;
                live_in[i] = inn;
                changed = true;
            }
        }
        if !changed {
            break;
        }
    }
    Flow { info, live_out, leader }
}

/// Treat PSW reads (including parity) as reads of A and C. A C call may preserve either
/// scratch value, so don't assume it kills a subsequent explicit read of those registers.
fn compare_info(it: &Item) -> Info {
    let mut x = info(it);
    if let Item::Ins { bytes, relocs, ops, .. } = it {
        let psw = |at| bytes.get(at) == Some(&0xd0) && !relocs.iter().any(|r| r.at == at);
        match bytes[0] {
            0x05 | 0x15 | 0x25 | 0x35 | 0x45 | 0x55 | 0x65 | 0x95 | 0xa6..=0xaf | 0xc0 | 0xe5 if psw(1) => {
                x.uses |= A | C;
            }
            0x85 if psw(1) => x.uses |= A | C,
            0xa2 if (0xd0..=0xd7).contains(&bytes[1]) => x.uses |= A | C,
            0x12 if relocs.first().is_some_and(|r| matches!(&r.target, Target::Sym(s) if is_user_call(s) || s == "?CALL_IND")) => {
                x.defs &= !(A | C);
            }
            // These generated epilogues have the same register inputs as ordinary returns,
            // with A additionally holding the frame size for the variant that frees locals.
            0x02 if ops.starts_with("?ICC_LEAVE_") || ops.starts_with("?ICC_POPDPTR_") => x.uses &= !(A | C),
            0x02 if ops.starts_with("?ICC_FREE_") => x.uses &= !C,
            _ => {}
        }
    }
    x
}

/// Adjacent `XRL A,#k` and zero/nonzero branches where neither successor reads A or C.
/// Keep parts with fixed relative offsets or inline control transfer untouched.
pub(crate) fn compare_branches(items: &[Item]) -> Option<Vec<Option<u8>>> {
    let eligible = |pair: &[Item]| match (&pair[0], &pair[1]) {
        (Item::Ins { bytes, relocs, comment: None, .. }, Item::Branch { cond: Cond::Z | Cond::NZ, .. })
            if bytes.len() == 2 && bytes[0] == 0x64 && relocs.is_empty() => Some(bytes[1]),
        _ => None,
    };
    if !items.windows(2).any(|pair| eligible(pair).is_some()) || items.iter().any(|it| {
        matches!(it, Item::Ins { mnem, comment, .. } if matches!(mnem.as_str(),
            "DJNZ" | "CJNE" | "SJMP" | "AJMP" | "JB" | "JNB" | "JBC" | "JZ" | "JNZ" | "JC" | "JNC" | "JMP")
            || mnem != "NOP" && comment.as_deref() == Some(""))
    }) {
        return None;
    }
    let flow = analyze_with(items, true);
    let pairs = items.windows(2).enumerate().map(|(i, pair)| {
        if flow.live_out[i + 1] & (A | C) == 0 { eligible(pair) } else { None }
    });
    // Index by branch, so layout can look ahead from its XRL to decide if that shrinks away.
    Some(std::iter::once(None).chain(pairs).collect())
}

fn is_code(it: &Item) -> bool {
    matches!(it, Item::Ins { .. } | Item::Branch { .. })
}

fn size(it: &Item) -> usize {
    match it {
        Item::Ins { bytes, .. } => bytes.len(),
        _ => 0,
    }
}

/// Delete definitions nobody reads.
fn dead(items: &mut Vec<Item>) -> bool {
    let f = analyze(items);
    let mut keep = vec![true; items.len()];
    for i in 0..items.len() {
        let x = &f.info[i];
        if matches!(items[i], Item::Ins { .. }) && x.pure && x.defs != 0 && x.defs & f.live_out[i] == 0 {
            keep[i] = false;
        }
    }
    let before = items.len();
    let mut k = 0;
    items.retain(|_| {
        k += 1;
        keep[k - 1]
    });
    items.len() != before
}

/// Delete copies of a value the destination already holds (value numbering per basic block).
fn redundant(items: &mut Vec<Item>) -> bool {
    let f = analyze(items);
    let mut keep = vec![true; items.len()];
    let mut val: HashMap<Set, u32> = HashMap::new();
    let mut consts: HashMap<String, u32> = HashMap::new();
    let mut next = 1u32;
    for i in 0..items.len() {
        if f.leader[i] {
            val.clear();
        }
        if !is_code(&items[i]) {
            continue;
        }
        if let Some((d, s)) = as_mov(&items[i]) {
            if d.kind != Kind::Mem && s.kind != Kind::Mem {
                let source = if s.kind == Kind::Imm {
                    *consts.entry(s.text.clone()).or_insert_with(|| {
                        next += 1;
                        next
                    })
                } else {
                    *val.entry(s.set()).or_insert_with(|| {
                        next += 1;
                        next
                    })
                };
                if val.get(&d.set()) == Some(&source) {
                    keep[i] = false;
                } else {
                    val.insert(d.set(), source);
                }
                continue;
            }
        }
        let clob = f.info[i].clob;
        val.retain(|&k, _| k & clob == 0);
    }
    let before = items.len();
    let mut k = 0;
    items.retain(|_| {
        k += 1;
        keep[k - 1]
    });
    items.len() != before
}

/// Copies through a temporary that dies:
/// `MOV x,s ... op y,x`  ->  `op y,s`      (x dead after the second, s unchanged between)
/// `MOV x,s ... MOV y,x` ->  `MOV y,s ...` (x dead after the second, y untouched between)
/// A removed instruction, until the end of the pass.
fn blank(items: &mut [Item], f: &mut Flow, i: usize) {
    items[i] = Item::Dir(String::new());
    f.info[i] = info(&items[i]);
}

/// `grown` holds the locations that earlier changes of this pass may have kept alive longer
/// than the pass's analysis says.
fn coalesce_one(items: &mut [Item], f: &mut Flow, i: usize, grown: &mut Set) -> bool {
    let Some((x, s)) = as_mov(&items[i]) else { return false };
    if x.kind == Kind::Mem || x.kind == Kind::Imm || x.key() == s.key() {
        return false;
    }
    let xs = x.set();
    if xs & *grown != 0 {
        return false;
    }
    // The first instruction after `i` that touches x, in the same block.
    let mut between: Set = 0;
    let mut touched: Set = 0;
    let mut memory_write = false;
    let mut j = i + 1;
    loop {
        if j >= items.len() || f.leader[j] {
            return false;
        }
        if is_code(&items[j]) {
            if f.info[j].uses & xs != 0 {
                break;
            }
            if f.info[j].clob & xs != 0 || f.info[j].stop {
                return false;
            }
            between |= f.info[j].clob;
            touched |= f.info[j].uses | f.info[j].clob;
            memory_write |= !f.info[j].pure;
        }
        j += 1;
    }
    if f.live_out[j] & xs != 0 {
        return false;
    }
    let source_stable = match s.kind {
        Kind::Imm => true,
        Kind::Mem => false,
        _ => between & s.set() == 0,
    };
    // A copy of memory (SFR, DATA variable) moves only to the very next instruction.
    let mem_adjacent = s.kind == Kind::Mem && j == i + 1;
    let _ = memory_write;
    let old = size(&items[i]) + size(&items[j]);
    if source_stable || mem_adjacent {
        let new = if let Some((y, from)) = as_mov(&items[j]) {
            if from.set() == xs && from.kind != Kind::Imm && !(y.kind == Kind::Mem && s.kind == Kind::Mem) {
                if y.key() == s.key() { Some(None) } else { build_mov(&y, &s).map(Some) }
            } else {
                None
            }
        } else if let Some((row, mnem, from)) = as_alu(&items[j]) {
            // ALU A,x with x not the accumulator itself.
            if from.set() == xs && x.kind != Kind::A && s.kind != Kind::Mem && s.kind != Kind::A {
                build_alu(row, &mnem, &s).map(Some)
            } else {
                None
            }
        } else {
            None
        };
        match new {
            Some(Some(it)) if size(&it) < old => {
                items[j] = it;
                f.info[j] = info(&items[j]);
                blank(items, f, i);
                *grown |= s.set();
                return true;
            }
            Some(None) => {
                blank(items, f, j);
                blank(items, f, i);
                *grown |= s.set();
                return true;
            }
            _ => {}
        }
    }
    // Destination renaming.
    let Some((y, from)) = as_mov(&items[j]) else { return false };
    if from.set() != xs || from.kind == Kind::Imm || y.kind == Kind::Mem || y.kind == Kind::Imm || y.set() & touched != 0 || y.set() & xs != 0 {
        return false;
    }
    let new = if y.key() == s.key() { None } else { match build_mov(&y, &s) { Some(it) => Some(it), None => return false } };
    match new {
        Some(it) => {
            if size(&it) >= old {
                return false;
            }
            // y == s would change meaning if y were read between; `touched` excludes it.
            items[i] = it;
            f.info[i] = info(&items[i]);
            blank(items, f, j);
            *grown |= y.set();
        }
        None => return false,
    }
    true
}

fn coalesce(items: &mut Vec<Item>) -> bool {
    let mut any = false;
    loop {
        let mut f = analyze(items);
        let mut grown: Set = 0;
        let mut changed = false;
        for i in 0..items.len() {
            changed |= coalesce_one(items, &mut f, i, &mut grown);
        }
        if !changed {
            return any;
        }
        items.retain(|i| !matches!(i, Item::Dir(s) if s.is_empty()));
        any = true;
    }
}

fn extended_r67_runtime(target: &str) -> bool {
    std::env::var("ICC_NOR67RUNTIME").is_err()
        && matches!(target, "?US_DIV_MOD" | "?S_DIV_MOD" | "?UL_DIV_MOD" | "?L_DIV_MOD" | "?L_MUL")
}

/// `?L_MOV_X`, emitted by the 32-bit operations on virtual registers (`ICC_NOLONGVREG` off).
pub fn long_vreg_runtime() -> bool {
    std::env::var_os("ICC_NOLONGVREG").is_none()
}

/// `?L_ADD`/`?L_SUB` on 32-bit areas (`ICC_NOLONGADD` off).
pub fn long_add_runtime() -> bool {
    long_vreg_runtime() && std::env::var_os("ICC_NOLONGADD").is_none()
}

/// `?L_ADD_X`... described precisely (with `?L_ADD` on areas; `ICC_LONGADD_NOXINFO` keeps them
/// opaque).
pub fn long_x_runtime() -> bool {
    long_add_runtime() && std::env::var_os("ICC_LONGADD_NOXINFO").is_none()
}

/// Runtime routines that leave R6 and R7 alone.
fn keeps_r67(target: &str) -> bool {
    matches!(target, "?XSTACK_DISP0_8" | "?ALLOC_XSTACK8" | "?DEALLOC_XSTACK8" | "?XLOAD_R2345" | "?XSTORE_R2345" | "?BANKED_ENTER_XDATA" | "?FUNC_ENTER_XDATA" | "?INTERRUPT_ENTER_XSP" | "?UC_SWITCH_SPARSE")
        || target.starts_with("?PUSH_XSTACK_I")
        || extended_r67_runtime(target)
        || (matches!(target, "?L_MOV_X" | "?L_MUL8") && long_vreg_runtime())
        || (matches!(target, "?L_ADD" | "?L_SUB") && long_add_runtime())
        || (matches!(target, "?L_ADD_X" | "?L_SUB_X" | "?L_AND_X" | "?L_IOR_X" | "?L_XOR_X") && long_x_runtime())
}

/// Keep the two most used virtual-register bytes in R6 and R7 instead, as the original does:
/// every access gets shorter. The frame helpers save and restore R6 and R7.
pub fn use_r6_r7(items: &mut [Item]) {
    let vnum = |r: &Reloc| match &r.target {
        Target::Sym(s) if s.starts_with("?V") => s[2..].parse::<u32>().ok().map(|n| n + r.addend as u32),
        _ => None,
    };
    let mut uses = [0u32; 32];
    let mut blocked = [false; 32];
    for it in items.iter() {
        let Item::Ins { mnem, ops, bytes, relocs, comment } = it else { continue };
        if matches!(comment, Some(c) if c.is_empty()) {
            return; // inline assembly may use anything
        }
        if ops.split(',').any(|o| o == "R6") || (ops.split(',').any(|o| o == "R7") && !items_is_leave_count(mnem, ops)) {
            return;
        }
        if mnem == "LCALL" {
            if let Some(Target::Sym(s)) = relocs.first().map(|r| &r.target) {
                let user = !s.starts_with('?') || s.starts_with("??");
                if !user && !keeps_r67(s) {
                    return;
                }
            }
        }
        // `MOV R0,#?Vn`: the address is handed to a routine that reads up to 4 bytes.
        let address = mnem == "MOV" && matches!(bytes[0], 0x78 | 0x79) && !relocs.is_empty();
        for r in relocs {
            if let Some(n) = vnum(r) {
                if n < 32 {
                    if address {
                        for k in n..(n + 4).min(32) {
                            blocked[k as usize] = true;
                        }
                    } else {
                        uses[n as usize] += 1;
                    }
                }
            }
        }
    }
    let mut order: Vec<usize> = (0..32).filter(|&n| uses[n] > 1 && !blocked[n]).collect();
    order.sort_by_key(|&n| (std::cmp::Reverse(uses[n]), n));
    order.truncate(2);
    if order.is_empty() {
        return;
    }
    // Keep the byte order of a pair (low in R6).
    order.sort_unstable();
    let target = |n: u32| order.iter().position(|&x| x as u32 == n).map(|i| 6 + i as u8);
    for it in items.iter_mut() {
        let Item::Ins { mnem, ops, bytes, relocs, .. } = it else { continue };
        let hit = |at: usize| relocs.iter().find(|r| r.at == at).and_then(vnum).and_then(target);
        let (h1, h2) = (hit(1), hit(2));
        if h1.is_none() && h2.is_none() {
            continue;
        }
        let (d, s) = {
            let (d, s) = split(ops);
            (d.to_string(), s.to_string())
        };
        let o = bytes[0];
        let others = |at: usize| -> Vec<Reloc> { relocs.iter().filter(|r| r.at == at).cloned().collect() };
        let new = match (o, h1, h2) {
            (0xE5, Some(r), _) => (mnem.clone(), format!("A,R{}", r), vec![0xE8 + r], vec![]),
            (0xF5, Some(r), _) => (mnem.clone(), format!("R{},A", r), vec![0xF8 + r], vec![]),
            (0xA8..=0xAF, Some(r), _) => (mnem.clone(), format!("{},0x{:x}", d, r), vec![o, r], vec![]),
            (0x88..=0x8F, Some(r), _) => (mnem.clone(), format!("0x{:x},{}", r, s), vec![o, r], vec![]),
            (0x75, Some(r), _) => {
                let rel: Vec<Reloc> = others(2).into_iter().map(|mut x| { x.at = 1; x }).collect();
                (mnem.clone(), format!("R{},{}", r, s), vec![0x78 + r, bytes[2]], rel)
            }
            // MOV dst,src: byte 1 is the source, byte 2 the destination.
            (0x85, Some(src), Some(dst)) => (mnem.clone(), format!("0x{:x},R{}", dst, src), vec![0x88 + src, dst], vec![]),
            (0x85, Some(src), None) => {
                let rel: Vec<Reloc> = others(2).into_iter().map(|mut x| { x.at = 1; x }).collect();
                (mnem.clone(), format!("{},R{}", d, src), vec![0x88 + src, bytes[2]], rel)
            }
            (0x85, None, Some(dst)) => (mnem.clone(), format!("R{},{}", dst, s), vec![0xA8 + dst, bytes[1]], others(1)),
            (0x05, Some(r), _) => (mnem.clone(), format!("R{}", r), vec![0x08 + r], vec![]),
            (0x15, Some(r), _) => (mnem.clone(), format!("R{}", r), vec![0x18 + r], vec![]),
            (0x25 | 0x35 | 0x45 | 0x55 | 0x65 | 0x95, Some(r), _) => (mnem.clone(), format!("A,R{}", r), vec![(o & 0xF0) | 8 | r], vec![]),
            (0xC0 | 0xD0, Some(r), _) => (mnem.clone(), format!("0x{:x}", r), vec![o, r], vec![]),
            // Anything else keeps the virtual register: then nothing may be renamed.
            _ => unreachable!("unhandled use of a virtual register: {} {}", mnem, ops),
        };
        *it = Item::Ins { mnem: new.0, ops: new.1, bytes: new.2, relocs: new.3, comment: None };
    }
}

/// An instruction with its direct operands that name a renamed virtual register turned into
/// the register (`target` gives Rn for ?Vn): the register form where the 8051 has one
/// (`MOV A,Rn`, `ADD A,Rn`, `INC Rn`...), the register's direct address (bank 0) otherwise.
/// None when the instruction names no renamed register.
fn rename_vregs(it: &Item, target: &dyn Fn(u32) -> Option<u8>) -> Option<Item> {
    let Item::Ins { mnem, ops, bytes, relocs, .. } = it else { return None };
    let hit = |at: usize| relocs.iter().find(|r| r.at == at && r.addend == 0).and_then(vnum).and_then(target);
    let (h1, h2) = (hit(1), if bytes.len() > 2 { hit(2) } else { None });
    if h1.is_none() && h2.is_none() {
        return None;
    }
    let (d, s) = {
        let (d, s) = split(ops);
        (d.to_string(), s.to_string())
    };
    let o = bytes[0];
    let others = |at: usize| -> Vec<Reloc> { relocs.iter().filter(|r| r.at == at).cloned().collect() };
    let shifted = |at: usize| -> Vec<Reloc> { others(at).into_iter().map(|mut x| { x.at = 1; x }).collect() };
    let m = mnem.clone();
    let new = match (o, h1, h2) {
        (0xE5, Some(r), _) => (m, format!("A,R{}", r), vec![0xE8 + r], vec![]),
        (0xF5, Some(r), _) => (m, format!("R{},A", r), vec![0xF8 + r], vec![]),
        (0xA8..=0xAF, Some(r), _) => (m, format!("{},0x{:x}", d, r), vec![o, r], vec![]),
        (0x88..=0x8F, Some(r), _) => (m, format!("0x{:x},{}", r, s), vec![o, r], vec![]),
        (0x75, Some(r), _) => (m, format!("R{},{}", r, s), vec![0x78 + r, bytes[2]], shifted(2)),
        // MOV dst,src: byte 1 is the source, byte 2 the destination.
        (0x85, Some(src), Some(dst)) => (m, format!("0x{:x},R{}", dst, src), vec![0x88 + src, dst], vec![]),
        (0x85, Some(src), None) => (m, format!("{},R{}", d, src), vec![0x88 + src, bytes[2]], shifted(2)),
        (0x85, None, Some(dst)) => (m, format!("R{},{}", dst, s), vec![0xA8 + dst, bytes[1]], others(1)),
        (0x05, Some(r), _) => (m, format!("R{}", r), vec![0x08 + r], vec![]),
        (0x15, Some(r), _) => (m, format!("R{}", r), vec![0x18 + r], vec![]),
        (0x25 | 0x35 | 0x45 | 0x55 | 0x65 | 0x95, Some(r), _) => (m, format!("A,R{}", r), vec![(o & 0xF0) | 8 | r], vec![]),
        (0xC5, Some(r), _) => (m, format!("A,R{}", r), vec![0xC8 + r], vec![]),
        _ => {
            // Any other direct operand: the register's address.
            let mut b = bytes.clone();
            let mut text: Vec<String> = ops.split(',').map(String::from).collect();
            let mut rel = Vec::new();
            for r in relocs {
                match vnum(r).filter(|_| r.addend == 0).and_then(target) {
                    Some(k) => {
                        b[r.at] = k;
                        let name = format!("?V{}", vnum(r).unwrap());
                        for t in text.iter_mut() {
                            if t.trim() == name {
                                *t = format!("0x{:x}", k);
                            }
                        }
                    }
                    None => rel.push(r.clone()),
                }
            }
            (m, text.join(","), b, rel)
        }
    };
    Some(Item::Ins { mnem: new.0, ops: new.1, bytes: new.2, relocs: new.3, comment: None })
}

/// Register allocation, after code generation: a virtual register byte that can share one of
/// R0..R5 with nothing else that is alive at the same time is moved there, so that every
/// access is a register access (one byte shorter, often) and the frame saves less. Values
/// that live across a call stay where they are (calls take R0..R5). Interference is the
/// classic test on the liveness of `analyze`: one is written while the other is alive (a copy
/// between the two does not count), or both are alive on entry. Virtual registers whose
/// address is handed to a runtime routine (`MOV R0,#?Vn`), inline assembly, interrupt
/// functions and `DJNZ` loops (byte distances baked in) are left alone. `ICC_NOREGALLOC`
/// turns it off.
pub fn vregs_to_regs(items: &mut Vec<Item>) -> bool {
    if std::env::var("ICC_NOREGALLOC").is_ok() {
        return false;
    }
    let mut blocked = [false; 32];
    let mut refs = [0u32; 32];
    for (i, it) in items.iter().enumerate() {
        let Item::Ins { mnem, ops, bytes, relocs, comment } = it else { continue };
        if matches!(comment, Some(c) if c.is_empty()) || mnem == "DJNZ" {
            return false;
        }
        let address = ops.split(',').any(|o| o.trim().starts_with("#?V") || o.trim().starts_with("#(?V"));
        for r in relocs {
            let Some(n) = vnum(r) else { continue };
            if n >= 32 {
                return false;
            }
            if address || matches!(bytes[0], 0x78 | 0x79) || r.addend != 0 {
                let width = routine_width(items, i);
                for k in n.saturating_sub(r.addend as u32)..(n + width).min(32) {
                    blocked[k as usize] = true;
                }
            } else {
                refs[n as usize] += 1;
            }
        }
        // Text and relocations must agree.
        let named = ops.split(',').filter(|o| o.trim().starts_with("?V")).count();
        let relocated = relocs.iter().filter(|r| vnum(r).is_some()).count();
        if !address && named != relocated {
            if std::env::var("ICC_RADBG").is_ok() {
                eprintln!("RA: text/reloc mismatch at {} {}", mnem, ops);
            }
            return false;
        }
    }
    let cands: Vec<u32> = {
        let mut v: Vec<u32> = (0..32).filter(|&n| refs[n as usize] > 0 && !blocked[n as usize]).collect();
        v.sort_by_key(|&n| (std::cmp::Reverse(refs[n as usize]), n));
        v
    };
    if cands.is_empty() {
        return false;
    }
    // A virtual register byte the function never names: each web is tried there first.
    const SCRATCH: u32 = 31;
    if refs[SCRATCH as usize] > 0 || blocked[SCRATCH as usize] || items.iter().any(|it| matches!(it, Item::Ins { ops, .. } if ops.contains("?V31"))) {
        return false;
    }
    let mut changed = false;
    // Web by web after the whole register (`ICC_RAWEBS`): measured on Z-Stack, splitting
    // costs more than it saves, because registers that differ from one piece of code to the
    // next make code less alike for the cross calls.
    let per_web = std::env::var("ICC_RAWEBS").is_ok();
    for &n in &cands {
        let ws = webs(items, n);
        if ws.is_empty() {
            continue;
        }
        let mut all: Vec<usize> = ws.iter().flatten().copied().collect();
        all.sort_unstable();
        // First every web together, as one location; then, if allowed, web by web.
        let mut tries = vec![all];
        if per_web && ws.len() > 1 {
            tries.extend(ws);
        }
        let mut chosen: Option<u8> = None;
        for (t, web) in tries.into_iter().enumerate() {
            rename_vreg_at(items, &web, n, SCRATCH);
            let f = analyze(items);
            let k = free_register(items, &f, vreg(SCRATCH), &web, chosen);
            if k.is_none() && std::env::var("ICC_RASTAT").is_ok() {
                // why: alive across something that clobbers R0..R5 (a call), or only other values
                let x = vreg(SCRATCH);
                let across_call = (0..items.len()).any(|i| is_code(&items[i]) && f.live_out[i] & x != 0 && (f.info[i].clob & (reg(0) | reg(1) | reg(2) | reg(3) | reg(4) | reg(5))) == (reg(0) | reg(1) | reg(2) | reg(3) | reg(4) | reg(5)) && f.info[i].defs & x == 0);
                eprintln!("RASTAT {} {}", if across_call { "call" } else { "regs" }, web.len());
            }
            if std::env::var("ICC_RADBG").is_ok() {
                eprintln!("RA {:?} ?V{} web {:?} -> {:?}", items.first(), n, web, k);
            }
            match k {
                Some(k) => {
                    let target = |m: u32| if m == SCRATCH { Some(k) } else { None };
                    for &i in &web {
                        if let Some(new) = rename_vregs(&items[i], &target) {
                            // A copy of a register to itself goes.
                            items[i] = match as_mov(&new) {
                                Some((d, s)) if d.key() == s.key() && d.kind != Kind::Mem => Item::Dir(String::new()),
                                _ => new,
                            };
                        }
                    }
                    changed = true;
                    chosen = chosen.or(Some(k));
                    if t == 0 {
                        // the whole register moved
                        break;
                    }
                }
                None => rename_vreg_at(items, &web, SCRATCH, n),
            }
        }
    }
    items.retain(|i| !matches!(i, Item::Dir(s) if s.is_empty()));
    changed
}

// ------------------------------------------------------------------ recoloring

/// The register an Rn-form opcode names (low three bits).
fn rn_of(b: u8) -> Option<u8> {
    match b & 0xF8 {
        0x08 | 0x18 | 0x28 | 0x38 | 0x48 | 0x58 | 0x68 | 0x78 | 0x88 | 0x98 | 0xA8 | 0xC8 | 0xE8 | 0xF8 => Some(b & 7),
        _ => None,
    }
}

/// One value of a location: the instructions that name it, the points that define it, and
/// where it is alive (after each item).
struct Web {
    members: Vec<usize>,
    defs: Vec<usize>,
    live: Vec<bool>,
    /// Something that does not name it reads or writes it (a call's parameters, a routine,
    /// the function's entry): it cannot move.
    fixed: bool,
}

/// Webs of the location `x`; `names(i)` tells whether item i names x in a way that can be
/// renamed. Reaching definitions include a definition at the function's entry.
fn webs_of(items: &[Item], f: &Flow, x: Set, names: &dyn Fn(usize) -> bool) -> Option<Vec<Web>> {
    let len = items.len();
    let mut defs: Vec<usize> = (0..len).filter(|&i| is_code(&items[i]) && f.info[i].defs & x != 0).collect();
    let entry_id = defs.len();
    defs.push(usize::MAX); // the entry
    if defs.len() > 127 {
        return None;
    }
    let def_id: HashMap<usize, usize> = defs.iter().enumerate().filter(|(_, &i)| i != usize::MAX).map(|(k, &i)| (i, k)).collect();
    let mut labels = HashMap::new();
    for (i, it) in items.iter().enumerate() {
        if let Item::Label(l) = it {
            labels.insert(l.as_str(), i);
        }
    }
    let mut preds: Vec<Vec<usize>> = vec![Vec::new(); len];
    for i in 0..len {
        let fall = match &items[i] {
            Item::Branch { cond, target } => {
                preds[*labels.get(target.as_str())?].push(i);
                *cond != Cond::Always
            }
            _ => !(is_code(&items[i]) && f.info[i].stop),
        };
        for target in crate::obj::switch_sparse_targets(items, i) {
            preds[*labels.get(target)?].push(i);
        }
        if fall && i + 1 < len {
            preds[i + 1].push(i);
        }
    }
    let mut inn = vec![0u128; len];
    let mut out = vec![0u128; len];
    loop {
        let mut changed = false;
        for i in 0..len {
            let mut r = preds[i].iter().fold(0u128, |a, &p| a | out[p]);
            if i == 0 {
                r |= 1u128 << entry_id;
            }
            let o = match def_id.get(&i) {
                Some(&k) => 1u128 << k,
                None => r,
            };
            if r != inn[i] || o != out[i] {
                inn[i] = r;
                out[i] = o;
                changed = true;
            }
        }
        if !changed {
            break;
        }
    }
    let n = defs.len();
    let mut parent: Vec<usize> = (0..n).collect();
    fn find(p: &mut Vec<usize>, x: usize) -> usize {
        let mut x = x;
        while p[x] != x {
            p[x] = p[p[x]];
            x = p[x];
        }
        x
    }
    let mut fixed = vec![false; n];
    fixed[entry_id] = true;
    for i in 0..len {
        if !is_code(&items[i]) {
            continue;
        }
        let uses = f.info[i].uses & x != 0;
        let is_def = def_id.contains_key(&i);
        let touches = uses || is_def || f.info[i].clob & x != 0;
        if !touches {
            continue;
        }
        let reach: Vec<usize> = (0..n).filter(|&k| inn[i] >> k & 1 == 1).collect();
        if uses {
            for w in reach.windows(2) {
                let (a, b) = (find(&mut parent, w[0]), find(&mut parent, w[1]));
                parent[a] = b;
            }
            if let (Some(&k), Some(&d)) = (def_id.get(&i), reach.first()) {
                let (a, b) = (find(&mut parent, k), find(&mut parent, d));
                parent[a] = b;
            }
        }
        if !names(i) {
            if uses {
                for &d in &reach {
                    fixed[d] = true;
                }
            }
            if let Some(&k) = def_id.get(&i) {
                fixed[k] = true;
            }
        }
    }
    let mut groups: HashMap<usize, Web> = HashMap::new();
    for k in 0..n {
        let r = find(&mut parent, k);
        let w = groups.entry(r).or_insert_with(|| Web { members: Vec::new(), defs: Vec::new(), live: vec![false; len], fixed: false });
        w.fixed |= fixed[k];
        if defs[k] != usize::MAX {
            w.defs.push(defs[k]);
        }
    }
    // members and liveness
    let root_of_def: Vec<usize> = (0..n).map(|k| find(&mut parent, k)).collect();
    for i in 0..len {
        if f.live_out[i] & x != 0 {
            for k in 0..n {
                if out[i] >> k & 1 == 1 {
                    groups.get_mut(&root_of_def[k]).unwrap().live[i] = true;
                }
            }
        }
        if is_code(&items[i]) && names(i) {
            let k = match def_id.get(&i) {
                Some(&k) => Some(k),
                None => (0..n).find(|&k| inn[i] >> k & 1 == 1),
            };
            match k {
                Some(k) => groups.get_mut(&root_of_def[k]).unwrap().members.push(i),
                None => return None,
            }
        }
    }
    Some(groups.into_values().filter(|w| !w.members.is_empty() || !w.defs.is_empty() || w.fixed).collect())
}

fn webs_interfere(a: &Web, b: &Web) -> bool {
    a.defs.iter().any(|&i| b.live[i]) || b.defs.iter().any(|&i| a.live[i])
}

/// Rename register `from` to `to` in an Rn-form instruction.
fn rename_rn(it: &mut Item, from: u8, to: u8) {
    let Item::Ins { ops, bytes, .. } = it else { return };
    if rn_of(bytes[0]) == Some(from) {
        bytes[0] = (bytes[0] & 0xF8) | to;
        let old = format!("R{}", from);
        *ops = ops.split(',').map(|o| if o.trim() == old { format!("R{}", to) } else { o.to_string() }).collect::<Vec<_>>().join(",");
    }
}

/// Recoloring: a virtual register value that found no free register in R0..R5 because
/// generator temporaries hold them is given one anyway when those temporaries can move to
/// another register (each to one where nothing else lives meanwhile). Only Rn-form
/// instructions are renamed; values read or written implicitly (calls, routines, `@Ri`,
/// the function's entry) stay. Opt-in (`ICC_RECOLOR_EARLY`): on Z-Stack it saves about
/// 330 bytes without cross calls but costs about 390 with them (moved registers make code
/// less alike), and after the cross calls almost nothing is left to move.
pub fn recolor(items: &mut Vec<Item>) -> bool {
    if std::env::var("ICC_NORECOLOR").is_ok() {
        return false;
    }
    let mut blocked = [false; 32];
    let mut refs = [0u32; 32];
    for (i, it) in items.iter().enumerate() {
        let Item::Ins { mnem, ops, bytes, relocs, comment } = it else { continue };
        if matches!(comment, Some(c) if c.is_empty()) || mnem == "DJNZ" {
            return false;
        }
        let address = ops.split(',').any(|o| o.trim().starts_with("#?V") || o.trim().starts_with("#(?V"));
        for r in relocs {
            let Some(n) = vnum(r) else { continue };
            if n >= 32 {
                return false;
            }
            if address || matches!(bytes[0], 0x78 | 0x79) || r.addend != 0 {
                for k in n.saturating_sub(r.addend as u32)..(n + routine_width(items, i)).min(32) {
                    blocked[k as usize] = true;
                }
            } else {
                refs[n as usize] += 1;
            }
        }
    }
    let f = analyze(items);
    let len = items.len();
    // the physical registers' webs, and where they are clobbered without a definition
    let mut regs: Vec<Vec<Web>> = Vec::new();
    let mut clob: Vec<Vec<usize>> = Vec::new();
    for k in 0..6u8 {
        let names = |i: usize| matches!(&items[i], Item::Ins { bytes, relocs, comment: None, .. } if rn_of(bytes[0]) == Some(k) && relocs.is_empty() && !(bytes.len() > 1 && bytes[1] == k && matches!(bytes[0] & 0xF8, 0xA8 | 0x88)));
        let Some(w) = webs_of(items, &f, reg(k), &names) else { return false };
        regs.push(w);
        clob.push((0..len).filter(|&i| is_code(&items[i]) && f.info[i].clob & reg(k) != 0 && f.info[i].defs & reg(k) == 0).collect());
    }
    let mut changed = false;
    let mut cands: Vec<u32> = (0..32).filter(|&n| refs[n as usize] > 0 && !blocked[n as usize]).collect();
    cands.sort_by_key(|&n| (std::cmp::Reverse(refs[n as usize]), n));
    for n in cands {
        let names = |i: usize| matches!(&items[i], Item::Ins { relocs, .. } if relocs.iter().any(|r| r.addend == 0 && vnum(r) == Some(n)));
        let Some(vwebs) = webs_of(items, &f, vreg(n), &names) else { continue };
        for w in vwebs {
            if w.fixed || w.members.is_empty() {
                continue;
            }
            // every naming instruction must be renamable (`rename_vregs` knows it)
            for k in [4u8, 5, 0, 1, 2, 3] {
                if clob[k as usize].iter().any(|&i| w.live[i]) {
                    continue;
                }
                let obstacles: Vec<usize> = (0..regs[k as usize].len()).filter(|&j| webs_interfere(&w, &regs[k as usize][j])).collect();
                if obstacles.iter().any(|&j| regs[k as usize][j].fixed) {
                    continue;
                }
                // a new register for every obstacle
                let mut plan: Vec<(usize, u8)> = Vec::new();
                let mut ok = true;
                for &j in &obstacles {
                    let o = &regs[k as usize][j];
                    let dest = (0..6u8).filter(|&k2| k2 != k).find(|&k2| {
                        !clob[k2 as usize].iter().any(|&i| o.live[i])
                            && !regs[k2 as usize].iter().any(|r| webs_interfere(o, r))
                            && !plan.iter().any(|&(pj, pk)| pk == k2 && webs_interfere(o, &regs[k as usize][pj]))
                    });
                    match dest {
                        Some(k2) => plan.push((j, k2)),
                        None => {
                            ok = false;
                            break;
                        }
                    }
                }
                if !ok {
                    continue;
                }
                // apply: obstacles first, then the virtual register's value
                let mut moved: Vec<(usize, u8)> = plan.clone();
                moved.sort_by(|a, b| b.0.cmp(&a.0));
                for (j, k2) in moved {
                    let o = regs[k as usize].remove(j);
                    for &i in &o.members {
                        rename_rn(&mut items[i], k, k2);
                    }
                    regs[k2 as usize].push(o);
                }
                if std::env::var("ICC_RCDBG").is_ok() {
                    eprintln!("RC {:?} ?V{} members {:?} defs {:?} -> R{} moving {:?}", items.first(), n, w.members, w.defs, k, plan);
                }
                let target = |m: u32| if m == n { Some(k) } else { None };
                for &i in &w.members {
                    if let Some(new) = rename_vregs(&items[i], &target) {
                        items[i] = match as_mov(&new) {
                            Some((d, s)) if d.key() == s.key() && d.kind != Kind::Mem => Item::Dir(String::new()),
                            _ => new,
                        };
                    }
                }
                // its instructions may name the register by address: it does not move again
                regs[k as usize].push(Web { members: w.members.clone(), defs: w.defs.clone(), live: w.live.clone(), fixed: true });
                changed = true;
                break;
            }
        }
    }
    items.retain(|i| !matches!(i, Item::Dir(s) if s.is_empty()));
    changed
}

/// Rename the references to ?V`from` in the given instructions to ?V`to`.
fn rename_vreg_at(items: &mut [Item], at: &[usize], from: u32, to: u32) {
    let (old, new) = (format!("?V{}", from), format!("?V{}", to));
    for &i in at {
        let Item::Ins { ops, relocs, .. } = &mut items[i] else { continue };
        for r in relocs.iter_mut() {
            if r.addend == 0 && vnum(r) == Some(from) {
                r.target = Target::Sym(new.clone());
            }
        }
        *ops = ops.split(',').map(|o| if o.trim() == old { new.clone() } else { o.to_string() }).collect::<Vec<_>>().join(",");
    }
}

/// A register of R0..R5 that the value in `x` (one web, named in the instructions `web`) can
/// live in: nothing else is written to it while x is alive and x is not written while it is
/// alive (a copy between the two does not count), and they are not both alive on entry.
/// Registers the web is copied to or from come first: the copy then goes.
fn free_register(items: &[Item], f: &Flow, x: Set, web: &[usize], wanted: Option<u8>) -> Option<u8> {
    let n_items = items.len();
    let enter = (0..n_items).find(|&i| matches!(&items[i], Item::Ins { mnem, ops, .. } if mnem == "LCALL" && (ops == "?BANKED_ENTER_XDATA" || ops == "?FUNC_ENTER_XDATA")));
    let first = (0..n_items).find(|&i| is_code(&items[i]));
    let at_entry: Set = match (enter, first) {
        (Some(e), _) => f.live_out[e],
        (None, Some(i)) => f.info[i].uses | (f.live_out[i] & !f.info[i].defs),
        _ => 0,
    };
    let copy = |i: usize| -> Option<(Set, Set)> {
        let (d, s) = as_mov(&items[i])?;
        if matches!(d.kind, Kind::R(_) | Kind::Dir(_)) && matches!(s.kind, Kind::R(_) | Kind::Dir(_)) {
            Some((d.set(), s.set()))
        } else {
            None
        }
    };
    let interfere = |y: Set| -> bool {
        if at_entry & x != 0 && at_entry & y != 0 {
            return true;
        }
        for i in 0..n_items {
            if !is_code(&items[i]) {
                continue;
            }
            let w = f.info[i].clob | f.info[i].defs;
            if w & (x | y) == 0 {
                continue;
            }
            if let Some(c) = copy(i) {
                if c == (x, y) || c == (y, x) {
                    continue;
                }
            }
            if (w & x != 0 && f.live_out[i] & y != 0) || (w & y != 0 && f.live_out[i] & x != 0) {
                return true;
            }
        }
        false
    };
    let mut prefs: Vec<u8> = wanted.into_iter().collect();
    for &i in web {
        if let Some((d, s)) = copy(i) {
            for (a, b) in [(d, s), (s, d)] {
                if a == x {
                    if let Some(k) = (0..6u8).find(|&k| reg(k) == b) {
                        // (R6/R7 are tried after the scratch registers anyway)
                        if !prefs.contains(&k) {
                            prefs.push(k);
                        }
                    }
                }
            }
        }
    }
    for k in [4u8, 5, 0, 1, 2, 3] {
        if !prefs.contains(&k) {
            prefs.push(k);
        }
    }
    // R6 and R7 keep their value across calls and the frame entry saves them for the caller,
    // but `use_r6_r7` has already given them to the most used registers: sharing them further
    // measured worse on Z-Stack (opt-in, `ICC_RA67`).
    if enter.is_some() && std::env::var("ICC_RA67").is_ok() {
        prefs.extend([7u8, 6]);
    }
    prefs.into_iter().find(|&k| !interfere(reg(k)))
}

/// The webs of virtual register `n`: groups of the instructions naming it that must keep
/// the same location (a use joins every definition that reaches it). Webs whose value is
/// also read where the register is not named (an opaque instruction), or read without a
/// definition in the function, are left out.
fn webs(items: &[Item], n: u32) -> Vec<Vec<usize>> {
    let len = items.len();
    let vn = vreg(n);
    let infos: Vec<Info> = items.iter().map(info).collect();
    let names = |i: usize| matches!(&items[i], Item::Ins { relocs, .. } if relocs.iter().any(|r| r.addend == 0 && vnum(r) == Some(n)));
    let defs: Vec<usize> = (0..len).filter(|&i| is_code(&items[i]) && infos[i].defs & vn != 0).collect();
    if defs.is_empty() || defs.len() > 128 {
        return Vec::new();
    }
    let def_id: HashMap<usize, usize> = defs.iter().enumerate().map(|(k, &i)| (i, k)).collect();
    // control flow
    let mut labels = HashMap::new();
    for (i, it) in items.iter().enumerate() {
        if let Item::Label(l) = it {
            labels.insert(l.as_str(), i);
        }
    }
    let mut preds: Vec<Vec<usize>> = vec![Vec::new(); len + 1];
    for i in 0..len {
        let fall = match &items[i] {
            Item::Branch { cond, target } => {
                match labels.get(target.as_str()) {
                    Some(&t) => preds[t].push(i),
                    None => return Vec::new(),
                }
                *cond != Cond::Always
            }
            _ => !(is_code(&items[i]) && infos[i].stop),
        };
        for target in crate::obj::switch_sparse_targets(items, i) {
            match labels.get(target) {
                Some(&t) => preds[t].push(i),
                None => return Vec::new(),
            }
        }
        if fall && i + 1 < len {
            preds[i + 1].push(i);
        }
    }
    // reaching definitions (bit k: definition k)
    let mut inn = vec![0u128; len];
    let mut out = vec![0u128; len];
    loop {
        let mut changed = false;
        for i in 0..len {
            let r = preds[i].iter().fold(0u128, |a, &p| a | out[p]);
            let o = match def_id.get(&i) {
                Some(&k) => 1u128 << k,
                None => r,
            };
            if r != inn[i] || o != out[i] {
                inn[i] = r;
                out[i] = o;
                changed = true;
            }
        }
        if !changed {
            break;
        }
    }
    // union-find over definitions
    let mut parent: Vec<usize> = (0..defs.len()).collect();
    fn find(p: &mut Vec<usize>, x: usize) -> usize {
        let mut x = x;
        while p[x] != x {
            p[x] = p[p[x]];
            x = p[x];
        }
        x
    }
    let mut bad = vec![false; defs.len()];
    let mut orphan_named: Vec<usize> = Vec::new();
    for i in 0..len {
        if !is_code(&items[i]) || infos[i].uses & vn == 0 {
            continue;
        }
        let reach: Vec<usize> = (0..defs.len()).filter(|&k| inn[i] >> k & 1 == 1).collect();
        if let Some(&k) = def_id.get(&i) {
            // a read-modify-write: its definition is the same web as what it reads
            for &d in &reach {
                let (a, b) = (find(&mut parent, k), find(&mut parent, d));
                parent[a] = b;
            }
        }
        for w in reach.windows(2) {
            let (a, b) = (find(&mut parent, w[0]), find(&mut parent, w[1]));
            parent[a] = b;
        }
        if !names(i) {
            // read by something that does not name it (a call, an opaque routine)
            for &d in &reach {
                bad[d] = true;
            }
        }
        if reach.is_empty() && names(i) {
            orphan_named.push(i);
        }
    }
    let mut groups: HashMap<usize, Vec<usize>> = HashMap::new();
    let mut root_bad: HashMap<usize, bool> = HashMap::new();
    for k in 0..defs.len() {
        let r = find(&mut parent, k);
        *root_bad.entry(r).or_insert(false) |= bad[k];
    }
    for i in 0..len {
        if !is_code(&items[i]) || !names(i) {
            continue;
        }
        let k = match def_id.get(&i) {
            Some(&k) => k,
            None => match (0..defs.len()).find(|&k| inn[i] >> k & 1 == 1) {
                Some(k) => k,
                None => continue,
            },
        };
        let r = find(&mut parent, k);
        groups.entry(r).or_default().push(i);
    }
    // A web reached by a read without a definition cannot move.
    let _ = orphan_named;
    let mut v: Vec<(usize, Vec<usize>)> = groups.into_iter().filter(|(r, _)| !root_bad[r]).collect();
    v.sort_by_key(|(_, w)| w[0]);
    v.into_iter().map(|(_, w)| w).collect()
}

fn items_is_leave_count(mnem: &str, ops: &str) -> bool {
    mnem == "MOV" && ops.starts_with("R7,#")
}

/// `MOV A,x` + `ADDC A,#0`  ->  `CLR A` + `ADDC A,x` (one byte less for a direct x).
fn carry_add(items: &mut [Item]) {
    for i in 0..items.len().saturating_sub(1) {
        let Some((d, s)) = as_mov(&items[i]) else { continue };
        if d.kind != Kind::A || !matches!(s.kind, Kind::Dir(_)) {
            continue;
        }
        let Some((0x30, mnem, v)) = as_alu(&items[i + 1]) else { continue };
        if v.kind == Kind::Imm && v.byte == 0 && v.reloc.is_none() {
            if let Some(add) = build_alu(0x30, &mnem, &s) {
                items[i] = ins("CLR", "A".into(), vec![0xE4], vec![]);
                items[i + 1] = add;
            }
        }
    }
}

/// `LCALL ?XSTACK_DISP0_8` + `MOV R2,DPL` + `MOV R3,DPH` with DPTR not needed afterwards is
/// `LCALL ?XSTACK_DISP101_8` (and 100 for R0:R1, 102 for R4:R5): 4 bytes less.
/// Returns the externals the replacements need.
fn disp_pairs(items: &mut Vec<Item>) -> Vec<&'static str> {
    let mut used = Vec::new();
    let mut flow: Option<Flow> = None;
    let mut i = 0;
    while i + 2 < items.len() {
        let is_disp = matches!(&items[i], Item::Ins { mnem, ops, .. } if mnem == "LCALL" && ops == "?XSTACK_DISP0_8");
        if !is_disp {
            i += 1;
            continue;
        }
        let pair = match (as_mov(&items[i + 1]), as_mov(&items[i + 2])) {
            (Some((d1, s1)), Some((d2, s2))) if s1.set() == DPL && s2.set() == DPH => match (d1.kind, d2.kind) {
                (Kind::R(0), Kind::R(1)) => Some("?XSTACK_DISP100_8"),
                (Kind::R(2), Kind::R(3)) => Some("?XSTACK_DISP101_8"),
                (Kind::R(4), Kind::R(5)) => Some("?XSTACK_DISP102_8"),
                _ => None,
            },
            _ => None,
        };
        if let Some(name) = pair {
            // Replacing only removes reads of DPTR, so an analysis done once stays safe.
            let f = flow.get_or_insert_with(|| analyze(items));
            // The routines leave DPTR alone and A holding the high byte.
            if f.live_out[i + 2] & (DPTR | A | C) == 0 {
                items[i] = ins("LCALL", name.into(), vec![0x12, 0, 0], vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(name.into()), addend: 0 }]);
                items.drain(i + 1..i + 3);
                flow = None;
                used.push(name);
            }
        }
        i += 1;
    }
    used
}

/// `A=0; ADD A,#lo; MOV DPL,A; A=0; ADDC A,#hi; MOV DPH,A` (the address of `XREG(k)`, a
/// constant offset from address 0) is `MOV DPTR,#hilo` when A is dead after. The sequence
/// leaves the carry clear: `CLR C` keeps that when the carry may be read.
fn const_dptr(items: &mut Vec<Item>) {
    let f = analyze(items);
    let raw = |it: &Item, b: &[u8]| matches!(it, Item::Ins { bytes, relocs, comment: None, .. } if relocs.is_empty() && bytes[..] == *b);
    let zero = |it: &Item| raw(it, &[0xE4]) || raw(it, &[0x74, 0]);
    let imm = |it: &Item, op: u8| match it {
        Item::Ins { bytes, relocs, comment: None, .. } if relocs.is_empty() && bytes.len() == 2 && bytes[0] == op => Some(bytes[1]),
        _ => None,
    };
    let mut found: Vec<(usize, usize, u8, u8, Option<u8>, bool)> = Vec::new();
    for s in 0..items.len().saturating_sub(5) {
        let (Some(lo), Some(hi)) = (imm(&items[s + 1], 0x24), imm(&items[s + 4], 0x34)) else { continue };
        if !(zero(&items[s]) && raw(&items[s + 2], &[0xF5, 0x82]) && zero(&items[s + 3])) {
            continue;
        }
        // `MOV DPH,A`, or the same through a register: `MOV Rn,A` + `MOV DPH,Rn`.
        let (end, via) = if raw(&items[s + 5], &[0xF5, 0x83]) {
            (s + 6, None)
        } else {
            let n = match &items[s + 5] {
                Item::Ins { bytes, comment: None, .. } if bytes.len() == 1 && bytes[0] & 0xF8 == 0xF8 => bytes[0] & 7,
                _ => continue,
            };
            if s + 6 >= items.len() || !raw(&items[s + 6], &[0x88 + n, 0x83]) {
                continue;
            }
            (s + 7, Some(n))
        };
        if f.live_out[end - 1] & A != 0 {
            continue;
        }
        found.push((s, end, hi, lo, via.filter(|&n| f.live_out[end - 1] & reg(n) != 0), f.live_out[end - 1] & C != 0));
    }
    for &(s, end, hi, lo, via, carry) in found.iter().rev() {
        let mut repl = vec![ins("MOV", format!("DPTR,#0x{:x}", (hi as u32) << 8 | lo as u32), vec![0x90, hi, lo], vec![])];
        if let Some(n) = via {
            repl.push(ins("MOV", format!("R{},#0x{:x}", n, hi), vec![0x78 + n, hi], vec![]));
        }
        if carry {
            repl.push(ins("CLR", "C".into(), vec![0xC3], vec![]));
        }
        items.splice(s..end, repl);
    }
}

/// Around an inlined body, keep DPTR when the code after it still reads the value it had
/// before (a call would have preserved it). Removes the markers.
pub fn keep_dptr(items: &mut Vec<Item>) {
    while let Some(end) = items.iter().position(|i| matches!(i, Item::Comment(c) if c.starts_with("; icc-inline-end "))) {
        let Item::Comment(c) = &items[end] else { return };
        let wanted = c.replace("-end ", "-begin ");
        let Some(begin) = items.iter().position(|i| matches!(i, Item::Comment(x) if *x == wanted)) else { return };
        if analyze(items).live_out[end] & DPTR != 0 {
            let stack = |m: &str, op: u8, name: &str, at: u8| ins(m, name.into(), vec![op, at], vec![]);
            items.splice(end..=end, [stack("POP", 0xD0, "DPH", 0x83), stack("POP", 0xD0, "DPL", 0x82)]);
            items.splice(begin..=begin, [stack("PUSH", 0xC0, "DPL", 0x82), stack("PUSH", 0xC0, "DPH", 0x83)]);
        } else {
            items.remove(end);
            items.remove(begin);
        }
    }
}

/// An interrupt function that calls nothing and has no frame saves only what it writes, on
/// the hardware stack, and returns with `RETI` (`PUSH A` is already there). False, leaving
/// the code alone, when any instruction's effects are not fully known.
pub fn leaf_isr(items: &mut Vec<Item>) -> bool {
    let lcall = |it: &Item, to: &str| matches!(it, Item::Ins { mnem, ops, .. } if mnem == "LCALL" && ops == to);
    let before = |items: &[Item], from: usize| (0..from).rev().find(|&i| matches!(items[i], Item::Ins { .. }));
    let Some(enter) = items.iter().position(|i| lcall(i, "?INTERRUPT_ENTER_XSP")) else { return false };
    let leaves: Vec<usize> = (0..items.len())
        .filter(|&i| matches!(&items[i], Item::Ins { mnem, ops, .. } if mnem == "LJMP" && ops == "?INTERRUPT_LEAVE_XSP"))
        .collect();
    let [leave] = leaves[..] else { return false };
    let (Some(size), Some(count)) = (before(items, enter), before(items, leave)) else { return false };
    let is_op = |it: &Item, op: u8| matches!(it, Item::Ins { bytes, .. } if bytes.len() == 2 && bytes[0] == op);
    if !is_op(&items[size], 0x74) || !is_op(&items[count], 0x7F) || count + 1 != leave {
        return false;
    }
    let mut written: Set = 0;
    let mut vregs: HashMap<u32, Reloc> = HashMap::new();
    for (i, it) in items.iter().enumerate() {
        if i == enter || i == size || i == count || i == leave {
            continue;
        }
        let Item::Ins { mnem, bytes, relocs, .. } = it else { continue };
        // The PUSH A of the entry.
        if i < enter && bytes[..] == [0xC0, 0xE0] {
            continue;
        }
        let x = info(it);
        let bit_write = matches!(bytes[0], 0x92 | 0xD2 | 0xC2 | 0xB2) && bytes.len() == 2 && bytes[1] < 0x80;
        if x.clob == ALL || x.stop || bit_write || matches!(mnem.as_str(), "LCALL" | "ACALL" | "PUSH" | "POP") {
            return false;
        }
        written |= x.clob;
        for r in relocs {
            if let Target::Sym(s) = &r.target {
                if let Some(n) = s.strip_prefix("?V").and_then(|n| n.parse::<u32>().ok()) {
                    vregs.insert(n + r.addend as u32, r.clone());
                }
            }
        }
    }
    // (name, direct address, relocation) of everything to save besides A.
    let mut save: Vec<(String, u8, Vec<Reloc>)> = vec![("PSW".into(), 0xD0, vec![])];
    for (set, name, at) in [(B, "B", 0xF0u8), (DPL, "DPL", 0x82), (DPH, "DPH", 0x83)] {
        if written & set != 0 {
            save.push((name.into(), at, vec![]));
        }
    }
    for n in 0..8u8 {
        if written & reg(n) != 0 {
            save.push((format!("0x{:x}", n), n, vec![]));
        }
    }
    for n in 0..32u32 {
        if written & vreg(n) != 0 {
            let Some(r) = vregs.get(&n) else { return false };
            save.push((format!("?V{}", n), 0, vec![Reloc { at: 1, ..r.clone() }]));
        }
    }
    let mut exit: Vec<Item> = save.iter().rev().map(|(name, at, r)| ins("POP", name.clone(), vec![0xD0, *at], r.clone())).collect();
    exit.push(ins("POP", "A".into(), vec![0xD0, 0xE0], vec![]));
    exit.push(ins("RETI", String::new(), vec![0x32], vec![]));
    items.splice(count..=leave, exit);
    let entry: Vec<Item> = save.iter().map(|(name, at, r)| ins("PUSH", name.clone(), vec![0xC0, *at], r.clone())).collect();
    items.splice(size..=enter, entry);
    items.retain(|i| !matches!(i, Item::Comment(c) if c.starts_with("; Saved register size") || c.starts_with("; Auto size")));
    true
}

/// The virtual register number a relocation names.
fn vnum(r: &Reloc) -> Option<u32> {
    match &r.target {
        Target::Sym(s) => s.strip_prefix("?V").and_then(|n| n.parse::<u32>().ok()).map(|n| n + r.addend as u32),
        _ => None,
    }
}

/// Bytes the routine reads or writes through the address in `MOV R0,#?Vn` (at item `i`).
fn routine_width(items: &[Item], i: usize) -> u32 {
    for it in items[i + 1..].iter().filter(|it| is_code(it)).take(4) {
        let Item::Ins { mnem, ops, .. } = it else { break };
        if mnem == "LCALL" || mnem == "LJMP" {
            return match ops.as_str() {
                "?PUSH_XSTACK_I_ONE" => 1,
                "?PUSH_XSTACK_I_TWO" => 2,
                "?PUSH_XSTACK_I_THREE" => 3,
                _ => 4,
            };
        }
    }
    4
}

/// Renumber the virtual registers still referenced to ?V0, ?V1... keeping their order, so
/// the frame saves no more than it has to. `limit` is the number allocated. Returns how many
/// are left, or None, changing nothing, when not every reference can be seen.
pub fn compact_vregs(items: &mut [Item], limit: u32) -> Option<u32> {
    // `?V3` or `#?V3`, with the prefix.
    let operand = |o: &str| -> Option<(bool, u32)> {
        let (hash, o) = match o.strip_prefix('#') {
            Some(rest) => (true, rest),
            None => (false, o),
        };
        o.strip_prefix("?V")?.parse::<u32>().ok().map(|n| (hash, n))
    };
    let limit = limit.min(32);
    let mut used = [false; 32];
    for (i, it) in items.iter().enumerate() {
        let Item::Ins { ops, bytes, relocs, comment, .. } = it else { continue };
        // Inline assembly may name any register.
        if matches!(comment, Some(c) if c.is_empty()) {
            return None;
        }
        // Text and relocations must agree, so that both can be rewritten.
        let mut named: Vec<u32> = ops.split(',').filter_map(|o| operand(o).map(|x| x.1)).collect();
        let mut relocated: Vec<u32> = relocs.iter().filter_map(vnum).collect();
        named.sort_unstable();
        relocated.sort_unstable();
        if named != relocated || relocs.iter().any(|r| r.addend != 0 && vnum(r).is_some()) {
            return None;
        }
        for n in relocated {
            if n >= limit {
                return None;
            }
            // `MOV R0,#?Vn` and `MOV R1,#?Vn` hand the address of up to 4 bytes to a routine.
            let width = if matches!(bytes[0], 0x78 | 0x79) { routine_width(items, i) } else { 1 };
            for k in n..(n + width).min(limit) {
                used[k as usize] = true;
            }
        }
    }
    let mut map = [0u32; 32];
    let mut count = 0;
    for k in 0..32 {
        if used[k] {
            map[k] = count;
            count += 1;
        }
    }
    for it in items.iter_mut() {
        let Item::Ins { ops, relocs, .. } = it else { continue };
        if !relocs.iter().any(|r| vnum(r).is_some()) {
            continue;
        }
        for r in relocs.iter_mut() {
            if let Some(n) = vnum(r) {
                r.target = Target::Sym(format!("?V{}", map[n as usize]));
            }
        }
        *ops = ops
            .split(',')
            .map(|o| match operand(o) {
                Some((hash, n)) => format!("{}?V{}", if hash { "#" } else { "" }, map[n as usize]),
                None => o.to_string(),
            })
            .collect::<Vec<_>>()
            .join(",");
    }
    Some(count)
}

/// A byte value known by name.
#[derive(Clone, Copy, PartialEq)]
enum Byte {
    /// Some value, told apart by number.
    Id(u32),
    K(u8),
    /// Low byte of value x plus a constant.
    Lo(u32, u8),
    /// High byte of (y:x) plus a constant.
    Hi(u32, u32, u16),
}

#[derive(Clone, PartialEq)]
enum Base {
    /// The 16-bit value made of two byte values (low, high).
    Pair(u32, u32),
    Abs,
    Symbol(String),
}

fn pointer(lo: Byte, hi: Byte) -> Option<(Base, u16)> {
    use Byte::*;
    match (lo, hi) {
        (Id(x), Id(y)) => Some((Base::Pair(x, y), 0)),
        (K(a), K(b)) => Some((Base::Abs, u16::from_le_bytes([a, b]))),
        (Lo(x, c), Hi(x2, y, add)) if x == x2 && add as u8 == c => Some((Base::Pair(x, y), add)),
        (Id(x), Hi(x2, y, add)) if x == x2 && add as u8 == 0 => Some((Base::Pair(x, y), add)),
        (Lo(x, 0), Id(y)) => Some((Base::Pair(x, y), 0)),
        _ => None,
    }
}

/// What the registers and DPTR hold, along straight code. Indexed like the bits of `Set`.
#[derive(Clone)]
struct Track {
    val: [Byte; 45],
    /// The carry is that of adding the constant to value x.
    carry: Option<(u32, u8)>,
    dptr: Option<(Base, u16)>,
    next: u32,
}

impl Track {
    fn new() -> Track {
        let mut t = Track { val: [Byte::K(0); 45], carry: None, dptr: None, next: 0 };
        t.reset();
        t
    }
    fn fresh(&mut self) -> Byte {
        self.next += 1;
        Byte::Id(self.next)
    }
    fn clobber(&mut self, set: Set) {
        for i in 0..self.val.len() {
            if set & (1 << i) != 0 {
                self.val[i] = self.fresh();
            }
        }
        if set & C != 0 {
            self.carry = None;
        }
        if set & DPTR != 0 {
            self.dptr = None;
        }
    }
    fn reset(&mut self) {
        self.clobber(ALL);
    }
    fn value(&mut self, o: &Op) -> Byte {
        match o.kind {
            Kind::Imm if o.reloc.is_none() => Byte::K(o.byte),
            Kind::Imm | Kind::Mem => self.fresh(),
            _ if o.set() == 0 => self.fresh(),
            _ => self.val[o.set().trailing_zeros() as usize],
        }
    }
    fn step(&mut self, it: &Item) {
        let x = info(it);
        let Item::Ins { bytes, relocs, comment: None, .. } = it else {
            self.clobber(x.clob);
            return;
        };
        if let Some((d, s)) = as_mov(it) {
            if d.kind == Kind::Mem || d.set() == 0 {
                // An SFR write may be to PSW.
                self.carry = None;
                return;
            }
            let v = self.value(&s);
            self.val[d.set().trailing_zeros() as usize] = v;
            if d.set() & DPTR != 0 {
                self.dptr = pointer(self.val[3], self.val[4]);
            }
            return;
        }
        match bytes[0] {
            // INC DPTR
            0xA3 => {
                if let Some((_, off)) = &mut self.dptr {
                    *off = off.wrapping_add(1);
                }
                self.val[3] = self.fresh();
                self.val[4] = self.fresh();
                return;
            }
            // MOV DPTR,#data16
            0x90 => {
                let imm = u16::from_be_bytes([bytes[1], bytes[2]]);
                self.dptr = match relocs.first() {
                    None => Some((Base::Abs, imm)),
                    Some(Reloc { target: Target::Sym(s), addend, .. }) => Some((Base::Symbol(s.clone()), imm.wrapping_add(*addend as u16))),
                    _ => None,
                };
                self.val[3] = self.fresh();
                self.val[4] = self.fresh();
                return;
            }
            // CLR A
            0xE4 => {
                self.val[0] = Byte::K(0);
                return;
            }
            _ => {}
        }
        if let Some((row @ (0x20 | 0x30), _, s)) = as_alu(it) {
            use Byte::*;
            let src = self.value(&s);
            let a = self.val[0];
            if row == 0x20 {
                let sum = match (a, src) {
                    (Id(v), K(c)) | (K(c), Id(v)) | (Lo(v, 0), K(c)) | (K(c), Lo(v, 0)) => Some((v, c)),
                    _ => None,
                };
                self.carry = sum;
                self.val[0] = match sum {
                    Some((v, c)) => Lo(v, c),
                    None => self.fresh(),
                };
            } else {
                let sum = match (a, src, self.carry) {
                    (Id(y), K(d), Some((v, c))) | (K(d), Id(y), Some((v, c))) => Some(Hi(v, y, u16::from_le_bytes([c, d]))),
                    _ => None,
                };
                self.carry = None;
                self.val[0] = match sum {
                    Some(v) => v,
                    None => self.fresh(),
                };
            }
            return;
        }
        self.clobber(x.clob);
    }
}

/// Only computes an address: writes nothing but A, the carry and DPTR, and reads no memory.
fn address_only(it: &Item) -> bool {
    let Item::Ins { bytes, comment: None, .. } = it else { return false };
    if matches!(bytes[0], 0xA3 | 0x90 | 0xE4) {
        return true;
    }
    if let Some((d, s)) = as_mov(it) {
        return d.kind != Kind::Mem && d.set() != 0 && d.set() & !(A | DPTR) == 0 && s.kind != Kind::Mem;
    }
    matches!(as_alu(it), Some((0x20 | 0x30, _, s)) if s.kind != Kind::Mem)
}

/// Where DPTR already holds an address at or just below the one about to be computed, step
/// it with INC DPTR instead, as the original does for the fields of a structure.
pub fn dptr_step(items: &mut Vec<Item>) {
    // Removing bytes would break relative jumps counted by hand; only DJNZ loops are known.
    let by_hand = items.iter().any(|i| match i {
        Item::Ins { mnem, ops, comment, .. } => matches!(comment, Some(c) if c.is_empty()) || (ops.contains('$') && mnem != "DJNZ"),
        _ => false,
    });
    if by_hand {
        return;
    }
    let f = analyze(items);
    let n = items.len();
    let mut frozen = vec![false; n];
    let mut join = vec![false; n + 1];
    for i in 0..n {
        let Item::Ins { mnem, bytes, .. } = &items[i] else { continue };
        if mnem != "DJNZ" {
            continue;
        }
        let mut back = -(bytes[bytes.len() - 1] as i8) as i64 - bytes.len() as i64;
        let mut j = i;
        while back > 0 && j > 0 {
            j -= 1;
            back -= size(&items[j]) as i64;
        }
        frozen[j..=i].iter_mut().for_each(|x| *x = true);
        join[j] = true;
        join[i + 1] = true;
    }
    let mut t = Track::new();
    // (first item, last item, INC DPTR count)
    let mut found: Vec<(usize, usize, u16)> = Vec::new();
    let mut i = 0;
    while i < n {
        if join[i] || matches!(items[i], Item::Label(_)) {
            t.reset();
        }
        if !frozen[i] && address_only(&items[i]) {
            if let Some((base, off)) = t.dptr.clone() {
                let mut u = t.clone();
                let (mut bytes, mut written) = (0usize, 0 as Set);
                let mut best: Option<(usize, u16, usize, Track)> = None;
                let mut j = i;
                while j < n && !frozen[j] {
                    if matches!(items[j], Item::Line(_) | Item::Comment(_)) {
                        j += 1;
                        continue;
                    }
                    if !address_only(&items[j]) {
                        break;
                    }
                    u.step(&items[j]);
                    bytes += size(&items[j]);
                    written |= info(&items[j]).clob;
                    if let Some((b, o)) = &u.dptr {
                        let d = o.wrapping_sub(off);
                        if *b == base && (d as usize) < bytes && f.live_out[j] & written & (A | C) == 0 {
                            let saved = bytes - d as usize;
                            if best.as_ref().map_or(true, |x| saved >= x.2) {
                                best = Some((j, d, saved, u.clone()));
                            }
                        }
                    }
                    j += 1;
                }
                if let Some((end, d, _, mut after)) = best {
                    found.push((i, end, d));
                    // DPTR is as computed; A and the carry are not, but nothing reads them.
                    let dptr = after.dptr.clone();
                    after.clobber(A | C | DPTR);
                    after.dptr = dptr;
                    t = after;
                    i = end + 1;
                    continue;
                }
            }
        }
        t.step(&items[i]);
        if f.info[i].stop {
            t.reset();
        }
        i += 1;
    }
    for &(s, e, d) in found.iter().rev() {
        let mut repl: Vec<Item> = items[s..e].iter().filter(|it| !is_code(it)).cloned().collect();
        repl.extend((0..d).map(|_| ins("INC", "DPTR".into(), vec![0xA3], vec![])));
        items.splice(s..=e, repl);
    }
}

/// Instructions that do nothing (`ICC_NOPEEPNOOP` disables the pass):
/// - `ORL A,#0`, `XRL A,#0`, `ANL A,#0xFF`: A, C, AC and OV stay as they are, and the parity
///   flag P is computed by the hardware from A at every cycle, so nothing else changes. They
///   come from copies folded into `ORL A,Rn` (the zero high byte of `events & 1` tested as an
///   int) and from byte-wise operations with a constant whose byte is the identity;
/// - `ADD A,#0`: A is unchanged, C is cleared (AC and OV too: the generated code never reads
///   them, and functions with inline assembly are left alone). Removed when C is dead; when the
///   next reader of C in the same block is an `ADDC` (16-bit additions of a constant whose low
///   byte is 0) that `ADDC` becomes an `ADD`; otherwise it becomes `CLR C` (one byte);
/// - `PUSH A ... POP A` with nothing in between that changes A, reads or writes memory (the
///   stack pointer is a memory direct), pushes, pops, calls or jumps: both go. The byte the
///   `PUSH` wrote above the stack pointer is garbage once popped. The 16-bit division (dividend
///   high byte saved around the load of R0) and the one-byte generic load leave these.
/// Items inside `DJNZ` loops are left alone (the loop distance is baked into the jump).
fn noops(items: &mut Vec<Item>) -> bool {
    if std::env::var_os("ICC_NOPEEPNOOP").is_some() {
        return false;
    }
    let f = analyze(items);
    let loops = crate::outline::in_loops(items);
    let asm = items.iter().any(|it| matches!(it, Item::Ins { comment: Some(c), .. } if c.is_empty()));
    let n = items.len();
    let plain = |i: usize| -> Option<&[u8]> {
        match &items[i] {
            Item::Ins { bytes, relocs, comment: None, .. } if relocs.is_empty() && !loops[i] => Some(bytes.as_slice()),
            _ => None,
        }
    };
    let mut drop = vec![false; n];
    let mut repl: Vec<(usize, Item)> = Vec::new();
    let mut i = 0;
    while i < n {
        let Some(b) = plain(i) else {
            i += 1;
            continue;
        };
        match b {
            [0x44, 0] | [0x64, 0] | [0x54, 0xFF] => drop[i] = true,
            [0x24, 0] if !asm => {
                if f.live_out[i] & C == 0 {
                    drop[i] = true;
                } else {
                    // The next reader of C, in the same block.
                    let mut j = i + 1;
                    let mut addc = None;
                    while j < n {
                        match &items[j] {
                            Item::Line(_) | Item::Comment(_) => {}
                            Item::Ins { .. } if !f.leader[j] => {
                                let x = &f.info[j];
                                if x.uses & C != 0 {
                                    if let (Some((0x30, _, s)), false) = (as_alu(&items[j]), loops[j]) {
                                        addc = build_alu(0x20, "ADD", &s);
                                    }
                                    break;
                                }
                                if x.clob & C != 0 || x.stop {
                                    break;
                                }
                            }
                            _ => break,
                        }
                        j += 1;
                    }
                    match addc {
                        Some(it) => {
                            drop[i] = true;
                            repl.push((j, it));
                        }
                        None => repl.push((i, ins("CLR", "C".into(), vec![0xC3], vec![]))),
                    }
                }
            }
            [0xC0, 0xE0] => {
                let mut j = i + 1;
                while j < n {
                    match &items[j] {
                        Item::Line(_) | Item::Comment(_) => {}
                        Item::Ins { bytes, .. } if !f.leader[j] && !loops[j] => {
                            if plain(j) == Some(&[0xD0, 0xE0]) {
                                drop[i] = true;
                                drop[j] = true;
                                break;
                            }
                            let x = &f.info[j];
                            // `MOVX @DPTR,A` writes XDATA, not the stack.
                            let movx_out = bytes[..] == [0xF0];
                            if (!x.pure && !movx_out) || x.stop || x.clob & A != 0 {
                                break;
                            }
                        }
                        _ => break,
                    }
                    j += 1;
                }
            }
            _ => {}
        }
        i += 1;
    }
    if !drop.iter().any(|&d| d) && repl.is_empty() {
        return false;
    }
    for (j, it) in repl {
        items[j] = it;
    }
    let mut k = 0;
    items.retain(|_| {
        k += 1;
        !drop[k - 1]
    });
    true
}

pub fn optimize(items: &mut Vec<Item>) -> Vec<&'static str> {
    let _ = (REGS, VREGS);
    for _ in 0..8 {
        let mut changed = redundant(items);
        changed |= dead(items);
        changed |= coalesce(items);
        changed |= noops(items);
        if !changed {
            break;
        }
    }
    const_dptr(items);
    if std::env::var("ICC_NOINCDEC").is_err() {
        inc_dec(items);
    }
    carry_add(items);
    disp_pairs(items)
}

/// `INC`/`DEC` (direct or register) of a location: R0..R7, a virtual register, B, DPL, DPH.
/// Memory directs (SFRs, DATA variables) are left alone: `INC P1` reads the port latch,
/// `MOV A,P1` the pins.
fn incdec_of(dec: bool, x: &Op) -> Option<Item> {
    let mnem = if dec { "DEC" } else { "INC" };
    Some(match &x.kind {
        Kind::R(n) => ins(mnem, x.text.clone(), vec![if dec { 0x18 } else { 0x08 } | n], vec![]),
        Kind::Dir(_) => ins(mnem, x.text.clone(), vec![if dec { 0x15 } else { 0x05 }, x.byte], reloc_at(&x.reloc, 1)),
        _ => return None,
    })
}

/// Increments and decrements by one, as the original writes them:
/// - `MOV A,x / ADD A,#1 / MOV x,A` -> `INC x` (`ADD A,#0xff` or `CLR C / SUBB A,#1` -> `DEC x`),
///   followed by `MOV A,x` when A is read afterwards;
/// - 16 bits x1:x0 + 1 (`ADD A,#1` then `ADDC A,#0` or `CLR A / ADDC A,x1`) ->
///   `INC x0 / MOV A,x0 / JNZ l / INC x1 / l:` (`INC DPTR` for DPH:DPL);
/// - 16 bits x1:x0 - 1 (`CLR C / SUBB A,#1` then `SUBB A,#0`) ->
///   `MOV A,x0 / JNZ l / DEC x1 / l: / DEC x0`.
/// The carry must not be read afterwards (nor A, for 16 bits). Functions with `DJNZ` loops
/// (byte distances baked in) are left alone.
fn inc_dec(items: &mut Vec<Item>) {
    if items.iter().any(|it| matches!(it, Item::Ins { mnem, .. } if mnem == "DJNZ")) {
        return;
    }
    let fname = match items.first() {
        Some(Item::Label(l)) => l.clone(),
        _ => return,
    };
    let f = analyze(items);
    let n = items.len();
    // The next instruction, None past a label (something may jump in between).
    let next = |i: usize| -> Option<usize> {
        let mut j = i + 1;
        while j < n {
            match &items[j] {
                Item::Ins { .. } | Item::Branch { .. } => return Some(j),
                Item::Label(_) => return None,
                _ => j += 1,
            }
        }
        None
    };
    let win = |i: usize, k: usize| -> Option<Vec<usize>> {
        let mut v = vec![i];
        while v.len() < k {
            v.push(next(*v.last().unwrap())?);
        }
        Some(v)
    };
    let imm = |o: &Op, b: u8| o.kind == Kind::Imm && o.reloc.is_none() && o.byte == b;
    let same = |a: &Op, b: &Op| a.kind == b.kind && a.text == b.text;
    let loc = |o: &Op| matches!(o.kind, Kind::R(_) | Kind::Dir(_));
    let bytes_are = |j: usize, b: &[u8]| matches!(&items[j], Item::Ins { bytes, comment: None, .. } if bytes[..] == *b);
    // A := x
    let load = |j: usize| as_mov(&items[j]).filter(|(d, s)| d.kind == Kind::A && loc(s)).map(|(_, s)| s);
    // x := A
    let store = |j: usize, x: &Op| as_mov(&items[j]).is_some_and(|(d, s)| s.kind == Kind::A && same(&d, x));
    let alu = |j: usize, row: u8| as_alu(&items[j]).filter(|(r, ..)| *r == row).map(|(_, _, s)| s);
    let dead = |j: usize, s: Set| f.live_out[j] & s == 0;

    let mut repl: Vec<(usize, usize, Vec<Item>)> = Vec::new();
    let mut labels = 0;
    let mut i = 0;
    while i < n {
        if !matches!(items[i], Item::Ins { .. }) {
            i += 1;
            continue;
        }
        let mut new_label = || {
            labels += 1;
            format!("??{}_inc{}", fname, labels)
        };
        let mut found: Option<(usize, Vec<Item>)> = None;
        // The 16-bit forms are opt-in (`ICC_INC16`): measured on Z-Stack they cost more than
        // the cross-called ADD/ADDC sequences they replace (the label also splits the block).
        let wide = std::env::var("ICC_INC16").is_ok();
        // 16-bit increment
        if let Some(w) = win(i, 6).filter(|_| wide) {
            if let Some(x0) = load(w[0]) {
                let hi = if let Some(x1) = load(w[3]) {
                    alu(w[4], 0x30).filter(|s| imm(s, 0)).map(|_| x1)
                } else if bytes_are(w[3], &[0xE4]) {
                    alu(w[4], 0x30).filter(loc)
                } else {
                    None
                };
                if let Some(x1) = hi {
                    if alu(w[1], 0x20).is_some_and(|s| imm(&s, 1)) && store(w[2], &x0) && store(w[5], &x1) && !same(&x0, &x1) && dead(w[5], A | C) {
                        let code = if x0.text == "DPL" && x1.text == "DPH" {
                            vec![ins("INC", "DPTR".into(), vec![0xA3], vec![])]
                        } else {
                            let l = new_label();
                            vec![
                                incdec_of(false, &x0).unwrap(),
                                build_mov(&Op::acc(), &x0).unwrap(),
                                Item::Branch { cond: Cond::NZ, target: l.clone() },
                                incdec_of(false, &x1).unwrap(),
                                Item::Label(l),
                            ]
                        };
                        found = Some((w[5], code));
                    }
                }
            }
        }
        // 16-bit decrement
        if found.is_none() {
            if let Some(w) = win(i, 7).filter(|_| wide) {
                let (lx, cc) = if bytes_are(w[1], &[0xC3]) { (w[0], w[1]) } else { (w[1], w[0]) };
                if let (Some(x0), true) = (load(lx), bytes_are(cc, &[0xC3])) {
                    if let Some(x1) = load(w[4]) {
                        if alu(w[2], 0x90).is_some_and(|s| imm(&s, 1))
                            && store(w[3], &x0)
                            && alu(w[5], 0x90).is_some_and(|s| imm(&s, 0))
                            && store(w[6], &x1)
                            && !same(&x0, &x1)
                            && dead(w[6], A | C)
                        {
                            let l = new_label();
                            let code = vec![
                                build_mov(&Op::acc(), &x0).unwrap(),
                                Item::Branch { cond: Cond::NZ, target: l.clone() },
                                incdec_of(true, &x1).unwrap(),
                                Item::Label(l),
                                incdec_of(true, &x0).unwrap(),
                            ];
                            found = Some((w[6], code));
                        }
                    }
                }
            }
        }
        // 8 bits
        if found.is_none() {
            let one = win(i, 3).and_then(|w| {
                let x = load(w[0])?;
                let s = alu(w[1], 0x20)?;
                let dec = if imm(&s, 1) { false } else if imm(&s, 0xff) { true } else { return None };
                store(w[2], &x).then_some((w[2], x, dec))
            });
            let one = one.or_else(|| {
                let w = win(i, 4)?;
                let (lx, cc) = if bytes_are(w[1], &[0xC3]) { (w[0], w[1]) } else { (w[1], w[0]) };
                let x = load(lx)?;
                (bytes_are(cc, &[0xC3]) && alu(w[2], 0x90).is_some_and(|s| imm(&s, 1)) && store(w[3], &x)).then_some((w[3], x, true))
            });
            if let Some((end, x, dec)) = one {
                if dead(end, C) {
                    let mut code = vec![incdec_of(dec, &x).unwrap()];
                    if !dead(end, A) {
                        code.push(build_mov(&Op::acc(), &x).unwrap());
                    }
                    found = Some((end, code));
                }
            }
        }
        match found {
            Some((end, code)) => {
                // keep the source-line marks of the window
                let mut v: Vec<Item> = items[i..=end].iter().filter(|x| matches!(x, Item::Line(_))).cloned().collect();
                v.extend(code);
                repl.push((i, end, v));
                i = end + 1;
            }
            None => i += 1,
        }
    }
    for (a, b, v) in repl.into_iter().rev() {
        items.splice(a..=b, v);
    }
}
