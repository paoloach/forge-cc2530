// A small 8051 core for the differential tests (included by exectest.rs). Banked code uses the
// CC2530 FMAP register (0x9F) as the bank number, XDATA pages use MPAGE (0x93). A program
// prints by writing to XDATA 0x7000 and stops by writing to 0x7001.

const ACC: usize = 0xE0;
const BR: usize = 0xF0;
const PSW: usize = 0xD0;
const SP: usize = 0x81;
const DPL: usize = 0x82;
const DPH: usize = 0x83;

struct Cpu {
    code: Vec<u8>,
    x: Vec<u8>,
    ram: [u8; 256],
    sfr: [u8; 256],
    pc: u16,
    out: Vec<u8>,
    stop: bool,
    /// Interrupt vector to raise now and then (written by the program to XDATA 0x7002; 0 none).
    irq: u8,
    in_service: bool,
}

impl Cpu {
    /// The linker file maps bank n (logical n8000h) to offset n * 8000h of the image (its -M
    /// line), which is also how the CC2530 maps flash bank n into the window at 8000h.
    fn phys(&self, a: u16) -> usize {
        if a < 0x8000 { a as usize } else { self.sfr[0x9F] as usize * 0x8000 + (a - 0x8000) as usize }
    }
    fn fetch(&mut self) -> u8 {
        let v = self.code[self.phys(self.pc)];
        self.pc = self.pc.wrapping_add(1);
        v
    }
    fn psw_read(&self) -> u8 {
        (self.sfr[PSW] & 0xFE) | (self.sfr[ACC].count_ones() as u8 & 1)
    }
    fn rd(&self, a: u8) -> u8 {
        let a = a as usize;
        if a < 0x80 { self.ram[a] } else if a == PSW { self.psw_read() } else { self.sfr[a] }
    }
    fn wr(&mut self, a: u8, v: u8) {
        let a = a as usize;
        if a < 0x80 { self.ram[a] = v } else { self.sfr[a] = v }
    }
    fn rn_addr(&self, n: u8) -> usize {
        (((self.sfr[PSW] >> 3) & 3) * 8 + n) as usize
    }
    fn rn(&self, n: u8) -> u8 {
        self.ram[self.rn_addr(n)]
    }
    fn set_rn(&mut self, n: u8, v: u8) {
        let a = self.rn_addr(n);
        self.ram[a] = v;
    }
    fn bit_addr(b: u8) -> (u8, u8) {
        if b < 0x80 { (0x20 + (b >> 3), b & 7) } else { (b & 0xF8, b & 7) }
    }
    fn bit(&self, b: u8) -> bool {
        let (a, n) = Self::bit_addr(b);
        self.rd(a) & (1 << n) != 0
    }
    fn set_bit(&mut self, b: u8, v: bool) {
        let (a, n) = Self::bit_addr(b);
        let old = self.rd(a);
        self.wr(a, if v { old | (1 << n) } else { old & !(1 << n) });
    }
    fn cy(&self) -> bool {
        self.sfr[PSW] & 0x80 != 0
    }
    fn set_flag(&mut self, mask: u8, v: bool) {
        if v { self.sfr[PSW] |= mask } else { self.sfr[PSW] &= !mask }
    }
    fn push(&mut self, v: u8) {
        self.sfr[SP] = self.sfr[SP].wrapping_add(1);
        self.ram[self.sfr[SP] as usize] = v;
    }
    fn pop(&mut self) -> u8 {
        let v = self.ram[self.sfr[SP] as usize];
        self.sfr[SP] = self.sfr[SP].wrapping_sub(1);
        v
    }
    fn dptr(&self) -> u16 {
        (self.sfr[DPH] as u16) << 8 | self.sfr[DPL] as u16
    }
    fn xwrite(&mut self, a: u16, v: u8) {
        if a == 0x7000 {
            if self.out.len() < 200_000 {
                self.out.push(v);
            }
        } else if a == 0x7001 {
            self.stop = true;
        } else if a == 0x7002 {
            self.irq = v;
        } else {
            self.x[a as usize] = v;
        }
    }
    fn add(&mut self, v: u8, carry: bool) {
        let a = self.sfr[ACC];
        let c = carry as u16;
        let r = a as u16 + v as u16 + c;
        let ac = (a & 15) as u16 + (v & 15) as u16 + c > 15;
        let ov = (!(a ^ v) & (a ^ r as u8) & 0x80) != 0;
        self.sfr[ACC] = r as u8;
        self.set_flag(0x80, r > 255);
        self.set_flag(0x40, ac);
        self.set_flag(0x04, ov);
    }
    fn subb(&mut self, v: u8) {
        let a = self.sfr[ACC];
        let c = self.cy() as i16;
        let r = a as i16 - v as i16 - c;
        let ac = (a & 15) as i16 - (v & 15) as i16 - c < 0;
        let ov = ((a ^ v) & (a ^ r as u8) & 0x80) != 0;
        self.sfr[ACC] = r as u8;
        self.set_flag(0x80, r < 0);
        self.set_flag(0x40, ac);
        self.set_flag(0x04, ov);
    }
    fn jump_if(&mut self, c: bool) {
        let d = self.fetch() as i8;
        if c {
            self.pc = self.pc.wrapping_add(d as u16);
        }
    }
    /// The source operand of the regular ALU rows: x4 #imm, x5 dir, x6/x7 @Ri, x8-xF Rn.
    fn operand(&mut self, op: u8) -> u8 {
        match op & 15 {
            4 => self.fetch(),
            5 => {
                let a = self.fetch();
                self.rd(a)
            }
            6 | 7 => self.ram[self.rn(op & 1) as usize],
            _ => self.rn(op & 7),
        }
    }
    fn step(&mut self) -> Result<(), String> {
        let at = self.pc;
        let op = self.fetch();
        if op & 0x1F == 0x01 || op & 0x1F == 0x11 {
            let low = self.fetch();
            let target = (self.pc & 0xF800) | ((op as u16 & 0xE0) << 3) | low as u16;
            if op & 0x10 != 0 {
                let r = self.pc;
                self.push(r as u8);
                self.push((r >> 8) as u8);
            }
            self.pc = target;
            return Ok(());
        }
        let (hi, lo) = (op >> 4, op & 15);
        if lo >= 4 && matches!(hi, 2 | 3 | 4 | 5 | 6 | 9) {
            let v = self.operand(op);
            match hi {
                2 => self.add(v, false),
                3 => {
                    let c = self.cy();
                    self.add(v, c)
                }
                4 => self.sfr[ACC] |= v,
                5 => self.sfr[ACC] &= v,
                6 => self.sfr[ACC] ^= v,
                _ => self.subb(v),
            }
            return Ok(());
        }
        let ri = self.rn(op & 1) as usize;
        match op {
            0x00 => {}
            0x02 | 0x12 => {
                let h = self.fetch();
                let l = self.fetch();
                if op == 0x12 {
                    let r = self.pc;
                    self.push(r as u8);
                    self.push((r >> 8) as u8);
                }
                self.pc = (h as u16) << 8 | l as u16;
            }
            0x22 | 0x32 => {
                if op == 0x32 {
                    self.in_service = false;
                }
                let h = self.pop();
                let l = self.pop();
                self.pc = (h as u16) << 8 | l as u16;
            }
            0x03 => self.sfr[ACC] = self.sfr[ACC].rotate_right(1),
            0x23 => self.sfr[ACC] = self.sfr[ACC].rotate_left(1),
            0x13 => {
                let a = self.sfr[ACC];
                self.sfr[ACC] = (a >> 1) | ((self.cy() as u8) << 7);
                self.set_flag(0x80, a & 1 != 0);
            }
            0x33 => {
                let a = self.sfr[ACC];
                self.sfr[ACC] = (a << 1) | self.cy() as u8;
                self.set_flag(0x80, a & 0x80 != 0);
            }
            0x04 => self.sfr[ACC] = self.sfr[ACC].wrapping_add(1),
            0x14 => self.sfr[ACC] = self.sfr[ACC].wrapping_sub(1),
            0x05 | 0x15 => {
                let a = self.fetch();
                let v = self.rd(a);
                self.wr(a, if op == 0x05 { v.wrapping_add(1) } else { v.wrapping_sub(1) });
            }
            0x06 | 0x07 => self.ram[ri] = self.ram[ri].wrapping_add(1),
            0x16 | 0x17 => self.ram[ri] = self.ram[ri].wrapping_sub(1),
            0x08..=0x0F => {
                let v = self.rn(op & 7).wrapping_add(1);
                self.set_rn(op & 7, v);
            }
            0x18..=0x1F => {
                let v = self.rn(op & 7).wrapping_sub(1);
                self.set_rn(op & 7, v);
            }
            0x10 => {
                let b = self.fetch();
                let c = self.bit(b);
                if c {
                    self.set_bit(b, false);
                }
                self.jump_if(c);
            }
            0x20 | 0x30 => {
                let b = self.fetch();
                let c = self.bit(b) == (op == 0x20);
                self.jump_if(c);
            }
            0x40 => {
                let c = self.cy();
                self.jump_if(c)
            }
            0x50 => {
                let c = !self.cy();
                self.jump_if(c)
            }
            0x60 => {
                let c = self.sfr[ACC] == 0;
                self.jump_if(c)
            }
            0x70 => {
                let c = self.sfr[ACC] != 0;
                self.jump_if(c)
            }
            0x80 => self.jump_if(true),
            0x42 | 0x43 | 0x52 | 0x53 | 0x62 | 0x63 => {
                let a = self.fetch();
                let v = if lo == 2 { self.sfr[ACC] } else { self.fetch() };
                let old = self.rd(a);
                let r = match hi {
                    4 => old | v,
                    5 => old & v,
                    _ => old ^ v,
                };
                self.wr(a, r);
            }
            0x72 | 0x82 | 0xA0 | 0xB0 => {
                let b = self.fetch();
                let mut v = self.bit(b);
                if op == 0xA0 || op == 0xB0 {
                    v = !v;
                }
                let c = if op == 0x72 || op == 0xA0 { self.cy() || v } else { self.cy() && v };
                self.set_flag(0x80, c);
            }
            0x73 => self.pc = self.dptr().wrapping_add(self.sfr[ACC] as u16),
            0x74 => self.sfr[ACC] = self.fetch(),
            0x75 => {
                let a = self.fetch();
                let v = self.fetch();
                self.wr(a, v);
            }
            0x76 | 0x77 => self.ram[ri] = self.fetch(),
            0x78..=0x7F => {
                let v = self.fetch();
                self.set_rn(op & 7, v);
            }
            0x83 => {
                let a = self.pc.wrapping_add(self.sfr[ACC] as u16);
                self.sfr[ACC] = self.code[self.phys(a)];
            }
            0x93 => {
                let a = self.dptr().wrapping_add(self.sfr[ACC] as u16);
                self.sfr[ACC] = self.code[self.phys(a)];
            }
            0x84 => {
                let (a, b) = (self.sfr[ACC], self.sfr[BR]);
                self.set_flag(0x80, false);
                self.set_flag(0x04, b == 0);
                if b != 0 {
                    self.sfr[ACC] = a / b;
                    self.sfr[BR] = a % b;
                }
            }
            0xA4 => {
                let r = self.sfr[ACC] as u16 * self.sfr[BR] as u16;
                self.sfr[ACC] = r as u8;
                self.sfr[BR] = (r >> 8) as u8;
                self.set_flag(0x80, false);
                self.set_flag(0x04, r > 255);
            }
            0x85 => {
                let s = self.fetch();
                let d = self.fetch();
                let v = self.rd(s);
                self.wr(d, v);
            }
            0x86 | 0x87 => {
                let d = self.fetch();
                let v = self.ram[ri];
                self.wr(d, v);
            }
            0x88..=0x8F => {
                let d = self.fetch();
                let v = self.rn(op & 7);
                self.wr(d, v);
            }
            0x90 => {
                self.sfr[DPH] = self.fetch();
                self.sfr[DPL] = self.fetch();
            }
            0x92 => {
                let b = self.fetch();
                let c = self.cy();
                self.set_bit(b, c);
            }
            0xA2 => {
                let b = self.fetch();
                let v = self.bit(b);
                self.set_flag(0x80, v);
            }
            0xA3 => {
                let d = self.dptr().wrapping_add(1);
                self.sfr[DPH] = (d >> 8) as u8;
                self.sfr[DPL] = d as u8;
            }
            0xA6 | 0xA7 => {
                let s = self.fetch();
                self.ram[ri] = self.rd(s);
            }
            0xA8..=0xAF => {
                let s = self.fetch();
                let v = self.rd(s);
                self.set_rn(op & 7, v);
            }
            0xB2 => {
                let b = self.fetch();
                let v = !self.bit(b);
                self.set_bit(b, v);
            }
            0xB3 => {
                let c = !self.cy();
                self.set_flag(0x80, c);
            }
            0xC2 | 0xD2 => {
                let b = self.fetch();
                self.set_bit(b, op == 0xD2);
            }
            0xC3 => self.set_flag(0x80, false),
            0xD3 => self.set_flag(0x80, true),
            0xB4..=0xBF => {
                let (a, b) = match lo {
                    4 => (self.sfr[ACC], self.fetch()),
                    5 => {
                        let d = self.fetch();
                        (self.sfr[ACC], self.rd(d))
                    }
                    6 | 7 => (self.ram[ri], self.fetch()),
                    _ => (self.rn(op & 7), self.fetch()),
                };
                self.set_flag(0x80, a < b);
                self.jump_if(a != b);
            }
            0xC0 => {
                let a = self.fetch();
                let v = self.rd(a);
                self.push(v);
            }
            0xD0 => {
                let a = self.fetch();
                let v = self.pop();
                self.wr(a, v);
            }
            0xC4 => self.sfr[ACC] = self.sfr[ACC].rotate_left(4),
            0xC5 => {
                let a = self.fetch();
                let v = self.rd(a);
                self.wr(a, self.sfr[ACC]);
                self.sfr[ACC] = v;
            }
            0xC6 | 0xC7 => std::mem::swap(&mut self.ram[ri], &mut self.sfr[ACC]),
            0xC8..=0xCF => {
                let v = self.rn(op & 7);
                let a = self.sfr[ACC];
                self.set_rn(op & 7, a);
                self.sfr[ACC] = v;
            }
            0xD5 => {
                let a = self.fetch();
                let v = self.rd(a).wrapping_sub(1);
                self.wr(a, v);
                self.jump_if(v != 0);
            }
            0xD6 | 0xD7 => {
                let (m, a) = (self.ram[ri], self.sfr[ACC]);
                self.ram[ri] = (m & 0xF0) | (a & 15);
                self.sfr[ACC] = (a & 0xF0) | (m & 15);
            }
            0xD8..=0xDF => {
                let v = self.rn(op & 7).wrapping_sub(1);
                self.set_rn(op & 7, v);
                self.jump_if(v != 0);
            }
            0xE0 => self.sfr[ACC] = self.x[self.dptr() as usize],
            0xE2 | 0xE3 => self.sfr[ACC] = self.x[(self.sfr[0x93] as usize) << 8 | ri],
            0xF0 => {
                let (d, v) = (self.dptr(), self.sfr[ACC]);
                self.xwrite(d, v);
            }
            0xF2 | 0xF3 => {
                let (d, v) = ((self.sfr[0x93] as u16) << 8 | ri as u16, self.sfr[ACC]);
                self.xwrite(d, v);
            }
            0xE4 => self.sfr[ACC] = 0,
            0xF4 => self.sfr[ACC] = !self.sfr[ACC],
            0xE5 => {
                let a = self.fetch();
                self.sfr[ACC] = self.rd(a);
            }
            0xE6 | 0xE7 => self.sfr[ACC] = self.ram[ri],
            0xE8..=0xEF => self.sfr[ACC] = self.rn(op & 7),
            0xF5 => {
                let a = self.fetch();
                let v = self.sfr[ACC];
                self.wr(a, v);
            }
            0xF6 | 0xF7 => self.ram[ri] = self.sfr[ACC],
            0xF8..=0xFF => {
                let v = self.sfr[ACC];
                self.set_rn(op & 7, v);
            }
            _ => return Err(format!("opcode {:02x} at {:04x} not simulated", op, at)),
        }
        Ok(())
    }
}

/// Load an Intel-extended hex image into one memory.
fn load_hex(text: &str, mem: &mut [u8]) {
    let mut base = 0usize;
    for line in text.lines().filter(|l| l.starts_with(':')) {
        let b: Vec<u8> = (1..line.trim_end().len() - 1).step_by(2).map(|i| u8::from_str_radix(&line[i..i + 2], 16).unwrap_or(0)).collect();
        let (n, addr, kind) = (b[0] as usize, (b[1] as usize) << 8 | b[2] as usize, b[3]);
        match kind {
            0 => mem[base + addr..base + addr + n].copy_from_slice(&b[4..4 + n]),
            2 => base = ((b[4] as usize) << 8 | b[5] as usize) << 4,
            4 => base = ((b[4] as usize) << 8 | b[5] as usize) << 16,
            _ => {}
        }
    }
}

/// Run the CODE and XDATA images until the program stops itself.
fn run_hex(code: &str, xdata: &str) -> Result<String, String> {
    let mut cpu = Cpu { code: vec![0; 1 << 21], x: vec![0; 65536], ram: [0; 256], sfr: [0; 256], pc: 0, out: Vec::new(), stop: false, irq: 0, in_service: false };
    // Instructions until the next interrupt, from a fixed pseudo-random sequence.
    let mut rng: u64 = env::var("SIM_IRQ_SEED").ok().and_then(|s| s.parse().ok()).unwrap_or(12345) | 1;
    let mut wait = 0u64;
    load_hex(code, &mut cpu.code);
    load_hex(xdata, &mut cpu.x);
    cpu.sfr[SP] = 7;
    cpu.sfr[0x9F] = 1; // FMAP after reset
    let limit: u64 = env::var("SIM_STEPS").ok().and_then(|s| s.parse().ok()).unwrap_or(200_000_000);
    let trace = env::var("SIM_TRACE").is_ok();
    let mut alt = vec![0xFFu8; if trace { 1 << 21 } else { 0 }];
    if trace {
        load_hex(code, &mut alt);
    }
    let mut ring: std::collections::VecDeque<String> = std::collections::VecDeque::new();
    for step in 0..limit {
        if trace {
            let a = cpu.phys(cpu.pc);
            ring.push_back(format!("{} pc {:04x} bank {} op {:02x} {:02x} {:02x} A {:02x} SP {:02x} DPTR {:04x}", step, cpu.pc, cpu.sfr[0x9F], cpu.code[a], cpu.code[a + 1], cpu.code[a + 2], cpu.sfr[ACC], cpu.sfr[SP], cpu.dptr()));
            if ring.len() > 60 {
                ring.pop_front();
            }
            if cpu.code[a] != alt[a] {
                for l in &ring {
                    eprintln!("{}", l);
                }
                return Err("fetch from code that was never loaded".into());
            }
        }
        if trace && step % 1_000_000 == 0 {
            eprintln!("step {} pc {:04x} bank {} sp {:02x}", step, cpu.pc, cpu.sfr[0x9F], cpu.sfr[SP]);
        }
        cpu.step()?;
        if cpu.stop {
            if trace { eprintln!("stopped after {} steps", step); }
            return Ok(String::from_utf8_lossy(&cpu.out).into_owned());
        }
        if cpu.irq != 0 && !cpu.in_service && cpu.sfr[0xA8] & 0x80 != 0 {
            if wait == 0 {
                // What the hardware does: LCALL to the vector.
                let r = cpu.pc;
                cpu.push(r as u8);
                cpu.push((r >> 8) as u8);
                cpu.pc = cpu.irq as u16;
                cpu.in_service = true;
                rng ^= rng << 13;
                rng ^= rng >> 7;
                rng ^= rng << 17;
                wait = 20 + rng % 1200;
            } else {
                wait -= 1;
            }
        }
    }
    Err(format!("did not stop: {}", String::from_utf8_lossy(&cpu.out).chars().rev().take(80).collect::<String>().chars().rev().collect::<String>()))
}
