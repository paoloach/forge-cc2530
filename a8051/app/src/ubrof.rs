//! UBROF output helpers.

use crate::expr::{Node, Val};

#[derive(Default, Clone)]
pub struct Buf {
    pub b: Vec<u8>,
}

impl Buf {
    pub fn u8(&mut self, v: u8) {
        self.b.push(v);
    }
    pub fn u16(&mut self, v: u16) {
        self.b.extend_from_slice(&v.to_be_bytes());
    }
    pub fn u32(&mut self, v: u32) {
        self.b.extend_from_slice(&v.to_be_bytes());
    }
    pub fn leb(&mut self, mut v: u64) {
        loop {
            let mut by = (v & 0x7f) as u8;
            v >>= 7;
            if v != 0 {
                by |= 0x80;
            }
            self.b.push(by);
            if v == 0 {
                break;
            }
        }
    }
    pub fn sleb(&mut self, mut v: i64) {
        loop {
            let by = (v & 0x7f) as u8;
            v >>= 7;
            let done = (v == 0 && by & 0x40 == 0) || (v == -1 && by & 0x40 != 0);
            self.b.push(if done { by } else { by | 0x80 });
            if done {
                break;
            }
        }
    }
    pub fn str8(&mut self, s: &[u8]) {
        let n = s.len().min(255);
        self.b.push(n as u8);
        self.b.extend_from_slice(&s[..n]);
    }
    pub fn str32(&mut self, s: &[u8]) {
        self.u32(s.len() as u32);
        self.b.extend_from_slice(s);
    }
    pub fn bytes(&mut self, s: &[u8]) {
        self.b.extend_from_slice(s);
    }
}

pub const T_ABS_8: u8 = 0x36;
pub const T_ABS_16: u8 = 0x37;
pub const T_ABS_32: u8 = 0x38;
pub const T_POP_8: u8 = 0x5A;
pub const T_POP_16: u8 = 0x5B;
pub const T_POP_32: u8 = 0x5C;
pub const T_POP_24: u8 = 0xA4;
pub const T_PUSH_EXT: u8 = 0x5D;
pub const T_PUSH_REL: u8 = 0x5E;
pub const T_PUSH_SFB: u8 = 0x5F;
pub const T_PUSH_SFE: u8 = 0x60;
pub const T_PUSH_ABS: u8 = 0x61;
pub const T_PUSH_PCR: u8 = 0x62;
pub const T_COPY: u8 = 0x70;
pub const T_LSR: u8 = 0x6E;
pub const T_CHECK: u8 = 0x73;
pub const T_STACK_ERROR: u8 = 0x9D;
pub const T_DELETE_TOS: u8 = 0x9C;
pub const T_ORG_REL1: u8 = 0xC7;
pub const T_COUNT: u8 = 0xC4;
pub const T_FRAME_SIZE: u8 = 0xCA;
pub const T_SRC_CALL: u8 = 0xCB;
pub const T_CFI: u8 = 0xD4;
pub const T_MODE: u8 = 0xDE;

/// Push the value of an expression tree (postfix).
pub fn push_node(o: &mut Buf, n: &Node) {
    match n {
        Node::Leaf(v) => push_val(o, v),
        Node::Sfb(s) => {
            o.u8(T_PUSH_SFB);
            o.leb(*s as u64);
            o.u32(0);
        }
        Node::Sfe(s) => {
            o.u8(T_PUSH_SFE);
            o.leb(*s as u64);
            o.u32(0);
        }
        Node::Pcr => {
            o.u8(T_PUSH_PCR);
            o.u32(0);
        }
        Node::Un(op, x) => {
            push_node(o, x);
            match *op {
                "-" => o.u8(0x6B),
                "~" => o.u8(0x6C),
                "!" => o.u8(0x8C),
                g if g.starts_with("byte") => {
                    o.u8(0x99);
                    o.u32(g[4..].parse::<u32>().unwrap_or(0));
                }
                _ => {}
            }
        }
        Node::Bin(op, a, b) => {
            push_node(o, a);
            push_node(o, b);
            match *op {
                "+" => o.u8(0x63),
                "-" => o.u8(0x64),
                "*" => o.u8(0x65),
                "/" => o.u8(0x66),
                "%" => o.u8(0x67),
                "&" => o.u8(0x68),
                "|" => o.u8(0x69),
                "^" => o.u8(0x6A),
                ">>" => {
                    // logical shift right as the original encodes it
                    o.u8(0x71);
                    o.u32(1);
                    o.u8(T_LSR);
                    o.u32(1);
                    o.u8(T_PUSH_ABS);
                    o.u32(0x7FFF_FFFF);
                    o.u8(0x68);
                    o.u8(0x71);
                    o.u32(1);
                    o.u8(T_PUSH_ABS);
                    o.u32(1);
                    o.u8(0x64);
                    o.u8(0xAA);
                    o.u8(0x6F);
                    o.u8(0x92);
                }
                "<<" => o.u8(0xAB),
                ">" => o.u8(0x82),
                ">=" => o.u8(0x84),
                "<" => o.u8(0x86),
                "<=" => o.u8(0x88),
                "==" => o.u8(0x8A),
                "!=" => o.u8(0x8B),
                "&&" => o.u8(0x8E),
                "||" => o.u8(0x8F),
                _ => {}
            }
        }
    }
}

pub fn push_val(o: &mut Buf, v: &Val) {
    match v {
        Val::Abs(x) => {
            o.u8(T_PUSH_ABS);
            o.u32(*x as u32);
        }
        Val::Rel(s, off) => {
            o.u8(T_PUSH_REL);
            o.leb(*s as u64);
            o.u32(*off as u32);
        }
        Val::Ext(s, off) => {
            o.u8(T_PUSH_EXT);
            o.leb(*s as u64);
            o.u32(*off as u32);
        }
        Val::Tree(n) => push_node(o, n),
    }
}

/// CRC used at the end of every module.
pub fn crc(data: &[u8]) -> u16 {
    let mut c: u16 = 0;
    for &b in data {
        c ^= b as u16;
        for _ in 0..8 {
            c = if c & 1 != 0 { (c >> 1) ^ 0xA001 } else { c >> 1 };
        }
    }
    c.reverse_bits()
}
