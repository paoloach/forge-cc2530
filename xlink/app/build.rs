// The GNU toolchain on this computer ships no import library for shlwapi.dll, which the window
// library's link opener asks for; a tiny one made from winlibs/shlwapi.def is kept in winlibs/.
fn main() {
    let dir = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let env = std::env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();
    if os == "windows" && env == "gnu" {
        println!("cargo:rustc-link-search=native={}/winlibs", dir);
    }
    println!("cargo:rerun-if-changed=build.rs");
}
