use std::{env, fs, path::PathBuf};
fn main() {
    // Slint's inline macro requires shared Label and History in one compilation unit.
    println!("cargo:rerun-if-changed=src/history.slint");
    println!("cargo:rerun-if-changed=src/slint_ui.rs");
    let template = include_str!("src/slint_ui.rs");
    let result = template
        .replacen("//!", "//", 1)
        .replace("// HISTORY_COMPONENT", include_str!("src/history.slint"));
    fs::write(
        PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("ui.rs"),
        result,
    )
    .unwrap();
}
