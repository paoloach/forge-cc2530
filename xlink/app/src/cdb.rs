//! Experimental narrow CDB output for compiler-generated void/no-argument
//! functions. All addresses are physical CODE addresses after placement.
use crate::link::{space_of, Def, Linker};
use std::collections::{BTreeMap, HashMap};
use std::path::Path;

#[derive(Clone, Debug)]
struct Function {
    name: String,
    public: bool,
    source: String,
    start: i64,
    end: i64,
    /// Addresses of every return instruction (several in optimized code).
    returns: Vec<i64>,
    lines: Vec<(String, u32, i64)>,
    /// Definition file and line, to recognize lines of inlined callees defined earlier.
    definition: Option<(String, u32)>,
    locals: Vec<LocalMarker>,
}

impl Function {
    /// Address recorded as the function exit (`L:X`). sdcdb attributes every C line whose
    /// address lies in `[start, exit]` to the function, so the exit must not precede the last
    /// line-bearing instruction. With no return instruction, the first address after the part.
    fn exit_address(&self, starts: &std::collections::HashSet<i64>) -> i64 {
        match self.returns.iter().max() {
            // The exclusive end can be the entry of the next function: stay inside this one.
            None if starts.contains(&self.end) && self.end > self.start => self.end - 1,
            None => self.end,
            Some(&last) => last.max(self.lines.iter().map(|l| l.2).max().unwrap_or(last)),
        }
    }
}

fn decode_hex(s: &str) -> Result<String, String> {
    if !s.is_ascii() || s.len() % 2 != 0 { return Err("invalid debug marker".into()); }
    let bytes = (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i+2], 16))
        .collect::<Result<Vec<_>, _>>().map_err(|_| "invalid debug marker")?;
    String::from_utf8(bytes).map_err(|_| "invalid debug marker".into())
}

fn scalar_size(s: &str) -> Option<u32> {
    match s {
        "SC:S" | "SC:U" => Some(1),
        "SI:S" | "SI:U" => Some(2),
        "SL:S" | "SL:U" | "SF:S" => Some(4),
        _ => None,
    }
}

/// Largest array dimension / opaque byte count accepted for a global.
const MAX_ELEMENTS: u32 = 4096;

fn supported_global_type(ty: &str, size: u32) -> bool {
    if let Some(n) = scalar_size(ty) { return size == n; }
    if let Some(tag) = ty.strip_prefix("ST").and_then(|s| s.strip_suffix(":S")) {
        return identifier(tag) && (1..=64).contains(&size);
    }
    if let Some(inner) = ty.strip_prefix("DX,") {
        return size == 2 && scalar_size(inner).is_some();
    }
    if let Some(inner) = ty.strip_prefix("DD,").or_else(|| ty.strip_prefix("DI,")) {
        return size == 1 && scalar_size(inner).is_some();
    }
    if let Some(inner) = ty.strip_prefix("DG,") {
        return size == 3 && scalar_size(inner).is_some();
    }
    let mut suffix = ty;
    let mut total = 1u32;
    let mut depth = 0;
    while let Some((count, inner)) = suffix.strip_prefix("DA").and_then(|v| v.split_once("d,")) {
        let Ok(count) = count.parse::<u32>() else { return false };
        if !(1..=MAX_ELEMENTS).contains(&count) || depth == 4 { return false }
        let Some(next) = total.checked_mul(count) else { return false };
        total = next;
        depth += 1;
        suffix = inner;
    }
    depth > 0 && scalar_size(suffix).and_then(|width| total.checked_mul(width)) == Some(size)
}

#[derive(Clone, Debug, Default)]
struct Marker {
    source: Option<String>,
    unit_source: Option<String>,
    /// (name, public, simple, definition line, definition file).
    function: Option<(String, bool, bool, Option<u32>, Option<String>)>,
    line: Option<u32>,
    return_pending: bool,
}

#[derive(Clone, Debug)]
struct GlobalMarker {
    name: String,
    ty: String,
    size: u32,
    source: String,
    is_static: bool,
}

#[derive(Clone, Debug, PartialEq)]
struct StructFieldMarker {
    tag: String,
    name: String,
    offset: u32,
    ty: String,
}

#[derive(Clone, Debug)]
struct LocalMarker { function: String, name: String, ty: String, kind: char, reg: u32, line: u32 }

#[derive(Clone, Debug)]
struct ParsedMarkers {
    lines: Vec<Marker>,
    globals: Vec<GlobalMarker>,
    structs: Vec<StructFieldMarker>,
    unit_source: Option<String>,
    locals: Vec<LocalMarker>,
}

fn markers(path: &str) -> Result<ParsedMarkers, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("cannot read debug sidecar '{}': {}", path, e))?;
    let mut state = Marker::default();
    let mut out = Vec::new();
    let mut globals = Vec::new();
    let mut structs = Vec::new();
    let mut locals = Vec::new();
    for line in text.lines() {
        let t = line.trim();
        if let Some(value) = t.strip_prefix("// ICC8051-DEBUG-FILE ") {
            let path = decode_hex(value)?;
            if path.is_empty() { return Err("missing debug source filename".into()); }
            if state.unit_source.is_none() { state.unit_source = Some(path.clone()); }
            state.source = Some(path);
        } else if let Some(value) = t.strip_prefix("// ICC8051-DEBUG-GLOBAL ").or_else(|| t.strip_prefix("// ICC8051-DEBUG-STATIC ")) {
            let is_static = t.starts_with("// ICC8051-DEBUG-STATIC ");
            let fields: Vec<_> = value.split_whitespace().collect();
            if fields.len() != 4 { return Err("invalid global marker".into()); }
            let name = decode_hex(fields[0])?;
            let ty = fields[1].to_string();
            let size: u32 = fields[2].parse().map_err(|_| "invalid global marker size")?;
            let source = decode_hex(fields[3])?;
            if !identifier(&name) || source.is_empty() || source.contains('\0') ||
               !supported_global_type(&ty, size) {
                return Err(format!("unsupported global debug marker '{}'", name));
            }
            globals.push(GlobalMarker { name, ty, size, source, is_static });
        } else if let Some(value) = t.strip_prefix("// ICC8051-DEBUG-STRUCT ") {
            let fields: Vec<_> = value.split_whitespace().collect();
            if fields.len() != 4 { return Err("invalid struct marker".into()); }
            let tag = fields[0].to_string();
            let name = decode_hex(fields[1])?;
            let offset = fields[2].parse::<u32>().map_err(|_| "invalid struct field offset")?;
            let ty = fields[3].to_string();
            if !identifier(&tag) || !identifier(&name) || offset >= 64 ||
                !matches!(ty.as_str(), "SC:S" | "SC:U" | "SI:S" | "SI:U" | "SL:S" | "SL:U") {
                return Err("unsupported struct debug marker".into());
            }
            structs.push(StructFieldMarker { tag, name, offset, ty });
        } else if let Some(value) = t.strip_prefix("// ICC8051-DEBUG-LOCAL ") {
            let fields: Vec<_> = value.split_whitespace().collect();
            if fields.len() != 5 { return Err("invalid local marker".into()); }
            let name = decode_hex(fields[0])?;
            let ty = fields[1].to_string();
            let kind = match fields[2] { "V" => 'V', "X" => 'X', _ => return Err("invalid local location".into()) };
            let reg = fields[3].parse::<u32>().map_err(|_| "invalid local register/offset")?;
            let line = fields[4].parse::<u32>().map_err(|_| "invalid local declaration line")?;
            let function = state.function.as_ref().map(|f| f.0.clone()).ok_or("local marker without function")?;
            let size = match ty.as_str() {
                "SC:U" | "SC:S" => 1,
                "SI:U" | "SI:S" => 2,
                "SL:U" | "SL:S" => 4,
                _ => return Err("unsupported local marker".into()),
            };
            if !identifier(&name) || (kind == 'V' && reg + size > 32) || (kind == 'X' && reg + size > 256) || line == 0 {
                return Err("unsupported local marker".into());
            }
            locals.push(LocalMarker { function, name, ty, kind, reg, line });
        } else if let Some(value) = t.strip_prefix("// ICC8051-DEBUG-LINE ") {
            state.line = Some(value.parse().map_err(|_| "invalid C line marker")?);
        } else if t == "// ICC8051-DEBUG-RETURN" {
            state.return_pending = true;
        } else if let Some(value) = t.strip_prefix("// ICC8051-DEBUG-FUNCTION ") {
            let fields: Vec<_> = value.split_whitespace().collect();
            // An optional fourth field is the line of the function definition.
            if !(3..=4).contains(&fields.len()) || !matches!(fields[1], "0" | "1") || !matches!(fields[2], "0" | "1") {
                return Err("invalid function marker".into());
            }
            let start_line = match fields.get(3) {
                Some(v) => Some(v.parse::<u32>().map_err(|_| "invalid function line")?),
                None => None,
            };
            state.function = Some((decode_hex(fields[0])?, fields[1] == "1", fields[2] == "1", start_line, state.source.clone()));
            state.line = None;
        } else if ["RSEG ", "ASEGN ", "COMMON "].iter().any(|d| t.to_ascii_uppercase().starts_with(d)) {
            state.line = None;
            state.function = None;
            state.return_pending = false;
        }
        out.push(state.clone());
        if !t.is_empty() && !t.starts_with("//") && state.return_pending {
            state.return_pending = false;
        }
    }
    Ok(ParsedMarkers { lines: out, globals, structs, unit_source: state.unit_source, locals })
}

fn identifier(s: &str) -> bool {
    !s.is_empty() && s.bytes().enumerate().all(|(i, b)| b == b'_' || b.is_ascii_alphabetic() || (i > 0 && b.is_ascii_digit()))
}

fn struct_fields(ty: &str, size: u32, markers: &[StructFieldMarker]) -> Result<Option<Vec<StructFieldMarker>>, String> {
    let Some(tag) = ty.strip_prefix("ST").and_then(|s| s.strip_suffix(":S")) else { return Ok(None) };
    let fields: Vec<_> = markers.iter().filter(|field| field.tag == tag).cloned().collect();
    if fields.is_empty() || fields.len() > 16 || !(1..=64).contains(&size) {
        return Err(format!("invalid debug layout for struct '{}'", tag));
    }
    let mut offset = 0u32;
    for field in &fields {
        let width = scalar_size(&field.ty).ok_or_else(|| format!("invalid type for struct '{}'", tag))?;
        if field.offset != offset || fields.iter().filter(|other| other.name == field.name).count() != 1 {
            return Err(format!("invalid debug layout for struct '{}'", tag));
        }
        offset = offset.checked_add(width).ok_or_else(|| format!("invalid debug layout for struct '{}'", tag))?;
    }
    if offset != size { return Err(format!("invalid debug size for struct '{}'", tag)); }
    Ok(Some(fields))
}

pub fn generate(linker: &Linker) -> Result<String, String> {
    let mut cache: HashMap<String, ParsedMarkers> = HashMap::new();
    let mut functions: BTreeMap<(usize, usize), Function> = BTreeMap::new();
    for (m, module) in linker.mods.iter().enumerate() {
        for entry in &module.source_lines {
            let Some(&pi) = module.part_ix.get(&entry.part) else { continue };
            if !linker.included.contains(&(m, pi)) || space_of(module.parts[pi].mem()) != 1 { continue; }
            let Some(base) = linker.addr.get(&(m, pi)) else { continue };
            let path = module.source_files.get(&entry.file).ok_or("missing UBROF debug file")?;
            if !cache.contains_key(path) { cache.insert(path.clone(), markers(path)?); }
            let Some(mark) = entry.line.checked_sub(1).and_then(|i| cache[path].lines.get(i as usize)) else {
                return Err(format!("assembler debug line {} outside '{}'", entry.line, path));
            };
            let (Some(source), Some(unit_source), Some((name, public, _simple, start_line, def_file))) = (&mark.source, &mark.unit_source, &mark.function) else { continue };
            // Optimized, non-void or parameterized functions are described too: the F record
            // always uses the generic `void` signature, locals only exist for the simple case.
            if !identifier(name) {
                return Err(format!("function '{}' has an unsupported name", name));
            }
            let start = linker.phys(*base);
            let address = linker.phys(*base + entry.offset as i64);
            if !(0..0x40000).contains(&start) || !(0..0x40000).contains(&address) || address != start + entry.offset as i64 {
                return Err(format!("function '{}' crosses an unsupported code mapping", name));
            }
            // The final instruction is not necessarily a return (it can be
            // an infinite loop). Using its address as the function exit makes
            // sdcdb falsely report program termination. Use the first address
            // after the part until return-site metadata is available.
            // phys(last byte) + 1: a function ending exactly on a bank boundary must not
            // be mapped through the first address of the next bank.
            let part_size = module.parts[pi].size as i64;
            let end = if part_size > 0 { linker.phys(*base + part_size - 1) + 1 } else { start };
            if end != start + part_size || !(0..0x40000).contains(&end) {
                return Err(format!("function '{}' crosses an unsupported code mapping", name));
            }
            let f = functions.entry((m, pi)).or_insert_with(|| Function {
                name: name.clone(), public: *public, source: unit_source.clone(), start, end, returns: Vec::new(), lines: Vec::new(),
                definition: start_line.zip(def_file.clone()).map(|(l, f)| (f, l)),
                locals: cache[path].locals.iter().filter(|local| local.function == *name).cloned().collect(),
            });
            if f.name != *name || f.public != *public || f.source != *unit_source { return Err("multiple functions in one debug segment part".into()); }
            if mark.return_pending {
                if !f.returns.contains(&address) { f.returns.push(address); }
            }
            if let Some(line) = mark.line.filter(|_| !mark.return_pending) {
                if line == 0 { return Err("invalid C source line 0".into()); }
                // Emit the first instruction for a contiguous source line.
                // Repeating the line for every instruction makes sdcdb use
                // its last address for breakpoints and stop mid-statement.
                let same_line = f.lines.last().is_some_and(|(file, previous, _)| file == source && *previous == line);
                if !same_line { f.lines.push((source.clone(), line, address)); }
            }
        }
    }
    if functions.is_empty() { return Err("no supported compiler debug functions in linked code".into()); }
    #[derive(Clone)]
    struct Global { name: String, ty: String, size: u32, space: char, addr: i64, declaration: String, fields: Option<Vec<StructFieldMarker>>, is_static: bool }
    let mut globals: BTreeMap<String, (String, Vec<Global>)> = BTreeMap::new();
    for (m, module) in linker.mods.iter().enumerate() {
        if !linker.included.iter().any(|&(owner, _)| owner == m) { continue; }
        for path in module.source_files.values() {
            if !cache.contains_key(path) { cache.insert(path.clone(), markers(path)?); }
            let parsed = &cache[path];
            let Some(unit) = &parsed.unit_source else { continue };
            for marker in &parsed.globals {
                let sym = if marker.is_static {
                    // File-scope static: a local symbol of this module.
                    let Some(sym) = module.syms.iter().find(|s| s.is_local() && s.name == marker.name) else { continue };
                    sym
                } else {
                    let Some(Def::Sym(owner, symbol_index)) = linker.defs.get(&marker.name) else { continue };
                    if *owner != m { continue; }
                    &module.syms[*symbol_index]
                };
                let Some(&pi) = module.part_ix.get(&sym.idx) else { return Err(format!("global '{}' has no segment", marker.name)); };
                if !sym.is_rel() || !linker.included.contains(&(m, pi)) { continue; }
                let base = linker.addr.get(&(m, pi)).ok_or_else(|| format!("global '{}' is not placed", marker.name))?;
                let logical = *base + sym.value as i64;
                let (space, addr, limit) = match module.parts[pi].mem() {
                    1 | 0x0f => ('C', linker.phys(logical), 0x40000),
                    2 => ('E', logical, 0x80),
                    3 => ('F', logical, 0x10000),
                    4 => ('G', logical, 0x100),
                    // Bit, absolute or other spaces: no record rather than a wrong one.
                    _ => continue,
                };
                if addr < 0 || addr + marker.size as i64 > limit { continue; }
                let file = Path::new(unit).file_name().and_then(|x| x.to_str()).ok_or("invalid source filename")?;
                let module_name = Path::new(file).file_stem().and_then(|x| x.to_str()).ok_or("invalid module name")?;
                if !identifier(module_name) || file != format!("{}.c", module_name) {
                    return Err(format!("unsupported source filename '{}'", file));
                }
                let group = globals.entry(module_name.to_string()).or_insert_with(|| (unit.clone(), Vec::new()));
                if group.0 != *unit { return Err(format!("duplicate source module '{}'", module_name)); }
                if group.1.iter().any(|g| g.name == marker.name && g.is_static == marker.is_static) { return Err(format!("duplicate global marker '{}'", marker.name)); }
                let fields = struct_fields(&marker.ty, marker.size, &parsed.structs)?;
                group.1.push(Global { name: marker.name.clone(), ty: marker.ty.clone(), size: marker.size,
                                      space, addr, declaration: marker.source.clone(), fields, is_static: marker.is_static });
            }
        }
    }
    let starts: std::collections::HashSet<i64> = functions.values().map(|f| f.start).collect();
    let mut modules: BTreeMap<String, (String, Vec<Function>)> = BTreeMap::new();
    for function in functions.into_values() {
        let file = Path::new(&function.source).file_name().and_then(|x| x.to_str()).ok_or("invalid source filename")?;
        let module = Path::new(file).file_stem().and_then(|x| x.to_str()).ok_or("invalid module name")?;
        if !identifier(module) || file != format!("{}.c", module) { return Err(format!("unsupported source filename '{}'", file)); }
        let value = modules.entry(module.to_string()).or_insert_with(|| (function.source.clone(), Vec::new()));
        if value.0 != function.source { return Err(format!("duplicate source module '{}'", module)); }
        value.1.push(function);
    }
    // A module can contain only globals; emit a module record for it too.
    for (name, (unit, _)) in &globals {
        let group = modules.entry(name.clone()).or_insert_with(|| (unit.clone(), Vec::new()));
        if group.0 != *unit { return Err(format!("duplicate source module '{}'", name)); }
    }
    // sdcdb identifies C files by basename. When two different files share one (for example
    // headers of the same name in two directories) the first one seen keeps its lines and the
    // others are dropped: best-effort metadata never aborts the link. Names sdcdb cannot
    // represent are dropped as well.
    let mut sources: BTreeMap<String, String> = BTreeMap::new();
    let mut accepted: HashMap<String, bool> = HashMap::new();
    let mut ok_source = |path: &str| -> bool {
        if let Some(&v) = accepted.get(path) { return v; }
        let verdict = match Path::new(path).file_name().and_then(|x| x.to_str()) {
            Some(basename) if !basename.is_empty() && basename.len() < 128 && !basename.contains(['$', ':', '\n', '\r']) => {
                match sources.get(basename) {
                    Some(previous) => previous == path,
                    None => { sources.insert(basename.into(), path.into()); true }
                }
            }
            _ => false,
        };
        accepted.insert(path.to_string(), verdict);
        verdict
    };
    for (_, funcs) in modules.values_mut() {
        for f in funcs.iter_mut() {
            // sdcdb places a function breakpoint on the lowest line number inside the function.
            // Lines of callees inlined from earlier in the same file would win over the
            // function's own first line, so they are folded into the call site instead.
            if let Some((file, first)) = f.definition.clone() {
                f.lines.retain(|(path, line, _)| *path != file || *line >= first);
            }
            f.lines.retain(|(path, _, _)| ok_source(path));
        }
    }
    for (_, group) in globals.values_mut() {
        group.retain(|g| ok_source(&g.declaration));
    }
    let mut out = String::new();
    for (module, (_, funcs)) in modules {
        out.push_str(&format!("M:{}\n", module));
        for f in &funcs {
            let scope = if f.public { "G".to_string() } else { format!("F{}", module) };
            out.push_str(&format!("F:{}${}$0_0$0({{2}}DF,SV:S),C,0,0,0,0,0\n", scope, f.name));
            out.push_str(&format!("S:{}${}$0_0$0({{2}}DF,SV:S),C,0,0\n", scope, f.name));
        }
        if let Some((_, group)) = globals.get(&module) {
            let mut definitions: BTreeMap<String, Vec<StructFieldMarker>> = BTreeMap::new();
            for global in group {
                if let Some(fields) = &global.fields {
                    let tag = global.ty.strip_prefix("ST").and_then(|s| s.strip_suffix(":S")).ok_or("invalid struct global")?.to_string();
                    if definitions.get(&tag).is_some_and(|previous| previous != fields) {
                        return Err(format!("conflicting debug layout for struct '{}'", tag));
                    }
                    definitions.entry(tag).or_insert_with(|| fields.clone());
                }
            }
            for (tag, fields) in definitions {
                out.push_str(&format!("T:F{}${}[", module, tag));
                for field in fields {
                    out.push_str(&format!("({{{}}}S:S${}$0_0$0({{{}}}{}),Z,0,0)",
                        field.offset, field.name, scalar_size(&field.ty).ok_or("invalid struct field")?, field.ty));
                }
                out.push_str("]\n");
            }
            for global in group {
                let scope = if global.is_static { format!("F{}", module) } else { "G".to_string() };
                out.push_str(&format!("S:{}${}$0_0$0({{{}}}{}),{},0,0\n", scope, global.name, global.size, global.ty, global.space));
                out.push_str(&format!("L:{}${}$0_0$0:{:X}\n", scope, global.name, global.addr));
            }
        }
        for f in &funcs {
            let scope = if f.public { "G".to_string() } else { format!("F{}", module) };
            out.push_str(&format!("L:{}${}$0$0:{:X}\n", scope, f.name, f.start));
            for (path, line, address) in &f.lines {
                let basename = Path::new(path).file_name().and_then(|x| x.to_str()).ok_or("invalid source filename")?;
                out.push_str(&format!("L:C${}${}$1_0$2:{:X}\n", basename, line, address));
            }
            out.push_str(&format!("L:X{}${}$0$0:{:X}\n", scope, f.name, f.exit_address(&starts)));
            for local in &f.locals {
                let Some((_, _, valid_from)) = f.lines.iter().find(|(file, line, _)| file == &f.source && *line > local.line) else { continue };
                // Stop before the last source statement, whose tail can be
                // followed by restoration of the caller's virtual registers.
                let Some((_, _, valid_until)) = f.lines.last() else { continue };
                if valid_until <= valid_from { continue }
                if local.kind == 'X' {
                    let Some(Def::Sym(owner, symbol_index)) = linker.defs.get("?XSP") else { continue };
                    let reg_module = &linker.mods[*owner];
                    let sym = &reg_module.syms[*symbol_index];
                    let Some(&pi) = reg_module.part_ix.get(&sym.idx) else { continue };
                    if !sym.is_rel() || !linker.included.contains(&(*owner, pi)) || reg_module.parts[pi].mem() != 2 ||
                       sym.value as u64 + 2 > reg_module.parts[pi].size as u64 { continue }
                    let Some(base) = linker.addr.get(&(*owner, pi)) else { continue };
                    let address = *base + sym.value as i64;
                    if !(0..0x7f).contains(&address) || *valid_from < f.start || *valid_until >= f.end { continue }
                    out.push_str(&format!("#ICC8051-LOCAL-XSTACK {} {} {} {} {:X} {:X} {:X} {:X}\n",
                        module, f.name, local.name, local.ty, address, local.reg, valid_from, valid_until));
                    continue;
                }
                let width = match &local.ty[..2] { "SC" => 1, "SI" => 2, "SL" => 4, _ => continue };
                let mut addresses = Vec::new();
                for reg in local.reg..local.reg + width {
                    let Some(Def::Sym(owner, symbol_index)) = linker.defs.get(&format!("?V{}", reg)) else { break };
                    let reg_module = &linker.mods[*owner];
                    let sym = &reg_module.syms[*symbol_index];
                    let Some(&pi) = reg_module.part_ix.get(&sym.idx) else { break };
                    if !sym.is_rel() || !linker.included.contains(&(*owner, pi)) || reg_module.parts[pi].mem() != 2 { break }
                    let Some(base) = linker.addr.get(&(*owner, pi)) else { break };
                    addresses.push(*base + sym.value as i64);
                }
                if addresses.len() != width as usize { continue }
                let address = addresses[0];
                if !(0..0x80).contains(&address) || address + width as i64 > 0x80 ||
                   addresses.iter().enumerate().any(|(i, a)| *a != address + i as i64) ||
                   *valid_from < f.start || *valid_until >= f.end { continue }
                // Ignored by sdcdb; consumed by the MCP server with a current-PC guard.
                out.push_str(&format!("#ICC8051-LOCAL {} {} {} {} {:X} {:X} {:X}\n",
                    module, f.name, local.name, local.ty, address, valid_from, valid_until));
            }
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::obj;

    #[test]
    fn compound_global_types_are_bounded_and_sized() {
        assert!(supported_global_type("DA4d,SC:U", 4));
        assert!(supported_global_type("DA3d,SI:S", 6));
        assert!(supported_global_type("DA2d,DA3d,SI:U", 12));
        assert!(!supported_global_type("DA2d,DA3d,SI:U", 6));
        assert!(supported_global_type("DX,SI:U", 2));
        assert!(supported_global_type("DD,SC:U", 1));
        assert!(supported_global_type("DI,SI:S", 1));
        assert!(!supported_global_type("DA4d,SC:U", 3));
        assert!(!supported_global_type("DA0d,SC:U", 0));
        assert!(!supported_global_type("DA4097d,SC:U", 4097));
        assert!(!supported_global_type("DX,SI:U", 3));
        assert!(supported_global_type("DG,SC:U", 3));
        assert!(!supported_global_type("DG,SC:U", 2));
        assert!(supported_global_type("ST__icc_struct_0:S", 8));
        assert!(!supported_global_type("ST__icc_struct_0:S", 65));
        assert!(!supported_global_type("STnot a tag:S", 8));
    }

    #[test]
    fn struct_layout_requires_named_contiguous_integer_fields() {
        let fields = vec![
            StructFieldMarker { tag: "sample".into(), name: "a".into(), offset: 0, ty: "SC:U".into() },
            StructFieldMarker { tag: "sample".into(), name: "b".into(), offset: 1, ty: "SI:S".into() },
        ];
        assert_eq!(struct_fields("STsample:S", 3, &fields).unwrap(), Some(fields.clone()));
        assert!(struct_fields("STsample:S", 2, &fields).is_err());
        let mut gap = fields.clone();
        gap[1].offset = 2;
        assert!(struct_fields("STsample:S", 3, &gap).is_err());
        let mut duplicate = fields;
        duplicate[1].name = "a".into();
        assert!(struct_fields("STsample:S", 3, &duplicate).is_err());
    }

    #[test]
    fn emits_file_scoped_function_records() {
        let data = include_bytes!("../tests/fixtures/ubrof_debug_static.r51");
        let mut modules = obj::load_file(data, 0).unwrap();
        modules[0].source_files.insert(0, concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/ubrof_debug_static.s51").into());
        let mut linker = Linker { mods: modules, ..Default::default() };
        linker.included.insert((0, 0));
        linker.addr.insert((0, 0), 0x100);
        let cdb = generate(&linker).unwrap();
        assert!(cdb.contains("F:Fexample$helper$0_0$0({2}DF,SV:S),C,0,0,0,0,0\n"));
        assert!(cdb.contains("L:Fexample$helper$0$0:100\n"));
        assert!(cdb.contains("L:XFexample$helper$0$0:101\n"));
    }

    #[test]
    fn retains_header_and_translation_unit_line_files() {
        let data = include_bytes!("../tests/fixtures/ubrof_debug_includes.r51");
        let mut modules = obj::load_file(data, 0).unwrap();
        modules[0].source_files.insert(0, concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/ubrof_debug_includes.s51").into());
        let mut linker = Linker { mods: modules, ..Default::default() };
        linker.included.insert((0, 0));
        linker.addr.insert((0, 0), 0x100);
        let cdb = generate(&linker).unwrap();
        assert!(cdb.contains("M:example\n"));
        assert!(cdb.contains("L:C$body.h$1$1_0$2:100\n"));
        assert!(cdb.contains("L:C$example.c$3$1_0$2:101\n"));
        let lines = linker.c_source_locations().unwrap();
        assert_eq!(lines.iter().map(|x| (x.file.as_str(), x.line)).collect::<Vec<_>>(),
                   vec![("body.h", 1), ("example.c", 3)]);
    }

    #[test]
    fn emits_physical_banked_addresses_after_code_mapping() {
        let data = include_bytes!("../tests/fixtures/ubrof_debug_return.r51");
        let mut modules = obj::load_file(data, 0).unwrap();
        modules[0].source_files.insert(0, concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/ubrof_debug_return.s51").into());
        let mut linker = Linker { mods: modules, ..Default::default() };
        linker.included.insert((0, 0));
        linker.addr.insert((0, 0), 0x100);
        linker.code_map.push((crate::opts::Range { lo: 0x100, hi: 0x1ff, open: false }, 0x28000));
        let cdb = generate(&linker).unwrap();
        assert!(cdb.contains("L:G$main$0$0:28000\n"));
        assert!(cdb.contains("L:C$example.c$3$1_0$2:28000\n"));
        assert!(cdb.contains("L:XG$main$0$0:28001\n"));
    }

    #[test]
    fn return_site_ends_function_without_inventing_a_source_line() {
        let data = include_bytes!("../tests/fixtures/ubrof_debug_return.r51");
        let mut modules = obj::load_file(data, 0).unwrap();
        modules[0].source_files.insert(0, concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/ubrof_debug_return.s51").into());
        let mut linker = Linker { mods: modules, ..Default::default() };
        linker.included.insert((0, 0));
        linker.addr.insert((0, 0), 0x100);
        let cdb = generate(&linker).unwrap();
        assert!(cdb.contains("L:C$example.c$3$1_0$2:100\n"));
        assert!(!cdb.contains("L:C$example.c$3$1_0$2:101\n"));
        assert!(cdb.contains("L:XG$main$0$0:101\n"));
    }

    #[test]
    fn emits_function_and_c_lines_from_linked_compiler_object() {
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
        let cdb = generate(&linker).unwrap();
        assert!(cdb.contains("M:sample\n"));
        assert!(cdb.contains("F:G$main$0_0$0({2}DF,SV:S),C,0,0,0,0,0\n"));
        assert!(cdb.contains("L:C$sample.c$3$1_0$2:"));
        assert!(cdb.contains("L:C$sample.c$4$1_0$2:"));
        assert!(cdb.contains("L:XG$main$0$0:"));
    }

    /// Link the optimized fixture without a linker run: every code part at 0x100 + n*0x100,
    /// every DATA/XDATA part in its own area, public symbols defined.
    fn optimized_linker() -> Linker {
        let data = include_bytes!("../tests/fixtures/optimized_sample.r51");
        let mut modules = obj::load_file(data, 0).unwrap();
        modules[0].source_files.insert(0, concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/optimized_sample.r51.s51").into());
        let mut linker = Linker { mods: modules, ..Default::default() };
        let (mut code, mut data_at) = (0x100i64, 0x30i64);
        for pi in 0..linker.mods[0].parts.len() {
            linker.included.insert((0, pi));
            match linker.mods[0].parts[pi].mem() {
                1 | 0x0f => { linker.addr.insert((0, pi), code); code += 0x100; }
                2 | 3 | 4 => { linker.addr.insert((0, pi), data_at); data_at += 0x20; }
                _ => {}
            }
        }
        for (i, sym) in linker.mods[0].syms.iter().enumerate() {
            if sym.is_public() { linker.defs.insert(sym.name.clone(), Def::Sym(0, i)); }
        }
        linker
    }

    #[test]
    fn optimized_functions_statics_and_opaque_globals_are_described() {
        let cdb = generate(&optimized_linker()).unwrap();
        // Public and static functions of optimized, non-void code.
        assert!(cdb.contains("F:G$work$0_0$0({2}DF,SV:S),C,0,0,0,0,0\n"));
        assert!(cdb.contains("F:G$main$0_0$0({2}DF,SV:S),C,0,0,0,0,0\n"));
        // File statics are scoped by module; scalars, arrays and opaque objects keep a size.
        assert!(cdb.contains("S:Foptimized_sample$scount$0_0$0({2}SI:U),"));
        assert!(cdb.contains("S:Foptimized_sample$sbuf$0_0$0({8}DA8d,SC:U),"));
        assert!(cdb.contains("S:G$gval$0_0$0({1}SC:U),"));
        assert!(cdb.contains("S:G$gbig$0_0$0({7}DA7d,SC:U),"));
        assert!(cdb.contains("S:G$gun$0_0$0({2}DA2d,SC:U),"));
        assert!(cdb.contains("L:Foptimized_sample$scount$0_0$0:"));
        // The header function's lines keep their own file.
        assert!(cdb.contains("L:C$defs.h$"));
    }

    #[test]
    fn exit_is_the_last_return_and_covers_every_line() {
        let cdb = generate(&optimized_linker()).unwrap();
        let start = |name: &str| -> i64 {
            let key = format!("L:G${}$0$0:", name);
            i64::from_str_radix(cdb.lines().find_map(|l| l.strip_prefix(key.as_str())).unwrap(), 16).unwrap()
        };
        let exit = |name: &str| -> i64 {
            let key = format!("L:XG${}$0$0:", name);
            i64::from_str_radix(cdb.lines().find_map(|l| l.strip_prefix(key.as_str())).unwrap(), 16).unwrap()
        };
        let (w0, w1) = (start("work"), exit("work"));
        assert!(w1 >= w0 && w1 < w0 + 0x100, "exit inside the part");
        // No C line of `work` lies beyond its exit address.
        let in_work: Vec<i64> = cdb.lines().filter_map(|l| l.strip_prefix("L:C$optimized_sample.c$"))
            .filter_map(|l| i64::from_str_radix(l.rsplit(':').next()?, 16).ok())
            .filter(|a| (w0..w0 + 0x100).contains(a)).collect();
        assert!(!in_work.is_empty() && in_work.iter().all(|a| *a <= w1));
    }

    #[test]
    fn lines_of_callees_inlined_from_earlier_in_the_file_fold_into_the_call_site() {
        // `sq` (lines 10-13) is inlined into `work` (defined on line 23): sdcdb would put a
        // function breakpoint on the lowest line, so no record may point before line 23.
        let cdb = generate(&optimized_linker()).unwrap();
        for line in cdb.lines().filter_map(|l| l.strip_prefix("L:C$optimized_sample.c$")) {
            let number: u32 = line.split('$').next().unwrap().parse().unwrap();
            let address = i64::from_str_radix(line.rsplit(':').next().unwrap(), 16).unwrap();
            if (0x100..0x200).contains(&address) { assert!(number >= 23, "line {} at {:X}", number, address); }
        }
    }

    #[test]
    fn unknown_and_unrepresentable_inputs_are_skipped_not_fatal() {
        // A static whose symbol is missing from the object is left out, not an error.
        let mut linker = optimized_linker();
        linker.mods[0].syms.retain(|s| s.name != "scount");
        let cdb = generate(&linker).unwrap();
        assert!(!cdb.contains("$scount$"));
        assert!(cdb.contains("S:Foptimized_sample$sbuf$"));
        // Array / opaque byte counts are bounded.
        assert!(supported_global_type("DA4096d,SC:U", 4096));
        assert!(!supported_global_type("DA4097d,SC:U", 4097));
    }

    #[test]
    fn negative_corrupt_markers_still_fail_closed() {
        let dir = std::env::temp_dir().join(format!("cdb-neg-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let text = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/optimized_sample.r51.s51")).unwrap();
        let bad_static = text.replacen("// ICC8051-DEBUG-STATIC 73636f756e74 SI:U 2", "// ICC8051-DEBUG-STATIC 73636f756e74 SI:U 3", 1);
        let bad_function = text.replacen("// ICC8051-DEBUG-FUNCTION 776f726b 1 0 23", "// ICC8051-DEBUG-FUNCTION 776f726b 1 0 xx", 1);
        let bad_name = text.replacen("// ICC8051-DEBUG-FUNCTION 776f726b 1 0 23", "// ICC8051-DEBUG-FUNCTION 3077 1 0 23", 1);
        for (n, bad) in [("static", bad_static), ("function", bad_function), ("name", bad_name)] {
            let path = dir.join(format!("{}.s51", n));
            std::fs::write(&path, bad).unwrap();
            let mut linker = optimized_linker();
            linker.mods[0].source_files.insert(0, path.to_string_lossy().into_owned());
            assert!(generate(&linker).is_err(), "{} must be rejected", n);
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn interrupt_vector_part_is_not_a_second_function() {
        let cdb = generate(&optimized_linker()).unwrap();
        assert_eq!(cdb.matches("F:G$timer_isr$0_0$0(").count(), 1);
        assert_eq!(cdb.matches("L:G$timer_isr$0$0:").count(), 1);
        // The vector (COMMON INTVEC) must not inherit the previous function marker.
        assert!(!cdb.contains("L:G$timer_isr$0$0:0\n"));
    }
}
