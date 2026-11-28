//! kinesis-confetti: confetti, fireworks, sparkles and a big title over the
//! whole desktop, drawn on the GPU. Started by `kinesisctl yay`.
//!
//!     kinesis-confetti [--seconds N] [--text T] [--volume 0-100] [--mute]
//!
//! It opens a Wayland "overlay" layer surface (above every window, like a
//! notification), anchored to all screen edges, with an empty input region
//! so every click passes through to the windows below.
//!
//! Exit codes: 0 done, 2 bad arguments, 3 cannot run here (no Wayland, no
//! layer-shell, no GPU) so the caller can fall back to the Python version.

mod audio;
mod gpu;
mod show;
mod title;

use std::ptr::NonNull;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use smithay_client_toolkit::{
    compositor::{CompositorHandler, CompositorState, Region},
    delegate_registry,
    output::{OutputHandler, OutputState},
    registry::{ProvidesRegistryState, RegistryState},
    registry_handlers,
    shell::{
        wlr_layer::{Anchor, KeyboardInteractivity, Layer, LayerShell, LayerShellHandler, LayerSurface, LayerSurfaceConfigure},
        WaylandSurface,
    },
};
use wayland_client::{
    globals::registry_queue_init,
    protocol::{wl_output, wl_surface},
    Connection, Proxy, QueueHandle,
};

use show::{Show, TitleBox, FADE_SECONDS};

const DEFAULT_SECONDS: f32 = 300.0;
const DEFAULT_TEXT: &str = "Defended";
const FRAME: Duration = Duration::from_nanos(1_000_000_000 / 60);

struct App {
    registry: RegistryState,
    outputs: OutputState,
    size: Option<(u32, u32)>,
    scale: i32,
    closed: bool,
}

impl CompositorHandler for App {
    fn scale_factor_changed(&mut self, _: &Connection, _: &QueueHandle<Self>, _: &wl_surface::WlSurface, factor: i32) {
        self.scale = factor.max(1);
    }
    fn transform_changed(&mut self, _: &Connection, _: &QueueHandle<Self>, _: &wl_surface::WlSurface, _: wl_output::Transform) {}
    fn frame(&mut self, _: &Connection, _: &QueueHandle<Self>, _: &wl_surface::WlSurface, _: u32) {}
    fn surface_enter(&mut self, _: &Connection, _: &QueueHandle<Self>, _: &wl_surface::WlSurface, _: &wl_output::WlOutput) {}
    fn surface_leave(&mut self, _: &Connection, _: &QueueHandle<Self>, _: &wl_surface::WlSurface, _: &wl_output::WlOutput) {}
}

impl OutputHandler for App {
    fn output_state(&mut self) -> &mut OutputState {
        &mut self.outputs
    }
    fn new_output(&mut self, _: &Connection, _: &QueueHandle<Self>, _: wl_output::WlOutput) {}
    fn update_output(&mut self, _: &Connection, _: &QueueHandle<Self>, _: wl_output::WlOutput) {}
    fn output_destroyed(&mut self, _: &Connection, _: &QueueHandle<Self>, _: wl_output::WlOutput) {}
}

impl LayerShellHandler for App {
    fn closed(&mut self, _: &Connection, _: &QueueHandle<Self>, _: &LayerSurface) {
        self.closed = true;
    }
    fn configure(&mut self, _: &Connection, _: &QueueHandle<Self>, _: &LayerSurface, configure: LayerSurfaceConfigure, _: u32) {
        let (w, h) = configure.new_size;
        if w > 0 && h > 0 {
            self.size = Some((w, h));
        }
    }
}

impl ProvidesRegistryState for App {
    fn registry(&mut self) -> &mut RegistryState {
        &mut self.registry
    }
    registry_handlers![OutputState];
}

delegate_registry!(App);
smithay_client_toolkit::delegate_dispatch2!(App);

fn ease_out_elastic(t: f32) -> f32 {
    if t <= 0.0 {
        return 0.0;
    }
    if t >= 1.0 {
        return 1.0;
    }
    2f32.powf(-10.0 * t) * ((t * 10.0 - 0.75) * (std::f32::consts::TAU / 3.0)).sin() + 1.0
}

struct Args {
    seconds: f32,
    text: String,
    volume: u32,
    /// Testing aid: write the show's audio to a WAV file instead of showing it.
    render_audio: Option<String>,
}

fn parse_args() -> Result<Args, String> {
    let mut args = Args { seconds: DEFAULT_SECONDS, text: DEFAULT_TEXT.to_string(), volume: audio::DEFAULT_VOLUME, render_audio: None };
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        let (name, inline) = match arg.split_once('=') {
            Some((n, v)) => (n.to_string(), Some(v.to_string())),
            None => (arg.clone(), None),
        };
        match name.as_str() {
            "--seconds" => {
                let v = inline.or_else(|| it.next()).ok_or("--seconds needs a number")?;
                let s: f32 = v.parse().map_err(|_| format!("--seconds needs a number, not {v:?}"))?;
                if !(1.0..=3600.0).contains(&s) {
                    return Err("--seconds must be between 1 and 3600".into());
                }
                args.seconds = s;
            }
            "--text" => {
                let v = inline.or_else(|| it.next()).ok_or("--text needs a value")?;
                args.text = v.trim().chars().take(40).collect();
            }
            "--volume" => {
                let v = inline.or_else(|| it.next()).ok_or("--volume needs a number from 0 to 100")?;
                let n: u32 = v.parse().map_err(|_| format!("--volume needs a number from 0 to 100, not {v:?}"))?;
                if n > 100 {
                    return Err("--volume must be between 0 and 100".into());
                }
                args.volume = n;
            }
            "--mute" => args.volume = 0,
            "--render-audio" => {
                args.render_audio = Some(inline.or_else(|| it.next()).ok_or("--render-audio needs a file")?);
            }
            "--terminal" => return Err("--terminal is handled by the Python version".into()),
            other => return Err(format!("unknown option {other}")),
        }
    }
    Ok(args)
}

fn main() {
    let args = match parse_args() {
        Ok(a) => a,
        Err(e) => {
            eprintln!("kinesisctl yay: {e}");
            std::process::exit(2);
        }
    };
    if let Some(path) = &args.render_audio {
        if let Err(e) = render_audio(&args, path) {
            eprintln!("kinesis-confetti: {e}");
            std::process::exit(1);
        }
        return;
    }
    if std::io::IsTerminal::is_terminal(&std::io::stdout()) {
        let secs = args.seconds as u32;
        let length = match (secs / 60, secs % 60) {
            (0, s) => format!("{s} s"),
            (m, 0) => format!("{m} min"),
            (m, s) => format!("{m} min {s} s"),
        };
        let what = if args.text.is_empty() { "yay!" } else { args.text.as_str() };
        println!("\u{1F389} {what} Confetti and fireworks for {length}. Ctrl+C stops it.");
    }
    if let Err(e) = run(&args) {
        eprintln!("kinesis-confetti: {e}");
        std::process::exit(3);
    }
}

fn run(args: &Args) -> Result<(), String> {
    let stop = Arc::new(AtomicBool::new(false));
    for sig in [signal_hook::consts::SIGINT, signal_hook::consts::SIGTERM, signal_hook::consts::SIGHUP] {
        signal_hook::flag::register(sig, Arc::clone(&stop)).map_err(|e| e.to_string())?;
    }

    let conn = Connection::connect_to_env().map_err(|e| format!("no Wayland session: {e}"))?;
    let (globals, mut queue) = registry_queue_init(&conn).map_err(|e| e.to_string())?;
    let qh = queue.handle();
    let compositor = CompositorState::bind(&globals, &qh).map_err(|e| format!("wl_compositor: {e}"))?;
    let layer_shell = LayerShell::bind(&globals, &qh).map_err(|e| format!("no layer-shell: {e}"))?;

    let surface = compositor.create_surface(&qh);
    let layer = layer_shell.create_layer_surface(&qh, surface, Layer::Overlay, Some("kinesis-confetti"), None);
    layer.set_anchor(Anchor::TOP | Anchor::BOTTOM | Anchor::LEFT | Anchor::RIGHT);
    layer.set_exclusive_zone(-1);
    layer.set_keyboard_interactivity(KeyboardInteractivity::None);
    layer.set_size(0, 0);
    // An empty input region: every click goes to the window below.
    let region = Region::new(&compositor).map_err(|e| e.to_string())?;
    layer.wl_surface().set_input_region(Some(region.wl_region()));
    layer.commit();

    let mut app = App {
        registry: RegistryState::new(&globals),
        outputs: OutputState::new(&globals, &qh),
        size: None,
        scale: 1,
        closed: false,
    };

    let started = Instant::now();
    while app.size.is_none() && !app.closed {
        queue.blocking_dispatch(&mut app).map_err(|e| e.to_string())?;
        if started.elapsed() > Duration::from_secs(5) {
            return Err("the compositor never sized the overlay".into());
        }
    }
    let (lw, lh) = app.size.ok_or("overlay closed")?;
    let mut scale = app.scale;
    layer.wl_surface().set_buffer_scale(scale);

    let display_ptr = NonNull::new(conn.backend().display_ptr() as *mut std::ffi::c_void).ok_or("no display pointer")?;
    let surface_ptr = NonNull::new(layer.wl_surface().id().as_ptr() as *mut std::ffi::c_void).ok_or("no surface pointer")?;
    // SAFETY: the connection and the layer surface live until the end of
    // this function, after the renderer is dropped.
    let mut renderer = unsafe { gpu::Renderer::new(display_ptr, surface_ptr, lw * scale as u32, lh * scale as u32)? };

    let title_image = title::render(&args.text, lw as f32, lh as f32);
    if let Some(image) = &title_image {
        renderer.set_title(image);
    }

    // Sound is optional: without an audio device the show is silent.
    let sound = if args.volume > 0 {
        match audio::Audio::start(args.volume) {
            Ok(a) => Some(a),
            Err(e) => {
                eprintln!("kinesis-confetti: no sound ({e})");
                None
            }
        }
    } else {
        None
    };
    let mut chimed = false;

    let mut show = Show::new(args.seconds);
    let (mut glow, mut paint, mut top) = (Vec::new(), Vec::new(), Vec::new());
    let start = Instant::now();
    let mut last = start;
    let mut next_frame = start;

    while !stop.load(Ordering::Relaxed) && !app.closed {
        // Handle compositor events without blocking.
        queue.dispatch_pending(&mut app).map_err(|e| e.to_string())?;
        queue.flush().map_err(|e| e.to_string())?;
        if let Some(guard) = queue.prepare_read() {
            // Non-blocking: returns WouldBlock when nothing is waiting.
            let _ = guard.read();
        }
        queue.dispatch_pending(&mut app).map_err(|e| e.to_string())?;

        let (lw, lh) = app.size.unwrap_or((lw, lh));
        if app.scale != scale {
            scale = app.scale;
            layer.wl_surface().set_buffer_scale(scale);
        }
        renderer.resize(lw * scale as u32, lh * scale as u32);
        let (w, h) = (lw as f32, lh as f32);

        let now = Instant::now();
        let t = now.duration_since(start).as_secs_f32();
        if t > args.seconds {
            break;
        }
        let dt = now.duration_since(last).as_secs_f32().min(1.0 / 30.0);
        last = now;

        // Title pose: pops in with a bounce, then bobs and sways.
        let pose = title_image.as_ref().map(|_| {
            let appear = ease_out_elastic((t / 1.1).min(1.0));
            gpu::TitlePose {
                cx: w / 2.0,
                cy: h / 2.0 + (t * 1.5).sin() * h * 0.008,
                rotation: (t * 0.9).sin() * 0.03 + (1.0 - appear) * -0.25,
                scale: (0.15 + 0.85 * appear) * (1.0 + 0.025 * (t * 2.6).sin()),
                alpha: (t / 0.25).min(1.0),
            }
        });
        let title_box = title_image.as_ref().map(|img| TitleBox { cx: w / 2.0, cy: h / 2.0, w: img.ink_w, h: img.ink_h });

        show.step(dt, t, w, h, title_box.as_ref());
        show.instances(&mut glow, &mut paint, &mut top);
        let fade = ((args.seconds - t) / FADE_SECONDS).clamp(0.0, 1.0);
        if let Some(sound) = &sound {
            if !chimed && title_image.is_some() && t > 0.12 {
                chimed = true;
                sound.play(audio::Sound::Chime);
            }
            for s in show.sounds.drain(..) {
                sound.play(s);
            }
            sound.set_fade(fade);
        } else {
            show.sounds.clear();
        }
        renderer.render((w, h), t, fade, &glow, &paint, &top, pose.as_ref())?;

        // 60 fps is plenty, even on a 165 Hz screen.
        next_frame += FRAME;
        let now = Instant::now();
        if next_frame > now {
            std::thread::sleep(next_frame - now);
        } else {
            next_frame = now;
        }
    }

    drop(sound);
    drop(renderer);
    drop(layer);
    Ok(())
}

/// Testing aid: run the show's timeline offline (1920x1080, 60 fps), mix its
/// sounds exactly like the live audio, write a 16-bit stereo WAV and print
/// the peak and average loudness.
fn render_audio(args: &Args, path: &str) -> Result<(), String> {
    const SR: u32 = 48_000;
    let (w, h) = (1920.0, 1080.0);
    let mut show = Show::new(args.seconds);
    let mut mixer = audio::Mixer::new(SR as f32, args.volume);
    let box_ = TitleBox { cx: w / 2.0, cy: h / 2.0, w: w * 0.7, h: h * 0.2 };
    let per_frame = (SR / 60) as usize;
    let mut samples: Vec<f32> = Vec::new();
    let mut buf = vec![0f32; per_frame * 2];
    let frames = (args.seconds * 60.0) as usize + 120;
    for i in 0..frames {
        let t = i as f32 / 60.0;
        if t <= args.seconds {
            show.step(1.0 / 60.0, t, w, h, Some(&box_));
        }
        if i == 7 && !args.text.is_empty() {
            mixer.play(audio::Sound::Chime);
        }
        for s in show.sounds.drain(..) {
            mixer.play(s);
        }
        let fade = ((args.seconds - t) / FADE_SECONDS).clamp(0.0, 1.0);
        mixer.render(&mut buf, 2, fade);
        samples.extend_from_slice(&buf);
    }

    let peak = samples.iter().fold(0f32, |m, s| m.max(s.abs()));
    let rms = (samples.iter().map(|s| s * s).sum::<f32>() / samples.len() as f32).sqrt();
    let loudest_second = samples
        .chunks(SR as usize * 2)
        .map(|c| (c.iter().map(|s| s * s).sum::<f32>() / c.len() as f32).sqrt())
        .fold(0f32, f32::max);
    let db = |x: f32| 20.0 * x.max(1e-9).log10();
    println!(
        "peak {:.1} dBFS, average {:.1} dBFS, loudest second {:.1} dBFS",
        db(peak),
        db(rms),
        db(loudest_second)
    );

    let mut wav = Vec::with_capacity(44 + samples.len() * 2);
    let data_len = (samples.len() * 2) as u32;
    wav.extend_from_slice(b"RIFF");
    wav.extend_from_slice(&(36 + data_len).to_le_bytes());
    wav.extend_from_slice(b"WAVEfmt ");
    wav.extend_from_slice(&16u32.to_le_bytes());
    wav.extend_from_slice(&1u16.to_le_bytes()); // PCM
    wav.extend_from_slice(&2u16.to_le_bytes()); // stereo
    wav.extend_from_slice(&SR.to_le_bytes());
    wav.extend_from_slice(&(SR * 4).to_le_bytes());
    wav.extend_from_slice(&4u16.to_le_bytes());
    wav.extend_from_slice(&16u16.to_le_bytes());
    wav.extend_from_slice(b"data");
    wav.extend_from_slice(&data_len.to_le_bytes());
    for s in samples {
        wav.extend_from_slice(&((s.clamp(-1.0, 1.0) * 32767.0) as i16).to_le_bytes());
    }
    std::fs::write(path, wav).map_err(|e| e.to_string())
}
