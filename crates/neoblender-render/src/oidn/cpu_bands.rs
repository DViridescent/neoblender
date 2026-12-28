//! Bounded CPU still-image denoising. OIDN's own memory cap can switch a
//! 1080p image from two large tiles directly to a 2 x 2 grid. Splitting
//! only the long axis leaves one direction with no redundant work.
//! The two guide networks finish their entire films before colour reads
//! them. Otherwise a second network could see a truncated guide at a seam.
use super::{Guides, Key};

type Pixel = [f32; 3];
const HALO: usize = crate::region::UNET_MARGIN as usize;
const ALIGN: usize = 16;

#[derive(Clone, Copy, Debug)]
pub(super) struct Bands {
    width: usize,
    height: usize,
    count: usize,
    step: usize,
}

impl Bands {
    pub(super) fn new(kind: &str, key: Key, can_meter: bool) -> Option<Self> {
        let (width, height, quality, guides, albedo, normal, _) = key;
        if kind != "cpu" || !can_meter || quality != 6 || guides != Guides::BalancedPrefilter || !albedo || !normal {
            return None;
        }
        let long = width.max(height);
        let count = match width.checked_mul(height)? {
            // Shorter films cost more in overlapping work than they save in scratch.
            786_432..=1_048_576 if long >= 1024 => 2,
            // Above a megapixel OIDN can already tile. Require enough
            // distance between seams to avoid a second dimension of work.
            1_048_577..=2_097_152 if long >= 1536 => 3,
            _ => return None,
        };
        // All origins are aligned, including the last. Each band has the
        // full frame's remainder modulo 16, even for odd image dimensions.
        let step = (long - 2 * HALO) / (count * ALIGN) * ALIGN;
        Some(Self {
            width,
            height,
            count,
            step,
        })
    }

    pub(super) fn shape(self) -> (usize, usize) {
        let omit = (self.count - 1) * self.step;
        if self.width >= self.height {
            (self.width - omit, self.height)
        } else {
            (self.width, self.height - omit)
        }
    }

    // Treat a horizontal strip as one long row. In landscape orientation
    // a strip instead consists of one short segment per scanline.
    fn rows(self) -> (usize, usize, usize, usize) {
        let (w, h) = self.shape();
        if self.width == w {
            (self.width * self.height, w * h, self.step * w, HALO * w)
        } else {
            (self.width, w, self.step, HALO)
        }
    }

    /// Buffers hold exactly one band. Stage a single channel triplet at a
    /// time. The output plane owns each pixel once, including any trailing
    /// unaligned pixels, and an error abandons the entire result.
    pub(super) fn execute<B: Copy, E>(
        self,
        color: (&[Pixel], B),
        albedo: (&[Pixel], B),
        normal: (&[Pixel], B),
        mut upload: impl FnMut(B, &[Pixel]) -> Result<(), E>,
        mut filter: impl FnMut(usize, &mut [Pixel]) -> Result<(), E>,
    ) -> Result<Vec<Pixel>, E> {
        let (pitch, len, step, halo) = self.rows();
        let (w, h) = self.shape();
        let mut block = vec![[0.; 3]; w * h];
        let mut pass = |index, inputs: &[(&[Pixel], B)]| {
            let mut film = vec![[0.; 3]; self.width * self.height];
            for i in 0..self.count {
                let start = i * step;
                for &(src, buf) in inputs {
                    for (dst, row) in block.chunks_exact_mut(len).zip(src.chunks_exact(pitch)) {
                        dst.copy_from_slice(&row[start..start + len]);
                    }
                    upload(buf, &block)?;
                }
                filter(index, &mut block)?;
                let lo = if i == 0 { 0 } else { halo };
                let hi = if i + 1 == self.count { len } else { step + halo };
                for (row, part) in film.chunks_exact_mut(pitch).zip(block.chunks_exact(len)) {
                    row[start + lo..start + hi].copy_from_slice(&part[lo..hi]);
                }
            }
            Ok(film)
        };
        let a = pass(0, &[albedo])?;
        let n = pass(1, &[normal])?;
        pass(2, &[color, (&a, albedo.1), (&n, normal.1)])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    fn key(w: usize, h: usize) -> Key {
        (w, h, 6, Guides::BalancedPrefilter, true, true, None)
    }

    #[test]
    fn only_large_metered_cpu_stills_use_bands() {
        let hd = key(1920, 1080);
        let layout = |k| Bands::new("cpu", k, true);
        assert_eq!(layout(hd).unwrap().shape(), (768, 1080));
        assert_eq!(layout(key(720, 1280)).unwrap().shape(), (720, 736));
        assert!(layout(key(800, 600)).is_none());
        assert!(layout(key(3840, 2160)).is_none());
        assert!(layout(key(usize::MAX, 2)).is_none());
        assert!(Bands::new("cpu", hd, false).is_none());
        assert!(Bands::new("metal", hd, true).is_none());
        for guides in [Guides::Prefilter, Guides::Noisy, Guides::Clean] {
            let mut k = hd;
            k.3 = guides;
            assert!(layout(k).is_none());
        }
        let mut k = hd;
        k.5 = false;
        assert!(layout(k).is_none());
        k = hd;
        k.2 = 5;
        assert!(layout(k).is_none());
        k = hd;
        k.6 = Some(0.4f32.to_bits());
        assert_eq!(layout(k).unwrap().shape(), layout(hd).unwrap().shape());
    }

    #[test]
    fn odd_sizes_keep_pooling_phase_and_full_context() {
        for (w, h) in [(1365, 757), (1024, 768), (1919, 1079), (1537, 943), (1024, 1024)] {
            for (width, height) in [(w, h), (h, w)] {
                let bands = Bands::new("cpu", key(width, height), true).unwrap();
                let (tw, th) = bands.shape();
                assert_eq!((tw % ALIGN, th % ALIGN), (width % ALIGN, height % ALIGN));
                assert_eq!(bands.step % ALIGN, 0);
                let (pitch, len, step, halo) = bands.rows();
                assert!(len >= step + 2 * halo);
                assert_eq!(len + (bands.count - 1) * step, pitch);
            }
        }
    }

    #[test]
    fn colour_sees_complete_prefiltered_guides_across_every_seam() {
        // A pair of radius-HALO kernels can read a raw texel two halos
        // away. This would fail if we ran all three networks per band.
        for (width, height) in [(541, 3), (3, 541)] {
            let bands = Bands {
                width,
                height,
                count: 3,
                step: 112,
            };
            let (w, h) = bands.shape();
            let coord = |i: usize| if width > height { i % width } else { i / width };
            let source = |bias: f32| {
                (0..width * height)
                    .map(|i| [coord(i) as f32 + bias; 3])
                    .collect::<Vec<_>>()
            };
            let (a, n, c) = (source(1.), source(2.), source(3.));
            let buffers = RefCell::new([Vec::new(), Vec::new(), Vec::new()]);
            let result = bands
                .execute(
                    (&c, 2usize),
                    (&a, 0),
                    (&n, 1),
                    |index, block| {
                        buffers.borrow_mut()[index] = block.to_vec();
                        Ok::<_, ()>(())
                    },
                    |index, block| {
                        let input = buffers.borrow();
                        assert_eq!(block.len(), w * h);
                        for (i, px) in block.iter_mut().enumerate() {
                            let j = if width > height {
                                i / w * w + (i % w + HALO).min(w - 1)
                            } else {
                                (i / w + HALO).min(h - 1) * w + i % w
                            };
                            *px = if index < 2 {
                                input[index][j]
                            } else {
                                [input[0][j][0], input[1][j][0], input[2][i][0]]
                            };
                        }
                        Ok(())
                    },
                )
                .unwrap();
            for (i, p) in result.iter().enumerate() {
                let q = (coord(i) + 2 * HALO).min(540) as f32;
                assert_eq!(*p, [q + 1., q + 2., coord(i) as f32 + 3.]);
            }
        }
    }

    #[test]
    fn a_failed_band_stops_before_colour() {
        let bands = Bands {
            width: 529,
            height: 1,
            count: 2,
            step: 160,
        };
        let data = [[0.; 3]; 529];
        let mut calls = 0;
        let r = bands.execute(
            (&data, 2),
            (&data, 0),
            (&data, 1),
            |_, _| Ok(()),
            |index, _| {
                calls += 1;
                if index == 1 {
                    Err("normal")
                } else {
                    Ok(())
                }
            },
        );
        assert_eq!(r, Err("normal"));
        assert_eq!(calls, 3);
    }
}
