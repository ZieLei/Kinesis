//! The show: confetti, fireworks and sparkles, simulated on the CPU (cheap)
//! and turned into one list of GPU instances per frame.

use std::f32::consts::{PI, TAU};

use crate::audio::Sound;
use crate::gpu::{Instance, Shape};

pub const FINALE_SECONDS: f32 = 15.0;
pub const FADE_SECONDS: f32 = 2.0;

const MAX_CONFETTI: usize = 1200;
const MAX_SPARKS: usize = 4000;
const MAX_GLINTS: usize = 400;

type Rgb = [f32; 3];

// Catppuccin-ish colours, to match the app.
const COLORS: [Rgb; 8] = [
    [0.95, 0.55, 0.66], // red
    [0.98, 0.70, 0.53], // peach
    [0.98, 0.89, 0.69], // yellow
    [0.65, 0.89, 0.63], // green
    [0.54, 0.86, 0.92], // sky
    [0.54, 0.71, 0.98], // blue
    [0.80, 0.65, 0.97], // mauve
    [0.96, 0.76, 0.91], // pink
];
const GOLD: Rgb = [1.0, 0.82, 0.45];
const WHITE: Rgb = [1.0, 1.0, 1.0];
const PINK: Rgb = [0.96, 0.55, 0.72];

fn rand(lo: f32, hi: f32) -> f32 {
    lo + fastrand::f32() * (hi - lo)
}

fn chance(p: f32) -> bool {
    fastrand::f32() < p
}

fn pick<T: Copy>(items: &[T]) -> T {
    items[fastrand::usize(..items.len())]
}

fn color() -> Rgb {
    pick(&COLORS)
}

// --------------------------------------------------
// Confetti
// --------------------------------------------------

struct Piece {
    x: f32,
    y: f32,
    vx: f32,
    vy: f32,
    angle: f32,
    spin: f32,
    flip: f32,
    flip_speed: f32,
    w: f32,
    h: f32,
    color: Rgb,
    shape: Shape,
    sway: f32,
    foil: bool,
}

impl Piece {
    fn new(x: f32, y: f32, vx: f32, vy: f32) -> Self {
        let w = rand(8.0, 15.0);
        Piece {
            x,
            y,
            vx,
            vy,
            angle: rand(0.0, TAU),
            spin: rand(-8.0, 8.0),
            flip: rand(0.0, TAU),
            flip_speed: rand(6.0, 14.0),
            w,
            h: w * rand(0.4, 0.7),
            color: color(),
            shape: pick(&[Shape::Rect, Shape::Rect, Shape::Rect, Shape::Circle, Shape::Ribbon, Shape::Star5]),
            sway: rand(0.0, TAU),
            // Foil pieces flash white when they face the light.
            foil: chance(0.35),
        }
    }

    fn step(&mut self, dt: f32, gravity: f32) {
        let drag = 0.55f32.powf(dt);
        self.vy += gravity * dt;
        self.vx *= drag;
        self.vy *= drag;
        // Paper flutter: a little sideways drift once it is falling.
        if self.vy > 0.0 {
            self.sway += dt * 3.0;
            self.x += self.sway.sin() * 40.0 * dt;
        }
        self.x += self.vx * dt;
        self.y += self.vy * dt;
        self.angle += self.spin * dt;
        self.flip += self.flip_speed * dt;
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Side {
    Left,
    Right,
}

fn cannon(out: &mut Vec<Piece>, width: f32, height: f32, side: Side, amount: usize) {
    let (x0, dir) = if side == Side::Left { (0.0, 1.0) } else { (width, -1.0) };
    let speed = height.max(600.0) * 1.55;
    for _ in 0..amount {
        let a = rand(55.0, 80.0).to_radians();
        let v = speed * rand(0.55, 1.05);
        out.push(Piece::new(x0, height + 10.0, a.cos() * v * dir, -a.sin() * v));
    }
}

// --------------------------------------------------
// Sparkles and fireworks
// --------------------------------------------------

struct Glint {
    x: f32,
    y: f32,
    size: f32,
    life: f32,
    max_life: f32,
    color: Rgb,
    angle: f32,
    spin: f32,
}

impl Glint {
    fn new(x: f32, y: f32, size: f32, life: f32, color: Rgb) -> Self {
        Glint { x, y, size, life, max_life: life, color, angle: rand(0.0, PI / 4.0), spin: rand(-1.5, 1.5) }
    }

    /// Grows, shines, shrinks away.
    fn strength(&self) -> f32 {
        let t = 1.0 - self.life / self.max_life;
        (PI * t).sin().max(0.0).powf(1.5)
    }
}

#[derive(Clone)]
struct Spark {
    x: f32,
    y: f32,
    px: f32,
    py: f32,
    vx: f32,
    vy: f32,
    life: f32,
    max_life: f32,
    color: Rgb,
    width: f32,
    drag: f32,
    gravity: f32,
    twinkle: bool,
    crackle: bool,
    glitter: bool,
}

impl Spark {
    fn new(x: f32, y: f32, vx: f32, vy: f32, color: Rgb, life: f32) -> Self {
        Spark {
            x,
            y,
            px: x,
            py: y,
            vx,
            vy,
            life,
            max_life: life,
            color,
            width: 2.2,
            drag: 0.25,
            gravity: 1.0,
            twinkle: false,
            crackle: false,
            glitter: false,
        }
    }
    fn width(mut self, w: f32) -> Self {
        self.width = w;
        self
    }
    fn drag(mut self, d: f32) -> Self {
        self.drag = d;
        self
    }
    fn gravity(mut self, g: f32) -> Self {
        self.gravity = g;
        self
    }
    fn twinkle(mut self, on: bool) -> Self {
        self.twinkle = on;
        self
    }
    fn crackle(mut self, on: bool) -> Self {
        self.crackle = on;
        self
    }
    fn glitter(mut self, on: bool) -> Self {
        self.glitter = on;
        self
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Peony,
    Ring,
    Willow,
    Glitter,
    Crossette,
    Heart,
}

struct Rocket {
    x: f32,
    y: f32,
    vx: f32,
    vy: f32,
    fuse: f32,
    kind: Kind,
    color: Rgb,
    trail: Vec<(f32, f32)>,
}

struct Flash {
    x: f32,
    y: f32,
    radius: f32,
    life: f32,
    color: Rgb,
}

fn explode(r: &Rocket, height: f32, out: &mut Vec<Spark>) {
    let (x, y, c) = (r.x, r.y, r.color);
    let scale = height / 1080.0;
    let polar = |a: f32, v: f32| (a.cos() * v, a.sin() * v);

    let ring = |out: &mut Vec<Spark>, count: usize, speed: f32, color: Rgb, life: f32, width: f32, twinkle: bool| {
        let offset = rand(0.0, TAU);
        for i in 0..count {
            let (vx, vy) = polar(offset + TAU * i as f32 / count as f32, speed);
            out.push(Spark::new(x, y, vx, vy, color, life).width(width).twinkle(twinkle));
        }
    };

    match r.kind {
        Kind::Peony => {
            let second = color();
            for _ in 0..110 {
                let (vx, vy) = polar(rand(0.0, TAU), rand(0.35, 1.0).sqrt() * 420.0 * scale);
                out.push(
                    Spark::new(x, y, vx, vy, pick(&[c, c, second]), rand(1.2, 1.9))
                        .twinkle(chance(0.3))
                        .glitter(chance(0.15)),
                );
            }
        }
        Kind::Ring => {
            ring(out, 72, 360.0 * scale, c, 1.6, 2.6, false);
            ring(out, 36, 190.0 * scale, WHITE, 1.1, 1.8, true);
        }
        Kind::Willow => {
            for _ in 0..110 {
                let (vx, vy) = polar(rand(0.0, TAU), rand(0.2, 1.0).sqrt() * 330.0 * scale);
                out.push(
                    Spark::new(x, y, vx, vy, GOLD, rand(2.6, 3.6))
                        .width(1.6)
                        .drag(0.5)
                        .gravity(0.45)
                        .crackle(chance(0.35))
                        .glitter(chance(0.3)),
                );
            }
        }
        Kind::Glitter => {
            // Strobing silver-gold sparks that shed glitter as they fall.
            for _ in 0..90 {
                let (vx, vy) = polar(rand(0.0, TAU), rand(0.3, 1.0).sqrt() * 380.0 * scale);
                out.push(
                    Spark::new(x, y, vx, vy, pick(&[WHITE, GOLD, [1.0, 0.93, 0.75]]), rand(1.8, 2.6))
                        .width(1.8)
                        .drag(0.35)
                        .gravity(0.6)
                        .twinkle(true)
                        .glitter(true),
                );
            }
        }
        Kind::Heart => {
            for i in 0..90 {
                let t = TAU * i as f32 / 90.0;
                // The classic heart curve, y flipped for screen coordinates.
                let hx = 16.0 * t.sin().powi(3);
                let hy = -(13.0 * t.cos() - 5.0 * (2.0 * t).cos() - 2.0 * (3.0 * t).cos() - (4.0 * t).cos());
                let k = 17.0 * scale;
                out.push(
                    Spark::new(x, y, hx * k, hy * k, PINK, 1.8)
                        .width(2.6)
                        .drag(0.2)
                        .gravity(0.35)
                        .glitter(i % 4 == 0),
                );
            }
        }
        Kind::Crossette => {
            for _ in 0..4 {
                let a = rand(0.0, TAU);
                for i in 0..5 {
                    let (vx, vy) = polar(a + (i as f32 - 2.0) * 0.12, rand(300.0, 380.0) * scale);
                    out.push(Spark::new(x, y, vx, vy, color(), 1.3).width(2.4));
                }
            }
            ring(out, 40, 120.0 * scale, WHITE, 0.8, 1.6, true);
        }
    }
}

fn launch(width: f32, height: f32, kind: Option<Kind>, x: Option<f32>) -> Rocket {
    let x = x.unwrap_or_else(|| rand(width * 0.1, width * 0.9));
    let peak = rand(height * 0.1, height * 0.42);
    // Launch speed that just reaches `peak` under rocket gravity.
    let gravity = height * 0.55;
    let vy = -(2.0 * gravity * (height - peak)).sqrt();
    let fuse = -vy / gravity * rand(0.92, 1.0);
    let kind = kind.unwrap_or_else(|| {
        let roll = fastrand::u32(0..100);
        match roll {
            0..=31 => Kind::Peony,
            32..=49 => Kind::Ring,
            50..=65 => Kind::Willow,
            66..=81 => Kind::Glitter,
            82..=91 => Kind::Crossette,
            _ => Kind::Heart,
        }
    });
    Rocket { x, y: height + 5.0, vx: rand(-40.0, 40.0), vy, fuse, kind, color: color(), trail: Vec::new() }
}

// --------------------------------------------------
// The show
// --------------------------------------------------

pub struct Show {
    seconds: f32,
    confetti: Vec<Piece>,
    rockets: Vec<Rocket>,
    sparks: Vec<Spark>,
    flashes: Vec<Flash>,
    glints: Vec<Glint>,
    title_glints: Vec<Glint>,
    /// Sound effects to play this frame (drained by the caller).
    pub sounds: Vec<Sound>,
    next_cannon: f32,
    first_cannon: bool,
    next_rocket: f32,
    next_rain: f32,
    next_twinkle: f32,
    next_title_glint: f32,
}

/// Where the title sits, for the glints around it.
pub struct TitleBox {
    pub cx: f32,
    pub cy: f32,
    pub w: f32,
    pub h: f32,
}

impl Show {
    pub fn new(seconds: f32) -> Self {
        Show {
            seconds,
            confetti: Vec::new(),
            rockets: Vec::new(),
            sparks: Vec::new(),
            flashes: Vec::new(),
            glints: Vec::new(),
            title_glints: Vec::new(),
            sounds: Vec::new(),
            next_cannon: 0.0,
            first_cannon: true,
            next_rocket: 0.4,
            next_rain: 1.5,
            next_twinkle: 0.0,
            next_title_glint: 0.0,
        }
    }

    fn add_rocket(&mut self, r: Rocket, w: f32) {
        self.sounds.push(Sound::Launch { pan: r.x / w, dur: r.fuse });
        self.rockets.push(r);
    }

    fn add_glint(&mut self, g: Glint) {
        if self.glints.len() < MAX_GLINTS {
            self.glints.push(g);
        }
    }

    fn schedule(&mut self, t: f32, w: f32, h: f32) {
        let finale = t > self.seconds - FINALE_SECONDS;
        if t > self.seconds - FADE_SECONDS {
            return;
        }

        if t >= self.next_cannon {
            let room = MAX_CONFETTI.saturating_sub(self.confetti.len());
            let mut fresh = Vec::new();
            if self.first_cannon || finale {
                cannon(&mut fresh, w, h, Side::Left, 220);
                cannon(&mut fresh, w, h, Side::Right, 220);
                self.sounds.push(Sound::Pop { pan: 0.08 });
                self.sounds.push(Sound::Pop { pan: 0.92 });
            } else {
                let side = pick(&[Side::Left, Side::Right]);
                cannon(&mut fresh, w, h, side, 160);
                self.sounds.push(Sound::Pop { pan: if side == Side::Left { 0.08 } else { 0.92 } });
            }
            fresh.truncate(room);
            self.confetti.extend(fresh);
            self.first_cannon = false;
            self.next_cannon = t + if finale { 2.5 } else { rand(7.0, 13.0) };
        }

        if t >= self.next_rain {
            for _ in 0..6 {
                if self.confetti.len() < MAX_CONFETTI {
                    self.confetti.push(Piece::new(rand(0.0, w), rand(-300.0, -10.0), rand(-60.0, 60.0), rand(80.0, 260.0)));
                }
            }
            self.next_rain = t + 0.4;
        }

        while t >= self.next_twinkle {
            // Stars twinkling all over the screen.
            let c = pick(&[WHITE, WHITE, GOLD, COLORS[4], COLORS[6], COLORS[7]]);
            self.add_glint(Glint::new(rand(0.0, w), rand(0.0, h), rand(6.0, 16.0), rand(0.6, 1.4), c));
            self.next_twinkle += rand(0.03, 0.09);
        }

        if t >= self.next_rocket {
            if finale {
                for _ in 0..fastrand::usize(3..=5) {
                    self.add_rocket(launch(w, h, None, None), w);
                }
                self.next_rocket = t + rand(0.35, 0.7);
            } else if chance(0.12) {
                // A salvo: rockets across the sky, one after another.
                let kind = pick(&[Kind::Peony, Kind::Ring, Kind::Willow, Kind::Glitter]);
                for i in 0..5 {
                    let mut r = launch(w, h, Some(kind), Some(w * (0.15 + 0.175 * i as f32)));
                    r.fuse += i as f32 * 0.12;
                    self.add_rocket(r, w);
                }
                self.next_rocket = t + rand(2.0, 3.0);
            } else {
                self.add_rocket(launch(w, h, None, None), w);
                self.next_rocket = t + rand(0.5, 1.4);
            }
        }
    }

    pub fn step(&mut self, dt: f32, t: f32, w: f32, h: f32, title: Option<&TitleBox>) {
        self.schedule(t, w, h);
        let gravity = h * 1.1;

        for p in &mut self.confetti {
            p.step(dt, gravity);
        }
        self.confetti.retain(|p| p.y < h + 40.0 && p.x > -80.0 && p.x < w + 80.0);

        let mut new_sparks = Vec::new();
        let mut new_glints = Vec::new();
        let mut i = 0;
        while i < self.rockets.len() {
            let r = &mut self.rockets[i];
            r.trail.push((r.x, r.y));
            if r.trail.len() > 10 {
                r.trail.remove(0);
            }
            r.vy += h * 0.55 * dt;
            r.x += r.vx * dt;
            r.y += r.vy * dt;
            r.fuse -= dt;
            if chance(0.5) {
                new_glints.push(Glint::new(r.x + rand(-3.0, 3.0), r.y + rand(0.0, 12.0), rand(3.0, 6.0), 0.35, GOLD));
            }
            if r.fuse <= 0.0 {
                explode(r, h, &mut new_sparks);
                let pan = (r.x / w).clamp(0.0, 1.0);
                let size = match r.kind {
                    Kind::Willow => 1.15,
                    Kind::Peony => 1.0,
                    Kind::Ring | Kind::Crossette => 0.9,
                    Kind::Heart => 0.85,
                    Kind::Glitter => 0.8,
                } * rand(0.85, 1.1);
                self.sounds.push(Sound::Boom { pan, size });
                match r.kind {
                    Kind::Willow => self.sounds.push(Sound::Crackle { pan, delay: 1.2, dur: 1.6 }),
                    Kind::Glitter => self.sounds.push(Sound::Crackle { pan, delay: 0.3, dur: 1.8 }),
                    Kind::Crossette => self.sounds.push(Sound::Crackle { pan, delay: 0.25, dur: 0.6 }),
                    _ => {}
                }
                self.flashes.push(Flash { x: r.x, y: r.y, radius: h * 0.14, life: 0.3, color: r.color });
                self.rockets.swap_remove(i);
            } else {
                i += 1;
            }
        }

        let spark_gravity = h * 0.35;
        for s in &mut self.sparks {
            s.px = s.x;
            s.py = s.y;
            let drag = s.drag.powf(dt);
            s.vx *= drag;
            s.vy = s.vy * drag + spark_gravity * s.gravity * dt;
            s.x += s.vx * dt;
            s.y += s.vy * dt;
            s.life -= dt;
            if s.crackle && s.life < s.max_life * 0.35 {
                s.crackle = false;
                for _ in 0..3 {
                    let a = rand(0.0, TAU);
                    new_sparks.push(Spark::new(s.x, s.y, a.cos() * 60.0, a.sin() * 60.0, WHITE, 0.25).width(1.4).twinkle(true));
                }
            }
            if s.glitter && chance(6.0 * dt) {
                let c = pick(&[WHITE, GOLD, s.color]);
                new_glints.push(Glint::new(s.x, s.y, rand(4.0, 9.0), rand(0.3, 0.6), c));
            }
        }
        self.sparks.retain(|s| s.life > 0.0 && s.y < h + 20.0);
        let room = MAX_SPARKS.saturating_sub(self.sparks.len());
        new_sparks.truncate(room);
        self.sparks.extend(new_sparks);
        for g in new_glints {
            self.add_glint(g);
        }

        for f in &mut self.flashes {
            f.life -= dt;
        }
        self.flashes.retain(|f| f.life > 0.0);

        for g in self.glints.iter_mut().chain(self.title_glints.iter_mut()) {
            g.life -= dt;
            g.angle += g.spin * dt;
        }
        self.glints.retain(|g| g.life > 0.0);
        self.title_glints.retain(|g| g.life > 0.0);

        // Glints popping around the title.
        if let Some(b) = title {
            let active = t < self.seconds - FADE_SECONDS;
            while active && t >= self.next_title_glint {
                if self.title_glints.len() < 50 {
                    let c = pick(&[WHITE, WHITE, GOLD, [1.0, 0.85, 0.95]]);
                    self.title_glints.push(Glint::new(
                        b.cx + rand(-0.55, 0.55) * b.w,
                        b.cy + rand(-0.6, 0.6) * b.h,
                        rand(12.0, 30.0),
                        rand(0.5, 0.9),
                        c,
                    ));
                }
                self.next_title_glint = t.max(self.next_title_glint) + rand(0.03, 0.1);
            }
        }
    }

    /// Instances for this frame: (additive light, normal paint over it).
    pub fn instances(&self, glow: &mut Vec<Instance>, paint: &mut Vec<Instance>, top: &mut Vec<Instance>) {
        glow.clear();
        paint.clear();
        top.clear();

        // Burst flashes.
        for f in &self.flashes {
            let k = f.life / 0.3;
            let r = f.radius * (1.4 - 0.4 * k);
            let c = [0.5 + 0.5 * f.color[0], 0.5 + 0.5 * f.color[1], 0.5 + 0.5 * f.color[2]];
            glow.push(Instance::new(f.x, f.y, r, r, 0.0, Shape::Soft, c, 0.55 * k));
        }

        // Rockets: a fading trail and a bright head.
        for r in &self.rockets {
            let n = r.trail.len();
            for i in 1..n {
                let a = i as f32 / n as f32;
                streak(glow, r.trail[i - 1], r.trail[i], 1.5 + a * 2.0, [1.0, 0.8, 0.5], a * 0.6);
            }
            glow.push(Instance::new(r.x, r.y, 8.0, 8.0, 0.0, Shape::Soft, [1.0, 0.9, 0.7], 0.6));
            glow.push(Instance::new(r.x, r.y, 2.5, 2.5, 0.0, Shape::Circle, [1.0, 1.0, 0.95], 1.0));
        }

        // Sparks: a soft wide streak under a bright core streak.
        for s in &self.sparks {
            let mut alpha = (s.life / s.max_life).max(0.0).powf(0.8);
            if s.twinkle && chance(0.4) {
                alpha *= 0.15;
            }
            let from = (s.px - (s.x - s.px) * 2.0, s.py - (s.y - s.py) * 2.0);
            if alpha > 0.45 {
                streak(glow, from, (s.x, s.y), s.width * 3.2, s.color, alpha * 0.22);
            }
            let bright = [(s.color[0] + 0.25).min(1.0), (s.color[1] + 0.25).min(1.0), (s.color[2] + 0.25).min(1.0)];
            streak(glow, from, (s.x, s.y), s.width, bright, alpha);
        }

        // Twinkles and glitter.
        for g in &self.glints {
            let s = g.strength();
            if s > 0.02 {
                glow.push(Instance::new(g.x, g.y, g.size * s, g.size * s, g.angle, Shape::Sparkle, g.color, s));
            }
        }

        // Confetti.
        for p in &self.confetti {
            if p.y < -50.0 {
                continue;
            }
            let face = p.flip.cos().abs();
            let shade = 0.72 + 0.28 * face;
            let mut c = [p.color[0] * shade, p.color[1] * shade, p.color[2] * shade];
            if p.foil && face > 0.9 {
                // Catching the light: blend towards white.
                let k = (face - 0.9) * 10.0;
                for v in &mut c {
                    *v += (1.0 - *v) * k;
                }
            }
            let squash = face.max(0.08);
            let (hw, hh) = match p.shape {
                Shape::Circle => (p.h * 0.7, p.h * 0.7 * squash),
                Shape::Star5 => (p.w * 0.6, p.w * 0.6 * squash),
                Shape::Ribbon => (p.w, p.h * squash),
                _ => (p.w / 2.0, p.h / 2.0 * squash),
            };
            paint.push(Instance::new(p.x, p.y, hw, hh, p.angle, p.shape, c, 1.0));
        }

        // Glints around the title, drawn above it.
        for g in &self.title_glints {
            let s = g.strength();
            if s > 0.01 {
                top.push(Instance::new(g.x, g.y, g.size * 0.6 * s, g.size * 0.6 * s, 0.0, Shape::Soft, g.color, 0.35 * s));
                top.push(Instance::new(g.x, g.y, g.size * s, g.size * s, g.angle, Shape::Sparkle, g.color, s));
            }
        }
    }
}

fn streak(out: &mut Vec<Instance>, from: (f32, f32), to: (f32, f32), width: f32, c: Rgb, alpha: f32) {
    let (dx, dy) = (to.0 - from.0, to.1 - from.1);
    let len = (dx * dx + dy * dy).sqrt();
    let half_w = width / 2.0;
    out.push(Instance::new(
        (from.0 + to.0) / 2.0,
        (from.1 + to.1) / 2.0,
        len / 2.0 + half_w,
        half_w,
        dy.atan2(dx),
        Shape::Streak,
        c,
        alpha,
    ));
}
