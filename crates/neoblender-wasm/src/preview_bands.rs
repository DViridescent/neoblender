//! Owned row packets for the worker preview. Nothing is shared between
//! WebAssembly memories. Only the collector can finish the film.
use super::{Preview, Session};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct PreviewBands {
    inner: neoblender_render::pathtracer::PreviewBands,
    pixel_limit: u64,
}

#[wasm_bindgen]
impl Session {
    /// Allocate only a row of scratch to start. The worker can grow to
    /// the size of a packet but never resolves or holds a display film.
    #[wasm_bindgen(js_name = createPreviewWorker)]
    #[allow(clippy::too_many_arguments)]
    pub fn create_preview_worker(
        &self,
        width: u32,
        height: u32,
        frame: Option<f64>,
        max_bounces: u32,
        seed: u32,
        denoise: bool,
        samples: u32,
    ) -> Result<PreviewBands, JsError> {
        let scene = &self.core.session.scene;
        let frame = self.core.frame_or_start(frame);
        if !frame.is_finite() {
            return Err(JsError::new("frame must be finite"));
        }
        let pixel_limit = Preview::pixel_limit(denoise && width >= 4 && height >= 4);
        Preview::check_size(width, height, pixel_limit)?;
        let ev = neoblender_kernel::evaluate_frame(scene, frame);
        let inner = neoblender_render::pathtracer::PreviewBands::worker(
            scene,
            &ev,
            [width, height],
            max_bounces,
            seed,
            denoise,
            samples,
        )
        .map_err(|e| JsError::new(&e))?;
        Ok(PreviewBands { inner, pixel_limit })
    }
}

#[wasm_bindgen]
impl Preview {
    #[wasm_bindgen(js_name = intoBands)]
    pub fn into_bands(self, samples: u32) -> Result<PreviewBands, JsError> {
        let inner =
            neoblender_render::pathtracer::PreviewBands::new(self.inner, samples).map_err(|e| JsError::new(&e))?;
        Ok(PreviewBands {
            inner,
            pixel_limit: self.pixel_limit,
        })
    }
}

#[wasm_bindgen]
impl PreviewBands {
    pub fn trace(&mut self, start: u32, end: u32, export: bool) -> Result<Vec<f32>, JsError> {
        self.inner.trace(start, end, export).map_err(|e| JsError::new(&e))
    }

    pub fn accept(&mut self, start: u32, end: u32, packet: &[f32]) -> Result<(), JsError> {
        self.inner.accept(start, end, packet).map_err(|e| JsError::new(&e))
    }

    pub fn finish(self) -> Result<Preview, JsError> {
        let inner = self.inner.finish().map_err(|e| JsError::new(&e))?;
        Ok(Preview {
            inner,
            pixel_limit: self.pixel_limit,
        })
    }
}
