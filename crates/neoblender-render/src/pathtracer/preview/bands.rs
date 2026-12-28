//! Assemble disjoint preview rows before any full-image operations. Each worker
//! uses exactly the serial film's pixel coordinates, sample order and camera.
use super::CpuPreview;
use std::ops::Range;

/// A single checkpoint distributed across identical, independent previews.
/// The coordinator may trace some rows itself. Every row is written once.
/// The caller supplies the same scene, camera, seed and sample count to all
/// workers. The packets are transient and private to that version of the film.
pub struct PreviewBands {
    film: CpuPreview,
    rows: Vec<bool>,
    samples: u32,
    export_only: bool,
}

impl PreviewBands {
    pub fn new(mut film: CpuPreview, samples: u32) -> Result<Self, String> {
        if samples == 0 || film.samples() != 0 || film.partial != 0 {
            return Err("bands require a fresh preview and a positive sample count".into());
        }
        // The first row we trace need not be row zero. Do this exactly once
        // even when the coordinator receives the entire film from its peers.
        if let Some(world) = &mut film.world {
            world.advance::<false>(0..samples);
        }
        let rows = vec![false; film.cam.h as usize];
        Ok(Self {
            film,
            rows,
            samples,
            export_only: false,
        })
    }

    /// A peer holds only its largest requested band of color, guide and
    /// focus data. It cannot collect rows, display an image or resume.
    pub fn worker(
        scene: &neoblender_ir::Scene,
        frame: &neoblender_ir::EvaluatedFrame,
        [width, height]: [u32; 2],
        max_bounces: u32,
        seed: u32,
        denoise: bool,
        samples: u32,
    ) -> Result<Self, String> {
        let film = CpuPreview::prepare::<false>(scene, frame, width, height, max_bounces, seed, denoise)?;
        let mut worker = Self::new(film, samples)?;
        worker.export_only = true;
        Ok(worker)
    }

    fn check(&self, rows: &Range<usize>) -> Result<(Range<usize>, usize), String> {
        if rows.is_empty() || rows.end > self.rows.len() || self.rows[rows.clone()].contains(&true) {
            return Err("invalid or overlapping preview rows".into());
        }
        let w = self.film.cam.w as usize;
        let pixels = rows.start * w..rows.end * w;
        let stride =
            if self.film.guides.albedo.is_empty() { 3 } else { 9 } + usize::from(!self.film.lens.radius.is_empty());
        let len = pixels
            .len()
            .checked_mul(stride)
            .filter(|&n| n <= isize::MAX as usize / size_of::<f32>())
            .ok_or("preview band exceeds address space")?;
        Ok((pixels, len))
    }

    /// Trace complete rows in [start, end). With export disabled they remain
    /// on this worker and no packet is allocated.
    pub fn trace(&mut self, start: u32, end: u32, export: bool) -> Result<Vec<f32>, String> {
        let rows = start as usize..end as usize;
        let (range, len) = self.check(&rows)?;
        let first = range.start;
        let range = if self.export_only {
            if !export {
                return Err("preview worker must export its rows".into());
            }
            let film = &mut self.film;
            for plane in [&mut film.color, &mut film.guides.albedo, &mut film.guides.normal] {
                if !plane.is_empty() {
                    plane.clear();
                    plane.resize(range.len(), [0.; 3]);
                }
            }
            if !film.lens.radius.is_empty() {
                film.lens.radius.clear();
                film.lens.radius.resize(range.len(), u8::MAX);
            }
            0..range.len()
        } else {
            range
        };
        self.film.trace_pixels(first, range.clone(), 0, self.samples);
        self.rows[rows].fill(true);
        let mut out = Vec::new();
        if export {
            out.reserve_exact(len);
            for plane in [&self.film.color, &self.film.guides.albedo, &self.film.guides.normal] {
                if !plane.is_empty() {
                    out.extend_from_slice(plane[range.clone()].as_flattened());
                }
            }
            if !self.film.lens.radius.is_empty() {
                out.extend(self.film.lens.radius[range].iter().map(|&r| f32::from(r)));
            }
        }
        Ok(out)
    }

    /// Validate the whole packet before changing the destination. Keep the
    /// lens footprint for defocus-aware filtering across worker boundaries.
    pub fn accept(&mut self, start: u32, end: u32, packet: &[f32]) -> Result<(), String> {
        let rows = start as usize..end as usize;
        let (range, len) = self.check(&rows)?;
        if self.export_only || packet.len() != len || !packet.iter().all(|v| v.is_finite()) {
            return Err("invalid preview row data".into());
        }
        let radii = &mut self.film.lens.radius;
        if !radii.is_empty() && packet[len - range.len()..].iter().any(|&v| f32::from(v as u8) != v) {
            return Err("invalid preview lens footprint".into());
        }
        let mut data = packet;
        for plane in [
            &mut self.film.color,
            &mut self.film.guides.albedo,
            &mut self.film.guides.normal,
        ] {
            if !plane.is_empty() {
                let dst = plane[range.clone()].as_flattened_mut();
                dst.copy_from_slice(&data[..dst.len()]);
                data = &data[dst.len()..];
            }
        }
        if !radii.is_empty() {
            for (r, &value) in radii[range].iter_mut().zip(data) {
                *r = value as u8;
            }
        }
        self.rows[rows].fill(true);
        Ok(())
    }

    /// Return an ordinary preview. Ideal guides, denoising, bloom, atmosphere
    /// and display transforms run only after the last packet arrives.
    pub fn finish(mut self) -> Result<CpuPreview, String> {
        if self.export_only || self.rows.contains(&false) {
            return Err("incomplete preview rows".into());
        }
        self.film.opts.samples = self.samples;
        Ok(self.film)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{PreviewFilter, ViewTransform};
    use neoblender_dsl::SceneSession;

    fn source(lens: bool) -> SceneSession {
        let mut session = SceneSession::new();
        let focus = if lens { ",dof_fstop=.8,dof_focus=3.5" } else { "" };
        session
            .eval_script(
                &format!(
                    r#"env("solid",color=#dfd5f4,strength=.8)
body = box(1.4,1,.8) | bevel(.05) | mat("gold")
cam("hero",pos=(2,-3,1),target=(0,0,0),lens=43{focus})"#
                ),
                true,
            )
            .unwrap();
        session
    }

    fn preview(guides: bool, lens: bool) -> CpuPreview {
        let session = source(lens);
        let ev = neoblender_kernel::evaluate_frame(&session.scene, 0.);
        CpuPreview::new(&session.scene, &ev, 69, 37, 4, 91, guides).unwrap()
    }

    #[test]
    fn workers_can_trace_out_of_order_and_resume_the_joined_preview() {
        for (guides, lens) in [(false, false), (true, false), (true, true)] {
            let mut reference = preview(guides, lens);
            let mut collector = PreviewBands::new(preview(guides, lens), 3).unwrap();
            let session = source(lens);
            let ev = neoblender_kernel::evaluate_frame(&session.scene, 0.);
            let mut worker = PreviewBands::worker(&session.scene, &ev, [69, 37], 4, 91, guides, 3).unwrap();
            assert_eq!(worker.film.color.len(), 69);
            assert!(worker.trace(1, 2, false).is_err());
            let bottom = worker.trace(23, 37, true).unwrap();
            assert!(collector.trace(7, 23, false).unwrap().is_empty());
            let top = worker.trace(0, 7, true).unwrap();
            assert_eq!(worker.film.color.len(), 69 * 7);
            assert!(worker.accept(7, 23, &vec![0.; bottom.len() / 14 * 16]).is_err());
            worker.trace(7, 23, true).unwrap();
            assert!(worker.finish().is_err());
            collector.accept(23, 37, &bottom).unwrap();
            collector.accept(0, 7, &top).unwrap();
            let mut joined = collector.finish().unwrap();
            reference.advance(3).unwrap();
            assert_eq!(joined.samples(), 3);
            for next in [0, 2] {
                if next > 0 {
                    reference.advance(next).unwrap();
                    joined.advance(next).unwrap();
                }
                assert_eq!(joined.color, reference.color);
                assert_eq!(joined.lens.radius, reference.lens.radius);
                assert_eq!(joined.guides.albedo, reference.guides.albedo);
                assert_eq!(joined.guides.normal, reference.guides.normal);
                if guides {
                    reference.set_filter(PreviewFilter::Guided).unwrap();
                    joined.set_filter(PreviewFilter::Guided).unwrap();
                }
                let image = |p: &mut CpuPreview| p.image(ViewTransform::AgX, 0.3).unwrap().rgba;
                assert_eq!(image(&mut joined), image(&mut reference));
            }
        }
    }

    #[test]
    fn malformed_rows_do_not_partially_update_the_film() {
        let fresh = || preview(true, true);
        let mut started = fresh();
        started.step(7).unwrap();
        assert!(PreviewBands::new(started, 1).is_err());
        assert!(PreviewBands::new(fresh(), 0).is_err());
        let mut a = PreviewBands::new(fresh(), 2).unwrap();
        let mut b = PreviewBands::new(fresh(), 2).unwrap();
        assert!(a.trace(1, 1, true).is_err());
        assert!(a.trace(4, u32::MAX, true).is_err());
        let mut band = b.trace(2, 5, true).unwrap();
        assert_eq!(band.len(), 3 * 69 * 10);
        assert!(a.accept(2, 5, &band[..band.len() - 1]).is_err());
        for value in [f32::NAN, 256., -1., 0.5] {
            *band.last_mut().unwrap() = value;
            assert!(a.accept(2, 5, &band).is_err());
            assert!(a.film.color.iter().all(|&v| v == [0.; 3]));
        }
        *band.last_mut().unwrap() = 0.;
        a.accept(2, 5, &band).unwrap();
        assert!(a.accept(2, 5, &band).is_err());
        assert!(a.trace(4, 6, false).is_err());
        assert!(a.finish().is_err());
    }
}
