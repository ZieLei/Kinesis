// Particles: one instanced quad each; the shape is computed per pixel.
// Title: one quad sampling a signed distance field of the text.
// Output is premultiplied alpha (the overlay is composited over the desktop).

struct Globals {
    screen: vec2<f32>,
    time: f32,
    fade: f32,
};
@group(0) @binding(0) var<uniform> globals: Globals;

fn to_clip(world: vec2<f32>) -> vec4<f32> {
    let ndc = vec2<f32>(world.x / globals.screen.x * 2.0 - 1.0, 1.0 - world.y / globals.screen.y * 2.0);
    return vec4<f32>(ndc, 0.0, 1.0);
}

fn corner(i: u32) -> vec2<f32> {
    var corners = array<vec2<f32>, 4>(
        vec2<f32>(-1.0, -1.0), vec2<f32>(1.0, -1.0), vec2<f32>(-1.0, 1.0), vec2<f32>(1.0, 1.0));
    return corners[i];
}

// --------------------------------------------------
// Particles
// --------------------------------------------------

struct Instance {
    @location(0) pos: vec2<f32>,
    @location(1) half_size: vec2<f32>,
    @location(2) rot_shape: vec2<f32>,
    @location(3) color: vec4<f32>,
};

struct ParticleOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) p: vec2<f32>,
    @location(1) half_size: vec2<f32>,
    @location(2) color: vec4<f32>,
    @location(3) @interpolate(flat) shape: u32,
};

@vertex
fn particle_vs(@builtin(vertex_index) vi: u32, inst: Instance) -> ParticleOut {
    // 1.5 px of margin so edges can be anti-aliased.
    let local = corner(vi) * (inst.half_size + vec2<f32>(1.5, 1.5));
    let c = cos(inst.rot_shape.x);
    let s = sin(inst.rot_shape.x);
    let world = inst.pos + vec2<f32>(local.x * c - local.y * s, local.x * s + local.y * c);
    var out: ParticleOut;
    out.clip = to_clip(world);
    out.p = local;
    out.half_size = inst.half_size;
    out.color = inst.color;
    out.shape = u32(inst.rot_shape.y + 0.5);
    return out;
}

fn sd_box(p: vec2<f32>, b: vec2<f32>) -> f32 {
    let d = abs(p) - b;
    return length(max(d, vec2<f32>(0.0))) + min(max(d.x, d.y), 0.0);
}

fn sd_capsule_x(p: vec2<f32>, half_len: f32, radius: f32) -> f32 {
    let hx = max(half_len - radius, 0.0);
    return length(vec2<f32>(max(abs(p.x) - hx, 0.0), p.y)) - radius;
}

// Inigo Quilez's five-pointed star.
fn sd_star5(p0: vec2<f32>, r: f32, rf: f32) -> f32 {
    let k1 = vec2<f32>(0.809016994375, -0.587785252292);
    let k2 = vec2<f32>(-k1.x, k1.y);
    var p = vec2<f32>(abs(p0.x), -p0.y);
    p -= 2.0 * max(dot(k1, p), 0.0) * k1;
    p -= 2.0 * max(dot(k2, p), 0.0) * k2;
    p.x = abs(p.x);
    p.y -= r;
    let ba = rf * vec2<f32>(-k1.y, k1.x) - vec2<f32>(0.0, 1.0);
    let h = clamp(dot(p, ba) / dot(ba, ba), 0.0, r);
    return length(p - ba * h) * sign(p.y * ba.x - p.x * ba.y);
}

fn coverage(d: f32) -> f32 {
    return clamp(0.5 - d, 0.0, 1.0);
}

@fragment
fn particle_fs(in: ParticleOut) -> @location(0) vec4<f32> {
    let p = in.p;
    let s = max(in.half_size, vec2<f32>(0.01));
    var a = 0.0;
    switch in.shape {
        // Rect (confetti)
        case 0u: {
            a = coverage(sd_box(p, s));
        }
        // Circle / ellipse
        case 1u: {
            let q = p / s;
            a = coverage((length(q) - 1.0) * min(s.x, s.y));
        }
        // Streak: a capsule along x, brighter at the head (+x)
        case 2u: {
            let t = clamp(p.x / s.x * 0.5 + 0.5, 0.0, 1.0);
            a = coverage(sd_capsule_x(p, s.x, s.y)) * mix(0.25, 1.0, t);
        }
        // Soft round glow
        case 3u: {
            let r2 = dot(p / s, p / s);
            let edge = exp(-3.5);
            a = max(exp(-3.5 * r2) - edge, 0.0) / (1.0 - edge);
        }
        // Sparkle: a four-pointed glint with a bright core
        case 4u: {
            let q = abs(p / s);
            let ray1 = 1.0 - (q.x + q.y * 6.0);
            let ray2 = 1.0 - (q.y + q.x * 6.0);
            let core = exp(-28.0 * dot(q, q));
            a = clamp(max(max(ray1, ray2), 0.0) * 1.5 + core, 0.0, 1.0);
        }
        // Five-pointed star (confetti), squashed by the flip
        case 5u: {
            let squash = s.y / s.x;
            let q = vec2<f32>(p.x, p.y / max(squash, 0.05));
            a = coverage(sd_star5(q, s.x, 0.45) * max(squash, 0.05));
        }
        // Ribbon: a wavy capsule
        case 6u: {
            var q = p;
            q.y -= sin(p.x / s.x * 3.14159) * s.y * 0.6;
            a = coverage(sd_capsule_x(q, s.x, s.y * 0.35));
        }
        default: {}
    }
    a *= in.color.a * globals.fade;
    return vec4<f32>(in.color.rgb * a, a);
}

// --------------------------------------------------
// Title
// --------------------------------------------------

struct TitleParams {
    // center.xy, half size of the image (px)
    a: vec4<f32>,
    // rotation, scale, time, alpha
    b: vec4<f32>,
    // ink width, ink height, padding, sdf min
    c: vec4<f32>,
    // sdf range, unused...
    d: vec4<f32>,
};
@group(1) @binding(0) var<uniform> title: TitleParams;
@group(1) @binding(1) var sdf_tex: texture_2d<f32>;
@group(1) @binding(2) var sdf_sampler: sampler;

struct TitleOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) uv: vec2<f32>,
};

@vertex
fn title_vs(@builtin(vertex_index) vi: u32) -> TitleOut {
    let c = corner(vi);
    let local = c * title.a.zw * title.b.y;
    let cr = cos(title.b.x);
    let sr = sin(title.b.x);
    let world = title.a.xy + vec2<f32>(local.x * cr - local.y * sr, local.x * sr + local.y * cr);
    var out: TitleOut;
    out.clip = to_clip(world);
    out.uv = c * 0.5 + vec2<f32>(0.5);
    return out;
}

fn hsv(h: f32, s: f32, v: f32) -> vec3<f32> {
    let k = vec3<f32>(1.0, 2.0 / 3.0, 1.0 / 3.0);
    let p = abs(fract(vec3<f32>(h) + k) * 6.0 - vec3<f32>(3.0));
    return v * mix(vec3<f32>(1.0), clamp(p - vec3<f32>(1.0), vec3<f32>(0.0), vec3<f32>(1.0)), s);
}

// Premultiplied "over".
fn over(dst: vec4<f32>, rgb: vec3<f32>, a: f32) -> vec4<f32> {
    return vec4<f32>(rgb * a, a) + dst * (1.0 - a);
}

@fragment
fn title_fs(in: TitleOut) -> @location(0) vec4<f32> {
    let time = title.b.z;
    let ink = title.c.xy;
    let pad = title.c.z;
    let d = textureSample(sdf_tex, sdf_sampler, in.uv).r * title.d.x + title.c.w;
    let ip = in.uv * title.a.zw * 2.0; // pixel position in the image
    let rel = (ip - vec2<f32>(pad)) / ink; // 0..1 across the letters

    var col = vec4<f32>(0.0);

    // Soft glow outside the letters, slowly shifting colour.
    let glow = pow(clamp(1.0 - d / 36.0, 0.0, 1.0), 2.2) * 0.6 * step(0.0, d);
    col = over(col, hsv(time * 0.05 + rel.x * 0.3 + 0.85, 0.35, 1.0), glow);

    // Dark outline keeps it readable over any window.
    col = over(col, vec3<f32>(0.12, 0.08, 0.20), clamp(6.5 - d, 0.0, 1.0) * 0.92);

    // Rainbow fill that cycles, with a shine sweep and a glossy top.
    let fill = clamp(0.5 - d, 0.0, 1.0);
    var rgb = hsv(time * 0.08 + rel.x * 0.6 + rel.y * 0.12, 0.5, 1.0);
    let sweep = fract(time / 3.2) * 2.2 - 0.6;
    let u = (rel.x + rel.y * 0.35 - sweep) * ink.x / ink.y;
    let shine = exp(-u * u * 6.0) * 0.75;
    let gloss = clamp(1.0 - rel.y / 0.6, 0.0, 1.0) * 0.45;
    rgb = mix(rgb, vec3<f32>(1.0), clamp(shine + gloss, 0.0, 1.0));
    col = over(col, rgb, fill);

    // Thin bright rim just inside the edge.
    let rim = clamp(1.0 - abs(d + 1.2) / 1.0, 0.0, 1.0) * 0.55;
    col = over(col, vec3<f32>(1.0), rim * fill);

    return col * title.b.w * globals.fade;
}
