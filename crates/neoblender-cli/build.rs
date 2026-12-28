use std::path::PathBuf;
use std::process::Command;

// The CLI always embeds the portable source. A matching CPython can also
// use this build artifact, avoiding a fresh parse of the whole bpy adapter
// for every one-shot job. No runtime cache directory or Python build
// dependency is required. Never compile a user's scene here.
fn compat_bytecode() {
    const SOURCE: &str = "../../neoblender_bridge/compat.py";
    println!("cargo:rerun-if-changed={SOURCE}");
    let code = r#"
import importlib.util, marshal, sys
if sys.implementation.name == 'cpython':
    with open(sys.argv[1], 'rb') as source:
        code = compile(source.read().decode('utf-8'), 'compat.py', 'exec')
    sys.stdout.buffer.write(bytes(sys.version_info[:2]) + importlib.util.MAGIC_NUMBER + marshal.dumps(code))
"#;
    let bytes = Command::new("python3")
        .args(["-I", "-S", "-c", code, SOURCE])
        .output()
        .ok()
        .filter(|result| result.status.success())
        .map(|result| result.stdout)
        .unwrap_or_default();
    let out = PathBuf::from(std::env::var_os("OUT_DIR").unwrap());
    std::fs::write(out.join("compat.bin"), bytes).expect("write optional embedded bpy adapter");
}

fn main() {
    compat_bytecode();
    // Drop dylibs nothing references at link time. The Metal backend loads Metal / Foundation itself on first GPU
    // use (neoblender-render metal_pt::system_default_device), so CLI calls that never touch the GPU skip loading them.
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        println!("cargo:rustc-link-arg=-Wl,-dead_strip_dylibs");
    }
}
