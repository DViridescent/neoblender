// Run as an example with neoblender-dsl and neoblender-kernel.
fn main() {
    let file = std::env::args().nth(1).expect("relay-motion.nb");
    let src = std::fs::read_to_string(file).unwrap();
    let mut session = neoblender_dsl::SceneSession::new();
    session.eval_script(&src, true).unwrap();
    let scene = &session.scene;
    for i in 0..=71 {
        let frame = neoblender_kernel::evaluate_frame(scene, i as f64);
        let mut cam = scene.active_camera();
        frame.camera_optics.apply(&mut cam);
        let record = serde_json::json!({
            "frame": i,
            "eye": frame.camera_pos,
            "target": frame.camera_target,
            "up": cam.up_at(i as f64),
            "lens": cam.lens_mm,
            "sensor": cam.sensor_width_mm,
        });
        println!("{record}");
    }
}
