//! The compiler driver: options -> preprocess -> parse -> generate -> write files, with the
//! console/IDE output of the original.

use std::path::{Path, PathBuf};

use crate::cmdline::{self, CmdError, Options};
use crate::diag::{Diags, Severity};
use crate::listing::{self, HeaderInfo};
use crate::paths;
use crate::pp::Pp;

/// One record of console output.
#[derive(Clone, Debug)]
pub enum Out {
    Dep(String),
    Inc(String),
    OutFile(String),
    Text(String),
    Diag { file: String, line: u32, col: u32, sev: Severity, tag: String, msg: String, src_line: String },
}

pub struct Result {
    pub exit: i32,
    pub records: Vec<Out>,
    pub ide: u32,
}

impl Result {
    /// Render as the original prints it (IDE protocol or plain text), plus stderr text.
    pub fn render(&self) -> (String, String) {
        let nl = if cfg!(windows) { "\r\n" } else { "\n" };
        let mut out = String::new();
        let mut err = String::new();
        if self.ide >= 2 {
            let v = self.ide;
            for r in &self.records {
                let body = match r {
                    Out::Dep(p) => format!("$$DEP_BEGIN $$FILEPATH \"{}\"", paths::ide_escape(p)),
                    Out::Inc(p) => format!("$$INC_BEGIN $$FILEPATH \"{}\"", paths::ide_escape(p)),
                    Out::OutFile(p) => format!("$$OUT_BEGIN $$FILEPATH \"{}\"", paths::ide_escape(p)),
                    Out::Text(t) => format!("$$MSG_BEGIN $$MSG_POS \"0\" \"0\" \"0\" \"0\" $$TYPE \"2\" $$TXT_BEGIN \"{}\"", paths::ide_escape(&format!("{}\n", t))),
                    Out::Diag { file, line, col, sev, tag, msg, .. } => {
                        let ty = match sev {
                            Severity::Remark => 9,
                            Severity::Warning => 10,
                            Severity::Error => 11,
                            Severity::Fatal => 12,
                        };
                        if file.is_empty() {
                            format!("$$MSG_BEGIN $$MSG_POS \"0\" \"0\" \"0\" \"0\" $$TYPE \"{}\" $$TAG \"{}\" $$TXT_BEGIN \"{}\"", ty, tag, paths::ide_escape(&format!("{}\n", msg)))
                        } else {
                            format!(
                                "$$MSG_BEGIN $$MSG_POS \"{}\" \"{}\" \"{}\" \"{}\" $$TYPE \"{}\" $$TAG \"{}\" $$FILEPATH \"{}\" $$TXT_BEGIN \"{}\"",
                                line, col, line, col, ty, tag, paths::ide_escape(file), paths::ide_escape(&format!("{}\n", msg))
                            )
                        }
                    }
                };
                out.push_str(&format!("$$TOOL_BEGIN $$VERSION \"{}\" {} $$TOOL_END {}", v, body, nl));
            }
            out.push_str(" $$TOOL_EXIT");
        } else {
            for r in &self.records {
                match r {
                    Out::Text(t) => {
                        out.push_str(t);
                        out.push_str(nl);
                    }
                    Out::Diag { file, line, col, sev, tag, msg, src_line } => {
                        let kind = match sev {
                            Severity::Remark => "Remark",
                            Severity::Warning => "Warning",
                            Severity::Error => "Error",
                            Severity::Fatal => "Fatal error",
                        };
                        let mut s = String::new();
                        if !file.is_empty() {
                            s.push_str(nl);
                            s.push_str(&format!("  {}{}", src_line, nl));
                            s.push_str(&format!("  {}^{}", " ".repeat(col.saturating_sub(1) as usize), nl));
                            s.push_str(&format!("\"{}\",{}  {}[{}]: {}", file, line, kind, tag, nl));
                            for l in wrap_msg(msg) {
                                s.push_str(&format!("          {}{}", l, nl));
                            }
                        } else {
                            s.push_str(&format!("{}[{}]: {}{}", kind, tag, msg, nl));
                        }
                        err.push_str(&s);
                    }
                    _ => {}
                }
            }
        }
        (out, err)
    }
}

fn wrap_msg(m: &str) -> Vec<String> {
    let mut v = Vec::new();
    let mut line = String::new();
    for w in m.split(' ') {
        if !line.is_empty() && line.len() + 1 + w.len() > 69 {
            v.push(std::mem::take(&mut line));
        }
        if !line.is_empty() {
            line.push(' ');
        }
        line.push_str(w);
    }
    if !line.is_empty() {
        v.push(line);
    }
    v
}

fn banner(records: &mut Vec<Out>) {
    records.push(Out::Text(String::new()));
    records.push(Out::Text(format!("   {}", listing::PRODUCT)));
}

/// Where the compiler's own header folders are.
fn system_dirs(opts: &Options) -> Vec<String> {
    let mut bases: Vec<PathBuf> = Vec::new();
    if let Some(d) = &opts.system_include_dir {
        bases.push(PathBuf::from(paths::native(d)));
    }
    if let Ok(d) = std::env::var("ICC8051_INC") {
        bases.push(PathBuf::from(d));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(bin) = exe.parent() {
            if let Some(root) = bin.parent() {
                bases.push(root.join("inc"));
            }
        }
    }
    bases.push(PathBuf::from(r"C:\Program Files (x86)\IAR Systems\Embedded Workbench 8.0\8051\inc"));
    for b in bases {
        if b.join("clib").is_dir() || b.join("dlib").is_dir() {
            let lib = if opts.dlib { "dlib" } else { "clib" };
            let base = paths::normalize(&b);
            let sep = if cfg!(windows) { "\\" } else { "/" };
            return vec![format!("{}{}{}{}", base, sep, lib, sep), format!("{}{}", base, sep)];
        }
    }
    Vec::new()
}

fn model_value(v: &str, table: &[(&str, i32)]) -> i32 {
    table.iter().find(|(n, _)| *n == v).map(|x| x.1).unwrap_or(0)
}

pub fn run(args: &[String]) -> Result {
    let mut records = Vec::new();
    let parsed = cmdline::Parser::new().parse(args);
    let ide_flag = if args.iter().any(|a| a == "--IDE3") { 3 } else if args.iter().any(|a| a == "--IDE2") { 2 } else { 0 };
    let opts = match parsed {
        Ok(o) => o,
        Err(e) => {
            let msg = match e {
                CmdError::CantOpen(f) => {
                    records.push(Out::Diag { file: String::new(), line: 0, col: 0, sev: Severity::Fatal, tag: "Su007".into(), msg: format!("Unable to open the command file \"{}\"", f), src_line: String::new() });
                    return Result { exit: 2, records, ide: ide_flag };
                }
                CmdError::Unexpected(v) => format!("Command line error: Unexpected command line arguments:\n{}", v.iter().map(|a| format!("            {}", a)).collect::<Vec<_>>().join("\n")),
                CmdError::BadValue(o, m) => format!("Command line error: in \"{}\":\n            {}", o, m),
                CmdError::MissingValue(o) => format!("Command line error: Missing argument for option {}", o),
                CmdError::MoreThanOneSource(v) => format!("Fatal error[Su011]: More than one source file specified:\n{}", v.iter().map(|a| format!("            {}", a)).collect::<Vec<_>>().join("\n")),
            };
            for l in msg.lines() {
                records.push(Out::Text(l.to_string()));
            }
            banner(&mut records);
            return Result { exit: 2, records, ide: ide_flag };
        }
    };
    let ide = opts.ide;
    for f in &opts.option_files {
        records.push(Out::Dep(f.clone()));
    }
    if !opts.silent {
        banner(&mut records);
    }
    let source = match &opts.source {
        Some(s) => s.clone(),
        None => {
            if !opts.silent {
                records.push(Out::Text(String::new()));
                for l in help_text().lines() {
                    records.push(Out::Text(l.to_string()));
                }
            }
            return Result { exit: 0, records, ide };
        }
    };
    let src_native = PathBuf::from(paths::native(&source));
    let src_abs = if src_native.is_absolute() || (source.len() > 1 && source.as_bytes()[1] == b':') {
        src_native.clone()
    } else {
        std::env::current_dir().unwrap_or_default().join(&src_native)
    };
    let src_display = paths::normalize(&src_abs);

    // ------------------------------------------------------------ preprocess
    let now = crate::clock::now();
    let mut pp = Pp::new();
    pp.date = now.c_date();
    pp.time = now.c_time();
    pp.define_text(include_str!("predef.txt"));
    let dm = model_value(&opts.data_model, &[("tiny", 0), ("small", 1), ("large", 2), ("generic", 3), ("far", 4), ("far_generic", 5)]);
    let cm = model_value(&opts.code_model, &[("near", 1), ("banked", 2), ("far", 3), ("banked_ext2", 4)]);
    let cc = model_value(&opts.calling_convention, &[("data_overlay", 0), ("idata_overlay", 1), ("idata_reentrant", 2), ("pdata_reentrant", 3), ("xdata_reentrant", 4), ("ext_stack_reentrant", 5)]);
    let cl = model_value(&opts.place_constants, &[("data", 0), ("data_rom", 1), ("code", 2)]);
    pp.define("__DATA_MODEL__", Some(&dm.to_string()));
    pp.define("__CODE_MODEL__", Some(&cm.to_string()));
    pp.define("__CALLING_CONVENTION__", Some(&cc.to_string()));
    pp.define("__CONSTANT_LOCATION__", Some(&cl.to_string()));
    if opts.char_is_signed {
        pp.define("__CHAR_MIN__", Some("(-128)"));
        pp.define("__CHAR_MAX__", Some("127"));
    }
    for (n, v) in &opts.defines {
        pp.define(n, v.as_deref());
    }
    for n in &opts.undefs {
        pp.undef(n);
    }
    pp.include_dirs = opts.include_dirs.clone();
    pp.sys_dirs = system_dirs(&opts);
    let mut diags = Diags::default();
    diags.suppressed = opts.diag_suppress.clone();
    if !pp.push_file(&src_abs) {
        records.push(Out::Diag { file: String::new(), line: 0, col: 0, sev: Severity::Fatal, tag: "Pe1696".into(), msg: format!("cannot open source file \"{}\"", source), src_line: String::new() });
        records.push(Out::Text("Fatal error detected, aborting.".into()));
        return Result { exit: 2, records, ide };
    }
    for p in opts.preinclude.iter().rev() {
        let pb = PathBuf::from(paths::native(p));
        pp.push_file(&pb);
    }
    let mut toks = Vec::new();
    loop {
        let t = pp.next();
        let eof = t.kind == crate::lex::TK::Eof;
        toks.push(t);
        if eof {
            break;
        }
    }
    for m in pp.messages.drain(..) {
        diags.add(m.loc, if m.error { Severity::Error } else { Severity::Warning }, if m.text.starts_with("cannot open") { "Pe1696" } else if m.text.starts_with("#error") { "Pe035" } else { "Pe000" }, m.text);
    }
    for d in &pp.deps {
        records.push(Out::Dep(d.clone()));
    }

    // ------------------------------------------------------------ parse
    let opt_level = match opts.optimize.chars().next() {
        Some('n') | Some('0') => 0,
        Some('l') | Some('1') => 1,
        Some('m') | Some('2') => 2,
        Some('h') | Some('3') | Some('z') | Some('s') => 3,
        _ => 1,
    };
    let mut parser = crate::parse::Parser::new(toks, &mut diags);
    parser.char_signed = opts.char_is_signed;
    parser.const_in_code = opts.place_constants == "code";
    parser.debug_includes = opts.debug;
    crate::inline::set_keep_lines(opts.debug && !opts.debug_globals_only);
    parser.default_opt = crate::ast::FuncOpt { level: opt_level, no_inline: opts.no_inline, no_cross_call: opts.no_cross_call };
    parser.translation_unit();
    let unit = parser.finish();

    // ------------------------------------------------------------ generate
    let model = crate::gen::Model { banked: opts.code_model == "banked", nr_vregs: opts.nr_virtual_regs.clamp(8, 32), single_dptr: opts.dptr == "16,1" };
    let stem = src_abs.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let module = if diags.errors() == 0 && !opts.no_code {
        Some(crate::gen::generate(&unit, &model, &mut diags, &stem))
    } else {
        None
    };

    // Diagnostics.
    let src_text: Vec<String> = pp.files.first().map(|f| f.text.lines().map(|s| s.to_string()).collect()).unwrap_or_default();
    for d in &diags.list {
        let file = pp.files.get(d.loc.file as usize).map(|f| f.path.clone()).unwrap_or_default();
        let src_line = pp.files.get(d.loc.file as usize).and_then(|f| f.text.lines().nth(d.loc.line.saturating_sub(1) as usize)).unwrap_or("").to_string();
        let sev = if d.sev == Severity::Warning && opts.warnings_are_errors { Severity::Error } else { d.sev };
        records.push(Out::Diag { file, line: d.loc.line, col: d.loc.col, sev, tag: d.tag.clone(), msg: d.msg.clone(), src_line });
    }
    let errors = diags.list.iter().filter(|d| d.sev >= Severity::Error || (opts.warnings_are_errors && d.sev == Severity::Warning)).count();
    let warnings = diags.warnings() - if opts.warnings_are_errors { diags.warnings() } else { 0 };

    // ------------------------------------------------------------ outputs
    let mut mems = None;
    if let (Some(module), 0) = (&module, errors) {
        let laid = listing::lay_out(module);
        let (_, m) = listing::summaries(&laid);
        mems = Some(m);
        let s51_path = opts.list_a.as_ref().map(|o| cmdline::output_path(o, &src_abs, "s51"));
        let lst_path = opts.list_c.as_ref().map(|o| cmdline::output_path(o, &src_abs, "lst"));
        let obj_path = match &opts.output {
            Some(o) => cmdline::output_path(o, &src_abs, "r51"),
            None => PathBuf::from(format!("{}.r51", stem)),
        };
        let dptr = {
            let mut it = opts.dptr.split(',');
            let size = it.next().unwrap_or("16").to_string();
            let n = it.next().unwrap_or("1").to_string();
            format!("{},{}", n, size)
        };
        let mk_header = |list: &Path, obj: Option<&Path>| HeaderInfo {
            date: now.header(),
            core: opts.core.clone(),
            code_model: opts.code_model.clone(),
            data_model: opts.data_model.clone(),
            calling_convention: opts.calling_convention.replace('_', " "),
            constant_location: opts.place_constants.clone(),
            dptr_setup: dptr.clone(),
            source: src_display.clone(),
            command_line: opts.display.clone(),
            locale: "English_USA.1252".into(),
            list_file: paths::normalize(list),
            object_file: obj.map(paths::normalize),
        };
        let rtmodel: Vec<(String, String)> = vec![
            ("__SystemLibrary".into(), if opts.dlib { "DLib".into() } else { "CLib".into() }),
            ("__calling_convention".into(), opts.calling_convention.clone()),
            ("__code_model".into(), opts.code_model.clone()),
            ("__core".into(), opts.core.clone()),
            ("__data_model".into(), opts.data_model.clone()),
            ("__dptr_size".into(), opts.dptr.split(',').next().unwrap_or("16").to_string()),
            ("__extended_stack".into(), "disabled".into()),
            ("__location_for_constants".into(), if opts.place_constants == "code" { "code".into() } else { "data".into() }),
            ("__number_of_dptrs".into(), opts.dptr.split(',').nth(1).unwrap_or("1").to_string()),
            ("__register_banks".into(), "*".into()),
            ("__rt_version".into(), "1".into()),
        ];
        let nl = if cfg!(windows) { "\r\n" } else { "\n" };
        let write = |p: &Path, lines: &[String]| -> bool {
            let mut s = lines.join(nl);
            s.push_str(nl);
            std::fs::write(p, s.as_bytes()).is_ok()
        };
        let s51_for = s51_path.clone().unwrap_or_else(|| obj_path.with_extension("s51"));
        let source_paths: Vec<String> = pp.files.iter().map(|f| f.path.clone()).collect();
        // Metadata only: addresses and memory spaces are resolved by the linker.
        // Keep unsupported types, const and static objects, and absolute SFRs out of this
        // subset rather than emit misleading debug information.
        let mut global_markers = Vec::new();
        if opts.debug {
            use crate::ast::{IntK, Storage, Ty};
            fn scalar(ty: &Ty) -> Option<&'static str> {
                match ty {
                    Ty::Int(IntK::Char, true) => Some("SC:S"),
                    Ty::Int(IntK::Char, false) => Some("SC:U"),
                    Ty::Int(IntK::Short | IntK::Int, true) => Some("SI:S"),
                    Ty::Int(IntK::Short | IntK::Int, false) => Some("SI:U"),
                    Ty::Int(IntK::Long, true) => Some("SL:S"),
                    Ty::Int(IntK::Long, false) => Some("SL:U"),
                    Ty::Float => Some("SF:S"),
                    _ => None,
                }
            }
            fn struct_code(types: &crate::ast::Types, index: usize) -> Option<String> {
                let definition = &types.structs[index];
                if definition.is_union || !definition.complete || definition.members.is_empty() ||
                    definition.members.len() > 16 || !(1..=64).contains(&definition.size) {
                    return None;
                }
                let mut offset = 0u32;
                for member in &definition.members {
                    if member.bits.is_some() || member.off != offset { return None; }
                    if scalar(&member.ty)? == "SF:S" { return None; }
                    offset = offset.checked_add(types.size(&member.ty))?;
                }
                if offset != definition.size { return None; }
                Some(format!("ST__icc_struct_{}:S", index))
            }
            let mut seen_structs = std::collections::HashSet::new();
            fn array_type(ty: &Ty, depth: u8) -> Option<String> {
                if depth == 0 { return None; }
                match ty {
                    Ty::Array(inner, Some(n)) if (1..=4096).contains(n) =>
                        array_type(inner, depth - 1).map(|child| format!("DA{}d,{}", n, child)),
                    Ty::Int(IntK::Char, true) => Some("SC:S".into()),
                    Ty::Int(IntK::Char, false) => Some("SC:U".into()),
                    Ty::Int(IntK::Short | IntK::Int, true) => Some("SI:S".into()),
                    Ty::Int(IntK::Short | IntK::Int, false) => Some("SI:U".into()),
                    Ty::Int(IntK::Long, true) => Some("SL:S".into()),
                    Ty::Int(IntK::Long, false) => Some("SL:U".into()),
                    _ => None,
                }
            }
            for g in &unit.globals {
                // Only data objects with a linker-assigned address in a CDB memory space.
                // `const` objects (code/ROM-mapped), absolute (`@`) objects, SFR/bit/code
                // objects and function-local statics (`f::x`) are left out.
                if g.is_func || g.is_const || g.at.is_some()
                    || !(g.defined || g.tentative)
                    || (g.storage == Storage::Extern && g.init.is_none())
                    || g.name.contains("::")
                    || !matches!(g.mem, crate::ast::Mem::Data | crate::ast::Mem::Idata | crate::ast::Mem::Pdata
                                        | crate::ast::Mem::Xdata | crate::ast::Mem::Ixdata) {
                    continue;
                }
                let size = unit.types.size(&g.ty);
                if size == 0 { continue; }
                let precise = if let Some(code) = scalar(&g.ty) {
                    Some(code.to_string())
                } else {
                    match &g.ty {
                        Ty::Bool => Some("SC:U".to_string()),
                        Ty::Array(..) => array_type(&g.ty, 5),
                        Ty::Ptr(element, crate::ast::Mem::Xdata) =>
                            scalar(element).map(|inner| format!("DX,{}", inner)),
                        Ty::Ptr(element, crate::ast::Mem::Data) =>
                            scalar(element).map(|inner| format!("DD,{}", inner)),
                        Ty::Ptr(element, crate::ast::Mem::Idata) =>
                            scalar(element).map(|inner| format!("DI,{}", inner)),
                        Ty::Ptr(element, crate::ast::Mem::Generic) =>
                            scalar(element).map(|inner| format!("DG,{}", inner)),
                        Ty::Struct(index) => struct_code(&unit.types, *index),
                        _ => None,
                    }
                };
                // Not representable (unions, nested/bit-field structs, enums, other pointers,
                // arrays of those): the raw bytes as `unsigned char[size]`.
                let code = match precise {
                    Some(c) => c,
                    None if size <= 4096 => format!("DA{}d,SC:U", size),
                    None => continue,
                };
                let name: String = g.name.as_bytes().iter().map(|b| format!("{:02x}", b)).collect();
                let path = source_paths.get(g.loc.file as usize).map(String::as_str).unwrap_or("\0");
                let file: String = path.as_bytes().iter().map(|b| format!("{:02x}", b)).collect();
                let kind = if g.storage == Storage::Static { "STATIC" } else { "GLOBAL" };
                global_markers.push(format!("// ICC8051-DEBUG-{} {} {} {} {}", kind, name, code, size, file));
                if let Ty::Struct(index) = &g.ty {
                    if code.starts_with("ST") && seen_structs.insert(*index) {
                        for member in &unit.types.structs[*index].members {
                            let field: String = member.name.as_bytes().iter().map(|b| format!("{:02x}", b)).collect();
                            let Some(kind) = scalar(&member.ty) else { continue };
                            global_markers.push(format!("// ICC8051-DEBUG-STRUCT __icc_struct_{} {} {} {}", index, field, member.off, kind));
                        }
                    }
                }
            }
        }
        let s51_lines = listing::write_s51(module, &laid, &src_text, &mk_header(&s51_for, None), &rtmodel, errors, warnings, opts.debug, opts.debug_globals_only, &source_paths, &global_markers);
        if let Some(p) = &s51_path {
            let lines = s51_lines.clone();
            if write(p, &lines) {
                records.push(Out::OutFile(paths::normalize(p)));
            } else {
                records.push(Out::Diag { file: String::new(), line: 0, col: 0, sev: Severity::Error, tag: "Ms003".into(), msg: format!("could not open file \"{}\" for writing", paths::normalize(p)), src_line: String::new() });
            }
        }
        if let Some(p) = &lst_path {
            let h = mk_header(p, Some(&obj_path));
            let lines = listing::write_lst(module, &laid, &src_text, &src_display, &h, errors, warnings);
            if write(p, &lines) {
                records.push(Out::OutFile(paths::normalize(p)));
            } else {
                records.push(Out::Diag { file: String::new(), line: 0, col: 0, sev: Severity::Error, tag: "Ms003".into(), msg: format!("could not open file \"{}\" for writing", paths::normalize(p)), src_line: String::new() });
            }
        }
        let mut s51_text = s51_lines.join(nl);
        s51_text.push_str(nl);
        match crate::ubrof::write_object(&s51_text, &obj_path, opts.debug) {
            Ok(()) => records.push(Out::OutFile(paths::normalize(&obj_path))),
            Err(m) => records.push(Out::Diag { file: String::new(), line: 0, col: 0, sev: Severity::Error, tag: "Ms003".into(), msg: m, src_line: String::new() }),
        }
    }
    let errors = records.iter().filter(|r| matches!(r, Out::Diag { sev, .. } if *sev >= Severity::Error)).count();
    if !opts.silent {
        if let Some(m) = &mems {
            if errors == 0 {
                records.push(Out::Text(" ".into()));
                for l in listing::memory_lines(m) {
                    records.push(Out::Text(l));
                }
            }
        }
        records.push(Out::Text(String::new()));
        records.push(Out::Text(format!("Errors: {}", listing::count(errors))));
        records.push(Out::Text(format!("Warnings: {}", listing::count(warnings))));
    }
    let exit = if errors > 0 {
        2
    } else if warnings > 0 && (opts.warnings_affect_exit_code || ide > 0) {
        1
    } else {
        0
    };
    Result { exit, records, ide }
}

pub fn help_text() -> String {
    let mut s = String::from("Available command line options:\n");
    for (o, d) in [
        ("--IDE2 / --IDE3", "Output in the IDE protocol"),
        ("-D symbol[=value]", "Define macro symbol"),
        ("-U symbol", "Undefine macro symbol"),
        ("-I directory", "Add #include search directory"),
        ("-f file", "Read command line options from file"),
        ("-lA / -la file|dir", "Assembler list file (.s51)"),
        ("-lC / -lc file|dir", "C list file (.lst)"),
        ("-o file|dir", "Object file (.r51)"),
        ("-e", "Enable language extensions"),
        ("--debug / -r", "Generate debug information"),
        ("--debug-globals-only", "Generate debug metadata only for supported global scalars"),
        ("--core=plain", "Core"),
        ("--dptr=16,1", "DPTR size and count"),
        ("--data_model=large", "Data model"),
        ("--code_model=banked", "Code model"),
        ("--calling_convention=xdata_reentrant", "Calling convention"),
        ("--place_constants=data_rom", "Constant placement"),
        ("--nr_virtual_regs n", "Number of virtual registers"),
        ("--diag_suppress tag,...", "Suppress diagnostics"),
        ("--silent", "Silent operation"),
    ] {
        s.push_str(&format!(" {:<40} {}\n", o, d));
    }
    s
}
