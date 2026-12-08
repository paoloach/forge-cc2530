//! Instruction builders: each helper appends one encoded 8051 instruction to a list.

use crate::obj::{Cond, Item, RelKind, Reloc, Target};

/// A direct (8-bit) address operand.
#[derive(Clone, Debug, PartialEq)]
pub enum Dir {
    /// Special function register with a fixed address.
    Sfr(u8, &'static str),
    /// Virtual register ?Vn.
    V(u32),
    /// A symbol in DATA memory (+ addend).
    Sym(String, i64),
    /// Absolute direct address (an `@`-located variable).
    Abs(u32),
}

pub const ACC: Dir = Dir::Sfr(0xE0, "A");
pub const B: Dir = Dir::Sfr(0xF0, "B");
pub const DPL: Dir = Dir::Sfr(0x82, "DPL");
pub const DPH: Dir = Dir::Sfr(0x83, "DPH");
pub const PSW: Dir = Dir::Sfr(0xD0, "PSW");

impl Dir {
    fn text(&self) -> String {
        match self {
            Dir::Sfr(_, n) => n.to_string(),
            Dir::V(k) => format!("?V{}", k),
            Dir::Sym(s, 0) => quote_sym(s),
            Dir::Sym(s, a) => format!("{} + {}", quote_sym(s), a),
            Dir::Abs(a) => format!("0x{:x}", a),
        }
    }
    /// Byte value and relocation (relative to the byte position given).
    fn enc(&self, at: usize) -> (u8, Option<Reloc>) {
        match self {
            Dir::Sfr(a, _) => (*a, None),
            Dir::Abs(a) => (*a as u8, None),
            Dir::V(k) => (0, Some(Reloc { at, kind: RelKind::Low8, target: Target::Sym(format!("?V{}", k)), addend: 0 })),
            Dir::Sym(s, a) => (0, Some(Reloc { at, kind: RelKind::Low8, target: Target::Sym(s.clone()), addend: *a })),
        }
    }
}

/// Quote a symbol for the assembler when it contains characters outside an identifier.
pub fn quote_sym(s: &str) -> String {
    let plain = s.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '?') && !s.starts_with(|c: char| c.is_ascii_digit());
    if plain {
        s.to_string()
    } else {
        format!("`{}`", s)
    }
}

pub fn imm(v: i64) -> String {
    let b = v & 0xff;
    format!("#0x{:x}", b)
}

#[derive(Default)]
pub struct Em {
    pub items: Vec<Item>,
}

#[derive(Clone, Copy, PartialEq)]
pub enum Alu {
    Add,
    Addc,
    Subb,
    Orl,
    Anl,
    Xrl,
}

impl Alu {
    fn name(self) -> &'static str {
        match self {
            Alu::Add => "ADD",
            Alu::Addc => "ADDC",
            Alu::Subb => "SUBB",
            Alu::Orl => "ORL",
            Alu::Anl => "ANL",
            Alu::Xrl => "XRL",
        }
    }
    fn base(self) -> u8 {
        match self {
            Alu::Add => 0x20,
            Alu::Addc => 0x30,
            Alu::Subb => 0x90,
            Alu::Orl => 0x40,
            Alu::Anl => 0x50,
            Alu::Xrl => 0x60,
        }
    }
}

impl Em {
    pub fn raw(&mut self, mnem: &str, ops: String, bytes: Vec<u8>, relocs: Vec<Reloc>) {
        self.items.push(Item::Ins { mnem: mnem.to_string(), ops, bytes, relocs, comment: None });
    }
    pub fn raw_c(&mut self, mnem: &str, ops: String, bytes: Vec<u8>, relocs: Vec<Reloc>, comment: String) {
        self.items.push(Item::Ins { mnem: mnem.to_string(), ops, bytes, relocs, comment: Some(comment) });
    }
    pub fn label(&mut self, l: &str) {
        self.items.push(Item::Label(l.to_string()));
    }
    pub fn comment(&mut self, c: &str) {
        self.items.push(Item::Comment(c.to_string()));
    }
    pub fn dir(&mut self, d: String) {
        self.items.push(Item::Dir(d));
    }
    pub fn branch(&mut self, cond: Cond, target: &str) {
        self.items.push(Item::Branch { cond, target: target.to_string() });
    }

    // ------------------------------------------------------------ moves
    pub fn mov_a_r(&mut self, n: u8) {
        self.raw("MOV", format!("A,R{}", n), vec![0xE8 + n], vec![]);
    }
    pub fn mov_r_a(&mut self, n: u8) {
        self.raw("MOV", format!("R{},A", n), vec![0xF8 + n], vec![]);
    }
    pub fn mov_a_imm(&mut self, v: i64) {
        self.raw("MOV", format!("A,{}", imm(v)), vec![0x74, v as u8], vec![]);
    }
    pub fn mov_a_negimm(&mut self, v: i64) {
        self.raw("MOV", format!("A,#-0x{:x}", v), vec![0x74, (-v) as u8], vec![]);
    }
    pub fn mov_r_imm(&mut self, n: u8, v: i64) {
        self.raw("MOV", format!("R{},{}", n, imm(v)), vec![0x78 + n, v as u8], vec![]);
    }
    pub fn mov_r0_addr(&mut self, d: &Dir) {
        // MOV R0,#?Vn (address of a direct location as an immediate)
        let (b, r) = d.enc(1);
        self.raw("MOV", format!("R0,#{}", d.text()), vec![0x78, b], r.into_iter().collect());
    }
    pub fn mov_r1_addr(&mut self, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("MOV", format!("R1,#{}", d.text()), vec![0x79, b], r.into_iter().collect());
    }
    pub fn mov_a_dir(&mut self, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("MOV", format!("A,{}", d.text()), vec![0xE5, b], r.into_iter().collect());
    }
    pub fn mov_dir_a(&mut self, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("MOV", format!("{},A", d.text()), vec![0xF5, b], r.into_iter().collect());
    }
    pub fn mov_r_dir(&mut self, n: u8, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("MOV", format!("R{},{}", n, d.text()), vec![0xA8 + n, b], r.into_iter().collect());
    }
    pub fn mov_dir_r(&mut self, d: &Dir, n: u8) {
        let (b, r) = d.enc(1);
        self.raw("MOV", format!("{},R{}", d.text(), n), vec![0x88 + n, b], r.into_iter().collect());
    }
    pub fn mov_dir_imm(&mut self, d: &Dir, v: i64) {
        let (b, r) = d.enc(1);
        self.raw("MOV", format!("{},{}", d.text(), imm(v)), vec![0x75, b, v as u8], r.into_iter().collect());
    }
    pub fn mov_dir_dir(&mut self, dst: &Dir, src: &Dir) {
        let (s, rs) = src.enc(1);
        let (d, rd) = dst.enc(2);
        let mut rel = Vec::new();
        rel.extend(rs);
        rel.extend(rd);
        self.raw("MOV", format!("{},{}", dst.text(), src.text()), vec![0x85, s, d], rel);
    }
    pub fn mov_dptr_sym(&mut self, s: &str, addend: i64) {
        let t = if addend == 0 { quote_sym(s) } else { format!("{} + {}", quote_sym(s), addend) };
        self.raw("MOV", format!("DPTR,#{}", t), vec![0x90, 0, 0], vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(s.to_string()), addend }]);
    }
    pub fn mov_dptr_imm(&mut self, v: i64) {
        self.raw("MOV", format!("DPTR,#0x{:x}", v & 0xffff), vec![0x90, (v >> 8) as u8, v as u8], vec![]);
    }
    pub fn movx_a_dptr(&mut self) {
        self.raw("MOVX", "A,@DPTR".into(), vec![0xE0], vec![]);
    }
    pub fn movx_dptr_a(&mut self) {
        self.raw("MOVX", "@DPTR,A".into(), vec![0xF0], vec![]);
    }
    pub fn movc(&mut self) {
        self.raw("MOVC", "A,@A+DPTR".into(), vec![0x93], vec![]);
    }
    pub fn mov_a_at_r0(&mut self) {
        self.raw("MOV", "A,@R0".into(), vec![0xE6], vec![]);
    }
    pub fn mov_at_r0_a(&mut self) {
        self.raw("MOV", "@R0,A".into(), vec![0xF6], vec![]);
    }
    pub fn movx_a_at_r0(&mut self) {
        self.raw("MOVX", "A,@R0".into(), vec![0xE2], vec![]);
    }
    pub fn movx_at_r0_a(&mut self) {
        self.raw("MOVX", "@R0,A".into(), vec![0xF2], vec![]);
    }
    pub fn inc_dptr(&mut self) {
        self.raw("INC", "DPTR".into(), vec![0xA3], vec![]);
    }
    pub fn inc_r(&mut self, n: u8) {
        self.raw("INC", format!("R{}", n), vec![0x08 + n], vec![]);
    }
    pub fn dec_r(&mut self, n: u8) {
        self.raw("DEC", format!("R{}", n), vec![0x18 + n], vec![]);
    }
    pub fn inc_dir(&mut self, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("INC", d.text(), vec![0x05, b], r.into_iter().collect());
    }
    pub fn dec_dir(&mut self, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("DEC", d.text(), vec![0x15, b], r.into_iter().collect());
    }
    pub fn inc_a(&mut self) {
        self.raw("INC", "A".into(), vec![0x04], vec![]);
    }

    // ------------------------------------------------------------ arithmetic
    pub fn alu_r(&mut self, op: Alu, n: u8) {
        self.raw(op.name(), format!("A,R{}", n), vec![op.base() + 0x08 + n], vec![]);
    }
    pub fn alu_imm(&mut self, op: Alu, v: i64) {
        self.raw(op.name(), format!("A,{}", imm(v)), vec![op.base() + 0x04, v as u8], vec![]);
    }
    pub fn alu_dir(&mut self, op: Alu, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw(op.name(), format!("A,{}", d.text()), vec![op.base() + 0x05, b], r.into_iter().collect());
    }
    pub fn clr_a(&mut self) {
        self.raw("CLR", "A".into(), vec![0xE4], vec![]);
    }
    pub fn cpl_a(&mut self) {
        self.raw("CPL", "A".into(), vec![0xF4], vec![]);
    }
    pub fn clr_c(&mut self) {
        self.raw("CLR", "C".into(), vec![0xC3], vec![]);
    }
    pub fn setb_c(&mut self) {
        self.raw("SETB", "C".into(), vec![0xD3], vec![]);
    }
    pub fn cpl_c(&mut self) {
        self.raw("CPL", "C".into(), vec![0xB3], vec![]);
    }
    pub fn rlc(&mut self) {
        self.raw("RLC", "A".into(), vec![0x33], vec![]);
    }
    pub fn rrc(&mut self) {
        self.raw("RRC", "A".into(), vec![0x13], vec![]);
    }
    pub fn mov_c_acc7(&mut self) {
        self.raw("MOV", "C,0xE0 /* A   */.7".into(), vec![0xA2, 0xE7], vec![]);
    }
    pub fn mul_ab(&mut self) {
        self.raw("MUL", "AB".into(), vec![0xA4], vec![]);
    }
    pub fn div_ab(&mut self) {
        self.raw("DIV", "AB".into(), vec![0x84], vec![]);
    }
    pub fn xch_a_r(&mut self, n: u8) {
        self.raw("XCH", format!("A,R{}", n), vec![0xC8 + n], vec![]);
    }
    pub fn push(&mut self, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("PUSH", d.text(), vec![0xC0, b], r.into_iter().collect());
    }
    pub fn pop(&mut self, d: &Dir) {
        let (b, r) = d.enc(1);
        self.raw("POP", d.text(), vec![0xD0, b], r.into_iter().collect());
    }
    pub fn djnz_r0_back(&mut self, label: &str, dist: i64) {
        // DJNZ R0,label where label is `dist` bytes before the end of this instruction.
        self.raw("DJNZ", format!("R0,{}", label), vec![0xD8, (-dist) as i8 as u8], vec![]);
    }
    pub fn setb_ea(&mut self) {
        self.raw("SETB", "0xa8.7".into(), vec![0xD2, 0xAF], vec![]);
    }
    pub fn clr_ea(&mut self) {
        self.raw("CLR", "0xa8.7".into(), vec![0xC2, 0xAF], vec![]);
    }
    pub fn mov_c_ea(&mut self) {
        self.raw("MOV", "C,0xa8.7".into(), vec![0xA2, 0xAF], vec![]);
    }
    pub fn mov_ea_c(&mut self) {
        self.raw("MOV", "0xa8.7,C".into(), vec![0x92, 0xAF], vec![]);
    }
    pub fn nop(&mut self) {
        self.raw("NOP", String::new(), vec![0x00], vec![]);
    }

    // ------------------------------------------------------------ control
    pub fn lcall(&mut self, s: &str) {
        self.raw("LCALL", quote_sym(s), vec![0x12, 0, 0], vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(s.to_string()), addend: 0 }]);
    }
    pub fn lcall_c(&mut self, s: &str, comment: String) {
        self.raw_c("LCALL", quote_sym(s), vec![0x12, 0, 0], vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(s.to_string()), addend: 0 }], comment);
    }
    pub fn ljmp(&mut self, s: &str) {
        self.raw("LJMP", quote_sym(s), vec![0x02, 0, 0], vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(s.to_string()), addend: 0 }]);
    }
    pub fn ret(&mut self) {
        self.raw("RET", String::new(), vec![0x22], vec![]);
    }
    pub fn reti(&mut self) {
        self.raw("RETI", String::new(), vec![0x32], vec![]);
    }
}
