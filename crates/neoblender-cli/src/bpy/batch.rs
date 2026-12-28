//! Native script packs. Only a single description and its geometry are
//! live at a time. Publish one directory after all GLBs have succeeded.
use super::{decode_compat, glb_scene, native, Description, COMPAT_BYTECODE};
use std::fs;
use std::path::{Path, PathBuf};

type Capture<'a> = dyn FnMut(&str) -> Result<Description, String> + 'a;

#[cfg(unix)]
fn with_adapter(task: impl FnOnce(&mut Capture<'_>) -> Result<(), String>) -> Result<(), String> {
    use std::io::{BufRead, BufReader, Write};
    let mut child = super::start_compat(COMPAT_BYTECODE, true)?;
    let mut input = child.stdin.take().expect("piped stdin");
    let mut output = BufReader::new(child.stdout.take().expect("piped stdout"));
    let result = task(&mut |src| {
        input
            .write_all(&(src.len() as u64).to_le_bytes())
            .and_then(|_| input.write_all(src.as_bytes()))
            .map_err(|e| format!("writing batch request: {e}"))?;
        let mut bytes = Vec::new();
        output.read_until(b'\n', &mut bytes).map_err(|e| e.to_string())?;
        if bytes.last() != Some(&b'\n') {
            return Err("bpy batch worker exited before completing the request".into());
        }
        decode_compat(&bytes)
    });
    // Every return path, including rejection of a script or a full disk,
    // closes the stream and reaps the interpreter before publishing.
    drop(input);
    drop(output);
    let status = child.wait().map_err(|e| e.to_string())?;
    result?;
    if !status.success() {
        return Err(format!("bpy batch process: {status}"));
    }
    Ok(())
}

#[cfg(not(unix))]
fn with_adapter(task: impl FnOnce(&mut Capture<'_>) -> Result<(), String>) -> Result<(), String> {
    // Without fork, preserve job isolation with the usual fresh interpreter.
    task(&mut |src| decode_compat(&super::run_compat(src, COMPAT_BYTECODE)?))
}

struct Stage {
    dir: PathBuf,
    reserved: Vec<PathBuf>,
    published: bool,
}

impl Drop for Stage {
    fn drop(&mut self) {
        if !self.published {
            for path in &self.reserved {
                let _ = fs::remove_file(path);
            }
            let _ = fs::remove_dir(&self.dir);
        }
    }
}

fn require_new(path: &Path) -> Result<(), String> {
    match fs::symlink_metadata(path) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e.to_string()),
        Ok(_) => Err(format!(
            "bpy batch needs a new directory, {} already exists",
            path.display()
        )),
    }
}

fn export(desc: Description, path: &Path) -> Result<Option<crate::readback::Readback>, String> {
    // The batch controls the destination. Respect explicit export options
    // such as export_apply, including the stricter default without a call.
    let bake_ik = match desc.exports.as_slice() {
        [] => {
            if let Some(reason) = &desc.default_glb_unsupported {
                return Err(reason.clone());
            }
            false
        }
        [job] if job.len() >= 2 && job[0] == "--out" => job[2..].iter().any(|s| s == "--glb-bake-ik"),
        _ => return Err("batch mode only supports GLB output".into()),
    };
    let item = native(desc)?;
    let mesh = glb_scene(&item.scene, item.camera_specs.is_some(), bake_ik)?;
    let specs = item.camera_specs.unwrap_or_default();
    neoblender_export::glb::export_glb_with_camera_specs(&mesh, path, &specs)?;
    Ok(crate::readback::read_back_from(&mesh, &item.scene, path, None))
}

pub(super) fn run(args: &[String]) -> Result<(), String> {
    const USAGE: &str = "usage: neoblender bpy --batch <new-directory> <script.py>... [--json]";
    let (dir, scripts) = args.split_first().ok_or(USAGE)?;
    let dest = Path::new(dir);
    if dir.starts_with('-') || dest.file_name().is_none() || scripts.is_empty() {
        return Err(USAGE.into());
    }
    require_new(dest)?;
    let parent = dest.parent().ok_or(USAGE)?;
    fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    let tmp = parent.join(format!(".nb-bpy-{}", std::process::id()));
    fs::create_dir(&tmp).map_err(|e| format!("create {}: {e}", tmp.display()))?;
    let mut stage = Stage {
        dir: tmp,
        reserved: Vec::new(),
        published: false,
    };
    let mut jobs = Vec::new();
    for script in scripts {
        if script == "--native-only" {
            continue;
        }
        let p = Path::new(script);
        if script.starts_with('-') || !p.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("py")) {
            return Err(USAGE.into());
        }
        if !p.is_file() {
            return Err(format!("missing bpy script {script}"));
        }
        let name = Path::new(p.file_name().ok_or(USAGE)?).with_extension("glb");
        // Reserve the actual names before executing any script. This also
        // catches case and Unicode aliases on the destination filesystem.
        let path = stage.dir.join(&name);
        fs::File::create_new(&path).map_err(|e| format!("cannot reserve {}: {e}", name.display()))?;
        stage.reserved.push(path);
        jobs.push((script, dest.join(name)));
    }
    if jobs.is_empty() {
        return Err(USAGE.into());
    }
    let mut reports = Vec::with_capacity(jobs.len());
    with_adapter(|capture| {
        for ((script, _), path) in jobs.iter().zip(&stage.reserved) {
            let src = fs::read_to_string(script).map_err(|e| format!("{script}: {e}"))?;
            let report = capture(&src)
                .and_then(|desc| export(desc, path))
                .map_err(|e| format!("native bpy batch {script}: {e}"))?;
            reports.push(report);
        }
        Ok(())
    })?;
    require_new(dest)?;
    fs::rename(&stage.dir, dest).map_err(|e| format!("publish {}: {e}", dest.display()))?;
    stage.published = true;
    crate::report_field("bpy_engine", serde_json::json!("native"));
    crate::report_field("batch_count", serde_json::json!(jobs.len()));
    for ((script, path), report) in jobs.into_iter().zip(reports) {
        let label = path.to_string_lossy();
        crate::artifact(&path, "glb", serde_json::json!({"source":script}));
        if !crate::json_mode() {
            println!("EXPORT {script} -> {label}");
        }
        if let Some(check) = report {
            crate::artifact_field(&path, "readback", check.to_json(&label));
            if !crate::json_mode() {
                for line in check.lines(&label) {
                    println!("{line}");
                }
            }
        }
    }
    Ok(())
}
