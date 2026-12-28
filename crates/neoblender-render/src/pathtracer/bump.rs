//! Object-space heights at a path hit. Keep three distinct directions:
//! the triangle defines the footprint, the smooth surface carries the coat,
//! and only the substrate gets the height perturbation.
use super::{
    add, cross, dot, graph_from_fac, neg, noise_graph_fac, noise_graph_roughness, normalize, scale, sub, xform_dir,
    xform_point, Ctx, MatInfo, PackedTri, Surface,
};

type V = [f32; 3];

#[derive(Clone, Copy)]
pub(super) struct Layer {
    pub smooth: V,
    // Smith G1 width squared, from the slope between the two normals.
    alpha2: f32,
    smooth_weight: f32,
}

impl Layer {
    fn new(smooth: V, mapped: V, strength: f32) -> Option<Self> {
        if smooth == mapped {
            return None;
        }
        let cosine = dot(smooth, mapped);
        let alpha2 = ((cosine * cosine).max(1e-12).recip() - 1.) * 0.125;
        Some(Self {
            smooth,
            alpha2: alpha2.clamp(0., 1.),
            smooth_weight: 1. - strength.clamp(0., 1.),
        })
    }

    // Single-direction masking from the slope of the bump.
    #[inline]
    fn visibility(self, wo: V) -> f32 {
        let c = dot(self.smooth, wo);
        if c <= 0. {
            return 0.;
        }
        if self.alpha2 == 0. || c >= 1. {
            return 1.;
        }
        let c2 = c * c;
        2. * c / (c + (c2 + self.alpha2 * (1. - c2)).sqrt())
    }

    /// Only attenuate radiance. Cosine sampling still uses the perturbed
    /// normal and its original PDF. Cycles smooths the outgoing direction.
    /// The reciprocal model includes incident masking too, using Smith's
    /// correlated G2 = 1 / (1 + Lambda_i + Lambda_o).
    #[inline]
    pub fn shadow(self, wi: V, wo: V, reciprocal: bool) -> f32 {
        let out = self.visibility(wo);
        if !reciprocal {
            return out;
        }
        // The bump node mixes a smooth and a tilted normal. Even an
        // arbitrarily weak tilt can give G2 near zero at grazing angles.
        // Never mask the smooth fraction of the substrate, in either
        // direction. Full strength retains the original Smith factor.
        let inc = self.visibility(wi);
        if inc == 0. || out == 0. {
            return self.smooth_weight;
        }
        let both = inc * out;
        (both / (inc + out - both)).max(self.smooth_weight)
    }
}

/// One-sided height differences depend on the orientation of the offsets.
/// Use the triangle's compact differential frame, including the diagonal
/// fallback, independently of the basis used to sample the BSDF.
fn axes(ng: V) -> (V, V) {
    let mut axis = [1.; 3];
    if ng[0] == ng[1] && ng[1] == ng[2] {
        axis[0] = -1.;
    }
    let t = normalize(cross(axis, ng));
    (t, cross(ng, t))
}

struct Footprint<'a> {
    inv: &'a [[f32; 4]; 3],
    co: V,
    ng: V,
    width: f32,
}

impl Footprint<'_> {
    /// Reconstruct the gradient in the smooth tangent plane. For a flat
    /// triangle the dual vectors reduce to the two sample axes. Projecting
    /// the offsets onto the smooth normal *before* looking up the heights
    /// would move them off the actual triangle.
    #[inline]
    fn sample(&self, n: &mut V, filter: f32, strength: f32, distance: f32, heights: impl FnOnce([V; 3]) -> V) -> f32 {
        let (x, y) = axes(self.ng);
        let step = (filter * self.width).max(1e-5);
        let offset = |dir| add(self.co, xform_dir(self.inv, scale(dir, step)));
        let [h, hx, hy] = heights([self.co, offset(x), offset(y)]);
        if strength <= 0. || distance == 0. || (h == hx && h == hy) {
            return h;
        }
        let u = cross(y, *n);
        let v = cross(*n, x);
        let det = dot(x, u);
        if det.abs() > 1e-7 {
            let gradient = add(scale(u, hx - h), scale(v, hy - h));
            let tilted = normalize(sub(*n, scale(gradient, distance / (det * step))));
            *n = normalize(add(scale(tilted, strength), scale(*n, 1. - strength)));
        }
        h
    }
}

// Guides and radiance must see the same surface even at grazing angles.
// Once the path has scattered diffusely the height field is unresolved;
// keep the centre sample for colour and roughness in that case.
#[inline]
#[allow(clippy::too_many_arguments)]
pub(super) fn surface(
    ctx: &Ctx,
    mi: &MatInfo,
    tri: &PackedTri,
    uv: [f32; 2],
    p: V,
    ng: V,
    backfacing: bool,
    path_len: f32,
    bump_on: bool,
) -> (Surface, Option<Layer>) {
    let face = |n| if backfacing { neg(n) } else { n };
    let original = tri.interpolate_normal(uv[0], uv[1]);
    let m = &mi.m;
    if !mi.has_proc && m.graph.is_none() {
        // Keep plain hits and tangent-space maps off the height-field path.
        let mut surf = mi.surface(tri, uv[0], uv[1], m.base_color, m.roughness, original);
        surf.normal = face(surf.normal);
        return (surf, None);
    }
    let smooth = face(original);
    let mut n = smooth;
    let footprint = |inv| Footprint {
        inv,
        co: xform_point(inv, p),
        ng,
        width: path_len * ctx.pixel_spread,
    };
    let mut weight = 0.;
    let (base, rough) = if mi.has_proc {
        let hit = footprint(&ctx.obj_inv[tri.obj_idx as usize]);
        let height = match mi.bump {
            Some((strength, distance)) if bump_on => hit.sample(&mut n, 0.1, strength, distance, |points| {
                weight = strength;
                crate::cycles_tex::heights_at(&m.procedural, points, 0.)
            }),
            _ => crate::cycles_tex::heights_at(&m.procedural, [hit.co], 0.)[0],
        };
        let tex = graph_from_fac(&m.procedural, m.base_color, m.roughness, height);
        (tex.albedo, tex.roughness)
    } else if let (Some(g), Some(inv)) = (&m.graph, ctx.obj_inv.get(tri.obj_idx as usize)) {
        let hit = footprint(inv);
        let height = match g.bump {
            Some(b) if bump_on => hit.sample(&mut n, b.filter_width, b.strength, b.distance, |points| {
                weight = b.strength;
                crate::cycles_tex::graph_samples(g, points)
            }),
            _ => noise_graph_fac(g, hit.co),
        };
        (m.base_color, noise_graph_roughness(g, height, m.roughness))
    } else {
        (m.base_color, m.roughness)
    };
    let bump = Layer::new(smooth, n, weight);
    // Tangent-space maps expect the mesh's original orientation.
    let mut surf = mi.surface(tri, uv[0], uv[1], base, rough, face(n));
    surf.normal = face(surf.normal);
    (surf, bump)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pathtracer::{
        build_closure_for_ray, eval_closure, eval_closure_masked, len, LobeKind, Material, UNIT_RGB,
    };

    fn close(a: V, b: V) {
        assert!(len(sub(a, b)) < 2e-5, "{a:?} vs {b:?}");
    }

    #[test]
    fn compact_frame_spans_the_triangle_even_on_a_diagonal() {
        for n in [
            [0., -1., 0.],
            [0., 0., -1.],
            normalize([1.; 3]),
            normalize([-1.; 3]),
            normalize([1., 1., 1.00001]),
        ] {
            let (x, y) = axes(n);
            close(cross(x, y), n);
            assert!((len(x) - 1.).abs() < 1e-5 && (len(y) - 1.).abs() < 1e-5);
        }
        let (x, _) = axes([0., -1., 0.]);
        close(x, normalize([1., 0., -1.]));
    }

    #[test]
    fn heights_follow_the_triangle_but_tilt_the_smooth_normal() {
        let inv = [[2., 0., 0., 3.], [0., 0.5, 0., -7.], [0., 0., 1., 2.]];
        let hit = Footprint {
            inv: &inv,
            co: [0.125, 0., 0.],
            ng: [0.6, 0., 0.8],
            width: 0.25,
        };
        for filter in [0.1, 0.8] {
            let mut n = [0., 0., 1.];
            let h = hit.sample(&mut n, filter, 1., 0.1, |p| {
                for q in p {
                    let dp = sub(q, hit.co);
                    assert!(dot([dp[0] * 0.5, dp[1] * 2., dp[2]], hit.ng).abs() < 1e-6);
                }
                p.map(|q| q[0] + 6. * q[1])
            });
            assert_eq!(h, 0.125);
            close(n, normalize([-0.2, -0.3, 1.]));
        }
    }

    #[test]
    fn degenerate_and_flat_heights_leave_the_original_normal_alone() {
        let inv = [[1., 0., 0., 0.], [0., 1., 0., 0.], [0., 0., 1., 0.]];
        let hit = Footprint {
            inv: &inv,
            co: [0.; 3],
            ng: [0., 0., 1.],
            width: 1.,
        };
        for (normal, values, weight) in [
            ([1., 0., 0.], [0.2, 0.3, 0.9], 1.),
            ([0., 0., 1.], [0.4; 3], 1.),
            ([0., 0., 1.], [0., 1., 0.], 0.),
        ] {
            let mut n = normal;
            assert_eq!(hit.sample(&mut n, 0.1, weight, 0.1, |_| values), values[0]);
            assert_eq!(n, normal);
            assert!(Layer::new(normal, n, weight).is_none());
        }
    }

    #[test]
    fn reciprocal_shadow_treats_both_directions_equally() {
        let z = [0., 0., 1.];
        let layer = Layer::new(z, normalize([1., 0., 1.]), 1.).unwrap();
        let wi = normalize([1., 0., 0.2]);
        let wo = normalize([0., -0.4, 0.1]);
        let g = layer.shadow(wi, wo, true);
        assert_eq!(g, layer.shadow(wo, wi, true));
        assert!(g > 0. && g < layer.visibility(wi).min(layer.visibility(wo)));
        assert_eq!(layer.shadow(neg(wi), neg(wo), true), 0.);
        assert_eq!(layer.shadow(neg(wi), wo, true), 0.);
        assert_eq!(layer.shadow(wi, wo, false), layer.visibility(wo));
        assert!((layer.shadow(wi, z, true) - layer.visibility(wi)).abs() < 1e-6);
    }

    #[test]
    fn weak_bumps_cannot_blacken_a_grazing_smooth_surface() {
        let n = [0., 0., 1.];
        let hit = normalize([1., 0., 0.001]);
        let mapped = normalize([0.05, 0., 1.]);
        let weak = Layer::new(n, mapped, 0.1).unwrap();
        let full = Layer::new(n, mapped, 1.).unwrap();
        assert!(full.shadow(hit, n, true) < 0.2);
        assert_eq!(weak.shadow(hit, n, true), 0.9);
        assert_eq!(weak.shadow(n, hit, true), 0.9);
        assert_eq!(weak.shadow(n, n, true), 1.);
        // The single-direction renderer matches the bump-node convention.
        assert_eq!(weak.shadow(n, hit, false), full.shadow(n, hit, false));
    }

    #[test]
    fn bump_masks_diffuse_energy_without_changing_its_pdf_or_the_coat_normal() {
        let smooth = [0., 0., 1.];
        let n = normalize([1., 0., 1.]);
        let layer = Layer::new(smooth, n, 1.).unwrap();
        assert_eq!(layer.visibility(smooth), 1.);
        assert_eq!(layer.visibility([1., 0., 0.]), 0.);
        assert_eq!(layer.visibility(neg(n)), 0.);
        let wo = [0.75_f32.sqrt(), 0., 0.5];
        let expected = 1. / (0.5 + 0.34375_f32.sqrt());
        assert!((layer.visibility(wo) - expected).abs() < 1e-6);
        let mi = MatInfo {
            m: Material {
                clearcoat: 0.2,
                clearcoat_roughness: 0.3,
                ior: 1.5,
                ..Default::default()
            },
            emission: [0.; 3],
            transparency: 0.,
            bump: None,
            has_proc: false,
            maps: None,
        };
        let wi = normalize([0.5, 0., 1.]);
        for directional in [false, true] {
            let mut c = build_closure_for_ray(
                directional,
                3,
                &mi,
                [0.45; 3],
                0.6,
                0.,
                [0.; 3],
                n,
                smooth,
                wi,
                false,
                0.,
                None,
                Some(layer),
            );
            let coat = c.lobes.iter().find(|l| l.kind == LobeKind::Coat).unwrap();
            close(coat.n, smooth);
            let diffuse = c.lobes.iter().find(|l| l.kind == LobeKind::Diffuse).unwrap();
            close(diffuse.n, n);
            let mask = neoblender_ir::RayVisibility::GLOSSY;
            let (f, pdf) = eval_closure_masked(&c, wi, wo, mask);
            let (_, joint) = eval_closure(&c, wi, wo);
            c.bump = None;
            let (bare, pdf0) = eval_closure_masked(&c, wi, wo, mask);
            assert!(pdf > 0. && dot(f, UNIT_RGB) > 0.);
            assert_eq!(pdf, pdf0);
            assert_eq!(joint, eval_closure(&c, wi, wo).1);
            let gain = if c.reciprocal {
                layer.shadow(wi, wo, true)
            } else {
                expected
            };
            close(f, scale(bare, gain));
        }
    }
}
