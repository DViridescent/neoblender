//! Surface-dependent next-event selection for small rectangular studio rigs.
//! Change only which emitter we draw. The conditional sample on that
//! emitter and the BSDF are unchanged. Both MIS paths use the same mass.
use super::{
    dot, light_local_weight, light_sel_pdf, scale, select_light, sub, AnalyticLight, LightSet, LightShape, Surface,
    LIGHT_MIX_FLOOR, MAX_LOCAL_LIGHTS, WEIGHT_CUTOFF,
};

type Vec3 = [f32; 3];

pub(super) struct Panel {
    center: Vec3,
    normal: Vec3,
    area: f32,
    flux: f32,
}

pub(super) fn collect(lights: &[AnalyticLight], entries: usize, disabled: bool) -> Vec<Panel> {
    if disabled || lights.len() < 2 || entries > MAX_LOCAL_LIGHTS {
        return Vec::new();
    }
    let mut panels = Vec::with_capacity(lights.len());
    for light in lights {
        let LightShape::Rect { c, n, lu, lv, .. } = light.shape else {
            return Vec::new();
        };
        panels.push(Panel {
            center: c,
            normal: n,
            area: lu * lv,
            flux: light.selection_scale,
        });
    }
    panels
}

struct Receiver {
    n: Vec3,
    reflected: Vec3,
    specular: f32,
    width2: f32,
}

impl Receiver {
    #[inline]
    fn weight(&self, panel: &Panel, p: Vec3) -> f32 {
        let to = sub(panel.center, p);
        let front = -dot(to, panel.normal);
        if front <= 0. {
            return 0.;
        }
        let d2 = dot(to, to);
        let inv = d2.max(1e-20).sqrt().recip();
        let irradiance = panel.flux * (front * inv).max(0.05) / d2.max(0.25 * panel.area);
        // Broaden the cosine and reflection lobe by the apparent size of
        // the panel. A panel can straddle the horizon even if its centre
        // is behind the receiver. Neither term is a visibility test.
        let spread = (0.1 * panel.area * inv * inv).min(1.);
        let mu = dot(self.n, to) * inv;
        let cosine = 0.5 * (mu + (mu * mu + spread).sqrt());
        let width2 = self.width2 + spread;
        let distance2 = 2. * (1. - dot(self.reflected, to) * inv);
        let glossy = 0.5 * width2.max(0.03) / (width2 + distance2).max(0.03).powi(2);
        // Conservative residual plus the uniform component below keep
        // off-axis sources sampleable even on polished surfaces.
        irradiance * (0.05 + cosine * (1. - self.specular) + self.specular * glossy)
    }
}

#[derive(Default)]
pub(super) struct Proposal {
    weights: [f32; MAX_LOCAL_LIGHTS],
    scale: f32,
    floor: f32,
}

impl Proposal {
    #[inline]
    fn mass(&self, w: f32) -> f32 {
        if w > 0. {
            w * self.scale + self.floor
        } else {
            0.
        }
    }

    #[inline]
    pub(super) fn pdf(&self, ls: &LightSet, origin: Vec3, slot: usize) -> f32 {
        if self.floor > 0. {
            self.mass(self.weights[slot])
        } else {
            light_sel_pdf(ls, origin, slot)
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub(super) fn draw(
        &mut self,
        ls: &LightSet,
        p: Vec3,
        u: f32,
        n: Vec3,
        wi: Vec3,
        surface: &Surface,
        transmission: f32,
    ) -> Option<(usize, f32)> {
        self.floor = 0.;
        if ls.panels.is_empty() || transmission > WEIGHT_CUTOFF {
            return select_light(ls, p, u);
        }
        let receiver = Receiver {
            n,
            reflected: sub(scale(n, 2. * dot(n, wi)), wi),
            specular: surface.metallic.clamp(0., 1.) * 0.9,
            // Reflection doubles an angular perturbation of the microfacet.
            width2: (2. * surface.rough * surface.rough).powi(2),
        };
        let mut sum = 0.;
        let mut positive = 0;
        let weights = &mut self.weights[..ls.sel_pdf.len()];
        for (i, w) in weights.iter_mut().enumerate() {
            // World and mesh entries have no single incident direction.
            *w = match ls.panels.get(i) {
                Some(panel) => receiver.weight(panel, p),
                None => 0.4 * light_local_weight(ls, p, i),
            };
            sum += *w;
            positive += u32::from(*w > 0.);
        }
        if !sum.is_normal() || positive == 0 {
            return select_light(ls, p, u);
        }
        self.scale = (1. - LIGHT_MIX_FLOOR) / sum;
        self.floor = LIGHT_MIX_FLOOR / positive as f32;
        let mut acc = 0.;
        let mut last = None;
        for (i, &weight) in self.weights[..ls.sel_pdf.len()].iter().enumerate() {
            if weight > 0. {
                let mass = self.mass(weight);
                acc += mass;
                last = Some((i, mass));
                if u < acc {
                    break;
                }
            }
        }
        last
    }
}
#[cfg(test)]
mod tests {
    use super::super::{build_lights, cached_env_map};
    use super::*;
    use neoblender_ir::{EnvPreset, Light, LightKind, Scene};

    fn rig(xs: &[f64]) -> LightSet {
        let mut scene = Scene::new();
        scene.environment.preset = EnvPreset::Solid;
        for (i, &x) in xs.iter().enumerate() {
            scene.lights.push(Light {
                id: i.to_string(),
                energy: 10.,
                color: [1.; 3],
                kind: LightKind::Area {
                    position: [x, 0., 2.],
                    target: [0.; 3],
                    size: [1.; 2],
                },
            });
        }
        let env = cached_env_map(&scene.environment);
        build_lights(&scene, &[], 3., &[], &env)
    }

    fn surface(rough: f32, metallic: f32) -> Surface {
        Surface {
            base: [0.5; 3],
            rough,
            metallic,
            emission: [0.; 3],
            normal: [0., 0., 1.],
        }
    }

    #[test]
    fn sampled_and_returned_mass_match_for_every_slot() {
        let mut ls = rig(&[-2., 2., 0.]);
        // Include both grouped emitters and place the receiver on the back
        // side of the third panel. A camera offset must not move the CDF.
        ls.panels = collect(&ls.analytic, 5, false);
        ls.panels[2].normal = [0., 0., 1.];
        ls.sel_pdf.resize(5, 0.);
        ls.env_entry = Some(3);
        ls.env_irrad = 0.3;
        ls.mesh_entry = Some(4);
        ls.mesh_center = [1., 1., 1.];
        ls.mesh_radius = 0.5;
        ls.mesh_power = 3.;
        let mut proposal = Proposal::default();
        let p = [0.; 3];
        let n = [0., 0., 1.];
        let wi = super::super::normalize([1., 0., 1.]);
        for material in [surface(1., 0.), surface(0.12, 1.), surface(0., 1.)] {
            let mut counts = [0; 5];
            let samples = 8192;
            for i in 0..samples {
                let (slot, q) = proposal
                    .draw(&ls, p, (i as f32 + 0.5) / samples as f32, n, wi, &material, 0.)
                    .unwrap();
                assert_eq!(q, proposal.pdf(&ls, [0.001, 0., 0.], slot));
                counts[slot] += 1;
            }
            let mass: Vec<_> = (0..5).map(|slot| proposal.pdf(&ls, p, slot)).collect();
            assert!((mass.iter().sum::<f32>() - 1.).abs() < 2e-6);
            for (count, &q) in counts.iter().zip(&mass) {
                assert!((*count as f32 - q * samples as f32).abs() < 1.1);
            }
            assert_eq!(mass[2], 0.);
            assert!(mass[0] > 0. && mass[1] > 0. && mass[3] > 0. && mass[4] > 0.);
            if material.metallic > 0. {
                assert!(mass[0] > mass[1] * 4.);
            } else {
                assert_eq!(mass[0], mass[1]);
            }
        }
    }

    #[test]
    fn transmission_falls_back_without_reusing_an_opaque_bounce() {
        let mut ls = rig(&[-1., 1.]);
        ls.panels = collect(&ls.analytic, 2, false);
        let p = [0.; 3];
        let n = [0., 0., 1.];
        let wi = super::super::normalize([0.5, 0., 1.]);
        let mut proposal = Proposal::default();
        let metal = surface(0.1, 1.);
        let _ = proposal.draw(&ls, p, 0.6, n, wi, &metal, 0.);
        assert!(proposal.pdf(&ls, p, 0) > 0.5);
        assert_eq!(proposal.draw(&ls, p, 0.6, n, wi, &metal, 1.), select_light(&ls, p, 0.6));
        assert_eq!(proposal.pdf(&ls, p, 0), light_sel_pdf(&ls, p, 0));
        assert!(collect(&ls.analytic, 2, true).is_empty());
        assert!(collect(&ls.analytic[..1], 2, false).is_empty());
        assert!(collect(&ls.analytic, MAX_LOCAL_LIGHTS + 1, false).is_empty());
        assert_eq!(collect(&ls.analytic, MAX_LOCAL_LIGHTS, false).len(), 2);
        ls.analytic[1].shape = LightShape::Point {
            p: [0.; 3],
            r: 1.,
            spot: None,
        };
        assert!(collect(&ls.analytic, 2, false).is_empty());
    }
}
