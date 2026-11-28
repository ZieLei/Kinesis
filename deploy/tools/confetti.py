#!/usr/bin/env python3
"""
Confetti, fireworks and sparkles over the whole desktop, for `kinesisctl yay`.

    kinesisctl yay                     five-minute show (Ctrl+C stops it)
    kinesisctl yay --seconds 30        shorter (or longer) show
    kinesisctl yay --text "Graduated"  a different title ("" for none)
    kinesisctl yay --terminal          terminal version

Draws on a transparent, click-through window that covers the screen, so you
can keep working underneath it. Nothing here touches Kinesis.

- Hyprland: a window rule (registered once per Hyprland session through
  `hyprctl eval`) makes the window float, pin, skip focus, blur, shadow,
  border and dimming; the window asks for the monitor's size.
- Other desktops: the window asks to be fullscreen.
- No desktop session, or GTK 4 missing: confetti in the terminal instead.

Run with the system Python (it needs PyGObject + GTK 4, not the backend venv).
The title font is Fredoka One (SIL Open Font License), shipped in fonts/.
"""

import colorsys
import ctypes
import ctypes.util
import json
import math
import os
import random
import shutil
import signal
import subprocess
import sys
import time

APP_ID = "kinesis-confetti"
DEFAULT_SECONDS = 300
DEFAULT_TEXT = "Defended"
FINALE_SECONDS = 15  # the last stretch gets the big salvo
FADE_SECONDS = 2.0
FONT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "FredokaOne-Regular.ttf")

# Particle caps keep a long show light on the CPU.
MAX_CONFETTI = 800
MAX_SPARKS = 1500
MAX_GLINTS = 140

# Catppuccin-ish colours, to match the app.
COLORS = [
    (0.95, 0.55, 0.66),  # red
    (0.98, 0.70, 0.53),  # peach
    (0.98, 0.89, 0.69),  # yellow
    (0.65, 0.89, 0.63),  # green
    (0.54, 0.86, 0.92),  # sky
    (0.54, 0.71, 0.98),  # blue
    (0.80, 0.65, 0.97),  # mauve
    (0.96, 0.76, 0.91),  # pink
]
GOLD = (1.0, 0.82, 0.45)
WHITE = (1.0, 1.0, 1.0)

HYPRLAND_RULE = """
if not _G.kinesis_confetti_rule then
    _G.kinesis_confetti_rule = hl.window_rule({
        match            = { class = "^%s$" },
        float            = true,
        pin              = true,
        move             = "0 0",
        size             = "monitor_w monitor_h",
        no_initial_focus = true,
        no_focus         = true,
        no_blur          = true,
        no_shadow        = true,
        no_dim           = true,
        no_anim          = true,
        border_size      = 0,
        rounding         = 0,
        decorate         = false,
        opacity          = "1 override",
    })
end
return "ok"
""" % APP_ID


def star_path(cr, x, y, radius, points=4, inner=0.28, rotation=0.0):
    """A pointy star (4 points: a sparkle glint; 5: a classic star)."""

    for i in range(points * 2):
        r = radius if i % 2 == 0 else radius * inner
        a = rotation + math.pi * i / points - math.pi / 2
        if i == 0:
            cr.move_to(x + math.cos(a) * r, y + math.sin(a) * r)
        else:
            cr.line_to(x + math.cos(a) * r, y + math.sin(a) * r)
    cr.close_path()


# --------------------------------------------------
# Confetti
# --------------------------------------------------


class Piece:
    __slots__ = ("x", "y", "vx", "vy", "angle", "spin", "flip", "flip_speed",
                 "w", "h", "color", "shape", "sway", "foil")

    def __init__(self, x, y, vx, vy):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.angle = random.uniform(0, math.tau)
        self.spin = random.uniform(-8, 8)
        self.flip = random.uniform(0, math.tau)
        self.flip_speed = random.uniform(6, 14)
        self.w = random.uniform(8, 15)
        self.h = self.w * random.uniform(0.4, 0.7)
        self.color = random.choice(COLORS)
        self.shape = random.choice(("rect", "rect", "rect", "circle", "ribbon", "star"))
        self.sway = random.uniform(0, math.tau)
        # Foil pieces flash white when they face the light.
        self.foil = random.random() < 0.35

    def step(self, dt, gravity):
        drag = 0.55 ** dt
        self.vy += gravity * dt
        self.vx *= drag
        self.vy *= drag
        # Paper flutter: a little sideways drift once it is falling.
        if self.vy > 0:
            self.sway += dt * 3
            self.x += math.sin(self.sway) * 40 * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.angle += self.spin * dt
        self.flip += self.flip_speed * dt


def cannon(width, height, side, amount):
    """Confetti shot from a bottom corner, up and inwards."""

    x0 = 0 if side == "left" else width
    direction = 1 if side == "left" else -1
    speed = max(height, 600) * 1.55
    pieces = []
    for _ in range(amount):
        angle = math.radians(random.uniform(55, 80))
        v = speed * random.uniform(0.55, 1.05)
        pieces.append(Piece(x0, height + 10, math.cos(angle) * v * direction,
                            -math.sin(angle) * v))
    return pieces


def rain(width, amount):
    """Confetti falling in from the top edge."""

    return [
        Piece(random.uniform(0, width), random.uniform(-300, -10),
              random.uniform(-60, 60), random.uniform(80, 260))
        for _ in range(amount)
    ]


# --------------------------------------------------
# Sparkles
# --------------------------------------------------


class Glint:
    """A star-shaped twinkle that grows, shines and shrinks away."""

    __slots__ = ("x", "y", "size", "life", "max_life", "color", "spin", "angle")

    def __init__(self, x, y, size, life, color=WHITE):
        self.x, self.y = x, y
        self.size = size
        self.life = self.max_life = life
        self.color = color
        self.angle = random.uniform(0, math.pi / 4)
        self.spin = random.uniform(-1.5, 1.5)

    def strength(self):
        t = 1 - self.life / self.max_life  # 0 -> 1
        return math.sin(math.pi * t) ** 1.5


# --------------------------------------------------
# Fireworks
# --------------------------------------------------


class Spark:
    __slots__ = ("x", "y", "px", "py", "vx", "vy", "life", "max_life", "color",
                 "width", "drag", "gravity", "twinkle", "crackle", "glitter")

    def __init__(self, x, y, vx, vy, color, life, width=2.2, drag=0.25,
                 gravity=1.0, twinkle=False, crackle=False, glitter=False):
        self.x = self.px = x
        self.y = self.py = y
        self.vx, self.vy = vx, vy
        self.color = color
        self.life = self.max_life = life
        self.width = width
        self.drag = drag
        self.gravity = gravity
        self.twinkle = twinkle
        self.crackle = crackle
        self.glitter = glitter

    def step(self, dt, gravity):
        self.px, self.py = self.x, self.y
        drag = self.drag ** dt
        self.vx *= drag
        self.vy = self.vy * drag + gravity * self.gravity * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.life -= dt


class Rocket:
    __slots__ = ("x", "y", "vx", "vy", "fuse", "kind", "color", "trail")

    def __init__(self, x, y, vx, vy, fuse, kind, color):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.fuse = fuse
        self.kind = kind
        self.color = color
        self.trail = []


class Flash:
    __slots__ = ("x", "y", "radius", "life", "color")

    def __init__(self, x, y, radius, color):
        self.x, self.y, self.radius, self.color = x, y, radius, color
        self.life = 0.3


def explode(rocket, height):
    """Sparks for one burst. Sizes scale with the screen."""

    x, y, color = rocket.x, rocket.y, rocket.color
    scale = height / 1080
    sparks = []

    def ring(count, speed, **kw):
        offset = random.uniform(0, math.tau)
        for i in range(count):
            a = offset + math.tau * i / count
            sparks.append(Spark(x, y, math.cos(a) * speed, math.sin(a) * speed, **kw))

    if rocket.kind == "peony":
        second = random.choice(COLORS)
        for _ in range(110):
            a = random.uniform(0, math.tau)
            v = random.uniform(0.35, 1.0) ** 0.5 * 420 * scale
            sparks.append(Spark(x, y, math.cos(a) * v, math.sin(a) * v,
                                random.choice((color, color, second)),
                                random.uniform(1.2, 1.9), twinkle=random.random() < 0.3,
                                glitter=random.random() < 0.15))
    elif rocket.kind == "ring":
        ring(72, 360 * scale, color=color, life=1.6, width=2.6)
        ring(36, 190 * scale, color=WHITE, life=1.1, width=1.8, twinkle=True)
    elif rocket.kind == "willow":
        for _ in range(110):
            a = random.uniform(0, math.tau)
            v = random.uniform(0.2, 1.0) ** 0.5 * 330 * scale
            sparks.append(Spark(x, y, math.cos(a) * v, math.sin(a) * v, GOLD,
                                random.uniform(2.6, 3.6), width=1.6, drag=0.5,
                                gravity=0.45, crackle=random.random() < 0.35,
                                glitter=random.random() < 0.3))
    elif rocket.kind == "glitter":
        # Strobing silver-gold sparks that shed glitter as they fall.
        for _ in range(90):
            a = random.uniform(0, math.tau)
            v = random.uniform(0.3, 1.0) ** 0.5 * 380 * scale
            sparks.append(Spark(x, y, math.cos(a) * v, math.sin(a) * v,
                                random.choice((WHITE, GOLD, (1.0, 0.93, 0.75))),
                                random.uniform(1.8, 2.6), width=1.8, drag=0.35,
                                gravity=0.6, twinkle=True, glitter=True))
    elif rocket.kind == "heart":
        for i in range(90):
            t = math.tau * i / 90
            # The classic heart curve, y flipped for screen coordinates.
            hx = 16 * math.sin(t) ** 3
            hy = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
            k = 17 * scale
            sparks.append(Spark(x, y, hx * k, hy * k, (0.96, 0.55, 0.72), 1.8,
                                width=2.6, drag=0.2, gravity=0.35, glitter=i % 4 == 0))
    elif rocket.kind == "crossette":
        for _ in range(4):
            a = random.uniform(0, math.tau)
            for i in range(5):
                b = a + (i - 2) * 0.12
                v = random.uniform(300, 380) * scale
                sparks.append(Spark(x, y, math.cos(b) * v, math.sin(b) * v,
                                    random.choice(COLORS), 1.3, width=2.4))
        ring(40, 120 * scale, color=WHITE, life=0.8, width=1.6, twinkle=True)
    return sparks


def launch(width, height, kind=None, x=None):
    x = random.uniform(width * 0.1, width * 0.9) if x is None else x
    peak = random.uniform(height * 0.1, height * 0.42)
    # Launch speed that just reaches `peak` under rocket gravity.
    gravity = height * 0.55
    vy = -math.sqrt(2 * gravity * (height - peak))
    fuse = -vy / gravity * random.uniform(0.92, 1.0)
    kind = kind or random.choices(
        ("peony", "ring", "willow", "glitter", "crossette", "heart"),
        weights=(32, 18, 16, 16, 10, 8))[0]
    return Rocket(x, height + 5, random.uniform(-40, 40), vy, fuse, kind,
                  random.choice(COLORS))


# --------------------------------------------------
# The title ("Defended")
# --------------------------------------------------


def load_title_font() -> str:
    """Make the bundled Fredoka One usable by Pango; return a family to ask for."""

    if os.path.exists(FONT_FILE):
        try:
            fontconfig = ctypes.CDLL(ctypes.util.find_library("fontconfig") or "libfontconfig.so.1")
            fontconfig.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            if fontconfig.FcConfigAppFontAddFile(None, FONT_FILE.encode()):
                return "Fredoka One"
        except (OSError, AttributeError):
            pass
    return "Sans Heavy"


def ease_out_elastic(t):
    if t <= 0:
        return 0.0
    if t >= 1:
        return 1.0
    return 2 ** (-10 * t) * math.sin((t * 10 - 0.75) * (math.tau / 3)) + 1


class Title:
    """
    The big animated title.

    Stroking a screen-wide text outline with thick glow lines costs tens of
    milliseconds, far too much to redo every frame. So the expensive parts
    are drawn once into images (glow + outline, the letter shapes as a
    stencil, the bright rim) and each frame only composites them: the
    cycling rainbow and the shine sweep are cheap gradients pushed through
    the stencil, and the pop/bob/tilt are just a transform on the images.
    """

    PAD = 40  # room around the letters for the glow

    def __init__(self, text, family):
        self.text = text
        self.family = family
        self.size = None  # (width, height) the images were built for
        self.extent = (0, 0)  # letters' ink size
        self.under = None  # glow + dark outline
        self.stencil = None  # letter shapes (alpha only)
        self.rim = None  # thin bright edge
        self.glints = []
        self.next_glint = 0.0

    def build(self, width, height):
        import cairo
        import gi
        gi.require_version("Pango", "1.0")
        gi.require_version("PangoCairo", "1.0")
        from gi.repository import Pango, PangoCairo

        self.size = (width, height)
        if not self.text:
            return

        scratch = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        layout = PangoCairo.create_layout(scratch)
        font = Pango.FontDescription.from_string(self.family)
        layout.set_text(self.text, -1)

        # Largest size that keeps the title within ~70% of the width.
        px = height * 0.22
        for _ in range(3):
            font.set_absolute_size(px * Pango.SCALE)
            layout.set_font_description(font)
            ink, _logical = layout.get_pixel_extents()
            if ink.width <= width * 0.7:
                break
            px *= width * 0.7 / ink.width
        ink, _logical = layout.get_pixel_extents()
        self.extent = (ink.width, ink.height)

        w, h = int(ink.width + 2 * self.PAD), int(ink.height + 2 * self.PAD)

        def surface_with_path(fmt):
            surface = cairo.ImageSurface(fmt, w, h)
            cr = cairo.Context(surface)
            cr.move_to(self.PAD - ink.x, self.PAD - ink.y)
            PangoCairo.layout_path(cr, layout)
            path = cr.copy_path()
            cr.new_path()
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            return surface, cr, path

        # Glow (wide faint strokes) under a dark outline for readability.
        self.under, cr, path = surface_with_path(cairo.FORMAT_ARGB32)
        for line, a, colour in ((46, 0.12, (0.96, 0.62, 0.86)),
                                (30, 0.18, (0.80, 0.70, 1.00)),
                                (18, 0.28, (1.00, 0.85, 0.60))):
            cr.append_path(path)
            cr.set_source_rgba(*colour, a)
            cr.set_line_width(line)
            cr.stroke()
        cr.append_path(path)
        cr.set_source_rgba(0.12, 0.08, 0.2, 0.9)
        cr.set_line_width(12)
        cr.stroke()

        # The letters themselves, as a stencil for the colour effects.
        self.stencil, cr, path = surface_with_path(cairo.FORMAT_A8)
        cr.append_path(path)
        cr.set_source_rgba(0, 0, 0, 1)
        cr.fill()

        # A thin bright rim on top.
        self.rim, cr, path = surface_with_path(cairo.FORMAT_ARGB32)
        cr.append_path(path)
        cr.set_source_rgba(1, 1, 1, 0.55)
        cr.set_line_width(2)
        cr.stroke()

    def step(self, dt, elapsed, width, height, active):
        if self.stencil is None:
            return
        tw, th = self.extent
        if active and elapsed >= self.next_glint and len(self.glints) < 40:
            # Glints sit along the letters' edges and just around them.
            self.glints.append(Glint(
                width / 2 + random.uniform(-0.55, 0.55) * tw,
                height / 2 + random.uniform(-0.6, 0.6) * th,
                random.uniform(10, 26), random.uniform(0.5, 0.9),
                random.choice((WHITE, WHITE, GOLD, (1.0, 0.85, 0.95)))))
            self.next_glint = elapsed + random.uniform(0.03, 0.12)
        for g in self.glints:
            g.life -= dt
            g.angle += g.spin * dt
        self.glints = [g for g in self.glints if g.life > 0]

    def draw(self, cr, width, height, elapsed, fade):
        import cairo

        if self.size != (width, height):
            self.build(width, height)
        if self.stencil is None:
            return

        appear = ease_out_elastic(min(1.0, elapsed / 1.1))
        scale = (0.15 + 0.85 * appear) * (1 + 0.025 * math.sin(elapsed * 2.6))
        bob = math.sin(elapsed * 1.5) * height * 0.008
        tilt = math.sin(elapsed * 0.9) * 0.03 + (1 - appear) * -0.25
        alpha = fade * min(1.0, elapsed / 0.25)
        tw, th = self.extent
        w, h = self.stencil.get_width(), self.stencil.get_height()

        def image(surface):
            # Bilinear is fast; cairo's default may pick a slow
            # high-quality filter when the image is scaled down.
            pattern = cairo.SurfacePattern(surface)
            pattern.set_filter(cairo.FILTER_BILINEAR)
            return pattern

        cr.save()
        cr.translate(width / 2, height / 2 + bob)
        cr.rotate(tilt)
        cr.scale(scale, scale)
        cr.translate(-w / 2, -h / 2)  # image space from here on
        stencil = image(self.stencil)

        # Glow + outline.
        cr.set_source(image(self.under))
        cr.paint_with_alpha(alpha)

        # Rainbow fill that slowly cycles, through the letter stencil.
        hue = (elapsed * 0.08) % 1
        fill = cairo.LinearGradient(self.PAD, self.PAD, w - self.PAD, h - self.PAD)
        for i in range(7):
            stop = i / 6
            r, g, b = colorsys.hsv_to_rgb((hue + stop * 0.6) % 1, 0.5, 1.0)
            fill.add_color_stop_rgba(stop, r, g, b, alpha)
        cr.set_source(fill)
        cr.mask(stencil)

        # A shiny band sweeping across the letters every few seconds.
        sweep = self.PAD + ((elapsed % 3.2) / 3.2) * (tw * 2.2) - tw * 0.6
        shine = cairo.LinearGradient(sweep - th, self.PAD, sweep + th, h - self.PAD)
        shine.add_color_stop_rgba(0.0, 1, 1, 1, 0)
        shine.add_color_stop_rgba(0.5, 1, 1, 1, 0.75 * alpha)
        shine.add_color_stop_rgba(1.0, 1, 1, 1, 0)
        cr.set_source(shine)
        cr.mask(stencil)

        # Top highlight: a glossy candy look.
        gloss = cairo.LinearGradient(0, self.PAD, 0, self.PAD + th * 0.6)
        gloss.add_color_stop_rgba(0, 1, 1, 1, 0.45 * alpha)
        gloss.add_color_stop_rgba(1, 1, 1, 1, 0)
        cr.set_source(gloss)
        cr.mask(stencil)

        # Thin bright rim.
        cr.set_source(image(self.rim))
        cr.paint_with_alpha(alpha)
        cr.restore()

        # Glints around the title.
        cr.save()
        cr.set_operator(cairo.OPERATOR_ADD)
        for g in self.glints:
            s = g.strength() * fade
            if s <= 0.01:
                continue
            r, gg, b = g.color
            cr.set_source_rgba(r, gg, b, 0.25 * s)
            cr.arc(g.x, g.y, g.size * 0.45 * s, 0, math.tau)
            cr.fill()
            star_path(cr, g.x, g.y, g.size * s, 4, 0.18, g.angle)
            cr.set_source_rgba(r, gg, b, s)
            cr.fill()
        cr.restore()


# --------------------------------------------------
# The show
# --------------------------------------------------


class Show:
    def __init__(self, seconds, title):
        self.seconds = seconds
        self.title = title
        self.confetti = []
        self.rockets = []
        self.sparks = []
        self.flashes = []
        self.glints = []
        self.next_cannon = 0.0
        self.next_rocket = 0.4
        self.next_rain = 1.5
        self.next_twinkle = 0.0

    def add_confetti(self, pieces):
        room = MAX_CONFETTI - len(self.confetti)
        if room > 0:
            self.confetti += pieces[:room]

    def add_glint(self, glint):
        if len(self.glints) < MAX_GLINTS:
            self.glints.append(glint)

    def schedule(self, elapsed, width, height):
        finale = elapsed > self.seconds - FINALE_SECONDS
        if elapsed > self.seconds - FADE_SECONDS:
            return

        if elapsed >= self.next_cannon:
            if self.next_cannon == 0.0 or finale:
                self.add_confetti(cannon(width, height, "left", 200))
                self.add_confetti(cannon(width, height, "right", 200))
            else:
                self.add_confetti(cannon(width, height, random.choice(("left", "right")), 150))
            self.next_cannon = elapsed + (2.5 if finale else random.uniform(7, 13))

        if elapsed >= self.next_rain:
            self.add_confetti(rain(width, 6))
            self.next_rain = elapsed + 0.4

        if elapsed >= self.next_twinkle:
            # Stars twinkling all over the screen.
            self.add_glint(Glint(random.uniform(0, width), random.uniform(0, height),
                                 random.uniform(6, 16), random.uniform(0.6, 1.4),
                                 random.choice((WHITE, WHITE, GOLD) + tuple(COLORS[4:]))))
            self.next_twinkle = elapsed + random.uniform(0.04, 0.12)

        if elapsed >= self.next_rocket:
            if finale:
                for _ in range(random.randint(3, 5)):
                    self.rockets.append(launch(width, height))
                self.next_rocket = elapsed + random.uniform(0.35, 0.7)
            elif random.random() < 0.12:
                # A salvo: rockets across the sky, one after another.
                kind = random.choice(("peony", "ring", "willow", "glitter"))
                for i in range(5):
                    rocket = launch(width, height, kind, x=width * (0.15 + 0.175 * i))
                    rocket.fuse += i * 0.12
                    self.rockets.append(rocket)
                self.next_rocket = elapsed + random.uniform(2.0, 3.0)
            else:
                self.rockets.append(launch(width, height))
                self.next_rocket = elapsed + random.uniform(0.5, 1.4)

    def step(self, dt, elapsed, width, height):
        self.schedule(elapsed, width, height)
        self.title.step(dt, elapsed, width, height, elapsed < self.seconds - FADE_SECONDS)
        gravity = height * 1.1

        for p in self.confetti:
            p.step(dt, gravity)
        self.confetti = [p for p in self.confetti
                         if p.y < height + 40 and -80 < p.x < width + 80]

        live_rockets = []
        for r in self.rockets:
            r.trail.append((r.x, r.y))
            del r.trail[:-10]
            r.vy += height * 0.55 * dt
            r.x += r.vx * dt
            r.y += r.vy * dt
            r.fuse -= dt
            if random.random() < 0.5:
                self.add_glint(Glint(r.x + random.uniform(-3, 3), r.y + random.uniform(0, 12),
                                     random.uniform(3, 6), 0.35, GOLD))
            if r.fuse <= 0:
                room = MAX_SPARKS - len(self.sparks)
                if room > 0:
                    self.sparks += explode(r, height)[:room]
                self.flashes.append(Flash(r.x, r.y, height * 0.14, r.color))
            else:
                live_rockets.append(r)
        self.rockets = live_rockets

        extra = []
        for s in self.sparks:
            s.step(dt, height * 0.35)
            if s.crackle and s.life < s.max_life * 0.35:
                s.crackle = False
                for _ in range(3):
                    a = random.uniform(0, math.tau)
                    extra.append(Spark(s.x, s.y, math.cos(a) * 60, math.sin(a) * 60,
                                       WHITE, 0.25, width=1.4, twinkle=True))
            if s.glitter and random.random() < 6 * dt:
                self.add_glint(Glint(s.x, s.y, random.uniform(4, 9),
                                     random.uniform(0.3, 0.6), random.choice((WHITE, GOLD, s.color))))
        self.sparks = [s for s in self.sparks if s.life > 0 and s.y < height + 20]
        self.sparks += extra[:max(0, MAX_SPARKS - len(self.sparks))]

        for f in self.flashes:
            f.life -= dt
        self.flashes = [f for f in self.flashes if f.life > 0]

        for g in self.glints:
            g.life -= dt
            g.angle += g.spin * dt
        self.glints = [g for g in self.glints if g.life > 0]

    def draw(self, cr, width, height, elapsed, fade):
        import cairo

        cr.set_line_cap(cairo.LINE_CAP_ROUND)

        # Light adds up: overlapping sparks get brighter, like real fireworks.
        cr.set_operator(cairo.OPERATOR_ADD)

        for f in self.flashes:
            k = f.life / 0.3
            r, g, b = f.color
            glow = cairo.RadialGradient(f.x, f.y, 0, f.x, f.y, f.radius * (1.4 - 0.4 * k))
            glow.add_color_stop_rgba(0, 1, 1, 1, 0.55 * k * fade)
            glow.add_color_stop_rgba(0.3, r, g, b, 0.25 * k * fade)
            glow.add_color_stop_rgba(1, r, g, b, 0)
            cr.set_source(glow)
            cr.arc(f.x, f.y, f.radius * 1.4, 0, math.tau)
            cr.fill()

        # Rockets: a fading trail and a bright head.
        for r in self.rockets:
            for i in range(1, len(r.trail)):
                a = i / len(r.trail)
                cr.set_source_rgba(1.0, 0.8, 0.5, a * 0.6 * fade)
                cr.set_line_width(1.5 + a * 2)
                cr.move_to(*r.trail[i - 1])
                cr.line_to(*r.trail[i])
                cr.stroke()
            cr.set_source_rgba(1, 0.9, 0.7, 0.35 * fade)
            cr.arc(r.x, r.y, 7, 0, math.tau)
            cr.fill()
            cr.set_source_rgba(1, 1, 0.95, fade)
            cr.arc(r.x, r.y, 2.5, 0, math.tau)
            cr.fill()

        # Sparks: a soft glow streak under a bright core streak.
        for s in self.sparks:
            alpha = max(0.0, s.life / s.max_life) ** 0.8
            if s.twinkle and random.random() < 0.4:
                alpha *= 0.15
            r, g, b = s.color
            x0, y0 = s.px - (s.x - s.px) * 2, s.py - (s.y - s.py) * 2
            if alpha > 0.45:
                cr.set_source_rgba(r, g, b, alpha * 0.22 * fade)
                cr.set_line_width(s.width * 3.2)
                cr.move_to(x0, y0)
                cr.line_to(s.x, s.y)
                cr.stroke()
            cr.set_source_rgba(min(1, r + 0.25), min(1, g + 0.25), min(1, b + 0.25), alpha * fade)
            cr.set_line_width(s.width)
            cr.move_to(x0, y0)
            cr.line_to(s.x, s.y)
            cr.stroke()

        # Twinkles and glitter.
        for g in self.glints:
            s = g.strength() * fade
            if s <= 0.02:
                continue
            r, gg, b = g.color
            star_path(cr, g.x, g.y, g.size * s, 4, 0.2, g.angle)
            cr.set_source_rgba(r, gg, b, s)
            cr.fill()

        cr.set_operator(cairo.OPERATOR_OVER)

        # Confetti.
        for p in self.confetti:
            if p.y < -50:
                continue
            r, g, b = p.color
            face = abs(math.cos(p.flip))
            shade = 0.72 + 0.28 * face
            r, g, b = r * shade, g * shade, b * shade
            if p.foil and face > 0.9:
                # Catching the light: blend towards white.
                k = (face - 0.9) * 10
                r, g, b = r + (1 - r) * k, g + (1 - g) * k, b + (1 - b) * k
            cr.save()
            cr.translate(p.x, p.y)
            cr.rotate(p.angle)
            # Fake 3D tumble: squash one axis by the flip phase.
            cr.scale(1.0, max(0.08, face))
            cr.set_source_rgba(r, g, b, fade)
            if p.shape == "circle":
                cr.arc(0, 0, p.h * 0.7, 0, math.tau)
                cr.fill()
            elif p.shape == "ribbon":
                cr.set_line_width(p.h * 0.45)
                cr.move_to(-p.w, 0)
                cr.curve_to(-p.w / 3, -p.h, p.w / 3, p.h, p.w, 0)
                cr.stroke()
            elif p.shape == "star":
                star_path(cr, 0, 0, p.w * 0.6, 5, 0.45)
                cr.fill()
            else:
                cr.rectangle(-p.w / 2, -p.h / 2, p.w, p.h)
                cr.fill()
            cr.restore()

        # The title on top of everything.
        self.title.draw(cr, width, height, elapsed, fade)


# --------------------------------------------------
# Desktop overlay (GTK 4)
# --------------------------------------------------


def hyprland_rule() -> bool:
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or not shutil.which("hyprctl"):
        return False
    try:
        result = subprocess.run(["hyprctl", "eval", HYPRLAND_RULE],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def hyprland_monitor_size() -> tuple[int, int] | None:
    """Logical size of Hyprland's focused monitor (the one we open on)."""

    try:
        result = subprocess.run(["hyprctl", "monitors", "-j"],
                                capture_output=True, text=True, timeout=5)
        for monitor in json.loads(result.stdout):
            if monitor.get("focused"):
                scale = monitor.get("scale") or 1
                width, height = monitor["width"] / scale, monitor["height"] / scale
                if monitor.get("transform", 0) % 2:  # rotated 90/270 degrees
                    width, height = height, width
                return round(width), round(height)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        pass
    return None


def run_overlay(seconds: float, text: str) -> bool:
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return False

    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib, Gtk
        import cairo
    except (ImportError, ValueError):
        return False

    GLib.set_prgname(APP_ID)
    GLib.set_application_name("Kinesis confetti")
    family = load_title_font()  # before GTK/Pango start using fontconfig
    on_hyprland = hyprland_rule()

    if not Gtk.init_check():
        return False

    css = Gtk.CssProvider()
    css.load_from_data(b"window, window.background { background: transparent; box-shadow: none; }")
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    loop = GLib.MainLoop()
    window = Gtk.Window(title="Kinesis confetti", decorated=False, resizable=False)
    window.set_can_focus(False)
    area = Gtk.DrawingArea(can_target=False)
    window.set_child(area)

    show = Show(seconds, Title(text, family))
    clock = {"start": None, "last": None}

    def draw(_area, cr, width, height):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        elapsed = 0 if clock["start"] is None else time.monotonic() - clock["start"]
        fade = max(0.0, min(1.0, (seconds - elapsed) / FADE_SECONDS))
        show.draw(cr, width, height, elapsed, fade)

    area.set_draw_func(draw)

    def tick(widget, _frame_clock):
        now = time.monotonic()
        width, height = widget.get_width(), widget.get_height()
        if width <= 1 or height <= 1:
            return GLib.SOURCE_CONTINUE

        if clock["start"] is None:
            clock["start"] = clock["last"] = now

        # 60 fps is plenty; high-refresh screens (144/165 Hz) would otherwise
        # make every frame cost 2-3x the CPU for no visible gain.
        if clock["last"] != clock["start"] and now - clock["last"] < 1 / 62:
            return GLib.SOURCE_CONTINUE

        elapsed = now - clock["start"]
        dt = min(now - clock["last"], 1 / 30)
        clock["last"] = now

        show.step(dt, elapsed, width, height)
        widget.queue_draw()

        if elapsed > seconds:
            loop.quit()
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def make_click_through(_window):
        surface = window.get_surface()
        if surface is not None:
            # An empty input region: every click goes to the window below.
            surface.set_input_region(cairo.Region())

    def stop(*_args):
        loop.quit()
        return GLib.SOURCE_REMOVE

    window.connect("realize", make_click_through)
    window.connect("close-request", lambda *_: (loop.quit(), False)[1])
    area.add_tick_callback(tick)

    # Ctrl+C in the terminal (or kill) ends the show cleanly.
    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix
        signal_add = GLibUnix.signal_add
    except (ImportError, ValueError):  # older PyGObject
        signal_add = GLib.unix_signal_add
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal_add(GLib.PRIORITY_HIGH, sig, stop)

    size = hyprland_monitor_size() if on_hyprland else None
    if size:
        # Floating windows keep the size they ask for; a screen-sized window
        # that gets centred ends up exactly over the screen.
        window.set_default_size(*size)
    else:
        window.fullscreen()

    window.present()
    GLib.timeout_add_seconds(int(seconds) + 15, stop)  # hard stop, whatever happens

    try:
        loop.run()
    finally:
        window.destroy()
    return True


# --------------------------------------------------
# Terminal fallback
# --------------------------------------------------


def run_terminal(seconds: float, text: str) -> None:
    message = f" ✨ {text or 'yay!'} ✨ "
    if not sys.stdout.isatty():
        print(f"\U0001F389 {text or 'yay!'}")
        return

    cols, rows = shutil.get_terminal_size((80, 24))
    glyphs = "*+x%#@o~✦✧"
    palette = [203, 209, 221, 114, 117, 75, 177, 218, 231]
    drops = [[random.uniform(0, cols - 1), random.uniform(-rows, 0),
              random.uniform(6, 14), random.choice(glyphs), random.choice(palette)]
             for _ in range(cols * 2)]

    out = sys.stdout
    out.write("\033[?25l\033[?1049h")  # hide cursor, alternate screen
    try:
        start = last = time.monotonic()
        while time.monotonic() < start + seconds:
            now = time.monotonic()
            dt, last = now - last, now
            frame = ["\033[H\033[2J"]
            for d in drops:
                d[1] += d[2] * dt
                d[0] += random.uniform(-0.6, 0.6)
                if d[1] >= rows:
                    d[1] = random.uniform(-4, 0)
                x, y = int(d[0]) % cols, int(d[1])
                if 0 <= y < rows:
                    frame.append(f"\033[{y + 1};{x + 1}H\033[38;5;{d[4]}m{d[3]}")
            colour = palette[int((now - start) * 4) % len(palette)]
            frame.append(f"\033[{rows // 2};{max(1, (cols - len(message)) // 2)}H"
                         f"\033[1;30;48;5;{colour}m{message}\033[0m")
            out.write("".join(frame))
            out.flush()
            time.sleep(1 / 30)
    except KeyboardInterrupt:
        pass
    finally:
        out.write("\033[0m\033[?1049l\033[?25h")
        out.flush()


def option(args: list[str], name: str) -> str | None:
    for i, arg in enumerate(args):
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
        if arg == name and i + 1 < len(args):
            return args[i + 1]
    return None


def main() -> int:
    args = sys.argv[1:]

    seconds = float(DEFAULT_SECONDS)
    value = option(args, "--seconds")
    if value is not None:
        try:
            seconds = float(value)
        except ValueError:
            sys.exit(f"kinesisctl yay: --seconds needs a number, not {value!r}")
        if not 1 <= seconds <= 3600:
            sys.exit("kinesisctl yay: --seconds must be between 1 and 3600")

    text = option(args, "--text")
    text = DEFAULT_TEXT if text is None else text.strip()[:40]

    if "--terminal" not in args:
        minutes, rest = divmod(int(seconds), 60)
        length = (f"{minutes} min" + (f" {rest} s" if rest else "")) if minutes else f"{rest} s"
        if sys.stdout.isatty():
            print(f"\U0001F389 {text or 'yay!'} Confetti and fireworks for {length}. Ctrl+C stops it.")
        if run_overlay(seconds, text):
            return 0

    # The terminal show stays short unless asked for.
    run_terminal(seconds if value is not None else 3.0, text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
