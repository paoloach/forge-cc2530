//! The compiled module: segment parts made of labels, instructions and data, with the byte
//! encoding and relocations needed by the list file and the object file.

use crate::lex::Loc;

#[derive(Clone, Debug, PartialEq)]
pub enum Target {
    /// A symbol (public, external or a label of another part).
    Sym(String),
    /// A label inside the same part.
    Label(String),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum RelKind {
    /// 16-bit address, high byte first (LCALL, LJMP, MOV DPTR,#).
    Abs16,
    /// 8-bit direct address or immediate low byte.
    Low8,
    /// High byte of an address.
    High8,
    /// 16-bit data, low byte first (DW).
    Data16,
    /// 24-bit data, low byte first (DC24).
    Data24,
}

#[derive(Clone, Debug)]
pub struct Reloc {
    pub at: usize,
    pub kind: RelKind,
    pub target: Target,
    pub addend: i64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Cond {
    Always,
    Z,
    NZ,
    C,
    NC,
}

#[derive(Clone, Debug)]
pub enum Item {
    Label(String),
    /// An encoded instruction: mnemonic, operand text, bytes, relocations.
    Ins { mnem: String, ops: String, bytes: Vec<u8>, relocs: Vec<Reloc>, comment: Option<String> },
    /// A conditional or unconditional jump to a label in the same part (sized at layout).
    Branch { cond: Cond, target: String },
    /// A comment line (`; Setup parameters ...`).
    Comment(String),
    /// An assembler directive without bytes (REQUIRE, FUNCALL, ...).
    Dir(String),
    /// Source line, including the preprocessor file ID.
    Line(Loc),
    /// Data definition: directive text and bytes with relocations.
    Data { text: String, bytes: Vec<u8>, relocs: Vec<Reloc>, mode: &'static str },
    /// Reserved space (DS).
    Space(u32, &'static str),
}

#[derive(Clone, Debug, Default)]
pub struct Part {
    /// Absolute part (ASEGN) at this address: counted as shared memory.
    pub abs: Option<u32>,
    /// COMMON part (interrupt vector) at this offset: counted as shared memory.
    pub common: Option<u32>,
    /// PUBWEAK part (shared constant): counted as shared memory.
    pub weak: bool,
    /// Comment line shown before the label (type of an absolute variable).
    pub note: Option<String>,
    /// Segment name and memory type (`BANKED_CODE`, `HUGECODE`).
    pub seg: String,
    pub seg_type: String,
    pub reorder: bool,
    pub root: bool,
    pub items: Vec<Item>,
    /// Source line that introduces this part (declaration line).
    pub line: u32,
    /// Public/local symbols defined at the start of the part.
    pub name: String,
    /// Stack usage information for the list file summary (function parts).
    pub func: Option<FuncInfo>,
    /// Kept out of the module cross call (`#pragma optimize` below high, or `no_cross_call`).
    pub no_xcall: bool,
    /// Allow the layout pass to fuse eligible comparisons in this function.
    pub opt_comparisons: bool,
}

#[derive(Clone, Debug, Default)]
pub struct FuncInfo {
    pub name: String,
    pub public: bool,
    pub near: bool,
    /// Preprocessor file ID of the function definition.
    pub debug_file: u32,
    /// Whether this function satisfies the initial CDB subset (signature, source, optimization).
    pub debug_void_no_params: bool,
    /// (name, CDB type, location kind, register/offset, declaration line).
    pub debug_locals: Vec<(String, String, char, u32, u32)>,
    pub istack: u32,
    pub xstack: u32,
    pub argframe: u32,
    pub calls: Vec<String>,
}

/// A laid-out instruction or data item with its offset in the part.
#[derive(Clone, Debug)]
pub struct Placed {
    pub off: u32,
    pub item: Item,
}

pub struct Module {
    pub name: String,
    pub parts: Vec<Part>,
    pub externs: Vec<String>,
    pub publics: Vec<String>,
    /// Symbol attributes: (name, FUNCTION flags) for the s51 header.
    pub functions: Vec<FuncInfo>,
    pub relays: Vec<String>,
}

/// Branch encodings: (short size, long size).
pub fn branch_sizes(c: Cond) -> (u32, u32) {
    match c {
        Cond::Always => (2, 3),
        _ => (2, 5),
    }
}

/// Lay out a part: size branches (short when the target is within reach) and compute offsets.
pub fn layout(part: &Part) -> (Vec<Placed>, u32) {
    let n = part.items.len();
    let comparisons = if part.opt_comparisons { crate::opt::compare_branches(&part.items) } else { None };
    let cjne = |i, long| -> Option<u8> {
        let value = comparisons.as_ref()?.get(i).copied().flatten()?;
        match (&part.items[i], long) {
            (Item::Branch { cond: Cond::NZ, .. }, false) | (Item::Branch { cond: Cond::Z, .. }, true) => Some(value),
            _ => None,
        }
    };
    // Start with every branch short, grow those that don't reach until stable.
    let mut long = vec![false; n];
    loop {
        let mut offs = vec![0u32; n + 1];
        let mut labels = std::collections::HashMap::new();
        let mut off = 0u32;
        for (i, it) in part.items.iter().enumerate() {
            offs[i] = off;
            if cjne(i, long[i]).is_some() {
                off += if long[i] { 6 } else { 3 };
            } else if i + 1 == n || cjne(i + 1, long[i + 1]).is_none() {
                off += item_size(it, long[i]);
            }
            if let Item::Label(l) = it {
                labels.insert(l.clone(), offs[i]);
            }
        }
        offs[n] = off;
        let mut changed = false;
        for (i, it) in part.items.iter().enumerate() {
            if let Item::Branch { target, .. } = it {
                if long[i] {
                    continue;
                }
                let t = match labels.get(target) {
                    Some(t) => *t as i64,
                    None => {
                        long[i] = true;
                        changed = true;
                        continue;
                    }
                };
                let from = offs[i] as i64 + if cjne(i, false).is_some() { 3 } else { 2 };
                let d = t - from;
                if !(-128..=127).contains(&d) {
                    long[i] = true;
                    changed = true;
                }
            }
        }
        if !changed {
            let mut out = Vec::with_capacity(n);
            for (i, it) in part.items.iter().enumerate() {
                if i + 1 < n && cjne(i + 1, long[i + 1]).is_some() {
                    continue;
                }
                match it {
                    Item::Branch { cond, target } => {
                        let mut cond = *cond;
                        let mut o = offs[i];
                        if let Some(value) = cjne(i, long[i]) {
                            let (to, disp) = if long[i] {
                                ("$+6", 3)
                            } else {
                                (target.as_str(), labels[target] as i64 - (o as i64 + 3))
                            };
                            let item = Item::Ins {
                                mnem: "CJNE".into(), ops: format!("A,#0x{:02x},{}", value, to),
                                bytes: vec![0xB4, value, disp as i8 as u8], relocs: vec![], comment: None,
                            };
                            out.push(Placed { off: o, item });
                            if !long[i] { continue; }
                            o += 3;
                            cond = Cond::Always;
                        }
                        for item in encode_branch(cond, target, long[i], o, &labels) {
                            let sz = item_size(&item, false);
                            out.push(Placed { off: o, item });
                            o += sz;
                        }
                    }
                    other => out.push(Placed { off: offs[i], item: other.clone() }),
                }
            }
            return (out, off);
        }
    }
}

fn item_size(it: &Item, long: bool) -> u32 {
    match it {
        Item::Ins { bytes, .. } => bytes.len() as u32,
        Item::Data { bytes, .. } => bytes.len() as u32,
        Item::Space(n, _) => *n,
        Item::Branch { cond, .. } => {
            let (s, l) = branch_sizes(*cond);
            if long { l } else { s }
        }
        _ => 0,
    }
}

fn encode_branch(c: Cond, target: &str, long: bool, off: u32, labels: &std::collections::HashMap<String, u32>) -> Vec<Item> {
    let short_op = |c: Cond| -> (u8, &'static str) {
        match c {
            Cond::Always => (0x80, "SJMP"),
            Cond::Z => (0x60, "JZ"),
            Cond::NZ => (0x70, "JNZ"),
            Cond::C => (0x40, "JC"),
            Cond::NC => (0x50, "JNC"),
        }
    };
    let inv = |c: Cond| -> Cond {
        match c {
            Cond::Z => Cond::NZ,
            Cond::NZ => Cond::Z,
            Cond::C => Cond::NC,
            Cond::NC => Cond::C,
            Cond::Always => Cond::Always,
        }
    };
    if !long {
        let t = labels[target] as i64;
        let d = t - (off as i64 + 2);
        let (op, m) = short_op(c);
        return vec![Item::Ins { mnem: m.into(), ops: target.to_string(), bytes: vec![op, d as i8 as u8], relocs: vec![], comment: None }];
    }
    let lj = Reloc { at: 1, kind: RelKind::Abs16, target: Target::Label(target.to_string()), addend: 0 };
    let ljmp = Item::Ins { mnem: "LJMP".into(), ops: format!("{} & 0xFFFF", target), bytes: vec![0x02, 0, 0], relocs: vec![lj], comment: None };
    if c == Cond::Always {
        return vec![ljmp];
    }
    // Inverted short jump over an LJMP.
    let (op, m) = short_op(inv(c));
    vec![Item::Ins { mnem: m.into(), ops: "$+5".into(), bytes: vec![op, 3], relocs: vec![], comment: None }, ljmp]
}

#[cfg(test)]
mod comparison_layout_tests {
    use super::*;

    fn ins(mnem: &str, ops: &str, bytes: &[u8]) -> Item {
        Item::Ins { mnem: mnem.into(), ops: ops.into(), bytes: bytes.to_vec(), relocs: vec![], comment: None }
    }

    fn compare(cond: Cond) -> [Item; 2] {
        [ins("XRL", "A,#0xff", &[0x64, 0xff]), Item::Branch { cond, target: "end".into() }]
    }

    fn ret() -> Item {
        ins("RET", "", &[0x22])
    }

    fn code(items: Vec<Item>) -> Vec<Vec<u8>> {
        let part = Part { items, opt_comparisons: true, ..Default::default() };
        layout(&part).0.into_iter().filter_map(|p| {
            if let Item::Ins { bytes, .. } = p.item { Some(bytes) } else { None }
        }).collect()
    }

    fn forward(cond: Cond, pad: u32) -> Vec<Item> {
        let mut items = compare(cond).to_vec();
        items.extend([Item::Space(pad, "CODE"), Item::Label("end".into()), ret()]);
        items
    }

    #[test]
    fn compare_displacements_and_long_forms() {
        assert_eq!(code(forward(Cond::NZ, 127))[0], [0xb4, 0xff, 127]);
        assert_eq!(code(forward(Cond::NZ, 128))[..3], [[0x64, 0xff].to_vec(), vec![0x60, 3], vec![0x02, 0, 0]]);
        assert_eq!(code(forward(Cond::Z, 127))[..2], [[0x64, 0xff], [0x60, 127]]);
        assert_eq!(code(forward(Cond::Z, 128))[..2], [[0xb4, 0xff, 3], [0x02, 0, 0]]);

        let backward = |pad| {
            let mut items = vec![Item::Label("end".into()), ret(), Item::Space(pad, "CODE")];
            items.extend(compare(Cond::NZ));
            items.push(ret());
            code(items)
        };
        assert_eq!(backward(124)[1], [0xb4, 0xff, 0x80]);
        assert_eq!(backward(125)[1], [0x64, 0xff]);

        let mut items = forward(Cond::NZ, 124);
        items.insert(0, Item::Branch { cond: Cond::NZ, target: "end".into() });
        let output = code(items);
        assert_eq!(output[0], [0x70, 127]); // Shrinking the comparison also keeps this jump short.
        assert_eq!(output[1], [0xb4, 0xff, 124]);
    }

    #[test]
    fn comparison_keeps_live_state_and_fixed_offsets() {
        let reads = [
            ins("MOV", "R2,A", &[0xfa]),
            ins("MOV", "R2,0xd0", &[0xaa, 0xd0]),
            ins("MOV", "C,0xd0.7", &[0xa2, 0xd7]),
        ];
        for read in reads {
            for on_taken in [false, true] {
                let mut items = forward(Cond::NZ, 0);
                items.insert(if on_taken { 4 } else { 2 }, read.clone());
                if !on_taken {
                    items.insert(3, ret());
                }
                assert_eq!(code(items)[0], [0x64, 0xff]);
            }
        }
        let mut items = forward(Cond::NZ, 0);
        items.push(ins("DJNZ", "R0,$", &[0xd8, 0xfe]));
        assert_eq!(code(items)[0], [0x64, 0xff]);

        let mut items = forward(Cond::NZ, 0);
        items.insert(1, Item::Label("alternate_entry".into()));
        assert_eq!(code(items)[0], [0x64, 0xff]);
    }
}

/// Targets of an inline `?UC_SWITCH_SPARSE` table immediately following its call.
pub fn switch_sparse_targets(items: &[Item], at: usize) -> Vec<&str> {
    if !matches!(&items[at], Item::Ins { mnem, ops, .. } if mnem == "LCALL" && ops == "?UC_SWITCH_SPARSE") {
        return Vec::new();
    }
    let mut targets = Vec::new();
    for item in &items[at + 1..] {
        let Item::Data { relocs, .. } = item else { break };
        for reloc in relocs {
            if let Reloc { kind: RelKind::Data16, target: Target::Label(label), .. } = reloc {
                targets.push(label.as_str());
            }
        }
    }
    targets
}

/// Drop the instructions no path from the function entry reaches (`if (0) ...`, code after
/// `return`, jumps after jumps). Source-line markers stay, for the listing.
pub fn prune_unreachable(items: &mut Vec<Item>) {
    let mut labels = std::collections::HashMap::new();
    for (i, it) in items.iter().enumerate() {
        if let Item::Label(l) = it {
            labels.insert(l.clone(), i);
        }
    }
    let mut seen = vec![false; items.len()];
    let mut work = vec![0usize];
    while let Some(mut i) = work.pop() {
        while i < items.len() && !seen[i] {
            seen[i] = true;
            let sparse = switch_sparse_targets(items, i);
            if !sparse.is_empty() {
                let mut j = i + 1;
                while matches!(items.get(j), Some(Item::Data { .. })) {
                    seen[j] = true;
                    j += 1;
                }
                for target in sparse {
                    if let Some(&target) = labels.get(target) {
                        work.push(target);
                    }
                }
                break;
            }
            match &items[i] {
                Item::Branch { cond, target } => {
                    match labels.get(target) {
                        Some(&t) => work.push(t),
                        // An unknown target: keep everything.
                        None => return,
                    }
                    if *cond == Cond::Always {
                        break;
                    }
                }
                Item::Ins { mnem, comment: None, .. } if mnem == "LJMP" || mnem == "RET" || mnem == "RETI" => break,
                _ => {}
            }
            i += 1;
        }
    }
    let mut k = 0;
    items.retain(|it| {
        let keep = seen[k] || matches!(it, Item::Line(_) | Item::Comment(_) | Item::Dir(_));
        k += 1;
        keep
    });
}

/// Remove redundant instructions between neighbours (labels stop the window):
/// `MOV R2,A` + `MOV A,R2`, `MOV ?V0,R2` + `MOV R2,?V0` (and the reverse forms), and jumps to the
/// very next label.
pub fn peephole(items: &mut Vec<Item>) {
    fn ins(it: &Item) -> Option<(&str, &str)> {
        match it {
            Item::Ins { mnem, ops, comment: None, .. } => Some((mnem.as_str(), ops.as_str())),
            _ => None,
        }
    }
    fn swapped(ops: &str) -> Option<String> {
        let mut p = ops.splitn(2, ',');
        let a = p.next()?;
        let b = p.next()?;
        Some(format!("{},{}", b, a))
    }
    loop {
        let mut changed = false;
        let mut i = 0;
        while i < items.len() {
            // next item that is not a source-line marker
            let mut j = i + 1;
            while j < items.len() && matches!(items[j], Item::Line(_)) {
                j += 1;
            }
            if j >= items.len() {
                break;
            }
            let remove = match (ins(&items[i]), ins(&items[j])) {
                (Some(("MOV", a)), Some(("MOV", b))) => {
                    // only register/direct/A moves (no immediates, no @ forms)
                    !a.contains('#') && !a.contains('@') && a.split(',').all(|o| o == "A" || (o.len() == 2 && o.starts_with('R')) || o.starts_with("?V")) && swapped(a).as_deref() == Some(b)
                }
                _ => false,
            };
            if remove {
                items.remove(j);
                changed = true;
                continue;
            }
            // Jcc L1; SJMP L2; L1:  ->  J!cc L2; L1:
            if let (Item::Branch { cond, target: t1 }, Item::Branch { cond: Cond::Always, target: t2 }) = (&items[i], &items[j]) {
                if *cond != Cond::Always && j + 1 < items.len() && matches!(&items[j + 1], Item::Label(l) if l == t1) {
                    let inv = match cond { Cond::Z => Cond::NZ, Cond::NZ => Cond::Z, Cond::C => Cond::NC, Cond::NC => Cond::C, Cond::Always => Cond::Always };
                    let t2 = t2.clone();
                    items[i] = Item::Branch { cond: inv, target: t2 };
                    items.remove(j);
                    changed = true;
                    continue;
                }
            }
            if let (Item::Branch { cond: Cond::Always, target }, Item::Label(l)) = (&items[i], &items[j]) {
                if target == l {
                    items.remove(i);
                    changed = true;
                    continue;
                }
            }
            i += 1;
        }
        if !changed {
            break;
        }
    }
}
