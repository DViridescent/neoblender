//! A pack must give the very same GLBs as isolated native exports. There
//! must be no partial outputs, silent Blender fallback or shared bpy state.
use serde_json::Value;
use std::{fs, path::PathBuf, process::Command};

const CUBE: &str = "import bpy\nbpy.ops.wm.read_factory_settings(use_empty=True)\nbpy.ops.mesh.primitive_cube_add()\n";
const EXPORT: &str = "bpy.ops.export_scene.gltf(filepath='output.glb',export_format='GLB')\n";

struct Work(PathBuf);
impl Work {
    fn new(name: &str) -> Self {
        let path = std::env::temp_dir().join(format!("nb-batch-{}-{name}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn run(&self, args: &[&str], ok: bool) -> Value {
        let out = Command::new(env!("CARGO_BIN_EXE_neoblender"))
            .current_dir(&self.0)
            .env("NEOBLENDER_DAEMON", "0")
            .env("NB_DISABLE_METAL", "1")
            .arg("bpy")
            .args(args)
            .arg("--json")
            .output()
            .unwrap();
        let stdout = String::from_utf8_lossy(&out.stdout);
        let stderr = String::from_utf8_lossy(&out.stderr);
        assert_eq!(out.status.success(), ok, "{args:?} {stdout} {stderr}");
        let report: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(report["ok"], ok);
        assert!(!stderr.contains("resident Blender"));
        if !ok {
            assert!(report["artifacts"].as_array().unwrap().is_empty());
        }
        assert!(!fs::read_dir(&self.0).unwrap().any(|p| p
            .unwrap()
            .file_name()
            .to_string_lossy()
            .starts_with(".nb-bpy-")));
        report
    }
    fn script(&self, name: &str, body: &str) {
        fs::write(self.0.join(name), body).unwrap();
    }
    fn read(&self, name: &str) -> Vec<u8> {
        fs::read(self.0.join(name)).unwrap()
    }
}
impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn pack_matches_separate_exports_and_isolates_python_state() {
    let w = Work::new("isolate");
    w.script(
        "first.py",
        &format!("{CUBE}import math\nmath.pi=900\nprint('script diagnostics')\n{EXPORT}"),
    );
    w.script("相机.py",&format!("import math\nassert math.pi < 4\n{CUBE}bpy.ops.object.camera_add(location=(1,2,3))\nbpy.context.object.data.lens=63\nbpy.ops.export_scene.gltf(filepath='output.glb',export_cameras=True)\n"));
    w.script("default.py", CUBE);
    let r = w.run(
        &["--batch", "out", "first.py", "相机.py", "default.py", "--native-only"],
        true,
    );
    assert_eq!(r["batch_count"], 3);
    assert_eq!(r["bpy_engine"], "native");
    assert_eq!(r["artifacts"].as_array().unwrap().len(), 3);
    assert!(!w.0.join("output.glb").exists());
    for (i, stem) in ["first", "相机", "default"].iter().enumerate() {
        let name = format!("{stem}.py");
        let art = &r["artifacts"][i];
        assert_eq!(art["kind"], "glb");
        assert_eq!(art["details"]["source"], name);
        assert!(art["readback"].is_object(), "{art}");
        let mut args = vec![name.as_str(), "--native-only"];
        if *stem == "default" {
            args.extend(["--out", "output.glb"]);
        }
        w.run(&args, true);
        let bytes = w.read(&format!("out/{stem}.glb"));
        assert!(bytes.starts_with(b"glTF"));
        assert!(bytes == w.read("output.glb"), "GLB mismatch for {stem}");
        fs::remove_file(w.0.join("output.glb")).unwrap();
    }
    assert!(w.read("out/相机.glb").windows(9).any(|s| s == br#""cameras""#));
}

#[test]
fn invalid_pack_rolls_back_without_opening_blender() {
    let w = Work::new("reject");
    w.script("cube.py", &format!("{CUBE}{EXPORT}"));
    w.script("fail.py", "import bpy\nimport unsupported_module\n");
    w.script(
        "blend.py",
        &format!("{CUBE}bpy.ops.wm.save_as_mainfile(filepath='test.blend')\n"),
    );
    for script in [
        "missing.py",
        "cube.py",
        "./cube.py",
        "fail.py",
        "blend.py",
        "--blender-only",
        "--out",
    ] {
        let r = w.run(&["--batch", "out", "cube.py", script], false);
        if script == "fail.py" {
            let msg = r["error"]["message"].as_str().unwrap();
            assert!(msg.contains("fail.py") && msg.contains("external import"), "{msg}");
        }
        assert!(!w.0.join("out").exists());
        assert!(!w.0.join("test.blend").exists());
        assert!(!w.0.join("output.glb").exists());
    }
    w.run(&["--batch", "out", "--native-only"], false);
    assert!(!w.0.join("out").exists());
    fs::create_dir(w.0.join("out")).unwrap();
    w.script("out/cube.glb", "keep");
    w.run(&["--batch", "out", "cube.py"], false);
    assert_eq!(w.read("out/cube.glb"), b"keep");
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink("missing", w.0.join("link")).unwrap();
        w.run(&["--batch", "link", "cube.py"], false);
        assert!(w.0.join("link").is_symlink());
    }
}

#[test]
fn large_requests_and_responses_cross_pipe_boundaries() {
    let w = Work::new("big");
    let pad = "# padding\n".repeat(18000);
    let body = "for i in range(320):\n    bpy.ops.mesh.primitive_cube_add(location=(3*i,0,0))\n";
    w.script("many.py", &format!("{pad}{CUBE}{body}{EXPORT}"));
    w.script("last.py", CUBE);
    let r = w.run(&["--batch", "out", "many.py", "last.py"], true);
    assert_eq!(r["batch_count"], 2);
    assert!(w.read("out/many.glb").len() > w.read("out/last.glb").len());
}
