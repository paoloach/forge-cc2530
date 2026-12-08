//! The link itself: load modules, keep what is needed, place it, fix it up.

use crate::msort;
use crate::obj::{self, Module, Op, Ref, K_EXTERN, K_PUB_ABS, K_WEAK_REL};
use crate::opts::{self, Env, InputKind, Opts, Range};
use std::collections::{BTreeMap, HashMap, HashSet};

/// A diagnostic: severity 'e' error, 'w' warning, 'f' fatal.
#[derive(Clone, Debug)]
pub struct Msg {
    pub sev: char,
    pub id: u32,
    pub text: String,
}

impl Msg {
    pub fn tag(&self) -> String {
        format!("{}{}", self.sev, self.id)
    }
    pub fn line(&self) -> String {
        let kind = match self.sev {
            'w' => "Warning",
            'f' => "Fatal error",
            _ => "Error",
        };
        format!("{}[{}{}]: {}", kind, self.sev, self.id, self.text)
    }
}

/// Where a global symbol is defined.
#[derive(Clone, Debug)]
pub enum Def {
    /// Module and symbol index.
    Sym(usize, usize),
    /// -D value (index in `abs_defs`).
    Abs(usize),
}

/// Address spaces as numbered by the segment type.
pub fn space_of(mem: u8) -> u8 {
    match mem {
        0xF | 0x1 => 1, // CODE / HUGECODE share code memory
        m => m,
    }
}

pub fn mem_name(mem: u8) -> &'static str {
    match mem {
        1 => "CODE",
        2 => "DATA",
        3 => "XDATA",
        4 => "IDATA",
        5 => "BIT",
        6 => "NEAR",
        7 => "CONST",
        0xF => "HUGECODE",
        _ => "UNTYPED",
    }
}

pub fn mem_by_name(s: &str) -> u8 {
    match s.to_ascii_uppercase().as_str() {
        "CODE" => 1,
        "DATA" => 2,
        "XDATA" => 3,
        "IDATA" => 4,
        "BIT" => 5,
        "CONST" => 7,
        "HUGECODE" => 0xF,
        _ => 0,
    }
}

/// Occupied intervals per address space.
#[derive(Default, Clone, Debug)]
pub struct Mem {
    used: BTreeMap<u8, Vec<(i64, i64)>>,
    /// -U: (space a, lo, hi) shares with (space b, lo2).
    shares: Vec<(u8, i64, i64, u8, i64)>,
}

impl Mem {
    fn is_free(&self, sp: u8, lo: i64, hi: i64) -> bool {
        if hi < lo {
            return true;
        }
        let check = |sp: u8, lo: i64, hi: i64| -> bool {
            match self.used.get(&sp) {
                None => true,
                Some(v) => v.iter().all(|&(a, b)| hi < a || lo > b),
            }
        };
        if !check(sp, lo, hi) {
            return false;
        }
        for &(a, alo, ahi, b, blo) in &self.shares {
            for (x, xlo, xhi, y, ylo) in [(a, alo, ahi, b, blo), (b, blo, blo + (ahi - alo), a, alo)] {
                if x == sp && !(hi < xlo || lo > xhi) {
                    let l = lo.max(xlo) - xlo + ylo;
                    let h = hi.min(xhi) - xlo + ylo;
                    if !check(y, l, h) {
                        return false;
                    }
                }
            }
        }
        true
    }
    fn occupy(&mut self, sp: u8, lo: i64, hi: i64) {
        if hi < lo {
            return;
        }
        self.used.entry(sp).or_default().push((lo, hi));
    }
    /// Lowest address >= from inside r, aligned, where `size` bytes are free.
    fn first_fit(&self, sp: u8, r: &Range, from: i64, size: i64, align: u32) -> Option<i64> {
        let a = 1i64 << align.min(16);
        let mut p = from.max(r.lo);
        p = (p + a - 1) / a * a;
        let end = if r.open { i64::MAX / 4 } else { r.hi };
        let used: Vec<(i64, i64)> = {
            let mut v = self.used.get(&sp).cloned().unwrap_or_default();
            for &(x, xlo, xhi, y, ylo) in &self.shares {
                if y == sp {
                    if let Some(u) = self.used.get(&x) {
                        for &(l, h) in u {
                            if !(h < xlo || l > xhi) {
                                v.push((l.max(xlo) - xlo + ylo, h.min(xhi) - xlo + ylo));
                            }
                        }
                    }
                }
                if x == sp {
                    if let Some(u) = self.used.get(&y) {
                        let yhi = ylo + (xhi - xlo);
                        for &(l, h) in u {
                            if !(h < ylo || l > yhi) {
                                v.push((l.max(ylo) - ylo + xlo, h.min(yhi) - ylo + xlo));
                            }
                        }
                    }
                }
            }
            v.sort();
            v
        };
        loop {
            if size > 0 && p + size - 1 > end {
                return None;
            }
            if size == 0 && p > end + 1 {
                return None;
            }
            let hi = p + size - 1;
            match used.iter().find(|&&(l, h)| size > 0 && !(hi < l || p > h)) {
                None => return Some(p),
                Some(&(_, h)) => {
                    p = h + 1;
                    p = (p + a - 1) / a * a;
                }
            }
        }
    }
    /// Highest aligned address in r where `size` bytes are free.
    fn top_fit(&self, sp: u8, r: &Range, size: i64, align: u32) -> Option<i64> {
        let a = 1i64 << align.min(16);
        let mut p = r.hi - size + 1;
        p = p / a * a;
        while p >= r.lo {
            if self.is_free(sp, p, p + size - 1) {
                return Some(p);
            }
            p -= a;
        }
        None
    }
}

/// The placed address of a segment part, by (module, part index).
pub type PartKey = (usize, usize);

/// Final location of an assembler debug statement in included code.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LinkedSourceLine {
    pub file: String,
    pub line: u32,
    pub logical: i64,
    pub physical: i64,
}

#[derive(Clone, Debug, Default)]
pub struct SegInfo {
    pub mem: u8,
    pub lo: Option<i64>,
    pub hi: Option<i64>,
    pub packed: bool,
    pub common: bool,
}

#[derive(Default)]
pub struct Linker {
    pub opts: Opts,
    pub files: Vec<String>,
    pub mods: Vec<Module>,
    pub loaded: Vec<bool>,
    /// Position of each module in the load order (program modules first, then libraries as
    /// they were needed).
    pub rank: Vec<usize>,
    pub load_order: Vec<usize>,
    pub defs: HashMap<String, Def>,
    pub abs_defs: Vec<(String, i64)>,
    pub included: HashSet<PartKey>,
    /// Order in which parts were found to be needed.
    pub incl_seq: HashMap<PartKey, usize>,
    pub addr: HashMap<PartKey, i64>,
    pub segs: BTreeMap<String, SegInfo>,
    pub msgs: Vec<Msg>,
    pub mem: Mem,
    pub entry: Option<i64>,
    pub entry_mod: Option<usize>,
    /// Bytes per address space (logical addresses).
    pub image: BTreeMap<u8, BTreeMap<i64, u8>>,
    /// -M translations for code: (logical range, physical start).
    pub code_map: Vec<(Range, i64)>,
    /// -Q copies: (source segment, target segment, target start).
    pub copies: Vec<(String, String, i64, i64, i64)>,
    pub undefined: Vec<(String, usize)>,
    pub superseded: HashMap<PartKey, (PartKey, i64)>,
    /// Parts generated for -Q initializers: (module, segment name, address, size).
    pub init_parts: Vec<(usize, String, i64, i64)>,
    /// Bytes placed per memory (for the summary).
    pub seg_bytes: BTreeMap<u8, i64>,
    /// The command line as the list file shows it.
    pub cmdline_display: Vec<String>,
}

struct DefEnv<'a> {
    known: &'a HashMap<String, i64>,
}
impl Env for DefEnv<'_> {
    fn get(&mut self, n: &str) -> Option<i64> {
        self.known.get(n).copied()
    }
}

impl Linker {
    pub fn error(&mut self, id: u32, text: String) {
        self.msgs.push(Msg { sev: 'e', id, text });
    }
    pub fn warn(&mut self, id: u32, text: String) {
        let tag = format!("w{}", id);
        if self.opts.warn_all_off || self.opts.warn_off.contains(&tag) {
            return;
        }
        self.msgs.push(Msg { sev: 'w', id, text });
    }
    pub fn errors(&self) -> usize {
        self.msgs.iter().filter(|m| m.sev != 'w').count()
    }
    pub fn warnings(&self) -> usize {
        self.msgs.iter().filter(|m| m.sev == 'w').count()
    }

    fn known_defs(&self) -> HashMap<String, i64> {
        self.abs_defs.iter().cloned().collect()
    }

    /// Find an input file: as given, then in the -I folders.
    pub fn find_file(&self, p: &str) -> Option<String> {
        if std::path::Path::new(p).exists() {
            return Some(p.to_string());
        }
        for d in &self.opts.incdirs {
            let q = std::path::Path::new(d).join(p);
            if q.exists() {
                return Some(q.to_string_lossy().to_string());
            }
        }
        None
    }

    // -----------------------------------------------------------------------------------------
    // Loading

    pub fn load(&mut self) -> Result<(), String> {
        match opts::eval_defs(&self.opts.defs) {
            Ok(v) => self.abs_defs = v,
            Err(e) => return Err(e),
        }
        let inputs = self.opts.inputs.clone();
        let mut kinds = Vec::new();
        for inp in &inputs {
            let Some(path) = self.find_file(&inp.path) else {
                return Err(format!("Unable to open file '{}'", inp.path));
            };
            let data = std::fs::read(&path).map_err(|_| format!("Unable to open file '{}'", path))?;
            let fi = self.files.len();
            self.files.push(path.clone());
            let mods = obj::load_file(&data, fi).map_err(|e| format!("Corrupt file '{}': {}", path, e))?;
            for m in mods {
                kinds.push(inp.kind.clone());
                self.mods.push(m);
            }
        }
        // -D symbols become publics of the absolute entry module
        for (i, (n, _)) in self.abs_defs.iter().enumerate() {
            self.defs.insert(n.clone(), Def::Abs(i));
        }
        self.loaded = vec![false; self.mods.len()];
        self.rank = vec![usize::MAX; self.mods.len()];
        let n = self.mods.len();
        for i in 0..n {
            let always = match kinds[i] {
                InputKind::Normal => !self.mods[i].lib,
                InputKind::Program => true,
                InputKind::Library => false,
            };
            if always {
                self.load_module(i);
            }
        }
        // library modules: load the first module (in file order) that defines a symbol still
        // missing, until nothing more is needed
        let mut wanted: Vec<String> = Vec::new();
        if let Some(e) = self.opts.entry.clone() {
            wanted.push(e);
        }
        wanted.extend(self.opts.required.clone());
        let restart = std::env::var("XL_LOAD").as_deref() == Ok("restart");
        let mut missing = self.missing(&wanted);
        loop {
            if missing.is_empty() {
                break;
            }
            let mut progress = false;
            for i in 0..n {
                if self.loaded[i] {
                    continue;
                }
                let defines = self.mods[i].syms.iter().any(|s| s.is_public() && missing.contains(&s.name));
                if defines {
                    self.load_module(i);
                    for s in &self.mods[i].syms {
                        if s.is_public() {
                            missing.remove(&s.name);
                        } else if s.kind == K_EXTERN {
                            let nm = self.rename(&s.name);
                            if !self.defs.contains_key(&nm) {
                                missing.insert(nm);
                            }
                        }
                    }
                    progress = true;
                    if restart {
                        break;
                    }
                }
            }
            if !progress {
                break;
            }
        }
        Ok(())
    }

    /// The name an external reference resolves to after -e renaming.
    pub fn rename(&self, name: &str) -> String {
        for (new, old) in &self.opts.renames {
            if old == name {
                return new.clone();
            }
        }
        name.to_string()
    }

    fn missing(&self, extra: &[String]) -> HashSet<String> {
        let mut out = HashSet::new();
        for (i, m) in self.mods.iter().enumerate() {
            if !self.loaded[i] {
                continue;
            }
            for s in &m.syms {
                if s.kind == K_EXTERN {
                    let n = self.rename(&s.name);
                    if !self.defs.contains_key(&n) {
                        out.insert(n);
                    }
                }
            }
        }
        for e in extra {
            if !self.defs.contains_key(e) {
                out.insert(e.clone());
            }
        }
        out
    }

    fn load_module(&mut self, i: usize) {
        self.loaded[i] = true;
        self.rank[i] = self.load_order.len();
        self.load_order.push(i);
        let syms: Vec<(usize, String, u8)> = self.mods[i]
            .syms
            .iter()
            .enumerate()
            .filter(|(_, s)| s.is_public())
            .map(|(k, s)| (k, s.name.clone(), s.kind))
            .collect();
        for (k, name, kind) in syms {
            match self.defs.get(&name) {
                None => {
                    self.defs.insert(name, Def::Sym(i, k));
                }
                Some(Def::Sym(m2, k2)) => {
                    let (m2, k2) = (*m2, *k2);
                    let old_weak = self.mods[m2].syms[k2].kind == K_WEAK_REL;
                    if kind == K_WEAK_REL {
                        // among weak copies the one from the earliest module in the input wins
                        if old_weak && i < m2 {
                            self.defs.insert(name, Def::Sym(i, k));
                        }
                        continue;
                    }
                    if old_weak {
                        self.defs.insert(name, Def::Sym(i, k));
                    } else {
                        let a = self.mods[m2].name.clone();
                        let fa = self.files[self.mods[m2].file].clone();
                        let b = self.mods[i].name.clone();
                        let fb = self.files[self.mods[i].file].clone();
                        self.error(27, format!("Entry \"{}\" in module {} ( {} ) redefined in module {} ( {} )", name, a, fa, b, fb));
                    }
                }
                Some(Def::Abs(_)) => {
                    let b = self.mods[i].name.clone();
                    let fb = self.files[self.mods[i].file].clone();
                    self.error(27, format!("Entry \"{}\" in module ?ABS_ENTRY_MOD ( Absolute ) redefined in module {} ( {} )", name, b, fb));
                }
            }
        }
    }

    // -----------------------------------------------------------------------------------------
    // Which segment parts are needed

    /// The part a global symbol lives in, if it is relative.
    pub fn def_part(&self, name: &str) -> Option<PartKey> {
        match self.defs.get(name)? {
            Def::Sym(m, k) => {
                let s = &self.mods[*m].syms[*k];
                if s.is_rel() {
                    self.mods[*m].part_ix.get(&s.idx).map(|&pi| (*m, pi))
                } else {
                    None
                }
            }
            Def::Abs(_) => None,
        }
    }

    /// Parts that define a weak public whose chosen definition is elsewhere: they are left out and
    /// references to them go to the chosen definition (with the offset difference).
    pub fn find_superseded(&mut self) {
        for m in 0..self.mods.len() {
            if !self.loaded[m] {
                continue;
            }
            for s in &self.mods[m].syms {
                if s.kind != K_WEAK_REL {
                    continue;
                }
                let Some(&pi) = self.mods[m].part_ix.get(&s.idx) else { continue };
                if let Some(Def::Sym(m2, k2)) = self.defs.get(&s.name) {
                    if *m2 != m {
                        let s2 = &self.mods[*m2].syms[*k2];
                        if let Some(&p2) = self.mods[*m2].part_ix.get(&s2.idx) {
                            self.superseded.insert((m, pi), ((*m2, p2), s2.value as i64 - s.value as i64));
                        }
                    }
                }
            }
        }
    }

    /// The part that really stands for (m, pi).
    pub fn real(&self, k: PartKey) -> PartKey {
        self.superseded.get(&k).map(|x| x.0).unwrap_or(k)
    }

    pub fn select(&mut self) {
        self.find_superseded();
        let mut work: Vec<PartKey> = Vec::new();
        let mut undefined: Vec<(String, usize)> = Vec::new();
        let mut seen_undef: HashSet<String> = HashSet::new();
        let mut follow = |me: &Linker, m: usize, r: Ref, work: &mut Vec<PartKey>, und: &mut Vec<(String, usize)>| match r {
            Ref::Part(no) => {
                if let Some(&pi) = me.mods[m].part_ix.get(&no) {
                    work.push(me.real((m, pi)));
                }
            }
            Ref::Ext(e) => {
                if let Some(n) = me.mods[m].ext.get(&e) {
                    let n = me.rename(n);
                    match me.def_part(&n) {
                        Some(k) => work.push(k),
                        None => {
                            if !me.defs.contains_key(&n) && seen_undef.insert(n.clone()) {
                                und.push((n, m));
                            }
                        }
                    }
                }
            }
        };
        for m in 0..self.mods.len() {
            if !self.loaded[m] {
                continue;
            }
            for (pi, p) in self.mods[m].parts.iter().enumerate() {
                if p.root() && !self.superseded.contains_key(&(m, pi)) {
                    work.push((m, pi));
                }
            }
            for r in self.mods[m].mod_refs.clone() {
                follow(self, m, r, &mut work, &mut undefined);
            }
        }
        let mut roots: Vec<String> = self.opts.entry.iter().cloned().collect();
        roots.extend(self.opts.required.clone());
        for e in &roots {
            match self.def_part(e) {
                Some(k) => work.push(k),
                None => {
                    if !self.defs.contains_key(e) {
                        undefined.push((e.clone(), usize::MAX));
                    }
                }
            }
        }
        let bfs = std::env::var("XL_GC").as_deref() == Ok("bfs");
        let mut head = 0usize;
        loop {
            let k = if bfs {
                if head >= work.len() {
                    break;
                }
                head += 1;
                work[head - 1]
            } else {
                match work.pop() {
                    Some(k) => k,
                    None => break,
                }
            };
            if !self.included.insert(k) {
                continue;
            }
            self.incl_seq.insert(k, self.incl_seq.len());
            let refs = self.mods[k.0].parts[k.1].refs.clone();
            for r in refs {
                follow(self, k.0, r, &mut work, &mut undefined);
            }
        }
        for (n, m) in &undefined {
            let (mn, f) = if *m == usize::MAX {
                ("?ABS_ENTRY_MOD".to_string(), "Absolute".to_string())
            } else {
                (self.mods[*m].name.clone(), self.files[self.mods[*m].file].clone())
            };
            self.error(46, format!("Undefined external \"{}\" referred in {} ( {} )", n, mn, f));
        }
        self.undefined = undefined;
    }

    // -----------------------------------------------------------------------------------------
    // Placement

    fn env_eval(&self, s: &str) -> Result<i64, String> {
        let k = self.known_defs();
        opts::eval(s, &mut DefEnv { known: &k }).map_err(|e| if let Some(x) = e.strip_prefix('?') { format!("Undefined symbol {}", x) } else { e })
    }

    fn env_ranges(&self, s: &str) -> Result<Vec<Range>, String> {
        let k = self.known_defs();
        opts::ranges(s, &mut DefEnv { known: &k }).map_err(|e| if let Some(x) = e.strip_prefix('?') { format!("Undefined symbol {}", x) } else { e })
    }

    /// Included parts of a segment, in module order then part order.
    fn seg_parts(&self, name: &str) -> Vec<PartKey> {
        let mut v: Vec<PartKey> = self.included.iter().copied().filter(|&(m, p)| self.mods[m].parts[p].seg == name && self.mods[m].parts[p].abs.is_none()).collect();
        if std::env::var("XL_RANK").as_deref() == Ok("1") {
            v.sort_by_key(|&(m, p)| (self.rank[m], p));
        } else {
            v.sort();
        }
        v
    }

    fn note_seg(&mut self, name: &str, mem: u8, lo: i64, hi: i64, packed: bool) {
        let e = self.segs.entry(name.to_string()).or_default();
        e.mem = mem;
        e.packed |= packed;
        if hi >= lo {
            e.lo = Some(e.lo.map_or(lo, |x| x.min(lo)));
            e.hi = Some(e.hi.map_or(hi, |x| x.max(hi)));
        } else if e.lo.is_none() {
            // empty segment: remember where it would start
            e.lo = Some(lo);
        }
    }

    pub fn place(&mut self) {
        // shares (-U)
        for s in self.opts.shares.clone() {
            if let Some((a, b)) = s.split_once('=') {
                let (ma, ra) = opts::split_mem(a);
                let (mb, rb) = opts::split_mem(b);
                if let (Ok(ra), Ok(rb)) = (self.env_ranges(&ra), self.env_ranges(&rb)) {
                    if let (Some(x), Some(y)) = (ra.first(), rb.first()) {
                        self.mem.shares.push((space_of(mem_by_name(&ma)), x.lo, x.hi, space_of(mem_by_name(&mb)), y.lo));
                    }
                }
            }
        }
        // absolute parts first
        let mut abs_parts: Vec<PartKey> = self.included.iter().copied().filter(|&(m, p)| self.mods[m].parts[p].abs.is_some()).collect();
        abs_parts.sort();
        for (m, p) in abs_parts {
            let part = &self.mods[m].parts[p];
            let a = part.abs.unwrap() as i64;
            let sp = space_of(part.mem());
            let size = part.size as i64;
            let name = part.seg.clone();
            let mem = part.mem();
            self.addr.insert((m, p), a);
            self.mem.occupy(sp, a, a + size - 1);
            self.note_seg(&name, mem, a, a + size - 1, false);
        }
        // code address translation (-M)
        for mp in self.opts.maps.clone() {
            let k = self.known_defs();
            match opts::mapping(&mp.text, &mut DefEnv { known: &k }) {
                Ok(v) => self.code_map.extend(v),
                Err(e) => self.error(15, format!("{} in -M{}", e, mp.text)),
            }
        }
        let placements = self.opts.placements.clone();
        for pl in &placements {
            let ranges = match self.env_ranges(&pl.ranges) {
                Ok(r) => r,
                Err(e) => {
                    self.error(15, format!("{} in {}", e, pl.text));
                    continue;
                }
            };
            let mem = mem_by_name(&pl.mem);
            let sp = space_of(mem);
            if pl.packed {
                self.place_packed(pl, sp, mem, &ranges);
            } else {
                self.place_seq(pl, sp, mem, &ranges);
            }
            // -Q copies whose source has just been placed
            for (src, dst) in self.opts.inits.clone() {
                if pl.segs.iter().any(|s| s.name == dst) && !self.copies.iter().any(|c| c.1 == dst) {
                    let _ = src;
                }
            }
        }
        // anything left unplaced
        let mut left: Vec<PartKey> = self.included.iter().copied().filter(|k| !self.addr.contains_key(k)).collect();
        left.sort();
        let mut reported = HashSet::new();
        for (m, p) in left {
            let part = &self.mods[m].parts[p];
            if part.size == 0 {
                continue;
            }
            if reported.insert(part.seg.clone()) {
                let s = part.seg.clone();
                self.error(16, format!("Segment {} (size: {:#x}) is not placed (no segment placement command)", s, part.size));
            }
        }
    }

    /// Size of a part when it starts at `at` (alignment inside a block).
    fn layout(&self, keys: &[PartKey], at: i64) -> (Vec<i64>, i64) {
        let mut p = at;
        let mut offs = Vec::new();
        for &(m, pi) in keys {
            let part = &self.mods[m].parts[pi];
            let a = 1i64 << part.align().min(16);
            p = (p + a - 1) / a * a;
            offs.push(p);
            p += part.size as i64;
        }
        (offs, p - at)
    }

    fn place_seq(&mut self, pl: &opts::Placement, sp: u8, mem: u8, ranges: &[Range]) {
        let mut cur: Option<i64> = None;
        for spec in &pl.segs {
            // the -Q initializer of another segment
            if let Some((src, _)) = self.opts.inits.iter().find(|(_, d)| *d == spec.name).cloned() {
                self.place_copy(&src, &spec.name, sp, mem, ranges, pl.packed, cur);
                continue;
            }
            let parts = self.seg_parts(&spec.name);
            let common = parts.iter().any(|&(m, p)| self.mods[m].parts[p].common());
            let forced = spec.size.as_ref().and_then(|s| self.env_eval(s).ok());
            let align = parts.first().map(|&(m, p)| self.mods[m].parts[p].align()).unwrap_or(0);
            let size = if common {
                parts.iter().map(|&(m, p)| self.mods[m].parts[p].size as i64).max().unwrap_or(0)
            } else {
                let (_, s) = self.layout(&parts, 0);
                s
            };
            let total = forced.map(|f| f.max(size)).unwrap_or(size);
            let mut at = None;
            if pl.top {
                for r in ranges.iter().rev() {
                    if let Some(a) = self.mem.top_fit(sp, r, total, align) {
                        at = Some(a);
                        break;
                    }
                }
            } else {
                for r in ranges {
                    let from = match cur {
                        Some(c) if c >= r.lo && (r.open || c <= r.hi + 1) => c,
                        Some(c) if c > r.lo => continue,
                        _ => r.lo,
                    };
                    if let Some(a) = self.mem.first_fit(sp, r, from, total, align) {
                        at = Some(a);
                        break;
                    }
                }
            }
            let Some(start) = at else {
                self.error(16, format!("Segment {} (size: {:#x}) is too long for segment definition. At least {:#x} more bytes needed. The problem occurred while processing the segment placement command \"{}\"", spec.name, total, total, pl.text));
                continue;
            };
            if common {
                for &k in &parts {
                    self.addr.insert(k, start);
                }
            } else {
                let (offs, _) = self.layout(&parts, start);
                for (k, o) in parts.iter().zip(offs) {
                    self.addr.insert(*k, o);
                }
            }
            self.mem.occupy(sp, start, start + total - 1);
            self.note_seg(&spec.name, mem, start, start + total - 1, false);
            *self.seg_bytes.entry(mem).or_default() += total;
            if common {
                if let Some(si) = self.segs.get_mut(&spec.name) {
                    si.common = true;
                }
            }
            cur = Some(start + total);
        }
    }

    /// Blocks of a packed placement: parts kept with the next part of the same segment of the
    /// same module, unless they may be reordered.
    fn blocks(&self, pl: &opts::Placement) -> Vec<(Vec<PartKey>, i64, u32)> {
        let mut out = Vec::new();
        let mut names: Vec<String> = pl.segs.iter().map(|s| s.name.clone()).collect();
        if std::env::var("XL_SEGS").as_deref() == Ok("alpha") {
            names.sort();
        }
        if std::env::var("XL_SEGS").as_deref() == Ok("rev") {
            names.reverse();
        }
        for name in &names {
            let seg_start = out.len();
            let parts = self.seg_parts(name);
            let mut i = 0;
            while i < parts.len() {
                let mut blk = vec![parts[i]];
                while i + 1 < parts.len() {
                    let (m, p) = parts[i];
                    let (m2, _) = parts[i + 1];
                    if m2 == m && !self.mods[m].parts[p].reorder() {
                        i += 1;
                        blk.push(parts[i]);
                    } else {
                        break;
                    }
                }
                i += 1;
                let (_, size) = self.layout(&blk, 0);
                let (m, p) = blk[0];
                let align = self.mods[m].parts[p].align();
                out.push((blk, size, align));
            }
            if let Ok(v) = std::env::var("XL_PARTREV") {
                let start = seg_start;
                let tail = &mut out[start..];
                match v.as_str() {
                    "1" => tail.sort_by_key(|b| (b.0[0].0, std::cmp::Reverse(b.0[0].1))),
                    "2" => tail.sort_by_key(|b| (std::cmp::Reverse(b.0[0].0), std::cmp::Reverse(b.0[0].1))),
                    "3" => tail.sort_by_key(|b| (std::cmp::Reverse(b.0[0].0), b.0[0].1)),
                    _ => {}
                }
            }
        }
        // order the blocks are handed to the sort (experiment switch while matching the original)
        match std::env::var("XL_ORDER").as_deref() {
            Ok("mod") => out.sort_by_key(|b| b.0[0]),
            Ok("modrev") => {
                out.sort_by_key(|b| b.0[0]);
                out.reverse();
            }
            Ok("rev") => out.reverse(),
            Ok("incl") => out.sort_by_key(|b| b.0.iter().map(|k| self.incl_seq.get(k).copied().unwrap_or(usize::MAX)).min()),
            _ => {}
        }
        out
    }

    fn place_packed(&mut self, pl: &opts::Placement, sp: u8, mem: u8, ranges: &[Range]) {
        let mut blocks = self.blocks(pl);
        // the original sorts with the C++ library's unstable sort, biggest first
        if std::env::var("XL_SORT").as_deref() == Ok("stable") {
            blocks.sort_by(|a, b| b.1.cmp(&a.1));
        } else if std::env::var("XL_SORT").as_deref() == Ok("parts") {
            // sort every part by the size of its block, then take blocks in first-seen order
            let mut items: Vec<(usize, i64)> = Vec::new();
            for (bi, b) in blocks.iter().enumerate() {
                for _ in &b.0 {
                    items.push((bi, b.1));
                }
            }
            msort::sort_by(&mut items, |a, b| a.1 > b.1);
            let mut seen = vec![false; blocks.len()];
            let mut nb = Vec::new();
            for (bi, _) in items {
                if !seen[bi] {
                    seen[bi] = true;
                    nb.push(blocks[bi].clone());
                }
            }
            blocks = nb;
        } else {
            msort::sort_by(&mut blocks, |a, b| a.1 > b.1);
        }
        for spec in &pl.segs {
            if let Some((src, _)) = self.opts.inits.iter().find(|(_, d)| *d == spec.name).cloned() {
                self.place_copy(&src, &spec.name, sp, mem, ranges, true, None);
            }
        }
        for (blk, size, align) in blocks {
            let mut at = None;
            for r in ranges {
                if let Some(a) = self.mem.first_fit(sp, r, r.lo, size, align) {
                    // alignment inside the block may change its size
                    let (_, s2) = self.layout(&blk, a);
                    if s2 == size || self.mem.is_free(sp, a, a + s2 - 1) && (r.open || a + s2 - 1 <= r.hi) {
                        at = Some(a);
                        break;
                    }
                }
            }
            let Some(start) = at else {
                let (m, p) = blk[0];
                let name = self.mods[m].parts[p].seg.clone();
                self.error(16, format!("Segment {} (size: {:#x}) is too long for segment definition. The problem occurred while processing the segment placement command \"{}\"", name, size, pl.text));
                continue;
            };
            let (offs, s2) = self.layout(&blk, start);
            for (k, o) in blk.iter().zip(offs) {
                self.addr.insert(*k, o);
                let part = &self.mods[k.0].parts[k.1];
                let nm = part.seg.clone();
                let sz = part.size as i64;
                self.note_seg(&nm, mem, o, o + sz - 1, true);
            }
            self.mem.occupy(sp, start, start + s2 - 1);
            *self.seg_bytes.entry(mem).or_default() += s2;
        }
    }

    /// Place the initializer copy of segment `src` (as one block keeping its layout).
    fn place_copy(&mut self, src: &str, dst: &str, sp: u8, mem: u8, ranges: &[Range], packed: bool, from: Option<i64>) {
        let Some(info) = self.segs.get(src).cloned() else { return };
        let (Some(lo), Some(hi)) = (info.lo, info.hi) else { return };
        let size = hi - lo + 1;
        let mut at = None;
        for r in ranges {
            let f = from.filter(|&c| c >= r.lo && c <= r.hi).unwrap_or(r.lo);
            if let Some(a) = self.mem.first_fit(sp, r, f, size, 0) {
                at = Some(a);
                break;
            }
        }
        match at {
            Some(a) => {
                self.mem.occupy(sp, a, a + size - 1);
                self.note_seg(dst, mem, a, a + size - 1, packed);
                *self.seg_bytes.entry(mem).or_default() += size;
                self.copies.push((src.to_string(), dst.to_string(), lo, a, size));
            }
            None => self.error(16, format!("Segment {} (size: {:#x}) is too long for segment definition", dst, size)),
        }
    }

    // -----------------------------------------------------------------------------------------
    // Fix-ups

    pub fn sym_value(&self, name: &str) -> Option<i64> {
        match self.defs.get(name)? {
            Def::Abs(i) => Some(self.abs_defs[*i].1),
            Def::Sym(m, k) => {
                let s = &self.mods[*m].syms[*k];
                if s.kind == K_PUB_ABS || s.kind == obj::K_LOC_ABS {
                    return Some(s.value as i64);
                }
                let pi = *self.mods[*m].part_ix.get(&s.idx)?;
                let a = *self.addr.get(&(*m, pi))?;
                Some(a + s.value as i64)
            }
        }
    }

    fn seg_bounds(&self, m: usize, no: u32) -> Option<(i64, i64)> {
        let p = self.mods[m].part(no)?;
        let info = self.segs.get(&p.seg)?;
        let lo = info.lo?;
        let hi = info.hi.map(|h| h + 1).unwrap_or(lo);
        Some((lo, hi))
    }

    pub fn relocate(&mut self) {
        let mut keys: Vec<PartKey> = self.included.iter().copied().collect();
        keys.sort();
        let mut errs: Vec<Msg> = Vec::new();
        for (m, pi) in keys {
            let Some(&base) = self.addr.get(&(m, pi)) else { continue };
            let part = &self.mods[m].parts[pi];
            let sp = space_of(part.mem());
            // where the bytes go: a -Q copy writes them into the initializer instead
            let copy = self.copies.iter().find(|c| c.0 == part.seg).cloned();
            let mut out: Vec<(i64, u8)> = Vec::new();
            for ch in &part.chunks {
                let mut pc = base + ch.off as i64;
                let mut st: Vec<i64> = Vec::new();
                let mut msg = String::new();
                for op in &ch.ops {
                    match op {
                        Op::Bytes(b) => {
                            for &x in b {
                                out.push((pc, x));
                                pc += 1;
                            }
                        }
                        Op::PushAbs(v) => st.push(*v),
                        Op::PushRel(no, off) => {
                            let a = self.mods[m].part_ix.get(no).and_then(|&p2| match self.superseded.get(&(m, p2)) {
                                Some((k2, d)) => self.addr.get(k2).map(|x| x + d),
                                None => self.addr.get(&(m, p2)).copied(),
                            });
                            st.push(a.unwrap_or(0) + off);
                        }
                        Op::PushExt(e, off) => {
                            let n = self.mods[m].ext.get(e).map(|n| self.rename(n)).unwrap_or_default();
                            st.push(self.sym_value(&n).unwrap_or(0) + off);
                        }
                        Op::PushSfb(no, off) => st.push(self.seg_bounds(m, *no).map(|b| b.0).unwrap_or(0) + off),
                        Op::PushSfe(no, off) => st.push(self.seg_bounds(m, *no).map(|b| b.1).unwrap_or(0) + off),
                        Op::PushPcr(off) => st.push(pc + off),
                        Op::Bin(t) => {
                            let b = st.pop().unwrap_or(0);
                            let a = st.pop().unwrap_or(0);
                            st.push(bin(*t, a, b));
                        }
                        Op::Un(t) => {
                            let a = st.pop().unwrap_or(0);
                            st.push(match t {
                                0x6B => a.wrapping_neg(),
                                0x6C => !a,
                                0x8C => (a == 0) as i64,
                                0x8D => (a != 0) as i64,
                                0x9A => a & 0xFFFF,
                                0x9B => (a >> 16) & 0xFFFF,
                                _ => a,
                            });
                        }
                        Op::Arg(t, n) => match t {
                            0x6D => {
                                let a = st.pop().unwrap_or(0);
                                st.push(((a as u32 as u64) << n) as u32 as i32 as i64);
                            }
                            0x6E => {
                                let a = st.pop().unwrap_or(0);
                                st.push(((a as u32) >> (*n).min(31)) as i64);
                            }
                            0x71 => {
                                let k = *n as usize;
                                let v = if st.len() > k { st[st.len() - 1 - k] } else { 0 };
                                st.push(v);
                            }
                            0x99 => {
                                let a = st.pop().unwrap_or(0);
                                st.push((a >> (8 * n)) & 0xFF);
                            }
                            _ => {}
                        },
                        Op::Copy => {
                            let v = *st.last().unwrap_or(&0);
                            st.push(v);
                        }
                        Op::Swap => {
                            let l = st.len();
                            if l >= 2 {
                                st.swap(l - 1, l - 2);
                            }
                        }
                        Op::Drop => {
                            st.pop();
                        }
                        Op::Error(s) => msg = s.clone(),
                        Op::Check(lo, hi) => {
                            let v = *st.last().unwrap_or(&0);
                            let v32 = v as i32 as i64;
                            let ok = (v >= *lo && v <= *hi) || (v32 >= *lo && v32 <= *hi && v > 0xFFFF_FFFF);
                            if !ok && !self.opts.range_check_off {
                                errs.push(range_msg(&msg, v, *lo, *hi, &self.mods[m].name, &part.seg, pc - base));
                            }
                        }
                        Op::Check2 => {
                            let b = st.pop().unwrap_or(0);
                            let a = *st.last().unwrap_or(&0);
                            if a != b {
                                errs.push(Msg { sev: 'e', id: 18, text: format!("Range error, \n {}", msg.trim()) });
                            }
                        }
                        Op::Pop(n) => {
                            let v = st.pop().unwrap_or(0);
                            for k in 0..*n {
                                out.push((pc, (v >> (8 * k)) as u8));
                                pc += 1;
                            }
                        }
                        Op::Quest(a, b) => {
                            let c = st.pop().unwrap_or(0);
                            st.push(if c != 0 { *a as i64 } else { *b as i64 });
                        }
                        Op::QuestVar => {
                            let c = st.pop().unwrap_or(0);
                            let b = st.pop().unwrap_or(0);
                            let a = st.pop().unwrap_or(0);
                            st.push(if c != 0 { b } else { a });
                        }
                    }
                }
            }
            let (sp_out, shift) = match &copy {
                Some((_, dst, src_lo, dst_lo, _)) => {
                    let dmem = self.segs.get(dst).map(|s| s.mem).unwrap_or(1);
                    (space_of(dmem), dst_lo - src_lo)
                }
                None => (sp, 0),
            };
            let img = self.image.entry(sp_out).or_default();
            for (a, b) in out {
                img.insert(a + shift, b);
            }
        }
        self.msgs.extend(errs);
        // entry point
        if let Some(e) = self.opts.entry.clone() {
            self.entry = self.sym_value(&e);
            self.entry_mod = match self.defs.get(&e) {
                Some(Def::Sym(m, _)) => Some(*m),
                _ => None,
            };
        }
    }

    /// Resolve assembler statement offsets only for included, placed code.
    /// These are assembler locations; C provenance is a separate step.
    pub fn source_locations(&self) -> Vec<LinkedSourceLine> {
        let mut lines = Vec::new();
        for (m, module) in self.mods.iter().enumerate() {
            for source in &module.source_lines {
                let Some(&pi) = module.part_ix.get(&source.part) else { continue };
                if !self.included.contains(&(m, pi)) || space_of(module.parts[pi].mem()) != 1 {
                    continue;
                }
                let (Some(base), Some(file)) = (self.addr.get(&(m, pi)), module.source_files.get(&source.file)) else { continue };
                let logical = base + source.offset as i64;
                lines.push(LinkedSourceLine { file: file.clone(), line: source.line, logical, physical: self.phys(logical) });
            }
        }
        lines
    }

    /// Associate placed assembler instructions with explicit compiler C-line
    /// markers. No inference is made from the human-readable source listing.
    /// A missing sidecar is reported instead of fabricating source positions.
    pub fn c_source_locations(&self) -> Result<Vec<LinkedSourceLine>, String> {
        let mut files: HashMap<String, Vec<Option<(String, u32)>>> = HashMap::new();
        let mut result = Vec::new();
        for asm in self.source_locations() {
            if !files.contains_key(&asm.file) {
                let content = std::fs::read_to_string(&asm.file)
                    .map_err(|e| format!("cannot read debug assembler source '{}': {}", asm.file, e))?;
                let mut source = None;
                let mut active = None;
                let mut locations = Vec::new();
                for line in content.lines() {
                    let t = line.trim();
                    if let Some(hex) = t.strip_prefix("// ICC8051-DEBUG-FILE ") {
                        if !hex.is_ascii() || hex.len() % 2 != 0 { return Err("invalid debug source filename".into()); }
                        let bytes = (0..hex.len()).step_by(2)
                            .map(|i| u8::from_str_radix(&hex[i..i+2], 16))
                            .collect::<Result<Vec<_>, _>>()
                            .map_err(|_| "invalid debug source filename")?;
                        let path = String::from_utf8(bytes).map_err(|_| "invalid debug source filename")?;
                        if path.is_empty() { return Err("missing debug source filename".into()); }
                        source = Some(path);
                    } else if let Some(value) = t.strip_prefix("// ICC8051-DEBUG-LINE ") {
                        active = Some(value.parse::<u32>().map_err(|_| "invalid debug source line")?);
                    } else if t.to_ascii_uppercase().starts_with("RSEG ") {
                        active = None;
                    }
                    locations.push(source.as_ref().zip(active).map(|(path, line)| (path.clone(), line)));
                }
                files.insert(asm.file.clone(), locations);
            }
            if let Some(locations) = files.get(&asm.file) {
                if let Some(Some((path, line))) = asm.line.checked_sub(1).and_then(|i| locations.get(i as usize)) {
                    result.push(LinkedSourceLine { file: path.clone(), line: *line, logical: asm.logical, physical: asm.physical });
                }
            }
        }
        Ok(result)
    }

    /// Logical code address → physical (after -M).
    pub fn phys(&self, a: i64) -> i64 {
        for (r, d) in &self.code_map {
            if a >= r.lo && a <= r.hi {
                return d + (a - r.lo);
            }
        }
        a
    }

    pub fn run(&mut self) -> Result<(), String> {
        self.load()?;
        self.select();
        self.place();
        if let Ok(p) = std::env::var("XL_FORCE_MAP") {
            self.force_from_map(&p);
        }
        self.relocate();
        Ok(())
    }

    /// Physical code address → logical (inverse of -M).
    pub fn logical(&self, p: i64) -> i64 {
        for (r, d) in &self.code_map {
            let len = r.hi - r.lo + 1;
            if p >= *d && p < d + len {
                return r.lo + (p - d);
            }
        }
        p
    }

    /// Test aid: take every part's address from a map file written by the original linker, so
    /// the fix-ups and output can be compared byte for byte independently of packing order.
    pub fn force_from_map(&mut self, path: &str) {
        let Ok(b) = std::fs::read(path) else { return };
        let text: String = b.iter().map(|&c| c as char).collect();
        let mut by_name: HashMap<String, usize> = HashMap::new();
        for (i, m) in self.mods.iter().enumerate() {
            if self.loaded[i] {
                by_name.entry(m.name.clone()).or_insert(i);
            }
        }
        let mut module: Option<usize> = None;
        let mut last: Option<(String, i64)> = None;
        for line in text.lines() {
            if let Some(p) = line.find("MODULE, NAME : ") {
                module = by_name.get(line[p + 15..].trim()).copied();
                continue;
            }
            if let Some(p) = line.find("segment, address: ") {
                let rest = &line[p + 18..];
                let mut it = rest.split_whitespace();
                let mem = it.next().unwrap_or("").to_string();
                let a = it.next().unwrap_or("").trim_end_matches(',');
                let a = a.split('.').next().unwrap_or("");
                if let Ok(v) = i64::from_str_radix(a, 16) {
                    last = Some((mem, v));
                }
                continue;
            }
            if let Some(p) = line.starts_with("  Segment part ").then_some(2) {
                let no: String = line[p + 13..].chars().take_while(|c| c.is_ascii_digit()).collect();
                if let (Some(m), Some((mem, a)), Ok(no)) = (module, last.clone(), no.parse::<u32>()) {
                    if let Some(&pi) = self.mods[m].part_ix.get(&no) {
                        if self.included.contains(&(m, pi)) && self.mods[m].parts[pi].abs.is_none() {
                            let la = if mem == "CODE" { self.logical(a) } else { a };
                            if std::env::var("XL_DBG").is_ok() && self.mods[m].name == "AF" { eprintln!("force AF#{} {} {:x} -> {:x}", no, mem, a, la); }
                            self.addr.insert((m, pi), la);
                        }
                    }
                }
            }
        }
        // segment bounds from the new addresses
        let keys: Vec<PartKey> = self.addr.keys().copied().collect();
        let mut fresh: BTreeMap<String, (i64, i64)> = BTreeMap::new();
        for k in keys {
            let p = &self.mods[k.0].parts[k.1];
            let a = self.addr[&k];
            if p.size == 0 {
                continue;
            }
            let e = fresh.entry(p.seg.clone()).or_insert((a, a + p.size as i64 - 1));
            e.0 = e.0.min(a);
            e.1 = e.1.max(a + p.size as i64 - 1);
        }
        for (n, (lo, hi)) in fresh {
            if let Some(s) = self.segs.get_mut(&n) {
                s.lo = Some(lo);
                s.hi = Some(hi);
            }
        }
        for c in self.copies.iter_mut() {
            if let Some(s) = self.segs.get(&c.0) {
                if let Some(lo) = s.lo {
                    c.2 = lo;
                }
            }
        }
    }
}

fn bin(t: u8, a: i64, b: i64) -> i64 {
    let ua = a as u32;
    let ub = b as u32;
    match t {
        0x63 => a.wrapping_add(b),
        0x64 => a.wrapping_sub(b),
        0x65 => a.wrapping_mul(b),
        0x66 => {
            if b == 0 {
                0
            } else {
                a / b
            }
        }
        0x67 => {
            if b == 0 {
                0
            } else {
                a % b
            }
        }
        0x68 => a & b,
        0x69 => a | b,
        0x6A => a ^ b,
        0x82 => (a > b) as i64,
        0x83 => (ua > ub) as i64,
        0x84 => (a >= b) as i64,
        0x85 => (ua >= ub) as i64,
        0x86 => (a < b) as i64,
        0x87 => (ua < ub) as i64,
        0x88 => (a <= b) as i64,
        0x89 => (ua <= ub) as i64,
        0x8A => (a == b) as i64,
        0x8B => (a != b) as i64,
        0x8D => (b != 0) as i64,
        0x8E => (a != 0 && b != 0) as i64,
        0x8F => (a != 0 || b != 0) as i64,
        0x90 => ((a != 0) ^ (b != 0)) as i64,
        0xAA => {
            if b >= 64 {
                if a < 0 {
                    -1
                } else {
                    0
                }
            } else {
                a >> b.max(0)
            }
        }
        0xAB => {
            if b >= 64 {
                0
            } else {
                a << b.max(0)
            }
        }
        _ => 0,
    }
}

fn range_msg(msg: &str, v: i64, lo: i64, hi: i64, module: &str, seg: &str, off: i64) -> Msg {
    let text = if msg.trim().is_empty() {
        format!("Range error, value {:#x} out of range [{:#x}, {:#x}] in module {}, segment {} at offset {:#x}", v, lo, hi, module, seg, off)
    } else {
        format!("Range error, {}\n       Value {:#x} out of range [{:#x}, {:#x}] in module {}, segment {} at offset {:#x}", msg.trim(), v, lo, hi, module, seg, off)
    };
    Msg { sev: 'e', id: 18, text }
}

#[cfg(test)]
mod debug_location_tests {
    use super::*;

    #[test]
    fn maps_real_compiler_debug_markers_to_placed_code() {
        let data = include_bytes!("../tests/fixtures/icc_debug_sample.r51");
        let mut modules = obj::load_file(data, 0).unwrap();
        modules[0].source_files.insert(0, concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/icc_debug_sample.r51.s51").into());
        let mut linker = Linker { mods: modules, ..Default::default() };
        for (pi, part) in linker.mods[0].parts.iter().enumerate() {
            if space_of(part.mem()) == 1 {
                linker.included.insert((0, pi));
                linker.addr.insert((0, pi), 0x100 + (pi as i64) * 0x100);
            }
        }
        let lines = linker.c_source_locations().unwrap();
        assert!(lines.iter().any(|x| x.line == 3 && x.file.ends_with("sample.c")));
        assert!(lines.iter().any(|x| x.line == 4 && x.file.ends_with("sample.c")));
        let line3 = lines.iter().find(|x| x.line == 3).unwrap();
        let line4 = lines.iter().find(|x| x.line == 4).unwrap();
        assert!(line3.logical < line4.logical);
    }

    #[test]
    fn maps_explicit_c_markers_after_placement() {
        let data = include_bytes!("../tests/fixtures/ubrof_debug_c.r51");
        let mut modules = obj::load_file(data, 0).unwrap();
        modules[0].source_files.insert(0, concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/ubrof_debug_c.s51").into());
        let mut linker = Linker { mods: modules, ..Default::default() };
        linker.included.insert((0, 0));
        linker.addr.insert((0, 0), 0x1234);
        let locations = linker.c_source_locations().unwrap();
        assert_eq!(locations.iter().map(|x| (x.file.as_str(), x.line, x.logical)).collect::<Vec<_>>(),
                   vec![("example.c", 3, 0x1234), ("example.c", 4, 0x1235)]);
    }

    #[test]
    fn resolves_only_included_code_and_applies_mapping() {
        let data = include_bytes!("../tests/fixtures/ubrof_debug_lines.r51");
        let modules = obj::load_file(data, 0).unwrap();
        let mut linker = Linker { mods: modules, ..Default::default() };
        assert!(linker.source_locations().is_empty());
        linker.included.insert((0, 0));
        linker.addr.insert((0, 0), 0x100);
        linker.code_map.push((Range { lo: 0x100, hi: 0x1ff, open: false }, 0x8000));
        let locations = linker.source_locations();
        assert_eq!(locations.len(), 2);
        assert_eq!((locations[0].line, locations[0].logical, locations[0].physical), (4, 0x100, 0x8000));
        assert_eq!((locations[1].line, locations[1].logical, locations[1].physical), (5, 0x101, 0x8001));
        assert!(locations[0].file.ends_with("ubrof-debug-test.s51"));
    }
}
