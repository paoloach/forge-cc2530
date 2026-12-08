//! Diagnostics collected during compilation.

use crate::lex::Loc;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Severity {
    Remark,
    Warning,
    Error,
    Fatal,
}

#[derive(Clone, Debug)]
pub struct Diag {
    pub loc: Loc,
    pub sev: Severity,
    pub tag: String,
    pub msg: String,
}

#[derive(Default)]
pub struct Diags {
    pub list: Vec<Diag>,
    pub suppressed: Vec<String>,
}

impl Diags {
    pub fn add(&mut self, loc: Loc, sev: Severity, tag: &str, msg: String) {
        if sev < Severity::Error && self.suppressed.iter().any(|s| s.eq_ignore_ascii_case(tag)) {
            return;
        }
        self.list.push(Diag { loc, sev, tag: tag.to_string(), msg });
    }
    pub fn error(&mut self, loc: Loc, tag: &str, msg: impl Into<String>) {
        self.add(loc, Severity::Error, tag, msg.into());
    }
    pub fn warning(&mut self, loc: Loc, tag: &str, msg: impl Into<String>) {
        self.add(loc, Severity::Warning, tag, msg.into());
    }
    pub fn errors(&self) -> usize {
        self.list.iter().filter(|d| d.sev >= Severity::Error).count()
    }
    pub fn warnings(&self) -> usize {
        self.list.iter().filter(|d| d.sev == Severity::Warning).count()
    }
}
