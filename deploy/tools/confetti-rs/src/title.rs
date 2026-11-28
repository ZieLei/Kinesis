//! The title ("Defended"): rendered once into a signed distance field.
//!
//! Every pixel stores how far it is from the letters' edge (negative inside).
//! From that one texture the shader draws the glow, the dark outline, the
//! rainbow fill, the shine and the rim, at any scale and rotation, for free.

use fontdue::layout::{CoordinateSystem, Layout, LayoutSettings, TextStyle};

const FONT: &[u8] = include_bytes!("../../fonts/FredokaOne-Regular.ttf");

/// Room around the letters for the glow, in pixels.
pub const PAD: usize = 44;
/// Distances stored in the texture: [SDF_MIN, SDF_MIN + SDF_RANGE] pixels.
pub const SDF_MIN: f32 = -20.0;
pub const SDF_RANGE: f32 = 64.0;

pub struct TitleImage {
    pub width: usize,
    pub height: usize,
    /// Size of the letters themselves (without padding).
    pub ink_w: f32,
    pub ink_h: f32,
    /// R8 texels: (distance - SDF_MIN) / SDF_RANGE.
    pub texels: Vec<u8>,
}

fn layout_bounds(layout: &Layout) -> Option<(f32, f32, f32, f32)> {
    let mut bounds: Option<(f32, f32, f32, f32)> = None;
    for g in layout.glyphs() {
        if g.width == 0 || g.height == 0 {
            continue;
        }
        let (x0, y0, x1, y1) = (g.x, g.y, g.x + g.width as f32, g.y + g.height as f32);
        bounds = Some(match bounds {
            None => (x0, y0, x1, y1),
            Some((a, b, c, d)) => (a.min(x0), b.min(y0), c.max(x1), d.max(y1)),
        });
    }
    bounds
}

/// The title at the largest size that keeps it within 70% of the screen width.
pub fn render(text: &str, screen_w: f32, screen_h: f32) -> Option<TitleImage> {
    if text.trim().is_empty() {
        return None;
    }
    let font = fontdue::Font::from_bytes(FONT, fontdue::FontSettings::default()).ok()?;
    let mut layout = Layout::new(CoordinateSystem::PositiveYDown);

    let mut px = screen_h * 0.22;
    let mut bounds = None;
    for _ in 0..4 {
        layout.reset(&LayoutSettings::default());
        layout.append(&[&font], &TextStyle::new(text, px, 0));
        bounds = layout_bounds(&layout);
        let (x0, _, x1, _) = bounds?;
        if x1 - x0 <= screen_w * 0.7 {
            break;
        }
        px *= screen_w * 0.7 / (x1 - x0);
    }
    let (x0, y0, x1, y1) = bounds?;
    let ink_w = x1 - x0;
    let ink_h = y1 - y0;
    let width = ink_w.ceil() as usize + 2 * PAD;
    let height = ink_h.ceil() as usize + 2 * PAD;

    // Coverage of the letters (0..1).
    let mut coverage = vec![0f32; width * height];
    for g in layout.glyphs() {
        if g.width == 0 || g.height == 0 {
            continue;
        }
        let (metrics, bitmap) = font.rasterize_config(g.key);
        let ox = (g.x - x0).round() as isize + PAD as isize;
        let oy = (g.y - y0).round() as isize + PAD as isize;
        for row in 0..metrics.height {
            for col in 0..metrics.width {
                let (x, y) = (ox + col as isize, oy + row as isize);
                if x < 0 || y < 0 || x >= width as isize || y >= height as isize {
                    continue;
                }
                let i = y as usize * width + x as usize;
                coverage[i] = coverage[i].max(bitmap[row * metrics.width + col] as f32 / 255.0);
            }
        }
    }

    // Distances to the nearest inside pixel (for outside pixels) and to the
    // nearest outside pixel (for inside pixels).
    let inside: Vec<bool> = coverage.iter().map(|&c| c >= 0.5).collect();
    let to_inside = edt(width, height, |i| inside[i]);
    let to_outside = edt(width, height, |i| !inside[i]);

    let texels = (0..width * height)
        .map(|i| {
            let c = coverage[i];
            let d = if c > 0.0 && c < 1.0 {
                // Anti-aliased edge pixels: coverage gives the sub-pixel distance.
                0.5 - c
            } else if inside[i] {
                -(to_outside[i].sqrt() - 0.5)
            } else {
                to_inside[i].sqrt() - 0.5
            };
            (((d - SDF_MIN) / SDF_RANGE).clamp(0.0, 1.0) * 255.0).round() as u8
        })
        .collect();

    Some(TitleImage { width, height, ink_w, ink_h, texels })
}

/// Squared Euclidean distance transform (Felzenszwalb & Huttenlocher):
/// for every pixel, the squared distance to the nearest pixel where `seed`.
fn edt(width: usize, height: usize, seed: impl Fn(usize) -> bool) -> Vec<f32> {
    const INF: f32 = 1e20;
    let mut grid: Vec<f32> = (0..width * height).map(|i| if seed(i) { 0.0 } else { INF }).collect();

    let n = width.max(height);
    let mut f = vec![0f32; n];
    let mut d = vec![0f32; n];
    let mut v = vec![0usize; n];
    let mut z = vec![0f32; n + 1];

    for x in 0..width {
        for y in 0..height {
            f[y] = grid[y * width + x];
        }
        edt_1d(&f[..height], &mut d, &mut v, &mut z);
        for y in 0..height {
            grid[y * width + x] = d[y];
        }
    }
    for y in 0..height {
        f[..width].copy_from_slice(&grid[y * width..(y + 1) * width]);
        edt_1d(&f[..width], &mut d, &mut v, &mut z);
        grid[y * width..(y + 1) * width].copy_from_slice(&d[..width]);
    }
    grid
}

fn edt_1d(f: &[f32], d: &mut [f32], v: &mut [usize], z: &mut [f32]) {
    let n = f.len();
    let mut k = 0usize;
    v[0] = 0;
    z[0] = f32::NEG_INFINITY;
    z[1] = f32::INFINITY;
    for q in 1..n {
        let mut s;
        loop {
            let p = v[k];
            s = ((f[q] + (q * q) as f32) - (f[p] + (p * p) as f32)) / (2.0 * q as f32 - 2.0 * p as f32);
            if s <= z[k] && k > 0 {
                k -= 1;
            } else {
                break;
            }
        }
        if s <= z[k] {
            // k == 0: replace the only parabola.
            v[0] = q;
            z[0] = f32::NEG_INFINITY;
            z[1] = f32::INFINITY;
            continue;
        }
        k += 1;
        v[k] = q;
        z[k] = s;
        z[k + 1] = f32::INFINITY;
    }
    k = 0;
    for q in 0..n {
        while z[k + 1] < q as f32 {
            k += 1;
        }
        let p = v[k];
        let dq = q as f32 - p as f32;
        d[q] = dq * dq + f[p];
    }
}
