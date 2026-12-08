//! Command line and option (-f) file handling.
//!
//! Rules (observed with the original, see MECHANICS.md):
//! * an option file is split like a shell line: quotes group text and are removed, text next to
//!   a closing quote is glued to the same argument (`"C:\dir"\` gives `C:\dir\`), `//` and `/* */`
//!   comments are ignored;
//! * the "Command line" header shows every argument, quoted when it contains a space, and each
//!   option file as `-f <path> (<its arguments>)` (no parentheses when the file is empty);
//! * IDE protocol switches (`--IDE2`, `--IDE3`) are not shown.

use std::path::{Path, PathBuf};

use crate::paths;

#[derive(Clone, Debug, Default)]
pub struct Options {
    pub source: Option<String>,
    pub defines: Vec<(String, Option<String>)>, // in order; None value = "1"
    pub undefs: Vec<String>,
    pub include_dirs: Vec<String>,
    pub list_c: Option<String>,   // -lC / -lc
    pub list_c_opts: String,
    pub list_a: Option<String>,   // -lA / -la
    pub list_a_opts: String,
    pub output: Option<String>,
    pub diag_suppress: Vec<String>,
    pub diag_remark: Vec<String>,
    pub diag_warning: Vec<String>,
    pub diag_error: Vec<String>,
    pub ext_keywords: bool,
    pub debug: bool,
    pub debug_globals_only: bool,
    pub core: String,
    pub dptr: String,
    pub data_model: String,
    pub code_model: String,
    pub calling_convention: String,
    pub place_constants: String,
    pub nr_virtual_regs: u32,
    pub optimize: String,
    pub no_inline: bool,
    pub no_cross_call: bool,
    pub require_prototypes: bool,
    pub ide: u32,
    pub silent: bool,
    pub predef_macros: Option<String>,
    pub preinclude: Vec<String>,
    pub dlib: bool,
    pub warnings_are_errors: bool,
    pub warnings_affect_exit_code: bool,
    pub no_code: bool,
    pub only_stdout: bool,
    pub system_include_dir: Option<String>,
    pub char_is_signed: bool,
    /// The "Command line" text shown in list file headers.
    pub display: String,
    /// Option files read, in order (absolute, normalised), for the IDE dependency records.
    pub option_files: Vec<String>,
}

#[derive(Debug)]
pub enum CmdError {
    CantOpen(String),
    Unexpected(Vec<String>),
    BadValue(String, String),
    MissingValue(String),
    MoreThanOneSource(Vec<String>),
}

/// Split the text of an option file into arguments.
pub fn split_option_text(text: &str) -> Vec<String> {
    let b: Vec<char> = text.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c.is_whitespace() {
            i += 1;
            continue;
        }
        if c == '/' && i + 1 < b.len() && b[i + 1] == '/' {
            while i < b.len() && b[i] != '\n' {
                i += 1;
            }
            continue;
        }
        if c == '/' && i + 1 < b.len() && b[i + 1] == '*' {
            i += 2;
            while i + 1 < b.len() && !(b[i] == '*' && b[i + 1] == '/') {
                i += 1;
            }
            i += 2;
            continue;
        }
        let mut arg = String::new();
        while i < b.len() && !b[i].is_whitespace() {
            if b[i] == '"' {
                i += 1;
                while i < b.len() && b[i] != '"' {
                    arg.push(b[i]);
                    i += 1;
                }
                i += 1;
            } else {
                arg.push(b[i]);
                i += 1;
            }
        }
        out.push(arg);
    }
    out
}

fn quote_for_display(a: &str) -> String {
    if a.contains(' ') || a.is_empty() {
        format!("\"{}\"", a)
    } else {
        a.to_string()
    }
}

/// Options that take a separate value (`-D X`, `--nr_virtual_regs 16`...).
fn takes_value(name: &str) -> bool {
    matches!(
        name,
        "-D" | "-U" | "-I" | "-o" | "-f" | "-l" | "-lC" | "-lc" | "-lA" | "-la" | "-lB" | "-lb"
            | "-lCN" | "-lcN" | "-lAN" | "-laN" | "--diag_suppress" | "--diag_remark"
            | "--diag_warning" | "--diag_error" | "--nr_virtual_regs" | "--preinclude"
            | "--predef_macros" | "--dependencies" | "--system_include_dir" | "--core"
            | "--dptr" | "--data_model" | "--code_model" | "--calling_convention"
            | "--place_constants" | "--error_limit" | "--dlib_config" | "--extended_stack"
            | "--diagnostics_tables" | "--header_context" | "--mfc" | "--output" | "-r"
    )
}

pub struct Parser {
    pub opts: Options,
    unexpected: Vec<String>,
    sources: Vec<String>,
    cwd: PathBuf,
}

impl Parser {
    pub fn new() -> Self {
        Parser {
            opts: Options {
                core: "plain".into(),
                dptr: "16,1".into(),
                data_model: "small".into(),
                code_model: "near".into(),
                calling_convention: "idata_reentrant".into(),
                place_constants: "data".into(),
                nr_virtual_regs: 8,
                optimize: "l".into(),
                ..Default::default()
            },
            unexpected: Vec::new(),
            sources: Vec::new(),
            cwd: std::env::current_dir().unwrap_or_default(),
        }
    }

    /// Parse the program arguments (without the program name).
    pub fn parse(mut self, args: &[String]) -> Result<Options, CmdError> {
        let mut display = Vec::new();
        self.parse_list(args, &mut display, true)?;
        if self.sources.len() > 1 {
            return Err(CmdError::MoreThanOneSource(self.sources.clone()));
        }
        if !self.unexpected.is_empty() {
            return Err(CmdError::Unexpected(self.unexpected.clone()));
        }
        self.opts.source = self.sources.first().cloned();
        self.opts.display = display.join(" ");
        Ok(self.opts)
    }

    fn parse_list(&mut self, args: &[String], display: &mut Vec<String>, top: bool) -> Result<(), CmdError> {
        let mut i = 0;
        while i < args.len() {
            let a = args[i].clone();
            i += 1;
            if top && (a == "--IDE2" || a == "--IDE3" || a == "--NCG") {
                match a.as_str() {
                    "--IDE2" => self.opts.ide = 2,
                    "--IDE3" => self.opts.ide = 3,
                    _ => self.opts.no_code = true,
                }
                continue;
            }
            // Split `--name=value` and attached short values (`-DX`, `-Ohz`, `-lCdir`).
            let (name, attached): (String, Option<String>) = if a.starts_with("--") {
                match a.find('=') {
                    Some(p) => (a[..p].to_string(), Some(a[p + 1..].to_string())),
                    None => (a.clone(), None),
                }
            } else if a.starts_with('-') && a.len() > 1 {
                let short = ["-lCN", "-lcN", "-lAN", "-laN", "-lC", "-lc", "-lA", "-la", "-lB", "-lb", "-D", "-U", "-I", "-o", "-f", "-O", "-e", "-r", "-s", "-z"];
                let mut found = None;
                for s in short {
                    if a.starts_with(s) {
                        found = Some(s);
                        break;
                    }
                }
                match found {
                    Some(s) if a.len() > s.len() => (s.to_string(), Some(a[s.len()..].to_string())),
                    Some(s) => (s.to_string(), None),
                    None => (a.clone(), None),
                }
            } else {
                // Source file.
                display.push(quote_for_display(&a));
                self.sources.push(a);
                continue;
            };
            let value = if attached.is_some() {
                attached
            } else if takes_value(&name) && name != "-O" {
                if i < args.len() {
                    let v = args[i].clone();
                    i += 1;
                    Some(v)
                } else {
                    return Err(CmdError::MissingValue(a));
                }
            } else {
                None
            };
            // Display: the argument(s) exactly as given.
            if name == "-f" {
                let v = value.clone().unwrap_or_default();
                let path = self.resolve(&v);
                let text = match std::fs::read(&path) {
                    Ok(bytes) => String::from_utf8_lossy(&bytes).into_owned(),
                    Err(_) => return Err(CmdError::CantOpen(v)),
                };
                self.opts.option_files.push(paths::normalize(&path));
                let inner = split_option_text(&text);
                let mut sub = Vec::new();
                self.parse_list(&inner, &mut sub, false)?;
                let shown = if a == "-f" { format!("-f {}", quote_for_display(&v)) } else { quote_for_display(&a) };
                if sub.is_empty() {
                    display.push(shown);
                } else {
                    display.push(format!("{} ({})", shown, sub.join(" ")));
                }
                continue;
            }
            if a == name || attached_is_part(&a, &name) {
                display.push(quote_for_display(&a));
                if a == name {
                    if let Some(v) = &value {
                        if takes_value(&name) && name != "-O" {
                            display.push(quote_for_display(v));
                        }
                    }
                }
            } else {
                display.push(quote_for_display(&a));
            }
            self.apply(&name, value, &a)?;
        }
        Ok(())
    }

    fn resolve(&self, p: &str) -> PathBuf {
        let pb = PathBuf::from(paths::native(p));
        if pb.is_absolute() || p.len() > 1 && p.as_bytes()[1] == b':' {
            pb
        } else {
            self.cwd.join(pb)
        }
    }

    fn apply(&mut self, name: &str, value: Option<String>, raw: &str) -> Result<(), CmdError> {
        let v = value.clone().unwrap_or_default();
        let o = &mut self.opts;
        match name {
            "-D" => {
                match v.find('=') {
                    Some(p) => o.defines.push((v[..p].to_string(), Some(v[p + 1..].to_string()))),
                    None => o.defines.push((v.clone(), None)),
                }
            }
            "-U" => o.undefs.push(v),
            "-I" => o.include_dirs.push(v),
            "-o" | "--output" => o.output = Some(v),
            "-lC" | "-lc" | "-lCN" | "-lcN" => {
                o.list_c = Some(v);
                o.list_c_opts = name[2..].to_string();
            }
            "-lA" | "-la" | "-lAN" | "-laN" => {
                o.list_a = Some(v);
                o.list_a_opts = name[2..].to_string();
            }
            "-lB" | "-lb" => {}
            "--diag_suppress" => o.diag_suppress.extend(v.split(',').map(|s| s.trim().to_string())),
            "--diag_remark" => o.diag_remark.extend(v.split(',').map(|s| s.trim().to_string())),
            "--diag_warning" => o.diag_warning.extend(v.split(',').map(|s| s.trim().to_string())),
            "--diag_error" => o.diag_error.extend(v.split(',').map(|s| s.trim().to_string())),
            "-e" => o.ext_keywords = true,
            "--debug" | "-r" => o.debug = true,
            "--debug-globals-only" => { o.debug = true; o.debug_globals_only = true; },
            "--core" => o.core = v,
            "--dptr" => o.dptr = v,
            "--data_model" => {
                if !["tiny", "small", "large", "generic", "far", "far_generic"].contains(&v.as_str()) {
                    return Err(CmdError::BadValue(raw.to_string(), "Not a valid model".into()));
                }
                o.data_model = v
            }
            "--code_model" => {
                if !["near", "banked", "far", "banked_ext2"].contains(&v.as_str()) {
                    return Err(CmdError::BadValue(raw.to_string(), "Not a valid model".into()));
                }
                o.code_model = v
            }
            "--calling_convention" => o.calling_convention = v,
            "--place_constants" => o.place_constants = v,
            "--nr_virtual_regs" => o.nr_virtual_regs = v.parse().unwrap_or(8),
            "-O" => o.optimize = v,
            "--require_prototypes" => o.require_prototypes = true,
            "--silent" => o.silent = true,
            "--predef_macros" => o.predef_macros = Some(v),
            "--preinclude" => o.preinclude.push(v),
            "--dlib" => o.dlib = true,
            "--clib" => o.dlib = false,
            "--warnings_are_errors" => o.warnings_are_errors = true,
            "--warnings_affect_exit_code" => o.warnings_affect_exit_code = true,
            "--only_stdout" => o.only_stdout = true,
            "--system_include_dir" => o.system_include_dir = Some(v),
            "--char_is_signed" => o.char_is_signed = true,
            "--no_inline" => o.no_inline = true,
            "--no_cross_call" => o.no_cross_call = true,
            "-s" | "-z" | "--no_cse" | "--no_unroll" | "--no_code_motion"
            | "--no_tbaa" | "--no_size_constraints" | "--no_path_in_file_macros"
            | "--no_warnings" | "--no_wrap_diagnostics" | "--remarks" | "--strict" | "--c89"
            | "--vla" | "--use_c++_inline" | "--error_limit" | "--dependencies"
            | "--extended_stack" | "--dlib_config" | "--header_context" | "--mfc"
            | "--diagnostics_tables" | "--has_cobank" | "--no_static_destruction"
            | "--rom_mon_bp_padding" | "--omit_types" | "--no_ubrof_messages" | "--enable_restrict"
            | "--relaxed_fp" | "--guard_calls" | "--macro_positions_in_diagnostics" | "--no_system_include"
            | "--discard_unused_publics" | "--mfc_enable" | "--source_encoding" | "--text_out"
            | "--utf8_text_in" | "--no_bom" | "--NCG" => {}
            _ => self.unexpected.push(raw.to_string()),
        }
        Ok(())
    }
}

fn attached_is_part(a: &str, name: &str) -> bool {
    a.len() > name.len() && a.starts_with(name)
}

/// Output path for a list/object option: a folder gets `<stem>.<ext>` appended.
pub fn output_path(opt: &str, source: &Path, ext: &str) -> PathBuf {
    let stem = source.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let p = PathBuf::from(paths::native(opt));
    let is_dir = p.is_dir() || opt.ends_with('\\') || opt.ends_with('/');
    if is_dir {
        p.join(format!("{}.{}", stem, ext))
    } else if p.extension().is_none() {
        p.with_extension(ext)
    } else {
        p
    }
}
