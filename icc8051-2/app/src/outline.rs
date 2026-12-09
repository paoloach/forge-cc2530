//! Cross call: repeated straight-line instruction sequences become subroutines, local to a
//! function or shared by the functions of a module (which share a code bank).
//! A sequence of B bytes seen k times saves k*(B-3) - (B+1) bytes.

use std::collections::{HashMap, HashSet};

use crate::obj::{Cond, Item, RelKind, Reloc, Target};

const MAX_LEN: usize = 64;
/// How deep subroutines may call each other (2 bytes of IDATA stack a level).
const MAX_DEPTH: u32 = 4;
/// Return addresses that may be pending in subroutines when a function is called: they stay on
/// the IDATA stack for the whole call and add up along the call chain (the original: 2).
const MAX_PENDING: u32 = 2;

/// The subroutine an `LCALL` goes to, as its label.
fn called(it: &Item) -> Option<&str> {
    match it {
        Item::Ins { mnem, ops, .. } if mnem == "LCALL" => Some(ops.trim_end_matches(" & 0xFFFF")),
        _ => None,
    }
}

/// A call of a C function (not of a runtime routine or of a cross call subroutine).
fn calls_function(it: &Item) -> bool {
    matches!(it, Item::Ins { mnem, ops, comment, .. }
        if mnem == "LCALL" && (comment.is_some() || ops.contains("::?relay") || !ops.starts_with('?')))
}

/// What the body of a subroutine does, for the two limits on nesting.
#[derive(Default)]
struct Sub {
    /// Subroutines it calls.
    callees: Vec<String>,
    /// It calls a function itself.
    direct: bool,
}

/// (levels of subroutines from this one down, returns pending at the deepest function call
/// reached from it; 0 when it calls none)
fn below(label: &str, subs: &HashMap<String, Sub>, memo: &mut HashMap<String, (u32, u32)>) -> (u32, u32) {
    if let Some(&v) = memo.get(label) {
        return v;
    }
    let Some(s) = subs.get(label) else { return (0, 0) };
    let mut height = 1;
    let mut pending = u32::from(s.direct);
    for c in &s.callees {
        let (h, p) = below(c, subs, memo);
        height = height.max(h + 1);
        if p > 0 {
            pending = pending.max(p + 1);
        }
    }
    memo.insert(label.to_string(), (height, pending));
    (height, pending)
}

/// Returns pending while the body of this subroutine runs.
fn above(label: &str, callers: &HashMap<String, Vec<Option<String>>>, memo: &mut HashMap<String, u32>) -> u32 {
    if let Some(&v) = memo.get(label) {
        return v;
    }
    let mut n = 1;
    for c in callers.get(label).into_iter().flatten().flatten() {
        n = n.max(above(c, callers, memo) + 1);
    }
    memo.insert(label.to_string(), n);
    n
}

/// Instructions that behave the same one call level deeper.
fn movable(it: &Item) -> bool {
    let Item::Ins { mnem, ops, bytes, comment, .. } = it else { return false };
    if matches!(comment, Some(c) if c.is_empty()) {
        return false; // inline assembly
    }
    match mnem.as_str() {
        "RET" | "RETI" | "LJMP" | "DJNZ" | "SJMP" | "JZ" | "JNZ" | "JC" | "JNC" => false,
        "LCALL" => {
            comment.is_some()
                || !ops.starts_with('?')
                || ops.starts_with("??")
                || ops.starts_with("`??")
                || ops.starts_with("?PUSH_XSTACK_I")
                || matches!(ops.as_str(), "?XSTACK_DISP0_8" | "?XSTACK_DISP100_8" | "?XSTACK_DISP101_8" | "?XSTACK_DISP102_8" | "?ALLOC_XSTACK8" | "?DEALLOC_XSTACK8" | "?XLOAD_R2345" | "?XSTORE_R2345")
                // The IDATA long runtimes take their operands from R0/R1 and DPTR only and
                // do not look at the return address (`iar_long.s51`).
                || (matches!(ops.as_str(), "?L_MUL" | "?L_MUL8" | "?UL_DIV_MOD" | "?L_DIV_MOD" | "?L_MOV_X")
                    && crate::opt::long_vreg_runtime()
                    && std::env::var_os("ICC_LONGVREG_NOMOVE").is_none())
                || (matches!(ops.as_str(), "?L_ADD" | "?L_SUB") && crate::opt::long_add_runtime())
                || (matches!(ops.as_str(), "?L_ADD_X" | "?L_SUB_X" | "?L_AND_X" | "?L_IOR_X" | "?L_XOR_X") && crate::opt::long_x_runtime())
        }
        // Anything touching SP (direct 0x81).
        _ => !ops.split(',').any(|o| o == "SP") && !bytes.is_empty(),
    }
}

/// Items inside a `DJNZ R0,$-n` loop: their sizes are baked into the jump.
pub(crate) fn in_loops(items: &[Item]) -> Vec<bool> {
    let mut v = vec![false; items.len()];
    for (i, it) in items.iter().enumerate() {
        if let Item::Ins { mnem, bytes, .. } = it {
            if mnem == "DJNZ" {
                let mut back = -(bytes[1] as i8) as i64 - 2;
                let mut j = i;
                v[i] = true;
                while back > 0 && j > 0 {
                    j -= 1;
                    v[j] = true;
                    if let Item::Ins { bytes, .. } = &items[j] {
                        back -= bytes.len() as i64;
                    }
                }
            }
        }
    }
    v
}

/// The end of a function with a frame, `[LCALL ?DEALLOC_XSTACK8;] MOV R7,#saved;
/// LJMP ?..._LEAVE_XDATA`, becomes a jump to a stub shared by the whole program (in near code,
/// reachable from any bank); a size of the locals stays in A. Returns the stubs used:
/// (name, frees the locals, saved, leave routine). Run last: the other passes know nothing
/// about the stubs.
pub fn share_leave(items: &mut Vec<Item>) -> Vec<(String, bool, u8, String)> {
    let mut used = Vec::new();
    let code = |items: &[Item], from: usize| (0..from).rev().find(|&i| !matches!(items[i], Item::Line(_) | Item::Comment(_)));
    let mut i = items.len();
    while i > 0 {
        i -= 1;
        let leave = match &items[i] {
            Item::Ins { mnem, ops, .. } if mnem == "LJMP" && (ops == "?BANKED_LEAVE_XDATA" || ops == "?FUNC_LEAVE_XDATA") => ops.clone(),
            _ => continue,
        };
        // No label between the instructions: nothing may jump into the middle.
        let Some(r7) = code(items, i) else { continue };
        let saved = match &items[r7] {
            Item::Ins { bytes, .. } if bytes.len() == 2 && bytes[0] == 0x7F => bytes[1],
            _ => continue,
        };
        let mut first = r7;
        let mut frees = false;
        if let Some(call) = code(items, r7) {
            if matches!(&items[call], Item::Ins { mnem, ops, .. } if mnem == "LCALL" && ops == "?DEALLOC_XSTACK8") {
                first = call;
                frees = true;
            }
        }
        let kind = if leave.starts_with("?BANKED") { "B" } else { "F" };
        let name = format!("?ICC_{}_{}_{}", if frees { "FREE" } else { "LEAVE" }, kind, saved);
        let jump = Item::Ins {
            mnem: "LJMP".into(),
            ops: name.clone(),
            bytes: vec![0x02, 0, 0],
            relocs: vec![Reloc { at: 1, kind: RelKind::Abs16, target: Target::Sym(name.clone()), addend: 0 }],
            comment: None,
        };
        let mut repl: Vec<Item> = items[first..=i].iter().filter(|x| matches!(x, Item::Line(_))).cloned().collect();
        repl.push(jump);
        items.splice(first..=i, repl);
        used.push((name, frees, saved, leave));
        i = first;
    }
    used
}

/// `MOV A,#0` is `CLR A`, one byte shorter with the same effect on the flags. Inline assembly
/// and `DJNZ` loops (their sizes are baked into the jump) are left alone.
pub fn clear_a(items: &mut [Item]) {
    let loops = in_loops(items);
    for (i, it) in items.iter_mut().enumerate() {
        let Item::Ins { mnem, ops, bytes, relocs, comment } = it else { continue };
        if !loops[i] && bytes[..] == [0x74, 0] && relocs.is_empty() && !matches!(comment, Some(c) if c.is_empty()) {
            *mnem = "CLR".into();
            *ops = "A".into();
            *bytes = vec![0xE4];
        }
    }
}

/// What makes two instructions or jumps interchangeable; `None` ends a run.
fn key(it: &Item) -> Option<String> {
    match it {
        Item::Ins { mnem, ops, comment, .. } => {
            if mnem == "DJNZ" || matches!(comment, Some(c) if c.is_empty()) {
                None
            } else {
                Some(format!("{} {}", mnem, ops))
            }
        }
        Item::Branch { cond, target } => Some(format!("{:?} {}", cond, target)),
        _ => None,
    }
}

/// The run of instructions that ends just before `end`, going backwards: (item index, key).
fn run_before(items: &[Item], loops: &[bool], end: usize) -> Vec<(usize, String)> {
    let mut v = Vec::new();
    let mut i = end;
    while i > 0 {
        i -= 1;
        if matches!(items[i], Item::Line(_) | Item::Comment(_)) {
            continue;
        }
        match key(&items[i]) {
            Some(k) if !loops[i] => v.push((i, k)),
            _ => break,
        }
    }
    v
}

/// Tail merging: paths that reach the same label (or leave the same way: `RET`, `?BRET`)
/// with the same last instructions share them; the others jump into the copy that stays.
pub fn tail_merge(items: &mut Vec<Item>, fname: &str, pass: u32) {
    for round in 0..200 {
        let loops = in_loops(items);
        // Ways into each label: `(index of the jump or label, runs backwards from there)`.
        let mut ways: HashMap<&str, Vec<(usize, bool)>> = HashMap::new();
        // Exits count as jumps to a common label; the exit instruction goes with the jump.
        let exit = |it: &Item| -> Option<&'static str> {
            match it {
                Item::Ins { mnem, .. } if mnem == "RET" => Some(" ret"),
                Item::Ins { mnem, ops, .. } if mnem == "LJMP" && ops == "?BRET" => Some(" bret"),
                _ => None,
            }
        };
        for (i, it) in items.iter().enumerate() {
            match it {
                Item::Branch { cond: Cond::Always, target } => ways.entry(target.as_str()).or_default().push((i, true)),
                Item::Ins { .. } if exit(it).is_some() => ways.entry(exit(it).unwrap()).or_default().push((i, true)),
                Item::Label(l) => {
                    // Falling into the label.
                    let prev = items[..i].iter().rev().find(|x| !matches!(x, Item::Line(_) | Item::Comment(_)));
                    let falls = match prev {
                        Some(Item::Branch { cond: Cond::Always, .. }) => false,
                        Some(Item::Ins { mnem, .. }) => mnem != "LJMP" && mnem != "RET" && mnem != "RETI",
                        Some(Item::Label(_) | Item::Data { .. }) => false,
                        _ => true,
                    };
                    if falls {
                        ways.entry(l.as_str()).or_default().push((i, false));
                    }
                }
                _ => {}
            }
        }
        // (gain, keep: first item of the shared run, drop: first item and end of the other)
        let mut best: Option<(i64, usize, usize, usize)> = None;
        for v in ways.values() {
            if v.len() < 2 {
                continue;
            }
            let runs: Vec<Vec<(usize, String)>> = v.iter().map(|&(i, _)| run_before(items, &loops, i)).collect();
            for a in 0..v.len() {
                for b in 0..v.len() {
                    // `b` is dropped, so it must end with a jump or fall in; `a` stays.
                    if a == b {
                        continue;
                    }
                    let (ra, rb) = (&runs[a], &runs[b]);
                    let mut n = 0;
                    let mut bytes = 0i64;
                    while n < ra.len() && n < rb.len() && ra[n].1 == rb[n].1 {
                        // The two copies must not overlap.
                        let (x, y) = (ra[n].0, rb[n].0);
                        if x == y || (x < v[b].0 && v[b].0 <= v[a].0) || (y < v[a].0 && v[a].0 <= v[b].0) {
                            break;
                        }
                        bytes += match &items[y] {
                            Item::Ins { bytes, .. } => bytes.len() as i64,
                            _ => 2,
                        };
                        n += 1;
                    }
                    if n == 0 {
                        continue;
                    }
                    // The dropped path gets a jump (it had one already unless it fell through).
                    let gain = bytes - if v[b].1 { 0 } else { 3 } - 1;
                    if gain > 0 && best.map_or(true, |(g, k, d, _)| gain > g || (gain == g && (ra[n - 1].0, rb[n - 1].0) < (k, d))) {
                        let end = if v[b].1 { v[b].0 + 1 } else { v[b].0 };
                        best = Some((gain, ra[n - 1].0, rb[n - 1].0, end));
                    }
                }
            }
        }
        let Some((_, keep, from, end)) = best else { return };
        let label = format!("??{}_tm{}_{}", fname, pass, round);
        let mut repl: Vec<Item> = items[from..end].iter().filter(|i| matches!(i, Item::Line(_))).cloned().collect();
        repl.push(Item::Branch { cond: Cond::Always, target: label.clone() });
        let removed = (end - from) as isize - repl.len() as isize;
        items.splice(from..end, repl);
        let keep = if keep > from { (keep as isize - removed) as usize } else { keep };
        items.insert(keep, Item::Label(label));
    }
}

struct Best {
    gain: i64,
    len: usize,
    starts: Vec<usize>,
}

/// A piece of code the cross call can take sequences from: a function (with its local
/// subroutines), or a subroutine shared by several functions.
pub struct Unit {
    /// The function that owns it; empty for a shared subroutine.
    pub fname: String,
    pub items: Vec<Item>,
}

/// Cross call inside one function.
pub fn cross_call(items: &mut Vec<Item>, fname: &str) {
    let mut units = vec![Unit { fname: fname.to_string(), items: std::mem::take(items) }];
    cross_call_units(&mut units, 200);
    *items = units.remove(0).items;
}

/// An outlined helper ending in a call to another helper in this bank can hand it the
/// caller's return address. Keep the existing operand and relocation (local or shared).
fn tail_calls(items: &mut Vec<Item>, helpers: &HashSet<String>) {
    let mut in_helper = false;
    let mut i = 0;
    while i < items.len() {
        if let Item::Label(name) = &items[i] {
            in_helper = helpers.contains(name);
        } else if in_helper && called(&items[i]).is_some_and(|name| helpers.contains(name)) {
            let mut j = i + 1;
            while matches!(items.get(j), Some(Item::Line(_) | Item::Comment(_))) {
                j += 1;
            }
            if matches!(items.get(j), Some(Item::Ins { mnem, comment: None, .. }) if mnem == "RET") {
                if let Item::Ins { mnem, bytes, comment: None, .. } = &mut items[i] {
                    *mnem = "LJMP".into();
                    bytes[0] = 0x02;
                    items.remove(j);
                }
            }
        }
        i += 1;
    }
}

/// Cross call over the functions of a module. A sequence repeated inside one function becomes a
/// local subroutine of it; one found in several functions becomes a shared subroutine, a new
/// unit with an empty name. The caller keeps all of them in one code bank (XLINK places the
/// banked code of a module as one block).
pub fn cross_call_units(units: &mut Vec<Unit>, rounds: usize) {
    // The subroutines made so far.
    let mut made = HashSet::new();
    let mut shared = 0;
    for round in 0..rounds {
        // Tokens: one per instruction; source-line markers and comments are transparent.
        let mut ids: HashMap<String, u32> = HashMap::new();
        let mut tok: Vec<u32> = Vec::new();
        // (unit, item) of each token.
        let mut at: Vec<(usize, usize)> = Vec::new();
        let mut bytes_of: Vec<usize> = Vec::new();
        // The subroutine each token is in; None for function code.
        let mut inside: Vec<Option<String>> = Vec::new();
        let mut subs: HashMap<String, Sub> = HashMap::new();
        let mut callers: HashMap<String, Vec<Option<String>>> = HashMap::new();
        // +1 for PUSH, -1 for POP.
        let mut stack: Vec<i32> = Vec::new();
        let mut unique = u32::MAX;
        for (u, unit) in units.iter().enumerate() {
            let loops = in_loops(&unit.items);
            let mut current: Option<String> = None;
            for (i, it) in unit.items.iter().enumerate() {
                if matches!(it, Item::Line(_) | Item::Comment(_)) {
                    continue;
                }
                if let Item::Label(l) = it {
                    if made.contains(l) {
                        current = Some(l.clone());
                        subs.entry(l.clone()).or_default();
                    }
                }
                if let Some(t) = called(it).filter(|t| made.contains(*t)) {
                    callers.entry(t.to_string()).or_default().push(current.clone());
                    if let Some(s) = &current {
                        subs.entry(s.clone()).or_default().callees.push(t.to_string());
                    }
                } else if calls_function(it) {
                    if let Some(s) = &current {
                        subs.entry(s.clone()).or_default().direct = true;
                    }
                }
                let (id, size) = match it {
                    Item::Ins { mnem, ops, bytes, .. } if movable(it) && !loops[i] => {
                        let next = ids.len() as u32;
                        (*ids.entry(format!("{} {}", mnem, ops)).or_insert(next), bytes.len())
                    }
                    _ => {
                        unique -= 1;
                        (unique, 0)
                    }
                };
                tok.push(id);
                at.push((u, i));
                bytes_of.push(size);
                inside.push(current.clone());
                stack.push(match it {
                    Item::Ins { mnem, .. } if mnem == "PUSH" => 1,
                    Item::Ins { mnem, .. } if mnem == "POP" => -1,
                    _ => 0,
                });
            }
            // No run goes from one unit into the next.
            unique -= 1;
            tok.push(unique);
            at.push((u, unit.items.len()));
            bytes_of.push(0);
            inside.push(None);
            stack.push(0);
        }
        let n = tok.len();
        let mut below_memo = HashMap::new();
        let mut above_memo = HashMap::new();
        let pending_above: Vec<u32> = inside.iter().map(|s| s.as_ref().map_or(0, |s| above(s, &callers, &mut above_memo))).collect();
        // A run can move into a subroutine only when it never pops what it did not push (the
        // return address is below) and ends level.
        let balanced = |from: usize, len: usize| {
            let mut d = 0;
            for &x in &stack[from..from + len] {
                d += x;
                if d < 0 {
                    return false;
                }
            }
            d == 0
        };
        let mut best = Best { gain: 0, len: 0, starts: Vec::new() };
        // Windows that repeat at length len-1 are the only candidates at length len.
        let mut starts: Vec<usize> = (0..n).filter(|&i| (tok[i] as usize) < ids.len()).collect();
        for len in 2..=MAX_LEN {
            let mut groups: HashMap<&[u32], Vec<usize>> = HashMap::new();
            for &s in &starts {
                if s + len <= n && (tok[s + len - 1] as usize) < ids.len() {
                    groups.entry(&tok[s..s + len]).or_default().push(s);
                }
            }
            let mut next = Vec::new();
            for v in groups.values() {
                if v.len() < 2 {
                    continue;
                }
                next.extend_from_slice(v);
                if !balanced(v[0], len) {
                    continue;
                }
                // The run as a subroutine: levels under it, and returns pending (without
                // its own) at the function calls in it.
                let (mut height, mut pending, mut carries) = (0, 0, false);
                for t in v[0]..v[0] + len {
                    let (u, i) = at[t];
                    let it = &units[u].items[i];
                    if let Some(c) = called(it).filter(|c| made.contains(*c)) {
                        let (h, p) = below(c, &subs, &mut below_memo);
                        height = height.max(h);
                        pending = pending.max(p);
                        carries |= p > 0;
                    } else if calls_function(it) {
                        carries = true;
                    }
                }
                let mut chosen = Vec::new();
                let mut end = 0;
                for &s in v {
                    let over = pending_above[s] + 1 + height > MAX_DEPTH || (carries && pending_above[s] + 1 + pending > MAX_PENDING);
                    if s >= end && !over {
                        chosen.push(s);
                        end = s + len;
                    }
                }
                if chosen.len() < 2 {
                    continue;
                }
                let k = chosen.len() as i64;
                let b: i64 = bytes_of[v[0]..v[0] + len].iter().map(|&x| x as i64).sum();
                let gain = k * (b - 3) - (b + 1);
                if gain > best.gain || (gain == best.gain && gain > 0 && chosen[0] < best.starts[0]) {
                    best = Best { gain, len, starts: chosen };
                }
            }
            if next.is_empty() {
                break;
            }
            next.sort_unstable();
            starts = next;
        }
        if best.gain <= 0 {
            break;
        }
        let first = best.starts[0];
        let body: Vec<Item> = (first..first + best.len).map(|t| units[at[t].0].items[at[t].1].clone()).collect();
        // Local to a function when every copy is in it.
        let home = at[first].0;
        let local = !units[home].fname.is_empty() && best.starts.iter().all(|&s| at[s].0 == home);
        let label = if local {
            format!("??{}_sub{}", units[home].fname, round)
        } else {
            shared += 1;
            format!("??Subroutine{}", shared - 1)
        };
        made.insert(label.clone());
        let target = if local { Target::Label(label.clone()) } else { Target::Sym(label.clone()) };
        let call = Item::Ins {
            mnem: "LCALL".into(),
            ops: format!("{} & 0xFFFF", label),
            bytes: vec![0x12, 0, 0],
            relocs: vec![Reloc { at: 1, kind: RelKind::Abs16, target, addend: 0 }],
            comment: None,
        };
        // Replace from the end so the earlier positions stay valid. Source-line markers inside
        // a replaced run are kept before the call.
        for &s in best.starts.iter().rev() {
            let (u, from) = at[s];
            let to = at[s + best.len - 1].1;
            let items = &mut units[u].items;
            let mut repl: Vec<Item> = items[from..=to].iter().filter(|i| matches!(i, Item::Line(_))).cloned().collect();
            repl.push(call.clone());
            items.splice(from..=to, repl);
        }
        let mut sub = vec![Item::Label(label)];
        sub.extend(body);
        sub.push(Item::Ins { mnem: "RET".into(), ops: String::new(), bytes: vec![0x22], relocs: vec![], comment: None });
        if local {
            units[home].items.extend(sub);
        } else {
            units.push(Unit { fname: String::new(), items: sub });
        }
    }
    let fold_tails = !made.is_empty() && std::env::var_os("ICC_NOHELPERTAIL").is_none();
    for unit in units {
        if !unit.fname.is_empty() {
            tail_merge(&mut unit.items, &unit.fname, 1);
        }
        crate::obj::peephole(&mut unit.items);
        if fold_tails {
            tail_calls(&mut unit.items, &made);
        }
    }
}
