//! Sound effects, synthesised live (no audio files): rocket whistles,
//! booms, crackles, confetti pops and a chime for the title.
//!
//! The show sends `Sound` events over a channel; the audio thread turns
//! them into voices and mixes them. A soft limiter keeps a finale of
//! overlapping booms from clipping. Without an audio device it stays silent.

use std::f32::consts::{PI, TAU};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::Arc;

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, SizedSample};

pub const DEFAULT_VOLUME: u32 = 45;
const MAX_VOICES: usize = 64;

#[derive(Clone, Copy, Debug)]
pub enum Sound {
    /// A rocket going up; `dur` is its flight time. `pan`: 0 left .. 1 right.
    Launch { pan: f32, dur: f32 },
    /// A burst; `size` around 1.0.
    Boom { pan: f32, size: f32 },
    /// Crackling pops after a burst.
    Crackle { pan: f32, delay: f32, dur: f32 },
    /// A confetti cannon (party popper).
    Pop { pan: f32 },
    /// The title popping in.
    Chime,
}

/// Small, fast noise source (xorshift).
struct Noise(u32);

impl Noise {
    fn next(&mut self) -> f32 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        self.0 = x;
        (x as f32 / u32::MAX as f32) * 2.0 - 1.0
    }
}

/// Keep an oscillator phase in [0, TAU) (cheaper than `%`).
#[inline]
fn wrap(p: f32) -> f32 {
    if p >= TAU { p - TAU } else { p }
}

/// One-pole low-pass filter (coefficient computed by `coef`).
#[derive(Default)]
struct LowPass(f32);

impl LowPass {
    fn coef(cutoff: f32, sr: f32) -> f32 {
        1.0 - (-TAU * cutoff / sr).exp()
    }
    fn run(&mut self, x: f32, a: f32) -> f32 {
        self.0 += a * (x - self.0);
        self.0
    }
}

/// Envelopes, pitches and filter settings change slowly, so they are worked
/// out once per block of samples ("control rate") instead of every sample.
const CONTROL_BLOCK: u32 = 32;

struct Voice {
    sound: Sound,
    t: f32, // seconds since start (negative while delayed)
    len: f32,
    noise: Noise,
    phase: [f32; 8],
    lp1: LowPass,
    lp2: LowPass,
    /// Fixed filter coefficients for this voice.
    fixed: [f32; 2],
    /// Control values for the current block.
    ctrl: [f32; 8],
    ctrl_left: u32,
    pop_env: f32,
    pop_decay: f32,
    gains: (f32, f32),
}

const CHIME: [(f32, f32); 4] = [(1046.5, 0.0), (1318.5, 0.07), (1568.0, 0.14), (2093.0, 0.21)];

impl Voice {
    fn new(sound: Sound, seed: u32, sr: f32) -> Self {
        let (t, len) = match sound {
            Sound::Launch { dur, .. } => (0.0, dur + 0.05),
            // Ends once the rumble has decayed below hearing.
            Sound::Boom { size, .. } => (0.0, 1.4 + 1.2 * size),
            Sound::Crackle { delay, dur, .. } => (-delay, dur),
            Sound::Pop { .. } => (0.0, 1.0),
            Sound::Chime => (0.0, 2.6),
        };
        let fixed = match sound {
            Sound::Launch { .. } => [LowPass::coef(1800.0, sr), 0.0],
            Sound::Boom { .. } => [0.0, LowPass::coef(3000.0, sr)],
            Sound::Crackle { .. } => [LowPass::coef(2500.0, sr), 0.0],
            Sound::Pop { .. } => [LowPass::coef(900.0, sr), LowPass::coef(5000.0, sr)],
            Sound::Chime => [0.0, 0.0],
        };
        let pan = match sound {
            Sound::Launch { pan, .. } | Sound::Boom { pan, .. } | Sound::Crackle { pan, .. } | Sound::Pop { pan } => pan,
            Sound::Chime => 0.5,
        };
        // Equal-power pan.
        let a = pan.clamp(0.0, 1.0) * PI / 2.0;
        Voice {
            sound,
            t,
            len,
            noise: Noise(seed | 1),
            phase: [0.0; 8],
            lp1: LowPass::default(),
            lp2: LowPass::default(),
            fixed,
            ctrl: [0.0; 8],
            ctrl_left: 0,
            pop_env: 0.0,
            pop_decay: (-1.0 / (0.0035 * sr)).exp(),
            gains: (a.cos(), a.sin()),
        }
    }

    fn done(&self) -> bool {
        self.t > self.len
    }

    /// Work out this block's envelopes, pitches and filter settings.
    fn control(&mut self, t: f32, sr: f32) {
        let c = &mut self.ctrl;
        match self.sound {
            Sound::Launch { dur, .. } => {
                let k = (t / dur).min(1.0);
                c[0] = (650.0 + 1700.0 * k.powf(1.3)) * (1.0 + 0.012 * (TAU * 7.0 * t).sin());
                c[1] = (t / 0.08).min(1.0) * (1.0 - k.powi(4)).max(0.0) * 0.09;
            }
            Sound::Boom { size, .. } => {
                let fast = (-t / 0.06).exp();
                c[0] = 48.0 + 110.0 * fast;
                c[1] = (-t / (0.22 * size)).exp() * 0.9;
                c[2] = LowPass::coef(140.0 + 2600.0 * fast, sr);
                c[3] = (-t / (0.55 * size)).exp() * 2.2;
                c[4] = (-t / 0.012).exp() * 0.7;
                c[5] = 0.5 * size * (1.0 - t / self.len).max(0.0);
            }
            Sound::Crackle { dur, .. } => {
                // Pops per sample, thinning out over time.
                c[0] = 55.0 * (1.0 - t / dur).max(0.0) / sr;
            }
            Sound::Pop { .. } => {
                c[0] = 120.0 + 320.0 * (-t / 0.015).exp();
                c[1] = (-t / 0.02).exp() * 0.7;
                c[2] = (-t / 0.03).exp() * 1.6;
                c[3] = (-t / 0.35).exp() * 0.07 * (0.6 + 0.4 * (TAU * 23.0 * t).sin());
            }
            Sound::Chime => {
                for (i, (_, start)) in CHIME.iter().enumerate() {
                    let u = t - start;
                    let on = if u < 0.0 { 0.0 } else { (u / 0.004).min(1.0) };
                    c[i * 2] = on * (-u.max(0.0) / 0.8).exp();
                    c[i * 2 + 1] = on * (-u.max(0.0) / 0.25).exp() * 0.3;
                }
            }
        }
    }

    /// Next mono sample.
    fn sample(&mut self, sr: f32) -> f32 {
        let dt = 1.0 / sr;
        let t = self.t;
        self.t += dt;
        if t < 0.0 {
            return 0.0;
        }
        if self.ctrl_left == 0 {
            self.control(t, sr);
            self.ctrl_left = CONTROL_BLOCK;
        }
        self.ctrl_left -= 1;
        let c = self.ctrl;

        match self.sound {
            Sound::Launch { .. } => {
                // A rising whistle with a little vibrato, over a soft hiss.
                self.phase[0] = wrap(self.phase[0] + TAU * c[0] * dt);
                let p = self.phase[0];
                let tone = p.sin() * 0.6 + (2.0 * p).sin() * 0.12;
                let n = self.noise.next();
                let hiss = n - self.lp1.run(n, self.fixed[0]);
                (tone * 0.55 + hiss * 0.35) * c[1]
            }
            Sound::Boom { .. } => {
                // Thump (pitched a little high, with an overtone, so laptop
                // speakers still carry it) + falling rumble + a sharp crack.
                self.phase[0] = wrap(self.phase[0] + TAU * c[0] * dt);
                let p = self.phase[0];
                let thump = (p.sin() + (2.0 * p).sin() * 0.4) * c[1];
                let n = self.noise.next();
                let rumble = self.lp1.run(n, c[2]) * c[3];
                let crack = (n - self.lp2.run(n, self.fixed[1])) * c[4];
                (thump + rumble + crack) * c[5]
            }
            Sound::Crackle { .. } => {
                // Random tiny pops.
                if (self.noise.next() * 0.5 + 0.5) < c[0] {
                    self.pop_env = 0.35 + 0.65 * (self.noise.next() * 0.5 + 0.5);
                }
                // Flush to zero before it becomes a (very slow) denormal float.
                self.pop_env = if self.pop_env > 1e-5 { self.pop_env * self.pop_decay } else { 0.0 };
                let n = self.noise.next();
                let hp = n - self.lp1.run(n, self.fixed[0]);
                hp * self.pop_env * 0.32
            }
            Sound::Pop { .. } => {
                // Party popper: a quick bang, then paper rustling.
                let n = self.noise.next();
                self.phase[0] = wrap(self.phase[0] + TAU * c[0] * dt);
                let bang = self.phase[0].sin() * c[1];
                let hp = n - self.lp1.run(n, self.fixed[0]);
                let snap = self.lp2.run(hp, self.fixed[1]) * c[2];
                let rustle = hp * c[3];
                (bang + snap + rustle) * 0.45
            }
            Sound::Chime => {
                // A bright rising arpeggio (C6 E6 G6 C7) with soft overtones.
                let mut out = 0.0;
                for (i, (f, _)) in CHIME.iter().enumerate() {
                    if c[i * 2] == 0.0 {
                        continue;
                    }
                    let (a, b) = (i * 2, i * 2 + 1);
                    self.phase[a] = wrap(self.phase[a] + TAU * f * dt);
                    self.phase[b] = wrap(self.phase[b] + TAU * f * 2.01 * dt);
                    out += self.phase[a].sin() * c[a] + self.phase[b].sin() * c[b];
                }
                out * 0.11
            }
        }
    }
}

/// Mixes voices into interleaved frames.
pub struct Mixer {
    sr: f32,
    gain: f32,
    voices: Vec<Voice>,
    seed: u32,
}

impl Mixer {
    pub fn new(sample_rate: f32, volume: u32) -> Self {
        // Perceptual-ish curve: 45 (the default) is a moderate level.
        let v = volume.min(100) as f32 / 100.0;
        Mixer { sr: sample_rate, gain: v.powf(1.5) * 0.85, voices: Vec::new(), seed: 0x9E37_79B9 }
    }

    pub fn play(&mut self, sound: Sound) {
        if self.voices.len() >= MAX_VOICES {
            // Keep the big sounds; drop the oldest small one.
            if let Some(i) = self.voices.iter().position(|v| !matches!(v.sound, Sound::Boom { .. } | Sound::Chime)) {
                self.voices.remove(i);
            } else {
                return;
            }
        }
        self.seed = self.seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
        self.voices.push(Voice::new(sound, self.seed, self.sr));
    }

    /// Fill `out` (interleaved, `channels` per frame).
    pub fn render(&mut self, out: &mut [f32], channels: usize, fade: f32) {
        for frame in out.chunks_mut(channels) {
            let (mut l, mut r) = (0.0f32, 0.0f32);
            for v in &mut self.voices {
                let s = v.sample(self.sr);
                l += s * v.gains.0;
                r += s * v.gains.1;
            }
            // Soft limiter.
            let g = self.gain * fade;
            let (l, r) = ((l * g).tanh(), (r * g).tanh());
            match channels {
                1 => frame[0] = (l + r) * 0.5,
                _ => {
                    frame[0] = l;
                    frame[1] = r;
                    for c in frame.iter_mut().skip(2) {
                        *c = 0.0;
                    }
                }
            }
        }
        self.voices.retain(|v| !v.done());
    }
}

/// Live output. Dropping it stops the sound.
pub struct Audio {
    _stream: cpal::Stream,
    tx: Sender<Sound>,
    fade: Arc<AtomicU32>,
}

impl Audio {
    pub fn start(volume: u32) -> Result<Self, String> {
        let host = cpal::default_host();
        let device = host.default_output_device().ok_or("no audio output device")?;
        let supported = device.default_output_config().map_err(|e| e.to_string())?;
        let format = supported.sample_format();
        // A bigger buffer (about 21 ms) means far fewer wake-ups; the delay
        // is unnoticeable for fireworks.
        let frames = match supported.buffer_size() {
            cpal::SupportedBufferSize::Range { min, max } => Some(1024u32.clamp(*min, *max)),
            _ => None,
        };
        let mut config: cpal::StreamConfig = supported.into();
        if let Some(frames) = frames {
            config.buffer_size = cpal::BufferSize::Fixed(frames);
        }
        let (tx, rx) = channel();
        let fade = Arc::new(AtomicU32::new(1.0f32.to_bits()));

        use cpal::SampleFormat as F;
        let stream = match format {
            F::F32 => build::<f32>(&device, &config, rx, volume, fade.clone()),
            F::I16 => build::<i16>(&device, &config, rx, volume, fade.clone()),
            F::I32 => build::<i32>(&device, &config, rx, volume, fade.clone()),
            F::U16 => build::<u16>(&device, &config, rx, volume, fade.clone()),
            F::F64 => build::<f64>(&device, &config, rx, volume, fade.clone()),
            other => return Err(format!("unsupported sample format {other:?}")),
        }?;
        stream.play().map_err(|e| e.to_string())?;
        Ok(Audio { _stream: stream, tx, fade })
    }

    pub fn play(&self, sound: Sound) {
        let _ = self.tx.send(sound);
    }

    pub fn set_fade(&self, fade: f32) {
        self.fade.store(fade.clamp(0.0, 1.0).to_bits(), Ordering::Relaxed);
    }
}

fn build<T>(
    device: &cpal::Device,
    config: &cpal::StreamConfig,
    rx: Receiver<Sound>,
    volume: u32,
    fade: Arc<AtomicU32>,
) -> Result<cpal::Stream, String>
where
    T: SizedSample + FromSample<f32>,
{
    let channels = config.channels as usize;
    let mut mixer = Mixer::new(config.sample_rate as f32, volume);
    let mut scratch: Vec<f32> = Vec::new();
    device
        .build_output_stream(
            config.clone(),
            move |data: &mut [T], _| {
                while let Ok(sound) = rx.try_recv() {
                    mixer.play(sound);
                }
                scratch.resize(data.len(), 0.0);
                mixer.render(&mut scratch, channels, f32::from_bits(fade.load(Ordering::Relaxed)));
                for (out, s) in data.iter_mut().zip(&scratch) {
                    *out = T::from_sample(*s);
                }
            },
            |err| eprintln!("kinesis-confetti: audio: {err}"),
            None,
        )
        .map_err(|e| e.to_string())
}
