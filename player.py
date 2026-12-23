"""
On-screen player for the voice queue (voiced.py): a floating capsule that opens into a panel.

Look: MadeFire "Ember Capsule" (obsidian glass pill, ember orb) with the glowing edges of "Forge"
(amber hairline, a breathing amber rim while a reply is speaking). Fonts: Outfit, DM Sans and
JetBrains Mono, bundled in fonts/ and loaded privately for this process only.

Speed: everything is drawn on one Canvas (no widget per row), the 4 Hz state poll only touches items
whose values changed, and the frame timer runs only while something moves. The old Tk player rebuilt
every history row whenever a background run was logged, which froze it for a second or two each time.

Three sizes:
  capsule  one line: who is speaking, what about, how far; badge for calls waiting on you
  panel    the full summary, scrubbing, and your calls (pick an option, or type another / ask)
  library  panel plus up next and the last 7 days, each replayable
"""

from __future__ import annotations

import math
import os
import re
import sys
import threading
import time
from pathlib import Path

from voiced import (SKIPPED, active_sessions, answers_with_note, call_decisions, combined_answer, data_dir,
                    decisions_of, thread_title, write_failed)

HANG_S = 3.0  # the UI thread missed its heartbeat this long: write every thread's stack to the data folder


def sent_label(call: dict) -> str:
    """How far a picked answer got: queued for the watcher, passed on, or only copied ('' = nothing picked)."""
    if call.get("sent_answer"):
        return "DELIVERED TO PROJECT" if call.get("relayed_at") else "WAITING FOR RELAY"
    return "COPIED: PASTE IT THERE" if call.get("copied_answer") else ""


_HERE = Path(__file__).resolve().parent

KEY = "#020203"  # window transparency key: never used for anything drawn
CARD, CARD_HI, HOVER, HAIR = "#121214", "#1a1a1d", "#1d1d21", "#29292e"
FG, BODY, MUTED, FAINT = "#f7f7f7", "#e2e2e6", "#8e8f92", "#7c7d83"
AMBER, EMBER, BRONZE, COOLED = "#F59E0B", "#FBBF24", "#D97706", "#EA580C"
OBSIDIAN = "#0b0b0d"
INK = (255, 255, 255)                          # faint outlines and hover washes are this colour at low alpha
GLOW_WARM, GLOW_COOL = (245, 158, 11), (20, 184, 166)  # the card's ambient light
ACC, ACC_HI, ACC_INK, ACC_RGB = ("#F59E0B", "#EA580C"), ("#FBBF24", "#F59E0B"), "#0b0b0d", (245, 158, 11)  # filled buttons
SW_KNOB = "#fffaf0"
# only a theme with its own badge and orb colours sets these
CHIP = None                                    # option pills and quiet badges: (fill, text, outline)
ORB_FIRE, ORB_INK = ((234, 88, 12), (245, 158, 11), (253, 214, 110)), "#0b0b0d"  # the orb, rim to heart; its glyph
LINE = None                                    # progress, sliders and rules, where ACC[0] is too pale (None = ACC[0])
OPTIONAL = dict(CHIP=CHIP, ORB_FIRE=ORB_FIRE, ORB_INK=ORB_INK, LINE=LINE)
ORB_GLASS = (32, 27, 22)                       # the idle orb's dark glass

# Themes set the card, text, hairline and ambient light. The pulse colour is its own setting.
# EMBER doubles as accent text (values, eyebrows), so a light theme darkens it. Faint text is >= 4.5:1.
THEMES = {
    "ember": dict(CARD="#121214", CARD_HI="#1a1a1d", HOVER="#1d1d21", HAIR="#29292e", FG="#f7f7f7",
                  BODY="#e2e2e6", MUTED="#8e8f92", FAINT="#7c7d83", EMBER="#FBBF24", INK=(255, 255, 255),
                  GLOW_WARM=(245, 158, 11), GLOW_COOL=(20, 184, 166), ORB_GLASS=(32, 27, 22),
                  ACC=("#F59E0B", "#EA580C"), ACC_HI=("#FBBF24", "#F59E0B"), ACC_INK="#0b0b0d", ACC_RGB=(245, 158, 11), SW_KNOB="#fffaf0"),
    "graphite": dict(CARD="#161616", CARD_HI="#1f1f1f", HOVER="#242424", HAIR="#2e2e2e", FG="#fafafa",
                     BODY="#e5e5e5", MUTED="#a3a3a3", FAINT="#8a8a8a", EMBER="#f5f5f5", INK=(255, 255, 255),
                     GLOW_WARM=(255, 255, 255), GLOW_COOL=(160, 160, 160), ORB_GLASS=(30, 30, 30),
                     ACC=("#f5f5f5", "#cfcfcf"), ACC_HI=("#ffffff", "#e5e5e5"), ACC_INK="#111111", ACC_RGB=(229, 229, 229), SW_KNOB="#141414"),
    "midnight": dict(CARD="#0d1424", CARD_HI="#131c30", HOVER="#18223a", HAIR="#23304a", FG="#f1f5f9",
                     BODY="#dbe4f0", MUTED="#94a3b8", FAINT="#7d8aa0", EMBER="#93c5fd", INK=(255, 255, 255),
                     GLOW_WARM=(59, 130, 246), GLOW_COOL=(14, 165, 233), ORB_GLASS=(17, 26, 46),
                     ACC=("#60a5fa", "#3b82f6"), ACC_HI=("#93c5fd", "#60a5fa"), ACC_INK="#0b1220", ACC_RGB=(96, 165, 250), SW_KNOB="#f8fafc"),
    # MadeFire design system v5, Paper: a paper sheet (SHEETS) with a copper foil edge. Ink, never black;
    # Flame Paper for text, Flame for fills. CARD is the base colour drawn behind and around the sheet.
    "daylight": dict(CARD="#F9F4EC", CARD_HI="#FFFBF5", HOVER="#EFE6DA", HAIR="#D8D1CA", FG="#1A1418",
                     BODY="#1A1418", MUTED="#5E5560", FAINT="#6B6069", EMBER="#B8320C", INK=(26, 20, 24),
                     GLOW_WARM=(255, 107, 44), GLOW_COOL=(240, 180, 136), ORB_GLASS=(255, 251, 245),
                     ACC=("#FFB25B", "#FF6B2C"), ACC_HI=("#FFC678", "#FF8A47"), ACC_INK="#1A0904", ACC_RGB=(194, 55, 15), SW_KNOB="#1A1418",
                     CHIP=("#FFFBF5", "#1A1418", "#C6BFB9"), LINE="#E2531A"),
    # MadeFire design system v5 "Night and Flame": Night, Dusk, Smoke, Ember Ash; Bone text, Ash muted; flame gradient
    "madefire": dict(CARD="#1A151F", CARD_HI="#211A29", HOVER="#2A2130", HAIR="#352F38", FG="#F4EDE6",
                     BODY="#E4DCD5", MUTED="#B3A8A1", FAINT="#978C94", EMBER="#FFB25B", INK=(244, 237, 230),
                     GLOW_WARM=(255, 107, 44), GLOW_COOL=(194, 55, 15), ORB_GLASS=(17, 13, 24),
                     ACC=("#FFB25B", "#FF6B2C"), ACC_HI=("#FFC678", "#FF8A47"), ACC_INK="#1A0904", ACC_RGB=(255, 107, 44), SW_KNOB="#110D18"),
}
THEME_FONTS = {  # bundled OFL fonts first (fonts/), Windows fonts as fallback if a file is missing
    "ember": (("VQ Outfit Bold",), ("VQ Outfit Semibold",), ("VQ DM Sans",), ("VQ DM Sans Medium",),
              ("VQ JetBrains Mono",)),
    "graphite": (("VQ Inter Bold", "Segoe UI Variable Display Semib", "Segoe UI Semibold"),
                 ("VQ Inter Semibold", "Segoe UI Variable Display Semib", "Segoe UI Semibold"),
                 ("VQ Inter", "Segoe UI Variable Text", "Segoe UI"),
                 ("VQ Inter Medium", "Segoe UI Variable Text Semibold", "Segoe UI Semibold"),
                 ("VQ JetBrains Mono", "Cascadia Mono", "Consolas")),
    "midnight": (("VQ Space Grotesk Bold", "Bahnschrift SemiBold"), ("VQ Space Grotesk Medium", "Bahnschrift SemiBold"),
                 ("VQ Inter", "Segoe UI Variable Text", "Segoe UI"),
                 ("VQ Inter Medium", "Segoe UI Variable Text Semibold", "Segoe UI Semibold"),
                 ("VQ JetBrains Mono", "Cascadia Mono", "Consolas")),
    "daylight": (("VQ Outfit Medium",), ("VQ Outfit Medium",), ("VQ DM Sans",), ("VQ DM Sans Medium",), ("VQ JetBrains Mono",)),
    "madefire": (("VQ Outfit Medium",), ("VQ Outfit Medium",), ("VQ DM Sans",), ("VQ DM Sans Medium",),
                 ("VQ JetBrains Mono",)),  # v5 type: Outfit headings, DM Sans body, JetBrains Mono
}
# (headings, body): Inter, Space Grotesk and Fraunces run wider than Outfit/DM Sans at the same size, so a step
# smaller keeps the layout's metrics (no new truncation at Narrow + L)
V5 = ("daylight", "madefire")  # v5 type: tracked mono eyebrows; the question is the sheet's Fraunces statement
THEME_FONT_SCALE = {"graphite": (0.95, 0.95), "midnight": (0.95, 0.95)}
THEME_NAMES = {"ember": "Ember", "graphite": "Graphite", "midnight": "Midnight", "daylight": "Daylight", "madefire": "MadeFire"}

# The card's paper: top-left colour to bottom-right colour, soft lights (rgb, peak, centre x, y, radius x, y as
# parts of the card), then a texture tile (assets/, 2x; linen multiplies, grain lies on top). Two looks per
# theme; SHEET_LOOK picks one.
SHEET_LOOKS = {
    "madefire": {
        "A": dict(top=(7, 6, 11), bottom=(17, 13, 24), diag=True, tile="grain", px=240,
                  lights=(((255, 107, 44), 0.16, 0, 1, 0.62, 0.48), ((255, 178, 91), 0.04, 1, 0, 0.455, 0.3575))),
        "B": dict(top=(7, 6, 11), bottom=(17, 13, 24), diag=True, tile=None, px=240,
                  lights=(((255, 107, 44), 0.24, 0.1, 0.95, 0.75, 0.55), ((232, 71, 26), 0.08, 0, 1, 0.35, 0.3))),
    },
    "daylight": {
        "A": dict(top=(251, 247, 241), bottom=(239, 230, 218), diag=True, tile="grain", px=240,
                  lights=(((255, 107, 44), 0.08, 0, 1, 0.62, 0.48),)),
        "B": dict(top=(251, 247, 241), bottom=(239, 230, 218), diag=True, tile=None, px=200,
                  lights=(((255, 107, 44), 0.12, 0.1, 0.95, 0.75, 0.55), ((255, 178, 91), 0.06, 1, 0, 0.45, 0.35))),
    },
}
SHEET_LOOK = "A"
SHEETS = {name: looks[SHEET_LOOK] for name, looks in SHEET_LOOKS.items()}
FOIL = ((0, (169, 80, 42)), (0.18, (201, 104, 58)), (0.32, (226, 154, 104)), (0.42, (240, 180, 136)), (0.5, (255, 230, 202)),
        (0.58, (240, 180, 136)), (0.68, (226, 154, 104)), (0.82, (201, 104, 58)), (1, (169, 80, 42)))
RADIAL = 181                                   # Pillow's radial_gradient at the middle of an edge (255 is its corner)
FOIL_PX, FOIL_EDGE = 600, 1.5                  # the copper band repeats; its bright point follows the pointer
SPOT_REACH, SPOT_RIM, SPOT_HI = 520, 264, 165  # px radii (v5 spotlight)
SPOT_SLOW_MS, SPOT_SLOW_RUN = 50, 3  # this many frames in a row over this: the pointer light turns itself off
SPOT_REARM_S = 10  # ...and comes back after this long, so one busy moment does not turn it off for good

# Spotlight and shimmer. Themes in FX have their own light; the others use their accent when the setting says "all".
# rim, hi: the ring inside the edge, then white as an overlay. ig: while speaking the title flashes the first colour,
# cools to the second. (No wash and no text sheen: each repainted most of the canvas, and per-letter text jittered.)
FX = {
    "madefire": dict(rim=((247, 128, 59), 0.75), hi=0.32, ig=("#FFE7C2", "#FFB25B"), art=0.4,
                     glows=(((255, 107, 44), 0.05), ((232, 71, 26), 0.04), ((194, 55, 15), 0.03), ((255, 178, 91), 0.02))),
    "daylight": dict(rim=((247, 128, 59), 0.6), hi=0.18, ig=("#E8471A", "#B8320C"), art=0.25, glows=()),
}
DRIFT = ((26, 0.22, 0.12, 0.28, 0.20), (38, 0.80, 0.30, -0.26, 0.24), (51, 0.35, 0.85, 0.30, -0.22),
         (44, 0.75, 0.80, -0.20, -0.26))  # per glow: period s, start x, start y, drift x, drift y (of the panel)


def fx_of(theme: str, setting: str):
    """The theme's light, or None when the setting turns it off there."""
    if setting == "off" or (setting != "all" and theme not in FX):
        return None
    a = ACC_RGB
    return FX.get(theme) or dict(rim=(a, 0.75), hi=0.32, ig=(EMBER, EMBER), art=0.3,
                                 glows=((a, 0.07), (a, 0.05), (a, 0.04), (a, 0.04)))


IGNITE = 6.0  # seconds a title's cycle takes: each letter catches 55 ms after the one before, cools, then all rest


def ignite(i: int, t: float, fg: str, ig: tuple):
    """Letter i's colour at time t of the ignite cycle, or None while it rests."""
    k = ((t - 0.4 - i * 0.055) % IGNITE) / IGNITE
    if k >= 0.22:
        return None
    return (mix(fg, ig[0], k / 0.03) if k < 0.03 else mix(ig[0], ig[1], (k - 0.03) / 0.06) if k < 0.09
            else mix(ig[1], fg, (k - 0.09) / 0.13))


def drift_at(i: int, t: float) -> tuple:
    """Glow i's centre at time t, as fractions of the panel: out and back, ease-in-out."""
    period, x, y, dx, dy = DRIFT[i]
    k = 0.5 - 0.5 * math.cos(math.pi * t / period)
    return x + dx * k, y + dy * k


def apply_theme(name: str) -> None:
    """Point the colour names at a theme. Everything reads them when it draws, so a rebuild repaints all."""
    globals().update({**OPTIONAL, **(THEMES.get(name) or THEMES["ember"])})
EDGE_HOT = "#8a5410"  # rim colour at the top of a breath

W = 384           # logical px
CAP_H = 64
PAD = 22
R_PANEL = 22
ORB = 46
LIST_MAX = 300
BREATH = 2.6      # seconds per breath while speaking
LEVELS = 12       # pre-rendered glow levels

GLYPHS = {  # Segoe Fluent Icons on Windows, plain symbols elsewhere
    "play": ("", "▶"), "pause": ("", "❚❚"), "next": ("", "⏭"),
    "volume": ("", "♪"), "mute": ("", "✕"), "down": ("", "⌄"),
    "up": ("", "⌃"), "close": ("", "✕"), "send": ("", "➤"),
    "left": ("", "‹"), "right": ("", "›"),
    "gear": ("\ue713", "\u2699"), "mini": ("\ue921", "\u2013"),
}
STATUS_TAGS = {"not spoken: headless run": "background", "not spoken: muted": "muted",
               "not spoken: project muted": "project muted", "not spoken: do not disturb": "do not disturb",
               "not spoken: nothing to say": "no update", "not spoken: grouped": "grouped", "not spoken: found waiting": "waiting",
               "not spoken: project session": "project session",
               "skipped": "skipped", "cleared": "cleared", "removed": "removed"}
BACKGROUND = ("not spoken: headless run", "not spoken: grouped", "not spoken: nothing to say")


# ---------------------------------------------------------------- small helpers
def _rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(rgb)


def mix(a: str, b: str, t: float) -> str:
    t = min(1.0, max(0.0, t))
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(_rgb(a), _rgb(b)))


def bezier(x1: float, y1: float, x2: float, y2: float):
    """A CSS cubic-bezier easing as a function of t in [0, 1]."""
    def at(a, b, u):
        return 3 * a * u * (1 - u) ** 2 + 3 * b * u * u * (1 - u) + u ** 3

    def f(t: float) -> float:
        if t <= 0 or t >= 1:
            return min(1.0, max(0.0, t))
        lo, hi = 0.0, 1.0
        for _ in range(22):                           # solve x(u) = t by bisection
            mid = (lo + hi) / 2
            if at(x1, x2, mid) < t:
                lo = mid
            else:
                hi = mid
        return at(y1, y2, (lo + hi) / 2)
    return f


ease_out = bezier(0.23, 1, 0.32, 1)        # enters, presses, anything that answers the user
ease_in_out = bezier(0.77, 0, 0.175, 1)    # things moving on screen


def when(ts: float) -> str:
    return time.strftime("%I:%M %p", time.localtime(ts)).lstrip("0")


def day_label(ts: float) -> str:
    d, today = time.localtime(ts), time.localtime()
    days = (time.mktime(today[:3] + (0, 0, 0, 0, 0, -1)) - time.mktime(d[:3] + (0, 0, 0, 0, 0, -1))) / 86400
    if days < 0.5:
        return "Today"
    if days < 1.5:
        return "Yesterday"
    return time.strftime("%A, %b %d", d).replace(" 0", " ")


def clock(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def load_fonts() -> None:
    """Bundled fonts, visible to this process only (nothing is installed)."""
    if sys.platform != "win32":
        return
    import ctypes
    for f in sorted((_HERE / "fonts").glob("*.ttf")):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(str(f), 0x10, 0)  # FR_PRIVATE
        except Exception:
            pass


# ---------------------------------------------------------------- pre-rendered art (Pillow)
class Art:
    SS = 4  # supersampling for smooth edges

    def __init__(self, S: float):
        from PIL import Image, ImageDraw, ImageFilter, ImageTk
        self.I, self.D, self.F, self.TK = Image, ImageDraw, ImageFilter, ImageTk
        self.S = S
        self._cache: dict = {}

    def p(self, n: float) -> int:
        return max(1, int(round(n * self.S)))

    def _down(self, im, w, h):
        return im.convert("RGBa").resize((w, h), self.I.LANCZOS).convert("RGBA")

    def get(self, key, make):
        ph = self._cache.get(key)
        if ph is None:
            ph = self._cache[key] = self.TK.PhotoImage(make())
        return ph

    @staticmethod
    def mul(a, b):
        from PIL import ImageChops
        return ImageChops.multiply(a, b)

    @staticmethod
    def _rgba(c: str, a: int = 255):
        return (*_rgb(c), a)

    # the ember orb, at a glow level 0..1; dim = idle
    def orb(self, level: float, dim: bool = False):
        return self.get(("orb", round(level, 3), dim), lambda: self.orb_pil(level, dim))

    def orb_pil(self, level: float, dim: bool = False):
        level = round(level, 2)                       # bounded cache: 101 levels at most
        key = ("orb_pil", level, dim)
        if key in self._cache:
            return self._cache[key]

        def make():
            I, D, F, SS = self.I, self.D, self.F, self.SS
            d, g = self.p(ORB), self.p(18)
            size = d + 2 * g
            out = I.new("RGBA", (size, size), (0, 0, 0, 0))
            halo = I.new("RGBA", (size, size), (0, 0, 0, 0))
            if dim:  # idle: dark glass with an amber rim; the glyph carries the colour
                n = d * SS
                ball = I.new("RGBA", (n, n), (0, 0, 0, 0))
                dr = D.Draw(ball)
                dr.ellipse((0, 0, n - 1, n - 1), fill=(*ORB_FIRE[1], 130))
                k = int(SS * 1.5)
                dr.ellipse((k, k, n - 1 - k, n - 1 - k), fill=(*ORB_GLASS, 255))
                out.alpha_composite(self._down(ball, d, d), (g, g))
                return out
            a = int(70 + 120 * level)
            D.Draw(halo).ellipse((g - self.p(3), g - self.p(3), g + d + self.p(3), g + d + self.p(3)),
                                 fill=(*ORB_FIRE[1], a))
            out.alpha_composite(halo.filter(F.GaussianBlur(g / 2.4)))
            n = d * SS
            ball = I.new("RGBA", (n, n), (0, 0, 0, 0))
            dr = D.Draw(ball)
            stops = ([(0, (92, 52, 14)), (0.6, (138, 84, 16)), (1, (176, 116, 30))] if dim else
                     list(zip((0, 0.55, 1), ORB_FIRE)))
            hx, hy = n * 0.36, n * 0.30
            steps = 56
            for i in range(steps):
                t = i / (steps - 1)
                r = (n / 2) * (1 - t * 0.92)
                x, y = n / 2 + (hx - n / 2) * t, n / 2 + (hy - n / 2) * t
                for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
                    if t0 <= t <= t1:
                        k = (t - t0) / (t1 - t0)
                        col = tuple(round(u + (v - u) * k) for u, v in zip(c0, c1))
                        break
                dr.ellipse((x - r, y - r, x + r, y + r), fill=(*col, 255))
            out.alpha_composite(self._down(ball, d, d), (g, g))
            return out
        self._cache[key] = make()
        return self._cache[key]

    def knob(self):
        col, glow = LINE or ACC_HI[0], ACC_RGB

        def make():
            I, D, F = self.I, self.D, self.F
            d, g = self.p(11), self.p(8)
            size = d + 2 * g
            out = I.new("RGBA", (size, size), (0, 0, 0, 0))
            halo = I.new("RGBA", (size, size), (0, 0, 0, 0))
            D.Draw(halo).ellipse((g, g, g + d, g + d), fill=(*glow, 200))
            out.alpha_composite(halo.filter(F.GaussianBlur(g / 2)))
            n = d * self.SS
            ball = I.new("RGBA", (n, n), (0, 0, 0, 0))
            D.Draw(ball).ellipse((0, 0, n - 1, n - 1), fill=self._rgba(col))
            out.alpha_composite(self._down(ball, d, d), (g, g))
            return out
        return self.get(("knob", col), make)

    def circle(self, d: float, fill=None, outline=None):
        def make():
            I, D, SS = self.I, self.D, self.SS
            dp = self.p(d)
            n = dp * SS
            im = I.new("RGBA", (n, n), (0, 0, 0, 0))
            dr = D.Draw(im)
            if outline:
                dr.ellipse((0, 0, n - 1, n - 1), fill=outline)
                dr.ellipse((SS, SS, n - 1 - SS, n - 1 - SS), fill=fill or (0, 0, 0, 0))
            else:
                dr.ellipse((0, 0, n - 1, n - 1), fill=fill)
            return self._down(im, dp, dp)
        return self.get(("circle", d, fill, outline), make)

    def pill(self, w: int, h: int, fill=None, outline=None, grad=None):
        """w, h in device px. grad=(c0, c1) paints a diagonal gradient instead of fill."""
        def make():
            I, D, SS = self.I, self.D, self.SS
            n_w, n_h = w * SS, h * SS
            mask = I.new("L", (n_w, n_h), 0)
            D.Draw(mask).rounded_rectangle((0, 0, n_w - 1, n_h - 1), radius=n_h // 2, fill=255)
            if grad:
                c0, c1 = _rgb(grad[0]), _rgb(grad[1])
                g = I.new("RGBA", (256, 1))
                g.putdata([tuple(round(a + (b - a) * x / 255) for a, b in zip(c0, c1)) + (255,) for x in range(256)])
                body = g.resize((n_w, n_h), I.BILINEAR)
            else:
                body = I.new("RGBA", (n_w, n_h), fill or (0, 0, 0, 0))
            im = I.new("RGBA", (n_w, n_h), (0, 0, 0, 0))
            if outline:
                im.paste(I.new("RGBA", (n_w, n_h), outline), (0, 0), mask)
                inner = I.new("L", (n_w, n_h), 0)
                D.Draw(inner).rounded_rectangle((SS, SS, n_w - 1 - SS, n_h - 1 - SS), radius=n_h // 2 - SS, fill=255)
                im.paste(I.new("RGBA", (n_w, n_h), (0, 0, 0, 0)), (0, 0), inner)
                if fill or grad:
                    im.paste(body, (0, 0), inner)
            else:
                im.paste(body, (0, 0), mask)
            return self._down(im, w, h)
        return self.get(("pill", w, h, fill, outline, grad), make)

    def corners(self, r: int, edge: str, inset: float = 0.0, ring: bool = True):
        """Four corner masks (device px radius r): key colour outside the curve, the rim on it, clear inside.
        The window can only hide pixels by colour key, all or nothing, so the key is binary: a pixel is key
        when under half of it lies inside the curve (inset by `inset` px). A blended key pixel would show as
        a dark fringe. On Windows CornerGlass draws the smooth curve and rim on top, so there is no ring here."""
        def make_all():
            I, D, SS = self.I, self.D, self.SS
            n, m, i = 2 * r * SS, 2 * r, int(round(inset * SS))
            out = I.new("L", (n, n), 255)
            D.Draw(out).ellipse((i, i, n - 1 - i, n - 1 - i), fill=0)
            hole = out.resize((m, m), I.BOX).point(lambda v: 255 if v >= 128 else 0)
            im = I.new("RGBA", (n, n), (0, 0, 0, 0))
            if ring:
                dr = D.Draw(im)
                dr.ellipse((i, i, n - 1 - i, n - 1 - i), fill=self._rgba(edge))
                dr.ellipse((i + SS, i + SS, n - 1 - i - SS, n - 1 - i - SS), fill=(0, 0, 0, 0))
            full = self._down(im, m, m)
            full.paste(I.new("RGBA", (m, m), self._rgba(KEY)), (0, 0), hole)
            return [full.crop(b) for b in ((0, 0, r, r), (r, 0, m, r), (0, r, r, m), (r, r, m, m))]
        key = ("corners", r, edge if ring else None, inset)
        if key not in self._cache:
            self._cache[key] = [self.TK.PhotoImage(c) for c in make_all()]
        return self._cache[key]

    def theme_card(self, w: int, h: int, t: dict, chosen: bool):
        """A theme swatch: its card colour lit by its ambient light, a text line, a ring when chosen."""
        def make():
            I, D, F, SS = self.I, self.D, self.F, self.SS
            n_w, n_h, r = w * SS, h * SS, self.p(10) * SS
            body = I.new("RGBA", (n_w, n_h), self._rgba(t["CARD"]))
            name = next((n for n in SHEETS if THEMES[n] is t), None)
            if name:
                body = self.sheet(name, w, h).resize((n_w, n_h)).convert("RGBA")
            light = I.new("RGBA", (n_w, n_h), (0, 0, 0, 0))
            D.Draw(light).ellipse((n_w * 0.45, -n_h * 0.9, n_w * 1.4, n_h * 0.9), fill=(*t["GLOW_WARM"], 90))
            body.alpha_composite(light.filter(F.GaussianBlur(n_h / 3)))
            D.Draw(body).rounded_rectangle((self.p(10) * SS, self.p(10) * SS, n_w * 0.55, self.p(14) * SS),
                                           radius=self.p(2) * SS, fill=self._rgba(t["MUTED"]))
            mask = I.new("L", (n_w, n_h), 0)
            D.Draw(mask).rounded_rectangle((0, 0, n_w - 1, n_h - 1), radius=r, fill=255)
            im = I.new("RGBA", (n_w, n_h), (0, 0, 0, 0))
            im.paste(body, (0, 0), mask)
            ring = I.new("L", (n_w, n_h), 0)
            k = SS * (2 if chosen else 1)
            D.Draw(ring).rounded_rectangle((0, 0, n_w - 1, n_h - 1), radius=r, fill=255)
            D.Draw(ring).rounded_rectangle((k, k, n_w - 1 - k, n_h - 1 - k), radius=r - k, fill=0)
            im.paste(I.new("RGBA", (n_w, n_h), self._rgba(ACC[0] if chosen else t["HAIR"])), (0, 0), ring)
            return self._down(im, w, h)
        return self.get(("theme_card", w, h, tuple(sorted((k, str(v)) for k, v in t.items())), chosen), make)

    def glow_corners(self, s: int, r: int, step: int, cols: tuple):
        """Four corner images (s x s device px) of the inner glow rings: ring i fills the band between the
        rounded rectangles inset 1 + i*step and 1 + (i+1)*step (radius r minus the inset); None = no ring."""
        key = ("glowc", s, r, step, cols)
        if key not in self._cache:
            old = [k for k in self._cache if isinstance(k, tuple) and k[0] == "glowc"]
            if len(old) > 120:
                for k in old:
                    del self._cache[k]
            I, D, SS = self.I, self.D, self.SS
            n, big = s * SS, 4 * s * SS
            im = I.new("RGBA", (n, n), (0, 0, 0, 0))
            dr = D.Draw(im)
            last = max((i for i, col in enumerate(cols) if col), default=-1)
            for i in range(last + 2):
                ins = (1 + i * step) * SS
                rad = max(0, r * SS - ins)
                fill = self._rgba(cols[i]) if i <= last and cols[i] else (0, 0, 0, 0)
                dr.rounded_rectangle((ins, ins, big, big), radius=rad, fill=fill)
            tl = self._down(im, s, s)
            T = I.Transpose
            self._cache[key] = [self.TK.PhotoImage(x) for x in
                                (tl, tl.transpose(T.FLIP_LEFT_RIGHT), tl.transpose(T.FLIP_TOP_BOTTOM),
                                 tl.transpose(T.ROTATE_180))]
        return self._cache[key]

    def glow(self, w: int, h: int, kind: str):
        """Ambient light inside the card: amber from one side, a faint teal backlight, the Forge hairline on top."""
        def make():
            I, D, F = self.I, self.D, self.F
            im = I.new("RGBA", (w, h), (0, 0, 0, 0))
            lights = ([(w - self.p(70), h + self.p(10), self.p(150), (*GLOW_WARM, 46)),
                       (self.p(20), -self.p(20), self.p(120), (*GLOW_COOL, 16))] if kind == "cap" else
                      [(w - self.p(40), -self.p(50), self.p(190), (*GLOW_WARM, 44)),
                       (self.p(10), self.p(40), self.p(150), (*GLOW_COOL, 12))])
            light = sum(_rgb(CARD)) > 384
            for x, y, r, col in lights:
                # the blur mixes in this clear colour: black would leave grey smudges on a light card
                layer = I.new("RGBA", (w, h), (*col[:3], 0) if light else (0, 0, 0, 0))
                D.Draw(layer).ellipse((x - r, y - r, x + r, y + r), fill=col)
                im.alpha_composite(layer.filter(F.GaussianBlur(r / 2.2)))
            line = I.new("RGBA", (w, 1), (0, 0, 0, 0))
            px = line.load()
            for x in range(w):
                t = x / max(1, w - 1)
                a = max(0.0, 1 - abs(t - 0.58) / 0.42) ** 1.6
                px[x, 0] = (*GLOW_WARM, int(185 * a))
            im.alpha_composite(line, (0, 0))
            return im
        self._cache[("glow_make", w, h, kind)] = make
        return self.get(("glow", w, h, kind), lambda: self.glow_pil(w, h, kind, make))

    def falloff(self, r: int, peak: float, power: float = 1.6):
        """A soft disc of radius r as an L mask, `peak` (0..1) in the middle, 0 at the edge."""
        key = ("falloff", r, round(peak, 3), power)
        if key not in self._cache:
            g = self.I.radial_gradient("L").resize((2 * r, 2 * r), self.I.BICUBIC)
            self._cache[key] = g.point([round(255 * peak * max(0, 1 - v / RADIAL) ** power) for v in range(256)])
        return self._cache[key]

    def disc(self, r: int, rgb: tuple, peak: float, power: float = 1.6):
        """A soft colour disc as a Tk image."""
        def make():
            im = self.I.new("RGBA", (2 * r, 2 * r), (*rgb, 0))
            im.putalpha(self.falloff(r, peak, power))
            return im
        return self.get(("disc", r, rgb, round(peak, 3), power), make)

    def ring(self, base, x: int, y: int, fx: dict):
        """The spotlight on the ring inside the edge, over `base` (RGB); the pointer is at x, y from its corner."""
        I, (w, h) = self.I, base.size
        r1, r2 = self.p(SPOT_RIM), self.p(SPOT_HI)
        area = lambda r: (r - x, r - y, r - x + w, r - y + h)
        im = I.composite(I.new("RGB", (w, h), fx["rim"][0]), base, self.falloff(r1, fx["rim"][1], 1).crop(area(r1)))
        return I.composite(im.point(lambda v: min(255, 2 * v)), im, self.falloff(r2, fx["hi"], 1).crop(area(r2)))

    def tile(self, name: str, px: int):
        key = ("tile", name)
        if key not in self._cache:
            self._cache[key] = self.I.open(_HERE / "assets" / f"{name}.png").convert("RGBA").resize(
                (self.p(px),) * 2, self.I.LANCZOS)
        return self._cache[key]

    def sheet(self, name: str, w: int, h: int):
        """The whole card (RGB) for a theme in SHEETS."""
        key = ("sheet", name, w, h)
        if key not in self._cache:
            for old in [k for k in self._cache if isinstance(k, tuple) and k[0] == "sheet"][:-5]:
                del self._cache[old]
            I, sh = self.I, SHEETS[name]
            ramp = I.linear_gradient("L")
            if sh.get("diag"):  # top-left to bottom-right
                ramp = I.blend(ramp, ramp.rotate(90), 0.5)
            im = I.composite(I.new("RGB", (w, h), sh["bottom"]), I.new("RGB", (w, h), sh["top"]),
                             ramp.resize((w, h), I.BICUBIC))
            for rgb, peak, cx, cy, rx, ry in sh["lights"]:
                rx, ry = round(rx * w), round(ry * h)
                g = I.radial_gradient("L").resize((2 * rx, 2 * ry), I.BICUBIC).point(
                    [round(255 * peak * max(0, 1 - v / RADIAL)) for v in range(256)])
                x, y = round(cx * w), round(cy * h)
                im.paste(rgb, (x - rx, y - ry), g)
            try:
                t, full = (self.tile(sh["tile"], sh["px"]), I.new("RGBA", (w, h))) if sh.get("tile") else (None, None)
            except OSError:  # the tile file is missing: the plain fill
                t = None
            if t:
                for ty in range(0, h, t.height):
                    for tx in range(0, w, t.width):
                        full.paste(t, (tx, ty))
                im = (self.mul(im, full.convert("RGB")) if sh["tile"] == "linen" else
                      I.alpha_composite(im.convert("RGBA"), full).convert("RGB"))
            self._cache[key] = im
        return self._cache[key]

    def foil(self, w: int, gx: float):
        """The copper foil's colours along the top edge (w x 1 RGB), bright at gx."""
        P = self.p(FOIL_PX)
        if ("foil", w) not in self._cache:
            row = self.I.new("RGB", (P, 1))
            for x in range(P):
                t = x / P
                (a, ca), (b, cb) = next(q for q in zip(FOIL, FOIL[1:]) if t <= q[1][0])
                row.putpixel((x, 0), tuple(round(m + (n - m) * (t - a) / (b - a)) for m, n in zip(ca, cb)))
            strip = self.I.new("RGB", (w + 2 * P, 1))
            for x in range(0, w + 2 * P, P):
                strip.paste(row, (x, 0))
            self._cache[("foil", w)] = strip
        at = round(P / 2 - gx) % P
        return self._cache[("foil", w)].crop((at, 0, at + w, 1))

    def glow_pil(self, w: int, h: int, kind: str, make=None):
        """The ambient light as a Pillow image (CornerGlass samples it)."""
        key = ("glow_pil", w, h, kind)
        if key not in self._cache:
            if make is None:
                self.glow(w, h, kind)  # makes and caches it on first use
                make = self._cache.get(("glow_make", w, h, kind))
            if key not in self._cache:
                self._cache[key] = make()
        return self._cache[key]


class CornerGlass:
    """Windows only. Four tiny click-through windows with per-pixel alpha, one over each corner of the card.
    Tk hides pixels by colour key only, so its own corners are binary and stepped; these draw the smooth
    outer curve, the rim and a band of card colour that fades out inwards over the stepped edge.
    They are owned by the Tk window, so they stay just above it in the z-order."""
    INSET = 1.0   # px the Tk window's binary curve sits inside the true one (so the glass covers it)
    FADE = 1.0    # px over which the card band fades out, after staying solid to INSET + 0.5 px

    def __init__(self, root, art, count: int = 4):
        import ctypes
        from ctypes import wintypes as W
        self.ct, self.art = ctypes, art
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        self.u, self.g = u, g
        H = ctypes.c_void_p
        u.CreateWindowExW.restype = H
        u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, H, H, H, H]
        u.GetDC.restype, u.GetDC.argtypes = H, [H]
        u.ReleaseDC.argtypes = [H, H]
        u.ShowWindow.argtypes = [H, ctypes.c_int]
        u.DestroyWindow.argtypes = [H]
        u.GetWindowRect.argtypes = [H, ctypes.POINTER(W.RECT)]
        u.IsWindow.argtypes = [H]
        u.UpdateLayeredWindow.argtypes = [H, H, H, H, H, H, W.DWORD, H, W.DWORD]
        g.CreateCompatibleDC.restype, g.CreateCompatibleDC.argtypes = H, [H]
        g.CreateDIBSection.restype = H
        g.CreateDIBSection.argtypes = [H, H, ctypes.c_uint, ctypes.POINTER(H), H, W.DWORD]
        g.SelectObject.restype, g.SelectObject.argtypes = H, [H, H]
        g.DeleteObject.argtypes = [H]
        g.DeleteDC.argtypes = [H]

        class BLEND(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                        ("fmt", ctypes.c_ubyte)]
        self.BLEND, self.POINT, self.SIZE, self.RECT = BLEND, W.POINT, W.SIZE, W.RECT
        root.update_idletasks()
        self.owner = int(root.wm_frame(), 16)
        # LAYERED | TRANSPARENT (click-through) | TOOLWINDOW | NOACTIVATE | TOPMOST
        ex = 0x80000 | 0x20 | 0x80 | 0x08000000 | 0x8
        self.hw = [u.CreateWindowExW(ex, "Static", None, 0x80000000, 0, 0, 1, 1, self.owner, None, None, None)
                   for _ in range(count)]
        if not all(self.hw):
            raise OSError("CreateWindowExW failed")
        self.r, self.quads, self.alpha, self.shown = 0, None, 0.0, False
        self._cache: dict = {}

    def _render(self, r: int, edge: str, band, backdrop, light=None):
        key = (r, edge, band or backdrop[0], light and light[0])
        if key not in self._cache:
            foil, ring, ew = light[1:] if light else (None, None, 1.0)
            if len(self._cache) > 300:   # the rim pulse makes a new colour every frame
                self._cache.clear()
            I, D, SS = self.art.I, self.art.D, self.art.SS
            n, m = 2 * r * SS, 2 * r
            # the band is what the card shows there: a flat glow-ring colour, or the card under its ambient light
            col = I.new("RGB", (n, n), _rgb(band)) if band else backdrop[1].resize((n, n), I.NEAREST)
            def hoop(i, o):  # a ring from i to o px inside the curve
                m_ = I.new("L", (n, n), 0)
                i, o = round(i * SS), round(o * SS)
                D.Draw(m_).ellipse((i, i, n - 1 - i, n - 1 - i), fill=255)
                D.Draw(m_).ellipse((o, o, n - 1 - o, n - 1 - o), fill=0)
                return m_
            rim = hoop(0, ew)
            col.paste(foil.resize((n, n), I.NEAREST) if foil else I.new("RGB", (n, n), _rgb(edge)), (0, 0), rim)
            if ring:  # the spotlight, just inside the edge
                col.paste(ring.resize((n, n), I.NEAREST), (0, 0), hoop(ew, ew + 1))
            a = I.new("L", (n, n), 0)
            da = D.Draw(a)
            da.ellipse((0, 0, n - 1, n - 1), fill=255)
            steps = 8
            for k in range(1, steps + 1):  # card band: solid to the inset curve, then fading out
                i = int(round((max(self.INSET + 0.5, ew + 1 if light else 0) + self.FADE * k / steps) * SS))
                if 2 * i < n - 2:
                    da.ellipse((i, i, n - 1 - i, n - 1 - i), fill=round(255 * (1 - k / steps)))
            col.putalpha(a)
            full = col.convert("RGBa").resize((m, m), I.BOX)   # premultiplied, as UpdateLayeredWindow wants
            rr, gg, bb, aa = full.split()
            full = I.merge("RGBa", (bb, gg, rr, aa))           # BGRA byte order
            self._cache[key] = [full.crop(b).tobytes() for b in
                                ((0, 0, r, r), (r, 0, m, r), (0, r, r, m), (r, r, m, m))]
        return self._cache[key]

    def _spots(self):
        rc = self.RECT()
        self.u.GetWindowRect(self.owner, self.ct.byref(rc))
        r = self.r
        return [(rc.left, rc.top), (rc.right - r, rc.top), (rc.left, rc.bottom - r), (rc.right - r, rc.bottom - r)]

    def _push(self, content: bool):
        if not self.r or not self.quads:
            return
        ct, u, g, r = self.ct, self.u, self.g, self.r
        blend = self.BLEND(0, 0, max(0, min(255, round(255 * self.alpha))), 1)  # AC_SRC_ALPHA
        if not content:
            for hw, (x, y) in zip(self.hw, self._spots()):
                u.UpdateLayeredWindow(hw, None, ct.byref(self.POINT(x, y)), None, None, None, 0,
                                      ct.byref(blend), 2)
            return
        self._blit([(hw, x, y, r, r, data) for hw, (x, y), data in zip(self.hw, self._spots(), self.quads)])

    def blit(self, i: int, x: int, y: int, w: int, h: int, data: bytes, alpha: float = 1.0):
        """Show premultiplied BGRA pixels (w x h) in window i at screen x, y."""
        self.alpha = alpha
        self._blit([(self.hw[i], x, y, w, h, data)])

    def _blit(self, items):
        ct, u, g = self.ct, self.u, self.g
        blend = self.BLEND(0, 0, max(0, min(255, round(255 * self.alpha))), 1)  # AC_SRC_ALPHA
        screen = u.GetDC(None)
        mem = g.CreateCompatibleDC(screen)
        try:
            for hw, x, y, w, h, data in items:
                hdr = (ct.c_uint32 * 11)(40, w, (-h) & 0xFFFFFFFF, 1 | (32 << 16), 0, 0, 0, 0, 0, 0, 0)
                bits = ct.c_void_p()
                bmp = g.CreateDIBSection(mem, ct.addressof(hdr), 0, ct.byref(bits), None, 0)
                if not bmp:
                    continue
                ct.memmove(bits, data, len(data))
                old = g.SelectObject(mem, bmp)
                u.UpdateLayeredWindow(hw, screen, ct.byref(self.POINT(x, y)), ct.byref(self.SIZE(w, h)), mem,
                                      ct.byref(self.POINT(0, 0)), 0, ct.byref(blend), 2)
                g.SelectObject(mem, old)
                g.DeleteObject(bmp)
        finally:
            g.DeleteDC(mem)
            u.ReleaseDC(None, screen)

    def shape(self, r: int, edge: str, band, backdrop, light=None):
        """band: flat colour just inside the rim (the inner glow while it pulses), or None to use
        backdrop = (key, 2r x 2r RGB image): the card and its ambient light under the four corners."""
        r = int(r or 0)
        if r < 1:
            return
        self.r, self.quads = r, self._render(r, edge, band, backdrop, light)
        self._push(True)

    def sync(self):
        """Follow the Tk window (moved, resized, faded)."""
        self._push(False)

    def set_alpha(self, a: float):
        self.alpha = float(a)
        self._push(False)

    def show(self):
        if not self.shown:
            self.shown = True
            self._push(True)
            for hw in self.hw:
                self.u.ShowWindow(hw, 4)  # SW_SHOWNOACTIVATE

    def hide(self):
        if self.shown:
            self.shown = False
            for hw in self.hw:
                self.u.ShowWindow(hw, 0)

    def destroy(self):
        for hw in self.hw:
            if self.u.IsWindow(hw):
                self.u.DestroyWindow(hw)
        self.hw = []


class MiniOrb:
    """The minimized player: a glossy ember orb docked at the nearest screen edge. It pulses while speaking,
    shows waiting calls as a small pill, and grows a little on hover. Click restores the player where it was;
    drag moves the orb, and it settles on the nearest edge again.
    On Windows the Tk window only gives the click area (a binary disk); a layered window draws the
    antialiased orb, its shadow, rim and badge on top, so every edge is smooth."""
    BALL = 40    # logical px
    MARGIN = 10  # gap to the screen edge

    def __init__(self, w, cx: int, cy: int, dock: bool = True):
        self.w, tk = w, w.tk
        self.ball = w.p(self.BALL)
        self.size = round(self.ball * 2.1)          # halo, shadow, hover growth and the badge fit inside
        self.cx, self.cy = cx, cy
        self.state = None
        self.hover = 0.0
        self._cache = {}
        self._tip_job = None
        t = self.top = tk.Toplevel(w.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        try:
            t.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        t.configure(bg=KEY)
        c = self.c = tk.Canvas(t, width=self.size, height=self.size, bg=KEY, highlightthickness=0, bd=0)
        c.place(x=0, y=0)
        m = (self.size - self.ball) // 2
        self.disk = c.create_oval(m + 1, m + 1, m + self.ball - 1, m + self.ball - 1, fill=_hex(ORB_GLASS), width=0)
        self.img = c.create_image(0, 0, anchor="nw")
        c.configure(cursor="hand2")
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._move)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Button-3>", w._menu)
        c.bind("<Enter>", lambda e: self._hover(True))
        c.bind("<Leave>", lambda e: self._hover(False))
        self.glass = None
        if sys.platform == "win32":
            try:
                t.update_idletasks()
                self.glass = CornerGlass(t, w.art, count=1)
            except Exception as e:
                w.api.log(f"mini orb glass off: {e!r}")
        self._place()
        t.deiconify()
        if self.glass:
            self.glass.u.ShowWindow(self.glass.hw[0], 4)
        if dock:
            self.dock()

    # ---------------------------------------------------------- where it sits
    def _target(self, cx, cy):
        """The docked spot for a centre point: the nearer side edge of that monitor, height kept."""
        l, t, r, b = self.w._work_area(cx, cy)
        half = self.ball // 2 + self.w.p(self.MARGIN)
        x = l + half if cx < (l + r) / 2 else r - half
        return x, max(t + half, min(b - half, cy))

    def dock(self):
        """Slide to the nearest edge (ease-out, ~240 ms)."""
        x0, y0 = self.cx, self.cy
        x1, y1 = self._target(x0, y0)
        if (x1, y1) == (x0, y0):
            return

        def step(t):
            self.cx, self.cy = round(x0 + (x1 - x0) * t), round(y0 + (y1 - y0) * t)
            self._place()
        self.w._anim("minidock", 0.24, step, ease=ease_out)

    def _xy(self):
        return self.cx - self.size // 2, self.cy - self.size // 2

    def _place(self):
        x, y = self._xy()
        self.top.geometry(f"{self.size}x{self.size}+{x}+{y}")
        self._paint()

    # ---------------------------------------------------------- look
    def render(self, k: float, dim: bool, calls: int):
        state = (round(0.0 if dim else k, 2), calls)
        if state != self.state:
            self.state = state
            self._paint()

    def _image(self):
        k, calls = self.state or (0.0, 0)
        h = round(self.hover, 2)
        rim = self.w.cfg.get("rim_color") or AMBER
        key = (k, calls, h, rim)
        if key in self._cache:
            return self._cache[key]
        if len(self._cache) > 160:
            self._cache.clear()
        art, p = self.w.art, self.w.p
        I, D, F, SS = art.I, art.D, art.F, 4
        n = self.size
        out = I.new("RGBA", (n, n), (0, 0, 0, 0))
        d = self.ball * (1 + 0.07 * h)               # grows a little on hover
        c0 = n / 2
        # soft shadow under the orb
        sh = I.new("RGBA", (n, n), (0, 0, 0, 0))
        so = p(2) + p(1) * h
        D.Draw(sh).ellipse((c0 - d / 2 + p(1), c0 - d / 2 + so, c0 + d / 2 - p(1), c0 + d / 2 + so),
                           fill=(0, 0, 0, 110))
        out.alpha_composite(sh.filter(F.GaussianBlur(p(3) + p(1) * h)))
        # the glossy ember orb (with its halo, which breathes with the voice)
        full = art.orb_pil(k, dim=False)
        sc = d / self.w.p(ORB)
        o = full.resize((max(1, round(full.width * sc)), max(1, round(full.height * sc))), I.LANCZOS)
        out.alpha_composite(o, (round(c0 - o.width / 2), round(c0 - o.height / 2)))
        # gloss and a thin rim in the pulse colour, drawn large and scaled down (antialiased)
        m = round(d * SS)
        top = I.new("RGBA", (m, m), (0, 0, 0, 0))
        dr = D.Draw(top)
        dr.ellipse((m * 0.2, m * 0.08, m * 0.62, m * 0.4), fill=(255, 255, 255, 70))
        top = top.filter(F.GaussianBlur(m * 0.05))
        dr = D.Draw(top)
        rr, rg, rb, _ = Art._rgba(rim)
        dr.ellipse((0, 0, m - 1, m - 1), outline=(rr, rg, rb, int(150 + 100 * k)), width=max(SS, round(1.4 * SS)))
        top = top.resize((round(d), round(d)), I.LANCZOS)
        out.alpha_composite(top, (round(c0 - d / 2), round(c0 - d / 2)))
        if calls:
            label = str(calls) if calls < 10 else "9+"
            try:
                from PIL import ImageFont
                font = ImageFont.truetype(str(_HERE / "fonts" / "VQJetBrainsMono.ttf"), round(p(10) * SS))
            except Exception:
                font = None
            bh = p(16) * SS
            tw = D.Draw(I.new("RGBA", (1, 1))).textlength(label, font=font) if font else bh * 0.5
            bw = max(bh, round(tw + p(10) * SS))
            pill = I.new("RGBA", (bw, bh), (0, 0, 0, 0))
            dp = D.Draw(pill)
            dp.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=bh // 2, fill=Art._rgba(OBSIDIAN),
                                 outline=(rr, rg, rb, 230), width=max(SS, round(1.2 * SS)))
            dp.text((bw / 2, bh / 2), label, fill=(255, 255, 255, 255), font=font, anchor="mm")
            pill = pill.resize((round(bw / SS), round(bh / SS)), I.LANCZOS)
            px = round(c0 + d * 0.34 - pill.width / 2)
            py = round(c0 - d * 0.5 - pill.height * 0.15)
            out.alpha_composite(pill, (min(n - pill.width, px), max(0, py)))
        self._cache[key] = out
        return out

    def _paint(self):
        if not self.state:
            self.state = (0.0, 0)
        im = self._image()
        if self.glass:
            pm = im.convert("RGBa")
            rr, gg, bb, aa = pm.split()
            x, y = self._xy()
            self.glass.blit(0, x, y, self.size, self.size, self.w.art.I.merge("RGBa", (bb, gg, rr, aa)).tobytes(),
                            alpha=1.0)
            self.c.itemconfigure(self.img, state="hidden")
        else:
            self._photo = self.w.art.TK.PhotoImage(im)
            self.c.itemconfigure(self.img, image=self._photo)

    # ---------------------------------------------------------- hover, click, drag
    def _hover(self, on: bool):
        h0, h1 = self.hover, (1.0 if on else 0.0)

        def step(t):
            self.hover = h0 + (h1 - h0) * t
            self._paint()
        self.w._anim("minihover", 0.16 if on else 0.12, step, ease=ease_out)
        if self._tip_job:
            self.w.root.after_cancel(self._tip_job)
            self._tip_job = None
        self.w._tip_hide()
        if on:
            calls = (self.state or (0, 0))[1]
            text = "Claude VoicePlayer" + (f" · {calls} call{'s' if calls != 1 else ''}" if calls else "")
            first = (self.w._calls or [None])[0] if calls else None
            if first:  # which thread is first in line
                text += "\n" + self.w._fit(self.w._where(first, "Next: {}"), self.w.F["meta"], self.w.p(300))
            self._tip_job = self.w.root.after(450, lambda: (setattr(self, "_tip_job", None), self.w._tip_show(text)))

    def _press(self, e):
        self._down = (e.x_root, e.y_root, self.cx, self.cy)
        self._moved = False
        self.w._anims.pop("minidock", None)

    def _move(self, e):
        x0, y0, cx, cy = self._down
        if abs(e.x_root - x0) + abs(e.y_root - y0) > 4:
            self._moved = True
            self.w._tip_hide()
        if self._moved:
            self.cx, self.cy = cx + e.x_root - x0, cy + e.y_root - y0
            self._place()

    def _release(self, e):
        if getattr(self, "_moved", False):
            self.dock()
        else:
            self.w.restore()

    def destroy(self):
        if self._tip_job:
            self.w.root.after_cancel(self._tip_job)
        self.w._anims.pop("minidock", None)
        self.w._anims.pop("minihover", None)
        self.w._tip_hide()
        if self.glass:
            self.glass.destroy()
        try:
            self.top.destroy()
        except Exception:
            pass


APP_ID = "MadeFire.EmberVoicePlayer"  # taskbar group; stamp the same id on the Start shortcut so a pinned button relaunches it


class MemSettings:
    """Stand-in when the queue has no settings store (tests, harness)."""
    def __init__(self):
        self.version = 0
        self._v = {"text_size": 1.0, "opacity": 1.0, "voice": "af_heart", "speed": 1.0, "summaries": True,
                   "say_source": True, "speak_background": False, "speak_remote_sessions": False, "auto_open_calls": True,
                   "hide_when_idle": False, "calls_hours": 24, "desktop_answers": "send",
                   "pulse_with_voice": True, "rim_color": "#F59E0B", "glow_size": 12,
                   "spotlight": "madefire", "player_width": 1.0, "theme": "ember", "minimized": False, "reduce_motion": False,
                   "pinned_projects": [], "pinned_threads": [], "active_hours": 2, "layout": "classic"}

    def get(self, k):
        return self._v[k]

    def update(self, **kw):
        self._v.update(kw)
        self.version += 1
        return kw

    def reset(self):
        v = self.version
        self.__init__()
        self.version = v + 1


RIM_NAMES = {"#F59E0B": "Promethean Amber", "#EA580C": "Cooled Ember", "#FBBF24": "Ember Light",
             "#F43F5E": "Rose", "#8B5CF6": "Violet", "#3B82F6": "Blue", "#14B8A6": "Teal", "#E5E7EB": "White",
             "#FF6B2C": "Flame", "#B8320C": "Deep Flame"}
WIDTH_NAMES = {0.85: "Narrow", 1.0: "Default", 1.2: "Wide", 1.4: "Wider"}
SIZE_NAMES = {0.85: "Small", 1.0: "Default", 1.15: "Large", 1.3: "Larger", 1.5: "Largest"}
VOICE_NAMES = {"af_heart": "Heart", "af_bella": "Bella", "af_nicole": "Nicole", "af_sarah": "Sarah",
               "am_michael": "Michael", "am_adam": "Adam", "bf_emma": "Emma \u00b7 UK", "bm_george": "George \u00b7 UK"}


# ---------------------------------------------------------------- the player
class Widget:
    def __init__(self, vq, api):
        """api: log, open_session(item) -> str, resume_session(vq, item, answer) -> bool."""
        import tkinter as tk
        import tkinter.font as tkfont
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass
        load_fonts()
        self.tk, self.vq, self.api = tk, vq, api
        if sys.platform == "win32":
            try:  # its own taskbar group (not every pythonw app's), the same id as the Start shortcut
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
            except Exception:
                pass
        self.root = root = tk.Tk()
        root.report_callback_exception = lambda *exc: api.log(
            "player error: " + "".join(__import__("traceback").format_exception(*exc))[-1500:])
        root.title("Claude VoicePlayer")
        try:
            root.iconbitmap(default=str(Path(__file__).with_name("assets") / "ember-voice.ico"))
        except Exception:
            pass
        self.cfg = getattr(vq, "settings", None) or MemSettings()
        self.S0 = max(1.0, root.winfo_fpixels("1i") / 96)
        self._fams = set(tkfont.families(root))
        self._tkfont = tkfont
        self._scale_setup()

        root.overrideredirect(True)
        root.attributes("-topmost", True)
        for attr, val in (("-transparentcolor", KEY), ("-alpha", 0.0)):
            try:
                root.attributes(attr, val)
            except tk.TclError:
                pass
        root.configure(bg=KEY)
        self._tb_hidden = False
        self._anchor = self._taskbar_anchor()

        # state
        self.mode = "cap"           # cap | panel
        self.lib = False            # library open (panel only)
        self.h = self.p(CAP_H)      # current drawn height (device px)
        self._target_h = self.h
        self.hidden_until = 0.0
        self.hidden_for_next = None
        self.answered: set[str] = set()
        self._drafts: dict[str, dict] = {}  # call id -> answers so far, sent together once all are in
        self._typed: list[tuple] = []        # results from typing answers into the Claude app (worker thread)
        self._thumbs: dict = {}              # thumbnails for call context, by (path, w, h)
        self._call_ix = 0
        self._touch_at = 0.0        # last time he worked on the call on screen (hold: no switching away)
        self._held_new = None       # call id that came in during a hold
        self._auto_open = None      # call id that opened the panel by itself
        self._calls: list[dict] = []
        self._cur = None
        self._q: list[dict] = []
        self._paused = False
        self._shown = None
        self._prog = (0.0, 0.0, 0.0, False)  # pos, dur, wall clock, running
        self._env_k = 0.0                       # smoothed voice loudness for the pulse
        self._rings: list[list[int]] = []       # inner glow rings: four straight lines each
        self._ring_corner: list[int] = []       # and four antialiased corner images
        self._ring_k = 0.0
        self._scrub = None
        self._level = -1
        self._anims: dict = {}
        self._frame_job = None
        self._texts: dict = {}
        self._fills: dict = {}
        self._layout_key = None
        self._lib_sig = None
        self._open_row = None
        self._toast_until = 0.0
        self._slides, self._last_key = {}, 0.0
        self._tip = None
        self._tip_job = None
        self._visible = False
        self._badge_left = self.Wp
        self._cap_hover = False
        self._cap_track_end = self.Wp
        self._bar_y = 0
        self.view = "now"           # now | settings (panel)
        self._idle_since = None
        self._sliders: dict = {}
        self._glass = None                  # CornerGlass (Windows), made on first show
        self._mini = None                   # MiniOrb while minimized
        self._use_glass = sys.platform == "win32"
        root.bind("<Motion>", self._spot_kick, add="+")
        root.bind("<Configure>", lambda e: e.widget is root and self._glass and self._glass.sync(), add="+")

        self._build()
        self._place()
        self._apply_mode(instant=True)
        self._tick()

    def _look(self):
        """The settings that need a full redraw when they change."""
        return (self.cfg.get("text_size"), self.cfg.get("player_width"), self.cfg.get("theme"),
                self.cfg.get("spotlight"))

    def _scale_setup(self):
        """Sizes and fonts for the current text size setting (all of the player scales with it)."""
        self._built_size = self._look()
        apply_theme(self.cfg.get("theme"))
        self.S = self.S0 * float(self.cfg.get("text_size"))
        self.Wp = self.p(W * float(self.cfg.get("player_width") or 1.0))
        self.art = Art(self.S)
        fams, tkfont, root = self._fams, self._tkfont, self.root

        def fam(*names):
            return next((n for n in names if n in fams), "TkDefaultFont")
        tf = THEME_FONTS.get(self.cfg.get("theme")) or THEME_FONTS["ember"]
        outfit_b = fam(*tf[0], "VQ Outfit Bold", "Segoe UI Semibold", "DejaVu Sans")
        outfit = fam(*tf[1], "VQ Outfit Semibold", "Segoe UI Semibold", "DejaVu Sans")
        dm = fam(*tf[2], "VQ DM Sans", "Segoe UI", "DejaVu Sans")
        dm_m = fam(*tf[3], "VQ DM Sans Medium", "Segoe UI Semibold", "DejaVu Sans")
        mono = fam(*tf[4], "VQ JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono")
        icon = next((n for n in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if n in fams), None)
        self._g = 0 if icon else 1

        fh, fb = THEME_FONT_SCALE.get(self.cfg.get("theme"), (1.0, 1.0))

        def font(family, px, bold=False):
            k = 1.0 if family == mono else fh if family in (outfit_b, outfit) else fb
            return tkfont.Font(root=root, family=family, size=-self.p(px * k), weight="bold" if bold else "normal")
        bold_fallback = outfit_b in ("Segoe UI Semibold", "DejaVu Sans")
        self.F = {
            "title": font(outfit_b, 17, bold_fallback), "name": font(outfit, 14.5),
            "q": font(outfit, 15), "body": font(dm, 14), "line": font(dm, 12.5), "meta": font(dm, 11.5),
            "chip": font(dm_m, 13), "row": font(dm_m, 13), "snip": font(dm, 12), "mono": font(mono, 10),
            "mono_s": font(mono, 9), "icon": font(icon or dm, 12 if icon else 13), "icon_s": font(icon or dm, 10),
            "icon_orb": font(icon or dm, 14 if icon else 15), "link": font(dm_m, 12), "entry": font(dm, 13),
            "label": font(dm, 13),
        }
        v5 = self.cfg.get("theme") in V5
        self.F["eye"] = font(fam("VQ JetBrains Mono Tracked", mono), 9.5) if v5 else self.F["mono"]
        if self.cfg.get("theme") == "daylight":
            self.F["q"] = font(fam("VQ Fraunces Light", outfit), 17)

    def _rebuild(self):
        """Redraw everything at a new size (text size setting). Keeps position (right edge), mode and state."""
        self._tip_hide()
        if self._frame_job:
            self.root.after_cancel(self._frame_job)
            self._frame_job = None
        self._anims.clear()
        old_w = self.Wp
        self.c.destroy()
        self._scale_setup()
        x, y = self._xy
        self._xy = (x + old_w - self.Wp, y)
        self._texts, self._fills, self.chips = {}, {}, []
        self._rings, self._ring_corner = [], []
        self._layout_key, self._radius, self._edge, self._level = None, None, None, -1
        self.h = self._target_h = self.p(CAP_H)
        self._build()
        self._apply_mode(instant=True)
        if not self._on_screen():
            self._reset_position()
        if self._mini:
            cx, cy = self._mini.cx, self._mini.cy
            self._mini.destroy()
            self._mini = MiniOrb(self, cx, cy, dock=False)
        if self._glass:
            self._glass._cache.clear()
            self._glass_key = None
            self._glass_shape()

    # ---------------------------------------------------------- tiny utils
    def p(self, n: float) -> int:
        return int(round(n * self.S))

    def glyph(self, name: str) -> str:
        return GLYPHS[name][self._g]

    def _text(self, item, text: str) -> bool:
        if self._texts.get(item) != text:
            self._texts[item] = text
            self.c.itemconfigure(item, text=text)
            return True
        return False

    def _tint(self, item, color: str) -> None:
        """Ease a hover colour change (120 ms, ease-out). A new target starts from wherever the colour is now."""
        self._fills[item] = color
        try:
            start = self.c.itemcget(item, "fill")
        except self.tk.TclError:
            return
        if start == color or not (start.startswith("#") and len(start) == 7 and color.startswith("#")):
            self.c.itemconfigure(item, fill=color)
            return

        def step(t):
            try:
                self.c.itemconfigure(item, fill=mix(start, color, t))
            except self.tk.TclError:
                pass
        self._anim(f"tint:{item}", 0.12, step)

    _GENERIC_TAGS = {"pan", "ask", "set", "play", "cap", "current", "bg", "sethit", "askhit", "drag", "lib"}

    def _press_fx(self, e):
        """Press feedback without scaling: the pressed control dips 1 px and its text dims a step."""
        c = self.c
        if c.cget("cursor") != "hand2":
            return
        cur = c.find_withtag("current")
        if not cur:
            return
        own = [t for t in c.gettags(cur[0]) if t not in self._GENERIC_TAGS]
        items = c.find_withtag(own[-1]) if own else cur
        self._pressed = {}
        for i in items:
            if c.itemcget(i, "state") == "hidden" or c.type(i) not in ("text", "image"):
                continue
            xy = c.coords(i)
            if len(xy) != 2:
                continue
            fill = c.itemcget(i, "fill") if c.type(i) == "text" else ""
            dim = mix(fill, CARD, 0.22) if fill.startswith("#") and len(fill) == 7 else ""
            self._pressed[i] = (xy[0], xy[1], fill, dim)
            c.coords(i, xy[0], xy[1] + 1)
            if dim:
                c.itemconfigure(i, fill=dim)

    def _release_fx(self, e):
        c, pressed = self.c, getattr(self, "_pressed", None) or {}
        self._pressed = {}
        for i, (x, y, fill, dim) in pressed.items():
            try:
                xy = c.coords(i)
            except self.tk.TclError:
                continue
            if len(xy) == 2 and abs(xy[1] - (y + 1)) < 0.01:   # not moved by a new layout meanwhile
                self._anim(f"press:{i}", 0.1, lambda t, i=i, x=x, y=y: c.coords(i, x, y + 1 - t))
            if dim and c.itemcget(i, "fill") == dim:
                self._tint(i, self._fills.get(i) or fill)

    def _fill(self, item, color: str) -> None:
        if self._fills.get(item) != color:
            self._fills[item] = color
            self.c.itemconfigure(item, fill=color)

    def _ellipsize(self, text: str, font, maxw: int) -> str:
        text = " ".join((text or "").split())
        if font.measure(text) <= maxw:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.measure(text[:mid].rstrip() + "…") <= maxw:
                lo = mid
            else:
                hi = mid - 1
        cut = text[:lo]
        b = max(cut.rfind(ch) for ch in " -_/")       # end at a word boundary when one is near
        if b >= lo * 0.4:
            cut = cut[:b]
        return cut.rstrip(" ·:,;-_/") + "…"

    @staticmethod
    def _ellipsize_mid(text: str, font, maxw: int) -> str:
        """Cut in the middle, so both the project and the end of the thread name stay readable."""
        text = " ".join((text or "").split())
        if font.measure(text) <= maxw:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            k = (lo + hi + 1) // 2
            a = (k + 1) // 2
            if font.measure(text[:a].rstrip() + "…" + text[len(text) - (k - a):].lstrip()) <= maxw:
                lo = k
            else:
                hi = k - 1
        a = (lo + 1) // 2
        return text[:a].rstrip() + "…" + text[len(text) - (lo - a):].lstrip()

    def _fit(self, opts, font, maxw: int) -> str:
        """The first of several phrasings that fits, else the last one cut at a word."""
        opts = opts if isinstance(opts, tuple) else (opts,)
        for o in opts:
            if font.measure(o) <= maxw:
                return o
        return self._ellipsize(opts[-1], font, maxw)

    @staticmethod
    def _calls_names(n: int):
        s = "s" if n > 1 else ""
        return (f"{n} call{s} waiting on you", f"{n} call{s} waiting", f"{n} call{s}")

    @staticmethod
    def _thread(item) -> str:
        """The thread name for a row (re-read at display time, cached), unless it just repeats the project."""
        if not item:
            return ""
        try:
            t = thread_title(item.get("session_id") or "", item.get("cwd") or "", wait=False)
        except Exception:
            t = ""
        t = t or item.get("thread") or ""
        proj = (item.get("project") or "").lower()
        return "" if not t or t.lower() == proj or t.lower() == proj.rsplit(".", 1)[0] else t

    def _where(self, item, fmt="{}") -> tuple:
        """"project · thread" phrasings, longest first: the thread is cut at a word (with an ellipsis) before
        the project is touched, and the last phrasing is the project alone. For _fit."""
        proj = (item or {}).get("project") or "?"
        thread = self._thread(item)
        if not thread:
            return (fmt.format(proj),)
        words, opts = thread.split(), []
        for n in range(len(words), 0, -1):
            t = " ".join(words[:n]) + ("" if n == len(words) else "…")
            opts.append(fmt.format(f"{proj} · {t}"))
        return tuple(opts) + (fmt.format(proj),)

    def _last_lines(self, last):
        if not last:
            return ("Waiting for the next reply", "Waiting")
        t = when(last[0]["ts"])
        full, bare = self._where(last[0], "Last: {} · " + t), self._where(last[0], "{} · " + t)
        # thread phrasings with "Last:", then without it, then the project alone
        return full[:-1] + bare[:-1] + full[-1:] + bare[-1:] + (f"Last: {t}",)

    def _reduced(self) -> bool:
        if self.cfg.get("reduce_motion"):
            return True
        if getattr(self, "_win_anim", None) is None:
            self._win_anim = True
            if sys.platform == "win32":
                try:
                    import ctypes
                    v = ctypes.c_int(1)
                    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(v), 0)  # client-area animation
                    self._win_anim = bool(v.value)
                except Exception:
                    pass
        return not self._win_anim

    def _anim(self, name, dur, fn, ease=ease_out, done=None, delay=0.0):
        if self._reduced() and name not in ("alpha", "reveal"):  # reduced motion: fades stay, movement jumps
            fn(1.0)
            self._anims.pop(name, None)
            if done:
                done()
            return
        self._anims[name] = {"t0": time.perf_counter() + delay, "dur": max(0.001, dur), "fn": fn, "ease": ease,
                             "done": done}
        self._kick()

    def _glide(self, tag, dx, dy, dur=0.2, delay=0.0):
        """Offset `tag` by (dx, dy) and glide it back to where the layout put it (ease-out). A new slide of the
        same group first snaps the old one home, so nothing drifts. Skipped right after a key press."""
        if time.time() - self._last_key < 0.4 or not self._visible:
            return
        name = f"slide:{tag}"
        left = self._slides.pop(name, None)
        if left:
            self.c.move(tag, -left[0], -left[1])
            self._anims.pop(name, None)
        self.c.move(tag, dx, dy)
        self._slides[name] = [dx, dy]

        def step(t):
            cur = self._slides.get(name)
            if not cur:
                return
            tx, ty = dx * (1 - t), dy * (1 - t)
            self.c.move(tag, tx - cur[0], ty - cur[1])
            cur[0], cur[1] = tx, ty
        self._anim(name, dur, step, ease=ease_out, delay=delay,
                   done=lambda: self._slides.pop(name, None))

    def _end_slides(self):
        """A fresh layout put everything in place: forget glides that are still running. Header lines are not
        laid out again (they stay where they were created), so their glides snap home instead: forgetting them
        left each toast's leftover offset behind, and the subtitle drifted down over the call row."""
        fixed = {f"slide:{self.cap_line}", f"slide:{self.pan_meta}"}
        for name in list(self._slides):
            self._anims.pop(name, None)
            left = self._slides.pop(name)
            if name in fixed:
                self.c.move(name.split(":", 1)[1], -left[0], -left[1])

    def _stagger_chips(self):
        p = self.p
        for n in range(len(self.chips)):
            self._glide(f"chip{n}", 0, p(5), dur=0.22, delay=0.025 * n)

    def _kick(self):
        if self._frame_job is None:
            self._frame_job = self.root.after(0, self._frame)

    def _frame(self):
        self._frame_job = None
        now = time.perf_counter()
        for name, a in list(self._anims.items()):
            t = (now - a["t0"]) / a["dur"]
            if t < 0:                                  # staggered: not started yet
                continue
            t = min(1.0, t)
            try:
                a["fn"](a["ease"](t))
            except Exception as e:
                self.api.log(f"anim {name}: {e!r}")
                t = 1.0
            if t >= 1.0 and self._anims.get(name) is a:
                del self._anims[name]
                if a["done"]:
                    a["done"]()
        live = self._live(now)
        if self._anims or live:
            self._frame_job = self.root.after(16 if self._anims else 40, self._frame)

    # ---------------------------------------------------------- build
    def _build(self):
        tk, p, c0 = self.tk, self.p, None
        self.c = c = tk.Canvas(self.root, width=self.Wp, height=p(900), bg=KEY, highlightthickness=0, bd=0)
        c.place(x=0, y=0)
        # a borderless window never takes the keyboard by itself: clicking it does, so Space, M, 1-9 and Esc work
        c.bind("<ButtonPress-1>", lambda e: self.root.focus_force(), add="+")
        c.bind("<Enter>", lambda e: self._set_cap_hover(True), add="+")
        c.bind("<Leave>", lambda e: self._set_cap_hover(False), add="+")
        self._cap_hover = False
        self._set_off, self._set_max, self._set_bar_on, self._bar_job = 0, 0, False, None
        c.bind("<MouseWheel>", self._on_wheel, add="+")
        c.bind("<ButtonPress-1>", self._press_fx, add="+")
        c.bind("<ButtonPress-1>", self._note_press, add="+")
        self._presses: list[tuple] = []
        c.bind("<ButtonRelease-1>", self._release_fx, add="+")
        Wp = self.Wp

        # card: fill, ambient light, sheet, rim, corners on top (disabled: clicks fall through)
        self.card = c.create_rectangle(0, 0, Wp, self.h, fill=CARD, width=0, tags=("bg",))
        self.glow_cap = c.create_image(0, 0, anchor="nw", image=self.art.glow(Wp, p(CAP_H), "cap"),
                                       tags=("bg", "glowcap"), state="hidden")
        self.glow_pan = c.create_image(0, 0, anchor="nw", image=self.art.glow(Wp, p(240), "pan"),
                                       tags=("bg", "glowpan"), state="hidden")
        # the theme's textured card, over the hit areas, under everything else
        self._sheet_name = self.cfg.get("theme") if self.cfg.get("theme") in SHEETS else None
        self._sheet_key = None
        self.sheet = c.create_image(0, 0, anchor="nw", tags=("bg",), state="hidden")
        # the rim over the light and the sheet: created before them, the top edge was painted over (a notch where
        # the corner arcs, drawn above everything, met a top edge with no rim)
        self.rim_top = c.create_line(0, 0, Wp, 0, fill=HAIR, tags=("bg",))
        self.rim_l = c.create_line(0, 0, 0, self.h, fill=HAIR, tags=("bg",))
        self.rim_r = c.create_line(Wp - 1, 0, Wp - 1, self.h, fill=HAIR, tags=("bg",))
        self.rim_b = c.create_line(0, self.h - 1, Wp, self.h - 1, fill=HAIR, tags=("bg",))
        self._fx_build()
        for ev, fn in (("<ButtonPress-1>", self._drag_start), ("<B1-Motion>", self._drag), ("<Button-3>", self._menu),
                       ("<Double-Button-1>", self._double)):
            c.tag_bind("bg", ev, fn)
            c.tag_bind("drag", ev, fn)

        # orb (shared by both sizes; it glides between them)
        self.orb = c.create_image(0, 0, image=self.art.orb(0, dim=True), tags=("orb",))
        self.orb_g = c.create_text(0, 0, text=self.glyph("play"), font=self.F["icon_orb"], fill=ORB_INK, tags=("orb",))
        c.tag_bind("orb", "<Button-1>", lambda e: self._orb_click())
        c.tag_bind("orb", "<Enter>", lambda e: self._orb_hover(True))
        c.tag_bind("orb", "<Leave>", lambda e: self._orb_hover(False))
        self._tipify("orb", lambda: ("Replay the last one" if not (self._cur or self._q) else
                                     "Resume (Space)" if self._paused else "Pause (Space)"))

        # ---- capsule
        self.cap_name = c.create_text(p(66), p(22), anchor="w", text="", font=self.F["name"], fill=FG,
                                      tags=("cap", "capname"))
        self.cap_line = c.create_text(p(66), p(41), anchor="w", text="", font=self.F["line"], fill=MUTED,
                                      tags=("cap", "drag"))
        self.cap_track = c.create_line(p(66), p(55), p(200), p(55), fill=HAIR, width=max(1, p(2)), tags=("cap",))
        self.cap_fill = c.create_line(p(66), p(55), p(66), p(55), fill=LINE or ACC[0], width=max(1, p(2)), tags=("cap",))
        c.tag_bind("capname", "<Button-1>", lambda e: self._open(self._shown or self._call()))
        c.tag_bind("capname", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(self.cap_name, EMBER)))
        c.tag_bind("capname", "<Leave>", lambda e: (c.configure(cursor=""), self._tint(self.cap_name, FG)))
        self._tipify("capname", lambda: "Open this session")
        self.badge = c.create_image(0, p(32), anchor="e", tags=("cap", "badge"), state="hidden")
        self.badge_t = c.create_text(0, p(32), text="", font=self.F["mono_s"], fill=ACC_INK,
                                     tags=("cap", "badge"), state="hidden")
        c.tag_bind("badge", "<Button-1>", lambda e: self._set_mode("panel"))
        self._tipify("badge", lambda: "Open the panel")

        # icon buttons (both sizes)
        self.btn = {}
        for name, glyph, cmd, tip in (
                ("close", "close", self.hide_until_next, "Hide until the next voiceover (Esc)"),
                ("size", "down", self._toggle_mode, lambda: "Smaller" if self.mode == "panel" else "Open the panel"),
                ("mini", "mini", self.minimize, "Minimize to an orb"),
                ("mute", "volume", self.toggle_mute, lambda: "Unmute" if self.vq.muted else
                 "Mute: new replies go to history only (M)"),
                ("gear", "gear", self._toggle_settings, lambda: "Back" if self.view == "settings" else "Settings")):
            self.btn[name] = self._icon_button(name, glyph, cmd, tip)

        # ---- panel
        self.pan_name = c.create_text(p(PAD + ORB + 14), p(31), anchor="w", text="", font=self.F["title"], fill=FG,
                                      tags=("pan", "panname"))
        self.pan_arrow = c.create_text(0, p(31), anchor="w", text="↗", font=self.F["name"], fill=EMBER,
                                       tags=("pan", "panname"))
        self.pan_meta = c.create_text(p(PAD + ORB + 14), p(53), anchor="w", text="", font=self.F["meta"], fill=MUTED,
                                      tags=("pan", "drag"))
        c.tag_bind("panname", "<Button-1>", lambda e: self._open(self._shown or self._call()))
        c.tag_bind("panname", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(self.pan_name, EMBER)))
        c.tag_bind("panname", "<Leave>", lambda e: (c.configure(cursor=""), self._tint(self.pan_name, FG)))
        self._tipify("panname", lambda: "Open this session")
        self.body = c.create_text(p(PAD), 0, anchor="nw", text="", font=self.F["body"], fill=BODY,
                                  width=self.Wp - 2 * p(PAD), tags=("pan", "play", "drag"))
        self.bar_hit = c.create_rectangle(p(PAD) - p(4), 0, Wp - p(PAD) + p(4), 0, fill=CARD, width=0,
                                          tags=("pan", "play", "bar"))
        c.tag_lower(self.bar_hit, self.glow_cap)
        self.bar_track = c.create_line(p(PAD), 0, Wp - p(PAD), 0, fill=HAIR, width=max(1, p(3)), capstyle="round",
                                       tags=("pan", "play", "bar"))
        self.bar_fill = c.create_line(p(PAD), 0, p(PAD), 0, fill=LINE or ACC[0], width=max(1, p(3)), capstyle="round",
                                      tags=("pan", "play", "bar"))
        self.bar_tip = c.create_line(p(PAD), 0, p(PAD), 0, fill=EMBER, width=max(1, p(3)), capstyle="round",
                                     tags=("pan", "play", "bar"))
        self.knob = c.create_image(p(PAD), 0, image=self.art.knob(), tags=("pan", "play", "bar"))
        c.tag_bind("bar", "<ButtonPress-1>", self._scrub_move)
        c.tag_bind("bar", "<B1-Motion>", self._scrub_move)
        c.tag_bind("bar", "<ButtonRelease-1>", self._scrub_end)
        c.tag_bind("bar", "<Enter>", lambda e: c.configure(cursor="hand2"))
        c.tag_bind("bar", "<Leave>", lambda e: c.configure(cursor=""))
        self.skip_bg = c.create_image(0, 0, image=self.art.circle(34, outline=(*INK, 36)),
                                      tags=("pan", "play", "skip"))
        self.skip_g = c.create_text(0, 0, text=self.glyph("next"), font=self.F["icon"], fill=FG,
                                    tags=("pan", "play", "skip"))
        c.tag_bind("skip", "<Button-1>", lambda e: self.vq.skip())
        c.tag_bind("skip", "<Enter>", lambda e: (c.itemconfigure(self.skip_bg, image=self.art.circle(
            34, fill=(*INK, 16), outline=(*INK, 60))), c.configure(cursor="hand2")))
        c.tag_bind("skip", "<Leave>", lambda e: (c.itemconfigure(self.skip_bg, image=self.art.circle(
            34, outline=(*INK, 36))), c.configure(cursor="")))
        self._tipify("skip", lambda: "Skip to the next one (Right arrow)")
        self.times = c.create_text(0, 0, anchor="w", text="", font=self.F["mono"], fill=FAINT, tags=("pan", "play"))
        self.next_t = c.create_text(0, 0, anchor="e", text="", font=self.F["meta"], fill=MUTED, tags=("pan", "play"))

        # calls waiting on you
        self.call_rule = c.create_line(0, 0, 0, 0, fill=LINE or ACC[0], tags=("pan", "ask"))
        self.lane_rule = c.create_line(0, 0, 0, 0, fill=HAIR, tags=("pan",), state="hidden")  # Two lanes divider
        self.call_thread = c.create_text(0, 0, anchor="w", text="", font=self.F["meta"], fill=MUTED,
                                         tags=("pan", "ask", "callfrom"))
        self.call_hold = c.create_text(0, 0, anchor="e", text="● HELD", font=self.F["mono_s"], fill=EMBER,
                                       tags=("pan", "ask", "callhold"))
        self._tipify("callhold", lambda: "Held while you answer: new replies play but don't move this call")
        self.call_eyebrow = c.create_text(0, 0, anchor="w", text="YOUR CALL", font=self.F["eye"], fill=EMBER,
                                          tags=("pan", "ask"))
        self.call_from = c.create_text(0, 0, anchor="w", text="", font=self.F["mono"], fill=MUTED,
                                       tags=("pan", "ask", "callfrom"))
        c.tag_bind("callfrom", "<Button-1>", lambda e: self._open(self._call()))
        c.tag_bind("callfrom", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(
            self.call_from, EMBER if self._lanes() else FG)))
        c.tag_bind("callfrom", "<Leave>", lambda e: (c.configure(cursor=""), self._tint(
            self.call_from, FG if self._lanes() else MUTED)))
        self._tipify("callfrom", lambda: f"{' · '.join(x for x in ((self._call() or {}).get('project'), self._thread(self._call())) if x)}\nClick to open this session")
        self.call_pin = c.create_text(0, 0, anchor="w", text="☆", font=self.F["mono"], fill=FAINT,
                                      tags=("pan", "ask", "callpin"))
        c.tag_bind("callpin", "<Button-1>", lambda e: self._toggle_pin(self._call()))
        c.tag_bind("callpin", "<Shift-Button-1>", lambda e: (self._toggle_pin(self._call(), thread=True), "break")[1])
        c.tag_bind("callpin", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(self.call_pin, EMBER)))
        c.tag_bind("callpin", "<Leave>", lambda e: (c.configure(cursor=""), self._fill(
            self.call_pin, EMBER if self._pinned_state(self._call()) else FAINT)))
        self._tipify("callpin", lambda: {"thread": "Pinned thread (Shift+click to unpin)",
                                         "project": "Pinned project: its calls come first (click to unpin)"}.get(
            self._pinned_state(self._call()), "Pin this project (Shift+click: this thread only)"))
        self.call_act = c.create_text(0, 0, anchor="w", text="●", font=self.F["mono_s"], fill=EMBER,
                                      state="hidden", tags=("pan", "ask"))
        self.call_nav = c.create_text(0, 0, anchor="center", text="", font=self.F["mono"], fill=FAINT,
                                      tags=("pan", "ask"))
        self._nav_bg = {}
        for tag, d, glyph, tip in (("callprev", -1, "left", "Previous call"), ("callnext", 1, "right", "Next call")):
            bg = c.create_image(0, 0, image=self.art.circle(28, outline=(*INK, 36)), tags=("pan", "ask", tag))
            self._nav_bg[tag] = bg
            setattr(self, "call_prev" if d < 0 else "call_next",
                    c.create_text(0, 0, anchor="center", text=self.glyph(glyph), font=self.F["icon_s"], fill=MUTED,
                                  tags=("pan", "ask", tag)))
            c.tag_bind(tag, "<Button-1>", lambda e, d=d: (self._touch(), self._step_call(d)))
            c.tag_bind(tag, "<Double-Button-1>", lambda e, d=d: (self._touch(), self._step_call(d), "break")[2])
            c.tag_bind(tag, "<Enter>", lambda e, bg=bg: (c.configure(cursor="hand2"), c.itemconfigure(
                bg, image=self.art.circle(28, fill=(*INK, 16), outline=(*INK, 60)))))
            c.tag_bind(tag, "<Leave>", lambda e, bg=bg: (c.configure(cursor=""), c.itemconfigure(
                bg, image=self.art.circle(28, outline=(*INK, 36)))))
            self._tipify(tag, lambda tip=tip: tip)
        self.call_new = c.create_text(0, 0, anchor="w", text="", font=self.F["mono_s"], fill=EMBER,
                                      state="hidden", tags=("pan", "ask", "callnew"))
        c.tag_bind("callnew", "<Button-1>", lambda e: self._jump_new())
        c.tag_bind("callnew", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(self.call_new, FG)))
        c.tag_bind("callnew", "<Leave>", lambda e: (c.configure(cursor=""), self._tint(self.call_new, EMBER)))
        self._tipify("callnew", lambda: "Something new came in while you answer. Click to go there")
        self.call_dismiss = c.create_text(0, 0, anchor="e", text="Dismiss", font=self.F["mono"], fill=FAINT,
                                          tags=("pan", "ask", "dismiss"))
        c.tag_bind("dismiss", "<Button-1>", lambda e: self._dismiss())
        c.tag_bind("dismiss", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(self.call_dismiss, FG)))
        c.tag_bind("dismiss", "<Leave>", lambda e: (c.configure(cursor=""), self._tint(self.call_dismiss, FAINT)))
        self.question = c.create_text(p(PAD), 0, anchor="nw", text="", font=self.F["q"], fill=FG,
                                      width=self.Wp - 2 * p(PAD), tags=("pan", "ask", "drag"))
        self.chips: list[tuple] = []
        self.entry_bg = c.create_image(p(PAD), 0, anchor="nw", tags=("pan", "ask"))
        self.entry = tk.Entry(c, bg=CARD_HI, fg=FAINT, insertbackground=FG, relief="flat", bd=0,
                              highlightthickness=0, font=self.F["entry"])
        self.entry_win = c.create_window(p(PAD) + p(16), 0, anchor="w", window=self.entry,
                                         width=self.Wp - 2 * p(PAD) - p(16) - p(48), tags=("pan", "ask"))
        self.ctx_text = tk.Text(c, bg=CARD_HI, fg=BODY, relief="flat", bd=0, highlightthickness=0, wrap="word",
                                font=self.F["snip"], padx=0, pady=0, cursor="arrow", insertwidth=0,
                                selectbackground=BRONZE, spacing1=0, spacing3=self.p(4))
        self.ctx_win = c.create_window(0, 0, anchor="nw", window=self.ctx_text, tags=("pan", "ask"))
        # the review step's note: extra context or requests sent with the answers (Enter = new line)
        self.note = tk.Text(c, bg=CARD_HI, fg=FG, insertbackground=FG, relief="flat", bd=0, highlightthickness=0,
                            wrap="word", font=self.F["entry"], padx=0, pady=0, undo=True, selectbackground=BRONZE)
        self.note_win = c.create_window(0, 0, anchor="nw", window=self.note, tags=("pan", "ask"))
        self.note.bind("<Control-Return>", lambda e: self._note_send())
        self.note.bind("<FocusIn>", lambda e: (self._touch(), self._note_focus(True)))
        self.note.bind("<FocusOut>", lambda e: self._note_focus(False))
        self.note.bind("<Escape>", lambda e: self.root.focus_set())
        self._note_cid, self._note_box = None, None
        self._ctx_shown = False
        self._hint = "Another option, or ask a follow-up"
        self.entry.insert(0, self._hint)
        self.entry.bind("<FocusIn>", self._entry_focus)
        self.entry.bind("<FocusOut>", self._entry_blur)
        self.entry.bind("<Return>", lambda e: self._send_typed())
        self.entry.bind("<Key>", lambda e: self._touch(), add="+")
        self.entry.bind("<Escape>", lambda e: (self.root.focus_set(), "break")[1])
        self.send_bg = c.create_image(0, 0, image=self.art.circle(32, fill=Art._rgba(ACC[0])), tags=("pan", "ask", "send"))
        self.send_g = c.create_text(0, 0, text=self.glyph("send"), font=self.F["icon_s"], fill=ACC_INK,
                                    tags=("pan", "ask", "send"))
        c.tag_bind("send", "<Button-1>", lambda e: self._send_typed())
        c.tag_bind("send", "<Enter>", lambda e: (c.itemconfigure(self.send_bg, image=self.art.circle(
            32, fill=Art._rgba(ACC_HI[0]))), c.configure(cursor="hand2")))
        c.tag_bind("send", "<Leave>", lambda e: (c.itemconfigure(self.send_bg, image=self.art.circle(
            32, fill=Art._rgba(ACC[0]))), c.configure(cursor="")))
        self._tipify("send", lambda: "Send to the session (Enter)")

        # library toggle + list
        self.lib_t = c.create_text(p(PAD), 0, anchor="w", text="QUEUE & HISTORY", font=self.F["eye"], fill=MUTED,
                                   tags=("pan", "libtoggle"))
        self.lib_g = c.create_text(0, 0, anchor="w", text=self.glyph("down"), font=self.F["icon_s"], fill=MUTED,
                                   tags=("pan", "libtoggle"))
        self.lib_count = c.create_text(self.Wp - p(PAD), 0, anchor="e", text="", font=self.F["mono"], fill=FAINT,
                                       tags=("pan", "libtoggle"))
        c.tag_bind("libtoggle", "<Button-1>", lambda e: self._toggle_lib())
        c.tag_bind("libtoggle", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(self.lib_t, FG),
                                                      self._tint(self.lib_g, FG)))
        c.tag_bind("libtoggle", "<Leave>", lambda e: (c.configure(cursor=""), self._tint(self.lib_t, MUTED),
                                                      self._tint(self.lib_g, MUTED)))
        self.lst = tk.Canvas(c, bg=CARD, highlightthickness=0, bd=0, width=self.Wp - 2 * p(PAD), height=p(10))
        self.lst_win = c.create_window(p(PAD), 0, anchor="nw", window=self.lst, width=self.Wp - 2 * p(PAD),
                                       height=p(10), tags=("lib",), state="hidden")
        self.lst.bind("<MouseWheel>", lambda e: self.lst.yview_scroll(int(-e.delta / 40) or (-1 if e.delta > 0 else 1),
                                                                      "units"))
        self.lst.bind("<Button-4>", lambda e: self.lst.yview_scroll(-3, "units"))
        self.lst.bind("<Button-5>", lambda e: self.lst.yview_scroll(3, "units"))
        self.lst.configure(yscrollincrement=self.p(8), yscrollcommand=self._list_sheet)

        # corner masks last: on top of everything, insensitive to the mouse
        self.corner = [c.create_image(0, 0, anchor="nw", state="disabled") for _ in range(4)]
        self._radius = None
        self._edge = None

        root = self.root
        root.bind("<Escape>", lambda e: self.hide_until_next())
        root.bind("<space>", lambda e: self._key(self.toggle_pause))
        root.bind("<Right>", lambda e: self._key(self.vq.skip))
        root.bind("<m>", lambda e: self._key(self.toggle_mute))
        root.bind("<Return>", lambda e: self._key(self._enter))
        root.bind("<s>", lambda e: self._key(self._skip_question))
        for i in range(1, 10):
            root.bind(str(i), lambda e, i=i: self._key(lambda: self._pick_number(i)))

    def _key(self, fn):
        if self.root.focus_get() in (self.entry, self.note):
            return
        self._last_key = time.time()                 # keyboard actions never animate
        fn()

    def _icon_button(self, name, glyph, cmd, tip):
        c, tag = self.c, f"btn_{name}"
        bg = c.create_image(0, 0, image=self.art.circle(30, fill=(*INK, 16)), state="hidden", tags=(tag,))
        g = c.create_text(0, 0, text=self.glyph(glyph), font=self.F["icon"], fill=MUTED, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", lambda e: cmd())

        def hover(on):
            c.itemconfigure(bg, state="normal" if on else "hidden")
            self._fill(g, FG if on else self._btn_color(name))
            c.configure(cursor="hand2" if on else "")
        c.tag_bind(tag, "<Enter>", lambda e: hover(True))
        c.tag_bind(tag, "<Leave>", lambda e: hover(False))
        self._tipify(tag, tip if callable(tip) else (lambda: tip))
        return {"bg": bg, "g": g, "tag": tag, "glyph": glyph}

    def _btn_color(self, name):
        if name == "mute" and self.vq.muted or name == "gear" and self.view == "settings":
            return EMBER
        return MUTED

    def _set_glyph(self, name, glyph):
        b = self.btn[name]
        if b["glyph"] != glyph:
            b["glyph"] = glyph
            self.c.itemconfigure(b["g"], text=self.glyph(glyph))

    # ---------------------------------------------------------- tooltips
    def _tipify(self, tag, text_fn):
        self.c.tag_bind(tag, "<Enter>", lambda e: self._tip_arm(text_fn), add="+")
        self.c.tag_bind(tag, "<Leave>", lambda e: self._tip_hide(), add="+")
        self.c.tag_bind(tag, "<ButtonPress>", lambda e: self._tip_hide(), add="+")

    def _tip_arm(self, text_fn):
        self._tip_hide()
        self._tip_job = self.root.after(550, lambda: self._tip_show(text_fn()))

    def _tip_show(self, text):
        tk = self.tk
        self._tip_job = None
        x, y = self.root.winfo_pointerx(), self.root.winfo_pointery()
        t = self._tip = tk.Toplevel(self.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=HAIR)
        tk.Label(t, text=text, bg=CARD_HI, fg=BODY, font=self.F["meta"], padx=self.p(8), pady=self.p(4)).pack(
            padx=1, pady=1)
        t.update_idletasks()
        tx = min(x - t.winfo_reqwidth() // 2, self.root.winfo_screenwidth() - t.winfo_reqwidth() - self.p(8))
        t.geometry(f"+{max(self.p(8), tx)}+{y + self.p(18)}")

    def _tip_hide(self):
        if self._tip_job:
            self.root.after_cancel(self._tip_job)
            self._tip_job = None
        if self._tip:
            self._tip.destroy()
            self._tip = None

    # ---------------------------------------------------------- window
    def _place(self):
        x = self.root.winfo_screenwidth() - self.Wp - self.p(24)
        self.root.geometry(f"{self.Wp}x{self.h}+{x}+{self.p(24)}")
        self._xy = (x, self.p(24))

    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self._press_at, self._dragged = (e.x_root, e.y_root), False

    def _bare(self, y, cursor) -> bool:
        """A click on empty background: not a control, not the call header row."""
        band = getattr(self, "_call_band", None) if self.mode == "panel" else None
        return cursor != "hand2" and not (band and band[0] <= y <= band[1])

    def _note_press(self, e):
        self._presses = self._presses[-3:] + [(e.time, self._bare(e.y, self.c.cget("cursor")))]

    def _double(self, e):
        """Double-click on empty background opens or collapses the player. Both clicks must land on bare
        background (a fast click on a nav arrow then a near miss must not collapse it), and not after a drag."""
        if getattr(self, "_dragged", False) or self.view == "settings" or not self._bare(e.y, self.c.cget("cursor")):
            return
        first = [b for t, b in self._presses if t < e.time]
        if not first or not first[-1]:
            return
        self._toggle_mode()

    def _drag(self, e):
        px, py = getattr(self, "_press_at", (e.x_root, e.y_root))
        if abs(e.x_root - px) + abs(e.y_root - py) > self.p(4):
            self._dragged = True
        x, y = e.x_root - self._dx, e.y_root - self._dy
        self._xy = (x, y)
        self.root.geometry(f"+{x}+{y}")

    def _glow_rings(self, k: float, recolor=True):
        """Inner glow: rings inside the rim in the pulse colour, fading inwards. Straight parts are Tk lines
        (not jagged); the four corners are antialiased images that end exactly where the lines start."""
        c, p = self.c, self.p
        size = p(int(self.cfg.get("glow_size") or 0))
        step = max(1, p(2))
        n = size // step if size else 0
        while len(self._rings) < n:
            self._rings.append([c.create_line(0, 0, 0, 0, width=step, fill=CARD, state="hidden", tags=("bg", "ring"))
                                for _ in range(4)])
        while len(self._rings) > n:
            for ln in self._rings.pop():
                c.delete(ln)
        if not self._ring_corner:
            self._ring_corner = [c.create_image(0, 0, anchor="nw", state="hidden", tags=("bg", "ring"))
                                 for _ in range(4)]
        self._ring_k = k
        if not n or k <= 0.01:
            c.itemconfigure("ring", state="hidden")
            return
        rim = self.cfg.get("rim_color") or AMBER
        r, w, h = self._radius or 0, self.Wp, self.h
        if recolor or not getattr(self, "_ring_cols", None):
            # a faint ring would be darker than the card's ambient light behind it: leave it out
            self._ring_cols = [mix(CARD, rim, a) if a >= 0.09 else None
                               for a in (k * 0.8 * (1 - i / n) ** 1.7 for i in range(n))]
        cols = self._ring_cols
        s = min(max(r, 1 + n * step), w // 2, h // 2)  # corner square: the whole curve of every ring
        for i, lines in enumerate(self._rings):
            y = 1 + i * step + step / 2
            for ln, xy in zip(lines, ((s, y, w - s, y), (s, h - y, w - s, h - y),     # mirror of the top/left band
                                      (y, s, y, h - s), (w - y, s, w - y, h - s))):
                c.coords(ln, *xy)
                if cols[i]:
                    c.itemconfigure(ln, fill=cols[i], state="disabled")
                else:
                    c.itemconfigure(ln, state="hidden")
        imgs = self.art.glow_corners(s, r, step, tuple(cols))
        for item, img, xy in zip(self._ring_corner, imgs, ((0, 0), (w - s, 0), (0, h - s), (w - s, h - s))):
            c.coords(item, *xy)
            c.itemconfigure(item, image=img, state="disabled")
        c.tag_raise("ring", self.sheet)

    def _set_height(self, h: int):
        h = max(self.p(CAP_H), int(h))
        self.h = h
        if getattr(self, "_rings", None) and self._ring_k > 0.01:
            self._glow_rings(self._ring_k, recolor=False)
        c, Wp = self.c, self.Wp
        if h > int(c.cget("height")):                # the canvas must cover the whole window
            c.configure(height=h + self.p(200))
        c.coords(self.card, 0, 0, Wp, h)
        self._sheet_fit(h)
        c.coords(self.rim_l, 0, 0, 0, h)
        c.coords(self.rim_r, Wp - 1, 0, Wp - 1, h)
        c.coords(self.rim_b, 0, h - 1, Wp, h - 1)
        r = self._radius or 0
        for i, (x, y) in enumerate(((0, 0), (Wp - r, 0), (0, h - r), (Wp - r, h - r))):
            c.coords(self.corner[i], x, y)
        x, y = getattr(self, "_xy", (self.root.winfo_x(), self.root.winfo_y()))
        self.root.geometry(f"{Wp}x{h}+{x}+{y}")
        if getattr(self, "_edge_items", None):
            self._edge_draw()
        self._glass_shape()  # the bottom corners move over the ambient light

    def _sheet_fit(self, h: int):
        """Draw the sheet for the settled height; while the card grows or shrinks, the taller one shows."""
        if not self._sheet_name:
            return
        th = max(h, self._target_h)
        old = self._sheet_key
        if old and (old[1] == th or (h != self._target_h and old[1] > th)):
            return
        self._sheet_key = (self.Wp, th)
        self._sheet_pil = self.art.sheet(self._sheet_name, self.Wp, th)
        self._sheet_img = self.art.TK.PhotoImage(self._sheet_pil)
        self.c.itemconfigure(self.sheet, image=self._sheet_img, state="disabled")
        self._list_sheet()

    def _list_sheet(self, *_):
        """The history list is its own canvas: give it the piece of the sheet it covers, still while it scrolls."""
        if not self._sheet_name or not self._sheet_key:
            return
        l = self.lst
        x, y = (int(v) for v in (self.c.coords(self.lst_win) or (0, 0)))
        w, h = int(l.cget("width")), int(float(self.c.itemcget(self.lst_win, "height") or 0))
        if h < 2:
            return
        key = (x, y, w, h, self._sheet_name, self._sheet_key)
        if key != getattr(self, "_lst_key", None):
            self._lst_key = key
            self._lst_img = self.art.TK.PhotoImage(self._sheet_pil.crop((x, y, x + w, y + h)))
        top = l.canvasy(0)
        if l.find_withtag("sheet") and (l.itemcget("sheet", "image"), l.coords("sheet")[1]) == (str(self._lst_img), top):
            return  # a redraw calls back here: touching the item again would never end
        if not l.find_withtag("sheet"):
            l.create_image(0, 0, anchor="nw", tags=("sheet",), state="disabled")
        l.itemconfigure("sheet", image=self._lst_img)
        l.coords("sheet", 0, top)
        l.tag_lower("sheet")
        l.tag_lower("rowbg", "sheet")

    def _set_shape(self, radius: int, edge: str):
        if (radius, edge) == (self._radius, self._edge):
            return
        self._radius, self._edge = radius, edge
        masks = (self.art.corners(radius, edge, CornerGlass.INSET, ring=False) if self._use_glass
                 else self.art.corners(radius, edge))
        for item, img in zip(self.corner, masks):
            self.c.itemconfigure(item, image=img)
        self._glass_shape()
        for line in (self.rim_l, self.rim_r, self.rim_b, self.rim_top):
            self._fill(line, edge)
        self._set_height(self.h)

    def _resize(self, target: int, instant=False):
        target = int(target)
        if target == self._target_h and not instant:
            return
        self._target_h = target
        start = self.h
        if instant or not self._visible or abs(target - start) < 2:
            self._anims.pop("height", None)
            self._set_height(target)
            return
        self._anim("height", 0.24 if target > start else 0.17,
                   lambda t: self._set_height(start + (target - start) * t), ease=ease_out)

    def _fade_window(self, to: float, done=None, dur=0.18):
        try:
            start = float(self.root.attributes("-alpha"))
        except (self.tk.TclError, ValueError):
            start = 1.0

        def step(t):
            try:
                self._set_alpha(start + (to - start) * t)
            except self.tk.TclError:
                pass
        self._anim("alpha", dur, step, ease=ease_out, done=done)

    def show(self):
        self.hidden_until, self.hidden_for_next = 0.0, None
        if self.cfg.get("minimized"):
            if not self._mini:
                self.minimize()
            return
        if self._visible:
            return
        self._visible = True
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self._glass_show()
        x, y = self._xy
        self.root.geometry(f"+{x}+{y - self.p(10)}")
        self._anim("slide", 0.28, lambda t: self.root.geometry(f"+{x}+{round(y - self.p(10) * (1 - t))}"))
        self._fade_window(self._alpha())
        self._level = -1

    def _band(self):
        """Colour of the outermost inner-glow ring when it shows (CornerGlass's band must match it)."""
        a = (self._ring_k if self._rings else 0.0) * 0.8
        return mix(CARD, self.cfg.get("rim_color") or AMBER, a) if a >= 0.09 else None

    def _backdrop(self):
        """(key, image): the card and its ambient light under the four corners, quadrants of a 2r square."""
        r, Wp, h, p = self._radius, self.Wp, self.h, self.p
        cap = self.mode == "cap"
        if self._sheet_name and self._sheet_key:
            key = ("sheet", r, h, self._sheet_key)
            if getattr(self, "_bd", (None,))[0] != key:
                img = self.art.I.new("RGB", (2 * r, 2 * r))
                for (x, y), q in zip(((0, 0), (Wp - r, 0), (0, h - r), (Wp - r, h - r)), ((0, 0), (r, 0), (0, r), (r, r))):
                    img.paste(self._sheet_pil.crop((x, y, x + r, y + r)), q)
                self._bd = (key, img)
            return self._bd
        gw, gh, kind = Wp, p(CAP_H) if cap else p(240), "cap" if cap else "pan"
        spots = ((0, 0), (Wp - r, 0), (0, h - r), (Wp - r, h - r))
        key = (kind, r, Wp, tuple(min(y, gh) for _, y in spots))
        if getattr(self, "_bd", (None,))[0] != key:
            art = self.art
            ck = ("card_lit", gw, gh, kind, r)
            lit = art._cache.get(ck)
            if lit is None:
                lit = art.I.new("RGBA", (gw, gh + r), art._rgba(CARD))
                lit.alpha_composite(art.glow_pil(gw, gh, kind))
                lit = art._cache[ck] = lit.convert("RGB")
            img = art.I.new("RGB", (2 * r, 2 * r), _rgb(CARD))
            for (x, y), q in zip(spots, ((0, 0), (r, 0), (0, r), (r, r))):
                if y < gh:
                    img.paste(lit.crop((x, y, x + r, y + r)), q)
            self._bd = (key, img)
        return self._bd

    def _glass_shape(self):
        if not self._glass or not self._radius:
            return
        band, bd = self._band(), self._backdrop()
        light = self._corner_light(band, bd)
        key = (self._radius, self._edge, band or bd[0], light and light[0])
        if key != getattr(self, "_glass_key", None):
            self._glass_key = key
            self._glass.shape(self._radius, self._edge or HAIR, band, bd, light)

    # ---------------------------------------------------------- spotlight and shimmer
    def _fx_build(self):
        """Light over the card and its hit areas, under all content: drifting glows, the edge and its ring."""
        c = self.c
        self._fx_imgs, self._foil_imgs = [], []
        self._fx = fx_of(self.cfg.get("theme"), self.cfg.get("spotlight"))
        self._foil_on = self.cfg.get("theme") == "daylight"
        self._spot_at, self._spot_key, self._fire, self._slow, self._foil_sub = None, None, None, 0, [None] * 4
        self._drift_items, self._spot_rim, self._orb_lit = [], [], None
        # a loop from before a rebuild keeps running and just finds the new items
        self._edge_items = [c.create_image(0, 0, anchor="nw", state="disabled", tags=("bg", "edge")) for _ in range(4)] \
            if self._foil_on else []
        if not self._fx:
            return
        for rgb, peak in self._fx["glows"]:
            self._drift_items.append(c.create_image(0, 0, image=self.art.disc(round(self.Wp * 0.42), rgb, peak),
                                                    state="disabled", tags=("bg",)))
        self._spot_rim = [c.create_image(0, 0, anchor="nw", state="hidden", tags=("bg", "edge", "spotrim")) for _ in range(4)]
        self._orb_lit = c.create_image(0, 0, state="hidden")
        self._drift_place(time.time())
        self._drift_kick()
        self._spot_kick()

    def _drift_place(self, t: float):
        for i, item in enumerate(self._drift_items):
            x, y = drift_at(i, t)
            self.c.coords(item, round(x * self.Wp), round(y * self.h))

    def _drift_kick(self):
        if not getattr(self, "_drift_job", None):
            self._drift_job = self.root.after(250, self._drift)

    def _drift(self):
        """4 frames a second (about 2 px a step, unseen on a soft glow), only while the player is on screen and motion is on."""
        self._drift_job = None
        if not self._drift_items or self._reduced() or not self._visible:
            return  # _tick_once starts it again
        self._drift_place(time.time())
        self._drift_kick()

    def _spot_kick(self, e=None):
        if self._fx and not getattr(self, "_spot_job", None):
            self._spot_due = time.perf_counter()
            self._spot_job = self.root.after(1, self._spot)

    def _spot(self):
        """Follow the pointer, also outside the card (the light reaches in): 30 fps while it moves, slow otherwise.
        A frame costs its own work plus how late it ran (the repaint of the last frame and anything else on the
        UI thread). It backs off when frames are slow and stops when they stay slow."""
        self._spot_job = None
        if not self._fx:
            return
        if not self._visible:
            self._spot_draw(None)
            self._title_fire(None)
            return  # _tick_once starts it again
        t0 = time.perf_counter()
        if self._slow >= SPOT_SLOW_RUN and t0 - getattr(self, "_slow_at", t0) > SPOT_REARM_S:
            self._slow = 0
        late = max(0.0, t0 - getattr(self, "_spot_due", t0)) * 1000
        x, y = self.root.winfo_pointerx() - self.root.winfo_rootx(), self.root.winfo_pointery() - self.root.winfo_rooty()
        d = max(-x, x - self.Wp, -y, y - self.h, 0)
        at = (x - x % 3, y - y % 3) if d <= self.p(SPOT_REACH) and self._slow < SPOT_SLOW_RUN else None  # 3 px steps
        wave = self._wave()
        moved = at != self._spot_at
        if moved or at:
            self._spot_draw(at)
        self._title_fire(wave)
        ms = (time.perf_counter() - t0) * 1000 + late  # no update_idletasks here: forcing a redraw in a timer can lock up
        if moved and at:
            self._slow = self._slow + 1 if ms > SPOT_SLOW_MS else 0
            if self._slow == SPOT_SLOW_RUN:
                self._slow_at = t0
                if not getattr(self, "_slow_logged", False):
                    self._slow_logged = True
                    self.api.log(f"spotlight paused {SPOT_REARM_S}s: {SPOT_SLOW_RUN} frames over {SPOT_SLOW_MS} ms (last {ms:.0f} ms)")
                self._spot_draw(None)
        wait = 33 if moved or wave is not None else 100 if at else 150
        wait = max(wait, int(ms * 3))
        self._spot_due = time.perf_counter() + wait / 1000
        self._spot_job = self.root.after(wait, self._spot)

    def _wave(self):
        """Time in the title's ignite cycle while speaking (None at rest or with motion off)."""
        if not self._cur or self._paused or self._reduced():
            return None
        t = time.time() % IGNITE
        n = len(self.c.itemcget(self.cap_name if self.mode == "cap" else self.pan_name, "text"))
        return t if t < 0.4 + n * 0.055 + 0.22 * IGNITE else None

    def _spot_draw(self, at):
        """Light for the pointer at `at` (card px, may lie outside), or None: too far away."""
        self._spot_at = at
        if not self._fx:
            return
        c, fx, art, w, h, r = self.c, self._fx, self.art, self.Wp, self.h, self._radius or 0
        key = (at, w, h, r, self._edge, self._band(), self._sheet_key)
        if key == self._spot_key:
            return
        self._spot_key = key
        self._edge_draw()
        if at is None:
            c.itemconfigure(self._orb_lit, state="hidden")
            c.itemconfigure("spotrim", state="hidden", image="")
            self._glass_shape()
            return
        x, y = at
        e, reach, imgs = self._edge_px(), self.p(SPOT_RIM), []
        ie = math.ceil(e)
        for item, (x0, y0, x1, y1) in zip(self._spot_rim, ((r, ie, w - r, ie + 1), (r, h - ie - 1, w - r, h - ie),
                                                           (ie, r, ie + 1, h - r), (w - ie - 1, r, w - ie, h - r))):
            x0, x1, y0, y1 = max(x0, x - reach), min(x1, x + reach), max(y0, y - reach), min(y1, y + reach)
            if x0 >= x1 or y0 >= y1:
                c.itemconfigure(item, state="hidden", image="")  # never keep a name Tk has dropped
                continue
            img = art.TK.PhotoImage(art.ring(self._under((x0, y0, x1, y1)), x - x0, y - y0, fx))
            imgs.append(img)
            c.coords(item, x0, y0)
            c.itemconfigure(item, image=img, state="disabled")
        self._fx_imgs = imgs  # Tk keeps no reference of its own
        self._orb_light(x, y)
        self._glass_shape()

    def _edge_px(self) -> float:
        return FOIL_EDGE * self.S if self._foil_on else 1.0

    def _under(self, box: tuple):
        """What the card shows in `box` (RGB): the inner glow's colour while it pulses, or the sheet."""
        band = self._band()
        if self._sheet_name and self._sheet_key and not band:
            return self._sheet_pil.crop(box)
        return self.art.I.new("RGB", (box[2] - box[0], box[3] - box[1]), _rgb(band or CARD))

    def _foil_xs(self):
        """Where the copper glints on the top and on the bottom edge: at the pointer on the half it is in, else at
        rest. Tk repaints the box around everything that changed, so two edges at once repainted the whole card."""
        rest, at = -9999 * self.S, self._spot_at if self._fx else None
        if not at:
            return rest, rest
        return (at[0], rest) if at[1] < self.h / 2 else (rest, at[0])

    def _edge_draw(self):
        """The copper foil edge: 1.5 px, bright where the pointer is. Only an edge that changed is redrawn."""
        if not self._edge_items:
            return
        c, art, w, h, r, e = self.c, self.art, self.Wp, self.h, self._radius or 0, self._edge_px()
        tx, bx = self._foil_xs()
        rest, n = -9999 * self.S, math.ceil(e)
        if len(self._foil_imgs) != 4:
            self._foil_imgs, self._foil_sub = [""] * 4, [None] * 4
        for i, (horizontal, flip, xy, fx_) in enumerate(((True, False, (r, 0), tx), (True, True, (r, h - n), bx),
                                                         (False, False, (0, r), rest), (False, True, (w - n, r), rest))):
            key = (round(fx_), w, h, r, n)
            if key == self._foil_sub[i]:
                continue
            self._foil_sub[i] = key
            size = (w - 2 * r, n) if horizontal else (n, h - 2 * r)
            if min(size) < 1:
                self._foil_imgs[i] = ""
                c.itemconfigure(self._edge_items[i], image="")
                continue
            row = art.foil(w, fx_)
            im = (row.crop((r, 0, w - r, 1)) if horizontal else row.crop((xy[0], 0, xy[0] + n, 1))).resize(size, art.I.NEAREST)
            cover = art.I.new("L", (1, n) if horizontal else (n, 1), 255)
            if n > e:  # the last pixel is part covered
                at = 0 if flip else n - 1
                cover.putpixel((0, at) if horizontal else (at, 0), round(255 * (1 - n + e)))
            im.putalpha(cover.resize(size, art.I.NEAREST))
            self._foil_imgs[i] = art.TK.PhotoImage(im)
            c.coords(self._edge_items[i], *xy)
            c.itemconfigure(self._edge_items[i], image=self._foil_imgs[i])

    def _corner_light(self, band=None, bd=None):
        """(key, foil, ring, edge px) for the four corners as quadrants of a 2r square, or None: a plain edge."""
        r, at, art = self._radius, getattr(self, "_spot_at", None), self.art
        if not getattr(self, "_fx", None):
            at = None
        if not at and not self._foil_on:
            return None
        w, h, reach = self.Wp, self.h, self.p(SPOT_RIM)
        spots = list(zip(((0, 0), (w - r, 0), (0, h - r), (w - r, h - r)), ((0, 0), (r, 0), (0, r), (r, r))))
        foil = ring = None
        if self._foil_on:
            tx, bx = self._foil_xs()
            foil, rows = art.I.new("RGB", (2 * r, 2 * r)), (art.foil(w, tx), art.foil(w, bx))
            for (cx, cy), q in spots:
                foil.paste(rows[cy > 0].crop((cx, 0, cx + r, 1)).resize((r, r), art.I.NEAREST), q)
        near = [] if not at else [((cx, cy), q) for (cx, cy), q in spots if max(cx - at[0], 0, at[0] - cx - r) ** 2
                                  + max(cy - at[1], 0, at[1] - cy - r) ** 2 < reach ** 2]
        if near:
            base = art.I.new("RGB", (2 * r, 2 * r), _rgb(band)) if band else (bd or self._backdrop())[1]
            ring = base.copy()
            for (cx, cy), q in near:
                ring.paste(art.ring(base.crop((*q, q[0] + r, q[1] + r)), at[0] - cx, at[1] - cy, self._fx), q)
        if not foil and not ring:
            return None
        return ((tuple(map(round, self._foil_xs())) if foil else None, at if near else None, w, h), foil, ring,
                self._edge_px())

    def _orb_light(self, x: int, y: int):
        """The spotlight's warm blend on the orb."""
        c, art, p = self.c, self.art, self.p
        ox, oy = c.coords(self.orb) or (0, 0)
        d, reach = p(ORB), p(216)
        if c.itemcget(self.orb, "state") == "hidden" or (ox - x) ** 2 + (oy - y) ** 2 > (reach + d) ** 2:
            c.itemconfigure(self._orb_lit, state="hidden")
            return
        x0, y0 = int(ox - d / 2), int(oy - d / 2)
        if "orbmask" not in art._cache:
            m = art.I.new("L", (d * 4, d * 4), 0)
            art.D.Draw(m).ellipse((0, 0, d * 4 - 1, d * 4 - 1), fill=255)
            art._cache["orbmask"] = m.resize((d, d), art.I.LANCZOS)
        im = art.I.new("RGBA", (d, d), (255, 200, 140, 0))
        im.putalpha(art.mul(art._cache["orbmask"], art.falloff(reach, self._fx["art"], 1).crop(
            (x0 - x + reach, y0 - y + reach, x0 - x + reach + d, y0 - y + reach + d))))
        self._orb_img = art.TK.PhotoImage(im)
        c.coords(self._orb_lit, x0 + d / 2, y0 + d / 2)
        c.itemconfigure(self._orb_lit, image=self._orb_img, state="disabled")
        c.tag_raise(self._orb_lit, self.orb)

    def _title_fire(self, wave):
        """While speaking, the title catches fire and cools (the whole word: per-letter pieces jittered and lagged)."""
        c = self.c
        title = self.cap_name if self.mode == "cap" else self.pan_name
        base = self._fills.get(title, FG)
        col = ignite(0, wave, base, self._fx["ig"]) if wave is not None and self._fx else None
        want = (title, col)
        if want == self._fire:
            return
        old, self._fire = self._fire, want
        if old and old[0] != title and old[1]:
            c.itemconfigure(old[0], fill=self._fills.get(old[0], FG))
        c.itemconfigure(title, fill=col or base)

    def _set_alpha(self, a: float):
        self.root.attributes("-alpha", a)
        if self._glass:
            self._glass.set_alpha(a)

    def _glass_show(self):
        if self._use_glass and not self._glass:
            try:
                self._glass = CornerGlass(self.root, self.art)
                self._glass.alpha = float(self.root.attributes("-alpha"))
                self._glass_key = None
                self._glass_shape()
            except Exception as e:
                self.api.log(f"corner glass off: {e!r}")
                self._glass, self._use_glass = None, False
                r, edge, self._radius = self._radius, self._edge, None
                if r:
                    self._set_shape(r, edge or HAIR)
        if self._glass:
            self._glass.show()

    def _orb_offset(self):
        """Where the orb's centre sits inside the player, in device px."""
        p = self.p
        return (p(9 + ORB / 2), p(CAP_H / 2)) if self.mode == "cap" else (p(PAD + ORB / 2), p(PAD + ORB / 2))

    def minimize(self):
        """Shrink to a small ember orb where the player's orb is (kept across restarts)."""
        self.cfg.update(minimized=True)
        if self._mini:
            return
        ox, oy = self._orb_offset()
        x, y = self._xy
        self._tip_hide()
        if self._visible:
            self._withdraw()
        else:
            self.root.withdraw()
        self._mini = MiniOrb(self, x + ox, y + oy)
        self._mini.render(0, not (self._cur or self._q), len(self._calls))
        self._kick()

    def restore(self):
        """Back from the orb to the player, exactly where it was (same spot, same size) before minimizing."""
        self.cfg.update(minimized=False)
        if self._mini:
            self._mini.destroy()
            self._mini = None
            if not self._on_screen():
                self._reset_position()
        self.show()

    def summon(self):
        """Bring the player back for sure (the "Voice player" shortcut, POST /show): onto a visible screen,
        un-hidden, and redrawn from scratch in case the window lost its picture."""
        if self.cfg.get("minimized") or self._mini:
            self.restore()
            return
        if not self._on_screen():
            self._reset_position()
        if self._visible:
            self.root.after(10, self._rebuild)
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self._set_alpha(self._alpha())
            if self._glass:
                self._glass.show()
        else:
            self.show()

    # ---------------------------------------------------------- taskbar button
    def _taskbar_anchor(self):
        """The player's taskbar button. The card is a borderless tool window, which gets no button, so Win+D
        hid it for good. This invisible normal window owns the button: Win+D or a click on the button while it
        is active minimizes it, and the player hides with it; a click or Alt+Tab brings the player back."""
        tk = self.tk
        a = tk.Toplevel(self.root)
        a.title("Claude VoicePlayer")
        a.geometry("1x1+-32000+-32000")
        try:
            a.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        a.protocol("WM_DELETE_WINDOW", self.minimize)  # "Close window" on the button: down to the orb
        a.bind("<Unmap>", lambda e: e.widget is a and a.state() == "iconic" and self._tb_hide())
        a.bind("<Map>", lambda e: e.widget is a and self._tb_show())
        a.bind("<FocusIn>", lambda e: e.widget is a and self._tb_show())
        return a

    def _tb_hide(self):
        self._tb_hidden = True
        self._tip_hide()
        if self._mini:
            self._mini.top.withdraw()
            if self._mini.glass:
                self._mini.glass.u.ShowWindow(self._mini.glass.hw[0], 0)
        elif self._visible:
            self.hide_until_next()  # back for the next voiceover, like the menu's hide

    def _tb_show(self):
        if self._tb_hidden or not (self._visible or self._mini):
            self._tb_hidden = False
            self.summon()

    def _on_screen(self) -> bool:
        """True when the player's top-left area lies on a connected monitor (Windows; elsewhere assume so)."""
        if sys.platform != "win32":
            return True
        try:
            import ctypes
            from ctypes import wintypes as W
            x, y = self._xy
            u = ctypes.windll.user32
            u.MonitorFromRect.restype = ctypes.c_void_p
            rc = W.RECT(x, y, x + self.p(60), y + self.p(40))
            return bool(u.MonitorFromRect(ctypes.byref(rc), 0))  # MONITOR_DEFAULTTONULL
        except Exception:
            return True

    def _work_area(self, x=None, y=None):
        """(left, top, right, bottom) of the work area (no taskbar) of the monitor at x, y (default: the player)."""
        if x is None:
            x, y = self._xy
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes as W

                class MI(ctypes.Structure):
                    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]
                u = ctypes.windll.user32
                u.MonitorFromRect.restype = ctypes.c_void_p
                rc = W.RECT(x, y, x + self.p(60), y + self.p(40))
                mon = u.MonitorFromRect(ctypes.byref(rc), 2)  # MONITOR_DEFAULTTONEAREST
                mi = MI()
                mi.cbSize = ctypes.sizeof(MI)
                if u.GetMonitorInfoW(ctypes.c_void_p(mon), ctypes.byref(mi)):
                    w = mi.rcWork
                    return w.left, w.top, w.right, w.bottom
            except Exception:
                pass
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _room(self) -> int:
        """The tallest the player may grow from where it is without leaving the work area."""
        return max(self.p(240), self._work_area()[3] - self._xy[1] - self.p(12))

    def _alpha(self) -> float:
        return float(self.cfg.get("opacity"))

    def _withdraw(self):
        self._visible = False

        def gone():
            if not self._visible:
                self.root.withdraw()
                if self._glass:
                    self._glass.hide()
        self._fade_window(0.0, done=gone, dur=0.14)

    def _hide(self, secs):
        self.hidden_for_next = None
        self.hidden_until = time.time() + secs
        self._withdraw()

    def hide_until_next(self):
        cur = self.vq.state()["current"]
        self.hidden_until = 0.0
        self.hidden_for_next = (cur or {}).get("id", "")
        self._withdraw()

    def quit(self):
        self.vq.stop()
        if self._glass:
            self._glass.destroy()
        if self._mini:
            self._mini.destroy()
        self.root.destroy()

    def toggle_mute(self):
        self.vq.set_muted(not self.vq.muted)
        self._tick_once()

    def toggle_pause(self):
        self.vq.resume() if self.vq.paused else self.vq.pause()
        self._tick_once()

    def _menu(self, e):
        m = self.tk.Menu(self.root, tearoff=0)
        if self._mini:
            m.add_command(label="Restore the player", command=self.restore)
        else:
            m.add_command(label="Minimize to an orb", command=self.minimize)
        m.add_command(label="Hide until the next voiceover", command=self.hide_until_next)
        m.add_command(label="Hide for 1 hour", command=lambda: self._hide(3600))
        proj = (self._shown or {}).get("project")
        if proj and hasattr(self.vq, "quiet_project"):
            m.add_command(label=f"Mute {proj} for 1 hour", command=lambda: self.vq.quiet_project(proj, 3600))
        if self.mode == "panel" and self._call():
            self._pin_menu(m, self._call())
        m.add_separator()
        m.add_command(label="Clear the queue", command=self.vq.clear)
        m.add_command(label="Quit voice queue", command=self.quit)
        m.tk_popup(e.x_root, e.y_root)

    # ---------------------------------------------------------- sizes
    def _toggle_mode(self):
        self._set_mode("cap" if self.mode == "panel" else "panel")

    def _set_mode(self, mode, auto=False):
        if mode == self.mode:
            return
        self.mode = mode
        if mode == "cap":
            self.lib = False
            self.view = "now"
            self.c.delete("set")
            self.c.delete("setmask")
            self._set_off = self._set_max = 0
            self._auto_open = None
            if self.root.focus_get() is self.entry:
                self.root.focus_set()
        self._apply_mode()

    def _toggle_lib(self):
        self.lib = not self.lib
        self._lib_sig = None
        self._layout_key = None
        self._tick_once()

    def _apply_mode(self, instant=False):
        c, p = self.c, self.p
        cap = self.mode == "cap"
        self._layout_key = None
        if cap:
            c.itemconfigure("pan", state="hidden")
            c.itemconfigure("lib", state="hidden")
            c.itemconfigure("glowpan", state="hidden")
            c.itemconfigure("cap", state="normal")
            c.itemconfigure("glowcap", state="hidden" if self._sheet_name else "disabled")
        else:
            c.itemconfigure("cap", state="hidden")
            c.itemconfigure("glowcap", state="hidden")
        self._set_shape(p(CAP_H) // 2 if cap else p(R_PANEL), self._edge or HAIR)
        self._set_glyph("size", "down" if cap else "up")
        # orb glides to its spot; buttons move with it
        ox0, oy0 = c.coords(self.orb) or (0, 0)
        ox1, oy1 = (p(9 + ORB / 2), p(CAP_H / 2)) if cap else (p(PAD + ORB / 2), p(PAD + ORB / 2))

        def orb_to(t):
            x, y = ox0 + (ox1 - ox0) * t, oy0 + (oy1 - oy0) * t
            c.coords(self.orb, x, y)
            c.coords(self.orb_g, x, y)
        if instant or not self._visible:
            orb_to(1.0)
        else:
            self._anim("orb", 0.3, orb_to, ease=ease_in_out)
        self._place_buttons()
        if cap:
            self._resize(p(CAP_H), instant=instant)
        self._tick_once(force=True)
        if cap:
            self._reveal("cap")
        else:
            self._reveal("pan")
            if not instant:
                for tag in ("play", "ask"):
                    self._glide(tag, 0, -self.p(8), dur=0.24)
                self._stagger_chips()

    def _set_cap_hover(self, on: bool):
        """Hovering the capsule shows a minimize button in the badge's place."""
        if on == self._cap_hover:
            return
        self._cap_hover = on
        if self.mode == "cap":
            self._place_buttons()
            self._tick_once(force=True)

    def _head_w(self):
        """Panel header text width: from after the orb to a gap before the five buttons."""
        return self.Wp - self.p(PAD + ORB + 14) - self.p(PAD + 11 + 4 * 32 + 15 + 14)

    def _place_buttons(self):
        p, Wp, c = self.p, self.Wp, self.c
        y = p(CAP_H / 2) if self.mode == "cap" else p(PAD + ORB / 2)
        if self.mode == "cap":
            names = ("close", "size", "mini") if self._cap_hover else ("close", "size")
        else:
            names = ("close", "size", "mini", "mute", "gear")
        for name in ("close", "size", "mini", "mute", "gear"):
            b = self.btn[name]
            if name in names:
                x = (Wp - p(12) - p(15) - names.index(name) * p(31) if self.mode == "cap" else
                     Wp - p(PAD) - p(11) - names.index(name) * p(32))
                c.coords(b["bg"], x, y)
                c.coords(b["g"], x, y)
                c.itemconfigure(b["g"], state="normal")
            else:
                c.itemconfigure(b["g"], state="hidden")
                c.itemconfigure(b["bg"], state="hidden")

    def _reveal(self, group):
        """Fade a group's text in after a size change (images just appear)."""
        c = self.c
        items = [i for i in c.find_withtag(group) if c.type(i) == "text" and c.itemcget(i, "state") != "hidden"]
        targets = {i: self._fills.get(i) or c.itemcget(i, "fill") for i in items}
        if not self._visible:
            return

        def step(t):
            for i, col in targets.items():
                if col and col.startswith("#") and len(col) == 7:
                    c.itemconfigure(i, fill=mix(CARD, col, t))

        def done():
            for i, col in targets.items():
                c.itemconfigure(i, fill=self._fills.get(i, col))
        self._anim("reveal", 0.22, step, done=done)

    # ---------------------------------------------------------- orb, progress, breathing
    def _orb_click(self):
        if self._cur or self._q:
            self.toggle_pause()
        else:
            self._replay_last()

    def _orb_hover(self, on):
        self.c.configure(cursor="hand2" if on else "")

    def _live(self, now: float) -> bool:
        mini = self._mini if not self._visible else None
        if not self._visible and not mini:
            return False
        pos, dur, wall, running = self._prog
        speaking = running and self._cur is not None
        if dur:
            cur_pos = pos + ((time.time() - wall) if running else 0)
            frac = min(1.0, max(0.0, cur_pos / dur))
            if self._scrub is not None:
                frac = self._scrub
            if not mini:
                self._draw_progress(frac, dur)
        # ember: orb glow and the card's rim pulse with the voice (or breathe slowly)
        env = (self._cur or {}).get("env") if speaking and self.cfg.get("pulse_with_voice") else None
        if env and dur:
            i = int((pos + (time.time() - wall)) * ((self._cur or {}).get("env_fps") or 25))
            target = 0.1 + 0.9 * (env[i] if 0 <= i < len(env) else 0.0)
            # quick attack, gentler release: reads as a pulse on each syllable, not flicker
            self._env_k += (target - self._env_k) * (0.65 if target > self._env_k else 0.2)
            lvl = round(self._env_k * (LEVELS - 1))
        elif speaking:
            phase = (now % BREATH) / BREATH
            lvl = round((0.5 - 0.5 * math.cos(2 * math.pi * phase)) * (LEVELS - 1))
        else:
            lvl = -2 if not (self._cur or self._q) else LEVELS // 2
        if mini:
            dim = lvl == -2
            mini.render(0 if dim else lvl / (LEVELS - 1), dim, len(self._calls))
            return speaking
        if lvl != self._level:
            self._level = lvl
            dim = lvl == -2
            k = 0 if dim else lvl / (LEVELS - 1)
            self.c.itemconfigure(self.orb, image=self.art.orb(k, dim=dim))
            rim = self.cfg.get("rim_color") or AMBER
            edge = mix(HAIR, rim, 0.25 + 0.75 * k) if speaking else HAIR
            self._glow_rings(k if speaking else 0.0)  # first: the corner glass matches the ring colour
            self._set_shape(self._radius, edge)
        return speaking or self._scrub is not None

    def _draw_progress(self, frac, dur):
        c, p, Wp = self.c, self.p, self.Wp
        if self.mode == "cap":
            x0, x1 = p(66), self._cap_track_end
            y = p(55)
            c.coords(self.cap_track, x0, y, x1, y)
            c.coords(self.cap_fill, x0, y, x0 + (x1 - x0) * frac, y)
        else:
            y = self._bar_y
            x0, x1 = p(PAD), Wp - p(PAD)
            x = x0 + (x1 - x0) * frac
            c.coords(self.bar_track, x0, y, x1, y)
            c.coords(self.bar_fill, x0, y, x, y)
            c.coords(self.bar_tip, max(x0, x - p(28)), y, x, y)
            c.coords(self.knob, x, y)
            self._text(self.times, f"{clock(frac * dur)} / {clock(dur)}")

    def _scrub_move(self, e):
        x0, x1 = self.p(PAD), self.Wp - self.p(PAD)
        self._scrub = min(1.0, max(0.0, (e.x - x0) / max(1, x1 - x0)))
        self._kick()

    def _scrub_end(self, e):
        if self._scrub is not None and self._cur:
            self.vq.seek(self._scrub)
            pos, dur, _, running = self._prog
            self._prog = (self._scrub * dur, dur, time.time(), running)
        self._scrub = None

    # ---------------------------------------------------------- calls (decisions waiting on the user)
    def _collect_calls(self, cur) -> list[dict]:
        calls = self._collect_calls_raw(cur)
        ids = {self._call_id(x) for x in calls}
        for cid in getattr(self, "_prev_call_ids", set()) - ids:
            row = self.vq.history.get(cid) or {}
            if row.get("answered_in") == "thread":
                self._toast(f"{row.get('project') or 'A call'} was answered in its thread")
                self._drafts.pop(cid, None)
        self._prev_call_ids = ids
        return calls

    def _collect_calls_raw(self, cur) -> list[dict]:
        """One call per thread: every decision it asked since the user last wrote there (watch_answers closes rows
        once he does), oldest first, a re-asked item replacing its earlier wording in place. A new reply's
        decisions join the end of the group. Cloud pushes group by their thread."""
        now = time.time()
        hours = float(self.cfg.get("calls_hours"))
        rows = self.vq.history.since(now - 3600 * hours)  # newest first
        if cur and not any(r["id"] == (cur.get("replay_of") or cur["id"]) for r in rows) and not cur.get("replay_of"):
            rows.insert(0, dict(cur))
        groups: dict[str, list[dict]] = {}
        for r in reversed(rows):  # oldest first
            if (r.get("answer") or r.get("dismissed") or r.get("headless") or r["id"] in self.answered
                    or r.get("status") == "not spoken: remote session" or not call_decisions(r)):
                continue  # a project-started session: its project thread relays what needs the user
            if r.get("kind") == "approve":
                key = "approve:" + r["id"]
            elif r.get("kind") == "project":
                # an answer on its way keeps its own card, until the thread reports DONE
                key = "sent:" + r["id"] if r.get("sent_answer") else "thread:" + (r.get("thread_id") or r["id"])
            else:
                key = "session:" + (r.get("session_id") or r["id"])
            groups.setdefault(key, []).append(r)
        calls = [self._group_call(g) for g in groups.values()]
        calls.sort(key=lambda r: (self._priority(r), -r.get("ts", 0)))
        return calls

    @staticmethod
    def _group_call(rows: list[dict]) -> dict:
        """rows: one thread's open calls, oldest first -> one call (the newest row, with all of their decisions)."""
        if len(rows) == 1 and rows[0].get("kind") in ("project", "approve"):
            return rows[0]
        merged: list[dict] = []
        for r in rows:
            for d in call_decisions(r):
                d = {**d, "row": r["id"], "from_ts": r.get("ts", 0)}
                k = re.sub(r"\W+", " ", d.get("question", "")).strip().lower()
                at = next((i for i, m in enumerate(merged) if m["_k"] == k), None)
                if at is None:
                    merged.append({**d, "_k": k})
                else:
                    merged[at] = {**d, "_k": k}  # asked again: the newer wording, same place
        if any(m.get("options") for m in merged):  # status lines ("Ready for your review") give way to real choices
            merged = [m for m in merged if m.get("options")]
        else:
            merged = [m for m in merged if m["row"] == rows[-1]["id"]] or merged[-1:]
        for m in merged:
            m.pop("_k", None)
            if len(rows) > 1:  # which reply each question came from
                asked = "Asked " + time.strftime("%H:%M", time.localtime(m["from_ts"]))
                m["context"] = asked + (": " + m["context"] if m.get("context") else "")
        call = {**rows[-1], "id": rows[0]["id"], "replay_of": None, "group_ids": [r["id"] for r in rows],
                "decisions": merged, "decision": merged[0] if merged else rows[-1].get("decision")}
        return call

    # ---------------------------------------------------------- pins and priority
    def _active_projects(self) -> set:
        try:
            return set(active_sessions(float(self.cfg.get("active_hours") or 0), wait=False).values())
        except Exception:
            return set()

    def _priority(self, item) -> int:
        """0 pinned thread, 1 pinned project, 2 a project he worked in lately, 3 the rest."""
        if item.get("session_id") and item["session_id"] in self.cfg.get("pinned_threads"):
            return 0
        if item.get("project") in self.cfg.get("pinned_projects"):
            return 1
        if item.get("project") in self._active_projects():
            return 2
        return 3

    def _pinned_state(self, item) -> str:
        if not item:
            return ""
        if item.get("session_id") and item["session_id"] in self.cfg.get("pinned_threads"):
            return "thread"
        return "project" if item.get("project") in self.cfg.get("pinned_projects") else ""

    def _toggle_pin(self, item, thread=False):
        """Star: pin or unpin the item's project (or, with thread=True, only its thread)."""
        if not item:
            return
        key, val = ("pinned_threads", item.get("session_id")) if thread else ("pinned_projects", item.get("project"))
        if not val:
            return
        cur = self.cfg.get(key)
        on = val not in cur
        self.cfg.update(**{key: (cur + [val]) if on else [x for x in cur if x != val]})
        what = (f"this {item.get('project')} thread" if thread else item.get("project"))
        self._toast(f"Pinned {what}: its calls come first" if on else f"Unpinned {what}")
        self._layout_key = None
        self._tick_once(force=True)

    HOLD_S = 60

    def _lanes(self) -> bool:
        """Two lanes layout: playback on top at a fixed height, your calls below; a reply never moves a call."""
        return self.cfg.get("layout") == "lanes"

    @staticmethod
    def _clamp_lines(text: str, font, width: int, lines: int) -> str:
        """Greedy word wrap like Tk's; past `lines` lines, the last one ends with an ellipsis."""
        out, cur = [], ""
        for w in " ".join((text or "").split()).split(" "):
            t = f"{cur} {w}" if cur else w
            if font.measure(t) <= width or not cur:
                cur = t
            else:
                out.append(cur)
                cur = w
        if cur:
            out.append(cur)
        if len(out) <= lines:
            return "\n".join(out)
        last = out[lines - 1]
        while last and font.measure(last + "…") > width:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        return "\n".join(out[:lines - 1] + [last.rstrip(" ,.;:") + "…"])

    def _lane_text(self, text: str, width: int):
        """The playback lane's three lines, broken here and not again by Tk: its own wrap differs by a pixel or a
        word, and a fourth line would sit on the progress bar."""
        self.c.itemconfigure(self.body, width=0)
        self._text(self.body, self._clamp_lines(text, self.F["body"], width, 3))

    def _touch(self):
        self._touch_at = time.time()

    def _engaged(self) -> bool:
        """He is working through the call on screen: something new must not switch the panel away."""
        return self.mode == "panel" and bool(self._calls) and time.time() - self._touch_at < self.HOLD_S

    def _release(self):
        self._touch_at = 0.0

    def _held_label(self) -> str:
        """Project of whatever came in during a hold (a new call, or another session speaking)."""
        if not self._engaged():
            return ""
        ids = [self._call_id(i) for i in self._calls]
        if self._held_new in ids:
            return self._calls[ids.index(self._held_new)].get("project") or "?"
        cur, call = self._cur, self._call()
        if cur and call and cur.get("session_id") != call.get("session_id") and not self._lanes():
            return cur.get("project") or "?"
        return ""

    def _jump_new(self):
        ids = [self._call_id(i) for i in self._calls]
        held, self._held_new = self._held_new, None
        self._release()
        if held in ids:
            self._call_ix = ids.index(held)
        self._layout_key = None
        self._tick_once(force=True)

    def _call(self):
        if not self._calls:
            return None
        self._call_ix = min(self._call_ix, len(self._calls) - 1)
        return self._calls[self._call_ix]

    def _step_call(self, d):
        if self._calls:
            self._call_ix = (self._call_ix + d) % len(self._calls)
            self._layout_key = None
            self._tick_once()
            self._step_motion(d)

    def _step_motion(self, direction):
        """The next question comes in from the side it lives on: a few px and a fade, chips staggered."""
        self._glide("ask", self.p(10) * (1 if direction > 0 else -1), 0, dur=0.2)
        self._reveal("ask")
        self._stagger_chips()

    def _call_id(self, item):
        return item.get("replay_of") or item["id"]

    def _dismiss(self):
        item = self._call()
        if not item:
            return
        cid = self._call_id(item)
        self._drafts.pop(cid, None)
        for i in item.get("group_ids") or [cid]:
            self.answered.add(i)
            self.vq.history.update(i, dismissed=True)
        self._after_call()

    def _after_call(self):
        self._release()
        self._layout_key = None
        self._tick_once()
        if not self._calls and self._auto_open:
            self.root.after(1600, lambda: not self._calls and self._auto_open and self._set_mode("cap"))

    def _pick_number(self, i):
        item = self._call()
        if not item or self.mode != "panel" or self.view != "now":
            return
        decs, d = self._draft(item)
        if d["ix"] < len(decs) and i <= len(decs[d["ix"]]["options"]):
            self._reply(item, decs[d["ix"]]["options"][i - 1])

    def _enter(self):
        """Enter in the review step sends every answer."""
        item = self._call()
        if item and self.mode == "panel" and self.view == "now":
            decs, d = self._draft(item)
            if len(decs) > 1 and d["ix"] >= len(decs):
                self._send_all(item)

    def _skip_question(self):
        item = self._call()
        if item and self.mode == "panel" and self.view == "now":
            decs, d = self._draft(item)
            if len(decs) > 1 and d["ix"] < len(decs):
                self._reply(item, None)

    # a reply can ask several questions: answer them one by one, then send them together
    def _draft(self, call):
        cid = self._call_id(call)
        decs = decisions_of(call)
        d = self._drafts.get(cid)
        if not d or len(d["answers"]) != len(decs):
            d = self._drafts[cid] = {"answers": [None] * len(decs), "done": [False] * len(decs), "ix": 0}
        return decs, d

    def _draft_sig(self, call):
        if not call:
            return None
        _, d = self._draft(call)
        return d["ix"], tuple(d["answers"]), tuple(d["done"]), d.get("ctx", False), d.get("full", False), \
            call.get("sent_answer"), call.get("relayed_at"), call.get("copied_answer")

    def _reply(self, call, text):
        """Record one answer (None = skip). One question sends at once; several wait for Send answers."""
        self._touch()
        if call.get("kind") == "project" and len(decisions_of(call)) <= 1:  # a cloud thread: back through the watcher
            if text and text != SKIPPED:
                try:
                    sent = self.vq.answer_push(call, text)
                except Exception as e:
                    self.api.log(f"answer push: {e!r}")
                    sent = None
                if sent:
                    call["sent_answer"], call["relayed_at"] = text, None
                    self._release()
                    self._layout_key = None
                    self._toast(f"Waiting for relay to {call.get('thread') or call.get('project')}: {text}")
                    self._tick_once(force=True)
                    return
                self._copy(text)  # no way back: copy it and open the app
            self._open(call)
            return
        if call.get("kind") == "approve":  # approving happens where the session runs: open it
            self._open(call)
            return
        decs, d = self._draft(call)
        if len(decs) <= 1:
            self._answer(call, text or SKIPPED)
            return
        i = min(d["ix"], len(decs) - 1)
        d["answers"][i], d["done"][i] = text, True
        later = [j for j in range(i + 1, len(decs)) if not d["done"][j]]
        rest = [j for j in range(len(decs)) if not d["done"][j]]
        d["ix"] = later[0] if later else (rest[0] if rest else len(decs))
        self._layout_key = None
        self._tick_once()
        self._step_motion(1 if d["ix"] > i else -1)

    def _goto_question(self, call, i):
        self._touch()
        _, d = self._draft(call)
        back = i < d["ix"]
        d["ix"] = i
        self._layout_key = None
        self._tick_once()
        self._step_motion(-1 if back else 1)

    def _answer_pushes(self, call, answers):
        """Each pushed call in the group gets its own answer (the watcher sends one ANSWER per id)."""
        decs, sent = decisions_of(call), 0
        for dec, ans in zip(decs, answers):
            row = self.vq.history.get(dec.get("row") or call["id"])
            if not row or not ans or ans == SKIPPED:
                continue
            try:
                if self.vq.answer_push(row, ans):
                    sent += 1
            except Exception as e:
                self.api.log(f"answer push: {e!r}")
        self._toast(f"Sent {sent} answer{'s' if sent != 1 else ''} to {call.get('thread') or call.get('project')}"
                    if sent else "Nothing sent")
        self._after_call()

    def _send_all(self, call):
        decs, d = self._draft(call)
        note = self.note.get("1.0", "end").strip() if self._note_cid == self._call_id(call) else ""
        self.note.delete("1.0", "end")
        self._note_cid = None
        if self.root.focus_get() is self.note:
            self.root.focus_set()
        answers = list(d["answers"])
        if call.get("kind") == "project":  # one answer per pushed call: the note goes with the last one
            answers = answers_with_note(answers, note)
        self._answer(call, combined_answer(decs, d["answers"], note), answers=answers)

    def _note_send(self):
        item = self._call()
        if item and self.mode == "panel" and self.view == "now":
            decs, d = self._draft(item)
            if len(decs) > 1 and d["ix"] >= len(decs):
                self._send_all(item)
        return "break"

    def _note_focus(self, on):
        if self._note_box:
            self.c.itemconfigure(self._note_box, outline=EMBER if on else HAIR)

    def _set_hint(self, hint):
        if hint == self._hint:
            return
        showing = self.entry.get() == self._hint
        self._hint = hint
        if showing and self.root.focus_get() is not self.entry:
            self.entry.delete(0, "end")
            self.entry.insert(0, hint)

    def _link(self, x, y, text, fn, tag, anchor="e", color=None, tip=None):
        """A small mono text button (Back, Skip)."""
        c = self.c
        color = color or FAINT
        t = c.create_text(x, y, anchor=anchor, text=text, font=self.F["mono"], fill=color, tags=("pan", "ask", tag))
        c.tag_bind(tag, "<Button-1>", lambda e: fn())
        c.tag_bind(tag, "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(t, FG)))
        c.tag_bind(tag, "<Leave>", lambda e: (c.configure(cursor=""), c.itemconfigure(t, fill=color)))
        if tip:
            self._tipify(tag, lambda: tip)
        self.chips.append((t,))
        return self.F["mono"].measure(text)

    def _call_steps(self, call, decs, d, y):
        """Step row: QUESTION 2 OF 3 with Back and Skip, then one segment per question."""
        c, p, Wp = self.c, self.p, self.Wp
        n, ix = len(decs), d["ix"]
        review = ix >= n
        label = f"{n} ANSWERS READY" if review else f"QUESTION {ix + 1} OF {n}"
        t = c.create_text(p(PAD), y + p(6), anchor="w", text=label, font=self.F["mono"], fill=MUTED,
                          tags=("pan", "ask"))
        self.chips.append((t,))
        right = Wp - p(PAD)
        if not review:
            right -= self._link(right, y + p(6), "Skip", lambda: self._reply(call, None), "qskip",
                                tip="Leave this one to the agent (S)") + p(16)
        if ix > 0:
            self._link(right, y + p(6), "Back", lambda: self._goto_question(call, ix - 1), "qback")
        y += p(18)
        gap = p(6)
        seg = (Wp - 2 * p(PAD) - gap * (n - 1)) / n
        for j in range(n):
            x = p(PAD) + j * (seg + gap)
            col = AMBER if d["done"][j] else (FG if j == ix else HAIR)
            tag = f"qseg{j}"
            hit = c.create_rectangle(x, y - p(6), x + seg, y + p(8), fill=CARD, width=0, tags=("pan", "ask", "askhit", tag))
            ln = c.create_line(x, y + p(1), x + seg, y + p(1), fill=col, width=max(1, p(3)), capstyle="round",
                               tags=("pan", "ask", tag))
            c.tag_bind(tag, "<Button-1>", lambda e, j=j: self._goto_question(call, j))
            c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"))
            c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""))
            self._tipify(tag, lambda j=j: decs[j]["question"])
            self.chips.append((hit, ln))
        return y + p(18)

    def _ctx_toggle(self, call, key):
        self._touch()
        _, d = self._draft(call)
        d[key] = not d.get(key, False)
        if key == "ctx" and not d["ctx"]:
            d["full"] = False
        self._layout_key = None
        self._tick_once()

    def _thumb(self, path, w, h):
        """A cover-cropped thumbnail of a picture the reply points at (cached)."""
        key = (path, w, h)
        if key not in self._thumbs:
            from PIL import Image, ImageDraw, ImageTk
            im = Image.open(path).convert("RGB")
            s = max(w / im.width, h / im.height)
            im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
            l, t = (im.width - w) // 2, (im.height - h) // 2
            im = im.crop((l, t, l + w, t + h)).convert("RGBA")
            mask = Image.new("L", (w * 4, h * 4), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), radius=self.p(10) * 4, fill=255)
            im.putalpha(mask.resize((w, h), Image.LANCZOS))
            bg = Image.new("RGBA", (w, h), Art._rgba(CARD_HI))
            self._thumbs[key] = ImageTk.PhotoImage(Image.alpha_composite(bg, im))
        return self._thumbs[key]

    @staticmethod
    def _reply_text(message):
        t = re.sub(r"\*\*|__|`", "", message or "")
        t = re.sub(r"!?\[([^\]]*)\]\(([^)]*)\)", r"\1", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip()

    def _open_path(self, target):
        try:
            if sys.platform == "win32":
                import os
                os.startfile(target)
            else:
                import webbrowser
                webbrowser.open(target)
        except OSError as e:
            self._toast(f"Couldn't open it: {e.strerror or e}")

    def _call_context(self, call, dec, d, y):
        """What the question is about: a one-line hint that opens to the context, any pictures or previews
        the reply points at, and the full reply, so there's no need to open the session first."""
        c, p, Wp = self.c, self.p, self.Wp
        row = self.vq.history.get(dec.get("row") or self._call_id(call)) or {}
        ctx = (dec.get("context") or "").strip()
        vis = call.get("visuals") or row.get("visuals") or []
        msg = row.get("message") or call.get("message") or ""
        if not (ctx or vis or msg):
            return y
        x0, x1 = p(PAD), Wp - p(PAD)
        opened = d.get("ctx", False)
        # the toggle row
        g = c.create_text(x0, y + p(8), anchor="w", text=self.glyph("down" if opened else "right"),
                          font=self.F["icon_s"], fill=MUTED, tags=("pan", "ask", "ctxtog"))
        hint = ctx if ctx else ("Pictures and the full reply" if vis else "The full reply")
        lead = "Hide context" if opened else "About: "
        t1 = c.create_text(x0 + p(16), y + p(8), anchor="w", text=lead, font=self.F["mono"], fill=EMBER,
                           tags=("pan", "ask", "ctxtog"))
        items = [g, t1]
        if not opened:
            lw = self.F["mono"].measure(lead)
            t2 = c.create_text(x0 + p(16) + lw, y + p(8), anchor="w",
                               text=self._ellipsize(hint, self.F["meta"], x1 - x0 - p(16) - lw),
                               font=self.F["meta"], fill=MUTED, tags=("pan", "ask", "ctxtog"))
            items.append(t2)
        hit = c.create_rectangle(x0 - p(4), y - p(2), x1, y + p(18), fill=CARD, width=0,
                                 tags=("pan", "ask", "askhit", "ctxtog"))
        items.append(hit)
        c.tag_bind("ctxtog", "<Button-1>", lambda e: self._ctx_toggle(call, "ctx"))
        c.tag_bind("ctxtog", "<Enter>", lambda e: (c.configure(cursor="hand2"), self._tint(g, FG)))
        c.tag_bind("ctxtog", "<Leave>", lambda e: (c.configure(cursor=""), self._tint(g, MUTED)))
        self.chips.append(tuple(items))
        y += p(26)
        if not opened:
            return y + p(2)
        # the panel
        top = y
        pad = p(14)
        ix0, ix1 = x0 + pad, x1 - pad
        y += pad
        if ctx:
            t = c.create_text(ix0, y, anchor="nw", text=ctx, font=self.F["snip"], fill=BODY, width=ix1 - ix0,
                              tags=("pan", "ask"))
            self.chips.append((t,))
            bb = c.bbox(t)
            y = (bb[3] if bb else y) + p(12)
        imgs = [v for v in vis if v.get("kind") == "image"][:2]
        if imgs:
            gap = p(8)
            w = int(((ix1 - ix0) - gap * (len(imgs) - 1)) / len(imgs))
            h = p(110) if len(imgs) == 1 else p(84)
            for n, v in enumerate(imgs):
                try:
                    ph = self._thumb(v["path"], w, h)
                except Exception as e:  # a missing or odd file never breaks the panel
                    self.api.log(f"thumb {v.get('path')}: {e!r}")
                    continue
                tag = f"ctximg{n}"
                im = c.create_image(ix0 + n * (w + gap), y, anchor="nw", image=ph, tags=("pan", "ask", tag))
                c.tag_bind(tag, "<Button-1>", lambda e, pth=v["path"]: self._open_path(pth))
                c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"))
                c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""))
                self._tipify(tag, lambda v=v: f"Open {v.get('label') or 'the picture'}")
                self.chips.append((im,))
            y += h + p(12)
        links = [v for v in vis if v.get("kind") == "link"][:3]
        lx = ix0
        actions = [(v.get("label") or "Open", lambda u=v["url"]: self._open_path(u)) for v in links]
        if msg:
            actions.append(("Hide the full reply" if d.get("full") else "Read the full reply",
                            lambda: self._ctx_toggle(call, "full")))
        for n, (label, fn) in enumerate(actions):
            text = label + (" \u2197" if n < len(links) else "")
            tw = self.F["link"].measure(text)
            if lx > ix0 and lx + tw > ix1:
                lx, y = ix0, y + p(22)
            tag = f"ctxlnk{n}"
            t = c.create_text(lx, y, anchor="nw", text=text, font=self.F["link"], fill=EMBER, tags=("pan", "ask", tag))
            c.tag_bind(tag, "<Button-1>", lambda e, fn=fn: fn())
            c.tag_bind(tag, "<Enter>", lambda e, t=t: (self._tint(t, FG), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda e, t=t: (self._tint(t, EMBER), c.configure(cursor="")))
            self.chips.append((t,))
            lx += tw + p(18)
        if actions:
            y += p(22)
        if d.get("full") and msg:
            self.ctx_text.configure(state="normal")
            self.ctx_text.delete("1.0", "end")
            self.ctx_text.insert("1.0", self._reply_text(msg))
            self.ctx_text.configure(state="disabled")
            self.ctx_text.yview_moveto(0)
            h = p(190)
            c.coords(self.ctx_win, ix0, y + p(2))
            c.itemconfigure(self.ctx_win, width=ix1 - ix0, height=h)
            self._ctx_shown = True
            y += h + p(10)
        y += pad - p(6)
        box = c.create_rectangle(x0, top, x1, y, fill=CARD_HI, outline=HAIR, width=1,
                                 tags=("pan", "ask", "askhit"))
        self.chips.append((box,))
        return y + p(14)

    def _call_chips(self, call, dec, chosen, y):
        """Option pills. The chosen answer (or else the recommendation) is filled; the recommendation has a star."""
        c, p, Wp = self.c, self.p, self.Wp
        x, ch, maxw = p(PAD), p(36), Wp - 2 * p(PAD)
        rec = dec.get("recommended")
        opts = dec["options"]
        filled = opts.index(chosen) if chosen in opts else (rec if chosen is None else None)
        for n, opt in enumerate(opts):
            is_fill = filled == n
            label = ("\u2605 " if rec == n else "") + opt
            font = self.F["chip"]
            tw = min(font.measure(label), maxw - p(32))
            w = tw + p(30)
            if x > p(PAD) and x + w > Wp - p(PAD):
                x, y = p(PAD), y + ch + p(8)
            label = self._ellipsize(label, font, tw + 1)
            if is_fill:
                base, hover, ink = self.art.pill(w, ch, grad=ACC), self.art.pill(w, ch, grad=ACC_HI), ACC_INK
            elif CHIP:
                base = self.art.pill(w, ch, fill=(*_rgb(CHIP[0]), 255), outline=(*_rgb(CHIP[2]), 255))
                hover = self.art.pill(w, ch, fill=(*_rgb(CHIP[0]), 255), outline=(*ACC_RGB, 255))
                ink = CHIP[1]
            else:
                base = self.art.pill(w, ch, outline=(*INK, 36))
                hover = self.art.pill(w, ch, fill=(*INK, 14), outline=(*ACC_RGB, 120))
                ink = FG
            tag = f"chip{n}"
            img = c.create_image(x, y, anchor="nw", image=base, tags=("pan", "ask", tag))
            txt = c.create_text(x + w / 2, y + ch / 2, text=label, font=font,
                                fill=ink, tags=("pan", "ask", tag))
            c.tag_bind(tag, "<Button-1>", lambda e, o=opt, it=call: self._reply(it, o))
            c.tag_bind(tag, "<Enter>", lambda e, i=img, h=hover: (c.itemconfigure(i, image=h),
                                                                  c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda e, i=img, b=base: (c.itemconfigure(i, image=b),
                                                                 c.configure(cursor="")))
            self._tipify(tag, lambda n=n, o=opt: (f"Press {n + 1} to pick" if n < 9 else o))
            self.chips.append((img, txt))
            x += w + p(8)
        if opts:
            y += ch + p(12)
        if chosen and chosen not in opts:
            t = c.create_text(p(PAD), y, anchor="nw", width=maxw, text=f"Your answer: {chosen}",
                              font=self.F["meta"], fill=EMBER, tags=("pan", "ask"))
            self.chips.append((t,))
            bb = c.bbox(t)
            y = (bb[3] if bb else y) + p(10)
        return y

    def _call_review(self, call, decs, d, y):
        """Every question with its answer; click one to change it, then send them all in one message."""
        c, p, Wp = self.c, self.p, self.Wp
        maxw = Wp - 2 * p(PAD)
        tx = p(PAD) + p(24)
        for j, dec in enumerate(decs):
            tag = f"qrev{j}"
            top = y
            num = c.create_text(p(PAD), y + p(1), anchor="nw", text=f"{j + 1}", font=self.F["mono"], fill=EMBER,
                                tags=("pan", "ask", tag))
            q = c.create_text(tx, y, anchor="nw", width=maxw - p(24) - p(18), text=dec["question"],
                              font=self.F["meta"], fill=MUTED, tags=("pan", "ask", tag))
            bb = c.bbox(q)
            y = (bb[3] if bb else y) + p(3)
            ans = d["answers"][j]
            a = c.create_text(tx, y, anchor="nw", width=maxw - p(24) - p(18),
                              text=ans if ans else "Skipped: the agent decides",
                              font=self.F["chip"], fill=FG if ans else FAINT, tags=("pan", "ask", tag))
            bb = c.bbox(a)
            y = (bb[3] if bb else y)
            g = c.create_text(Wp - p(PAD), (top + y) / 2, anchor="e", text=self.glyph("right"), font=self.F["icon_s"],
                              fill=MUTED, tags=("pan", "ask", tag))
            hit = c.create_rectangle(p(PAD) - p(8), top - p(7), Wp - p(PAD) + p(8), y + p(7), fill=CARD, width=0,
                                     tags=("pan", "ask", "askhit", tag))
            c.tag_bind(tag, "<Button-1>", lambda e, j=j: self._goto_question(call, j))
            c.tag_bind(tag, "<Enter>", lambda e, h=hit, g=g: (self._tint(h, CARD_HI),
                                                              self._tint(g, FG), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda e, h=hit, g=g: (self._tint(h, CARD),
                                                              self._tint(g, MUTED), c.configure(cursor="")))
            self._tipify(tag, lambda: "Change this answer")
            self.chips.append((num, q, a, g, hit))
            y += p(16)
            if j < len(decs) - 1:
                ln = c.create_line(p(PAD), y - p(8), Wp - p(PAD), y - p(8), fill=HAIR, tags=("pan", "ask"))
                self.chips.append((ln,))
        y += p(2)
        y = self._call_note(call, d, y)
        bh = p(42)
        base = self.art.pill(maxw, bh, grad=ACC)
        hover = self.art.pill(maxw, bh, grad=ACC_HI)
        img = c.create_image(p(PAD), y, anchor="nw", image=base, tags=("pan", "ask", "sendall"))
        txt = c.create_text(Wp / 2, y + bh / 2, text=f"Send {len(decs)} answers to {call.get('project') or 'the session'}",
                            font=self.F["chip"], fill=ACC_INK, tags=("pan", "ask", "sendall"))
        c.tag_bind("sendall", "<Button-1>", lambda e: self._send_all(call))
        c.tag_bind("sendall", "<Enter>", lambda e: (c.itemconfigure(img, image=hover), c.configure(cursor="hand2")))
        c.tag_bind("sendall", "<Leave>", lambda e: (c.itemconfigure(img, image=base), c.configure(cursor="")))
        self._tipify("sendall", lambda: "One message with every answer (Enter)")
        self.chips.append((img, txt))
        return y + bh + p(4)

    def _call_note(self, call, d, y):
        """A box for anything else: extra context or requests, sent as the last part of the message."""
        c, p, Wp = self.c, self.p, self.Wp
        cid = self._call_id(call)
        if self._note_cid != cid:  # another call's review: keep that call's note in its draft, show this one's
            old = self._drafts.get(self._note_cid)
            if old is not None:
                old["note"] = self.note.get("1.0", "end").strip()
            self.note.delete("1.0", "end")
            self.note.insert("1.0", d.get("note", ""))
            self._note_cid = cid
        lbl = c.create_text(p(PAD), y, anchor="nw", text="ANYTHING ELSE?", font=self.F["eye"], fill=MUTED,
                            tags=("pan", "ask"))
        hint = c.create_text(Wp - p(PAD), y, anchor="ne", text="Ctrl+Enter sends", font=self.F["mono"], fill=FAINT,
                             tags=("pan", "ask"))
        y += self.F["mono"].metrics("linespace") + p(6)
        inner = self.F["entry"].metrics("linespace") * 3
        bh = inner + p(20)
        box = c.create_rectangle(p(PAD), y, Wp - p(PAD), y + bh, fill=CARD_HI, width=1,
                                 outline=EMBER if self.root.focus_get() is self.note else HAIR, tags=("pan", "ask"))
        self._note_box = box
        c.coords(self.note_win, p(PAD) + p(14), y + p(10))
        c.itemconfigure(self.note_win, width=Wp - 2 * p(PAD) - p(28), height=inner)
        c.tag_bind(box, "<Button-1>", lambda e: self.note.focus_set())
        self._tipify(box, lambda: "Extra context or requests for the session, sent after the answers")
        self.chips.append((lbl, hint, box))
        return y + bh + p(12)

    def _send_typed(self):
        text = self.entry.get().strip()
        item = self._call()
        if item and text and text != self._hint:
            self.entry.delete(0, "end")
            self.root.focus_set()
            self._reply(item, text)
        return "break"

    def _entry_focus(self, _e):
        self._touch()
        if self.entry.get() == self._hint:
            self.entry.delete(0, "end")
        self.entry.configure(fg=FG)
        self.c.itemconfigure(self.entry_bg, image=self._entry_img(True))

    def _entry_blur(self, _e):
        if not self.entry.get().strip():
            self.entry.delete(0, "end")
            self.entry.insert(0, self._hint)
            self.entry.configure(fg=FAINT)
        self.c.itemconfigure(self.entry_bg, image=self._entry_img(False))

    def _entry_img(self, focus):
        return self.art.pill(self.Wp - 2 * self.p(PAD), self.p(42), fill=Art._rgba(CARD_HI),
                             outline=(*ACC_RGB, 150) if focus else (*INK, 30))

    def _answer(self, item, text, answers=None):
        cid = self._call_id(item)
        self._drafts.pop(cid, None)
        if item.get("kind") == "project":  # a cloud thread's group: one answer back per pushed call
            self._answer_pushes(item, answers or [text])
            return
        if item.get("via_thread") or item.get("project_session"):  # a Claude Project's session: answered in
            # its project thread (or, with no thread link, where the session is open), never typed in behind it.
            # Copied is not sent: the call stays open until the answer shows up there.
            for i in item.get("group_ids") or [cid]:
                self.vq.history.update(i, copied_answer=text)
            self._copy(text)
            self.api.open_session(item)
            self._toast("Copied. Paste it in the project thread" if item.get("url") else "Copied. Paste it in the session")
            self._after_call()
            return
        for i in item.get("group_ids") or [cid]:  # the whole group closes: one message answered all of it
            self.answered.add(i)
            self.vq.history.update(i, answer=text, answered_at=time.time(),
                                   **({"answers": answers} if answers else {}))
        mode = self.cfg.get("desktop_answers")
        app_id = getattr(self.api, "desktop_app_id", None)
        if mode in ("send", "paste") and app_id and app_id(item):
            # the thread is open in the Claude app: type the answer there, so the thread shows it and the
            # app's own agent carries on (a background resume would leave that thread out of date)
            self._toast(f"Typing your answer{'s' if answers else ''} into the {item.get('project')} thread")
            threading.Thread(target=self._type_desktop, args=(item, text, mode == "send"), daemon=True).start()
            self._after_call()
            return
        if self.api.resume_session(self.vq, item, text):
            what = f"{len(answers)} answers" if answers else "Sent"
            self._toast(f"{what} sent to {item.get('project')}. Its reply will play here" if answers
                        else f"Sent to {item.get('project')}. Its reply will play here")
        else:
            self._copy(text)
            msg = self.api.open_session(item)
            self._toast((msg + ". " if msg else "") + "No session to resume: answer copied")
        self._after_call()

    def _type_desktop(self, item, text, send):
        """Worker thread: the UI only learns the result on the next tick (Tk is not thread-safe)."""
        try:
            code = self.api.type_into_desktop(item, text, send)
        except Exception as e:  # never lose an answer to an automation error
            self.api.log(f"type into desktop error: {e!r}")
            code = 5
        self._typed.append((item, text, code))

    def _typed_results(self):
        while self._typed:
            item, text, code = self._typed.pop(0)
            self._toast(self.api.desktop_result.get(code, "Answer copied"))
            if code in (3, 4, 5, 6):  # not delivered: keep the answer on the clipboard and the call open
                self._copy(text)
                for i in item.get("group_ids") or [self._call_id(item)]:
                    self.answered.discard(i)
                    self.vq.history.update(i, answer=None, answered_at=None, answers=None)
                self._layout_key = None

    # ---------------------------------------------------------- open, copy, replay, toast
    def _open(self, item):
        if not item:
            return
        msg = self.api.open_session(item)
        if not msg and item.get("session_id"):
            self._copy(self._resume_cmd(item))
            msg = "Resume command copied"
        self._toast(msg or "Can't tell where this session runs")

    @staticmethod
    def _resume_cmd(item) -> str:
        return f'cd "{item.get("cwd")}"; claude --resume {item["session_id"]}'

    def _copy(self, s, note=""):
        self.root.clipboard_clear()
        self.root.clipboard_append(s)
        if note:
            self._toast(note)

    def _toast(self, text):
        self._toast_until = time.time() + 2.6
        self._text(self.cap_line, self._ellipsize(text, self.F["line"], self._cap_line_w()))
        self._fill(self.cap_line, EMBER)
        self._text(self.pan_meta, self._ellipsize(text, self.F["meta"], self._head_w()))
        self._fill(self.pan_meta, EMBER)
        for item in (self.cap_line, self.pan_meta):
            self._glide(item, 0, self.p(5), dur=0.2)

    def _replay(self, item_id):
        if self.vq.muted:
            self.vq.set_muted(False)
        self.vq.replay(item_id)
        self._tick_once()

    def _replay_last(self):
        rows = [r for r in self.vq.history.recent(40) if r.get("status") == "spoken"] or self.vq.history.recent(1)
        if rows:
            self._replay(rows[0]["id"])

    # ---------------------------------------------------------- the 4 Hz poll
    def _tick(self):
        try:
            self._tick_once()
        except Exception as e:
            self.api.log(f"tick error: {e!r}")
        if not self.vq._stop:
            self.root.after(250, self._tick)

    def _cap_line_w(self):
        return self._badge_left - self.p(66) - self.p(10)

    def _tick_once(self, force=False):
        if self.vq._stop:
            self.root.destroy()
            return
        st = self.vq.state()
        cur, q = st["current"], st["queue"]
        if self.vq.show_requested:
            self.vq.show_requested = False
            self.summon()
        if self.vq.hide_requested:
            self.vq.hide_requested = False
            self.hide_until_next()
        if self._typed:
            self._typed_results()
        # settings changed from outside the player (the HTTP API or settings.json)
        if self._look() != self._built_size:
            self._built_size = self._look()
            self.root.after(10, self._rebuild)
            return
        if self.cfg.get("opacity") != getattr(self, "_built_alpha", None):
            self._built_alpha = self.cfg.get("opacity")
            if getattr(self, "_visible", False):
                try:
                    self._set_alpha(self._alpha())
                except self.tk.TclError:
                    pass
        if self._drift_items and self._visible and not self._reduced():
            self._drift_kick()
        if getattr(self, "_visible", False):
            self._spot_kick()
        first = not hasattr(self, "_started")
        if first:
            self._started = True
            self.show()
        if self.hidden_until and time.time() >= self.hidden_until:
            self.show()
        if self.hidden_for_next is not None and cur and cur.get("id") != self.hidden_for_next:
            self.api.log(f"showing again for {cur.get('id')}")
            self.show()
        if not self._visible and self.hidden_for_next is None and not self.hidden_until and (cur or q):
            self.show()
        self.vq.window["hidden"] = ("until next voiceover" if self.hidden_for_next is not None else
                                    time.strftime("until %H:%M", time.localtime(self.hidden_until))
                                    if self.hidden_until else None)
        self._cur, self._q, self._paused = cur, q, st["paused"]

        # calls: newest first; a new one opens the panel by itself
        calls = self._collect_calls(cur)
        new_ids = [self._call_id(i) for i in calls]
        old_ids = [self._call_id(i) for i in self._calls]
        if new_ids != old_ids:
            fresh = [i for i in new_ids if i not in old_ids]
            was = old_ids[self._call_ix] if old_ids and self._call_ix < len(old_ids) else None
            if was in new_ids:
                self._call_ix = new_ids.index(was)  # a re-order (pin) keeps the call you are looking at
            self._calls = calls
            if fresh and not first and self._engaged() and was in new_ids:
                self._held_new = fresh[0]  # he is mid-answer: keep his call, show a NEW chip instead
            elif fresh and not first:
                self._call_ix = new_ids.index(fresh[0])
                if not self._visible and self.hidden_for_next is not None:
                    self.show()  # a decision is waiting: come back even if hidden until the next voiceover
                if self._mini and self.cfg.get("auto_open_calls"):
                    self.restore()
                if self.mode == "cap" and self._visible and self.cfg.get("auto_open_calls"):
                    self._auto_open = fresh[0]
                    self._set_mode("panel")
            self._layout_key = None
        else:
            self._calls = calls
        if self._held_new and not self._engaged():  # the hold ran out (idle 60 s): go to what came in
            ids = [self._call_id(i) for i in self._calls]
            if self._held_new in ids:
                self._call_ix = ids.index(self._held_new)
            self._held_new = None
            self._layout_key = None

        # hide when idle (setting): out of the way 8 s after the last reply, back with the next one
        idle = not cur and not q and not self._calls and self.mode == "cap"
        if self.cfg.get("hide_when_idle") and idle and self._visible:
            self._idle_since = self._idle_since or time.time()
            if time.time() - self._idle_since > 8:
                self._idle_since = None
                self.hide_until_next()
        else:
            self._idle_since = None

        show = cur or (q[0] if q else None)
        self._shown = show
        p = self.p

        # progress model (interpolated by the frame timer)
        if cur:
            running = not st["paused"] and cur.get("status") == "playing"
            self._prog = (cur.get("position", 0.0), cur.get("duration", 0.0), time.time(), running)
        else:
            self._prog = (0.0, 0.0, 0.0, False)

        toast = time.time() < self._toast_until
        # badge (capsule)
        if self.vq.muted:
            badge, filled = "MUTED", False
        elif self._calls:
            badge, filled = (f"{len(self._calls)} CALL" + ("S" if len(self._calls) > 1 else "")), True
        elif q:
            badge, filled = f"{len(q)} NEXT", False
        else:
            badge, filled = "", False
        right = self.Wp - p(12) - p(15) - p(31) - p(17)
        if badge:
            tw = self.F["mono_s"].measure(badge)
            bw, bh = tw + p(16), p(20)
            if CHIP and not filled:
                img = self.art.pill(bw, bh, fill=(*_rgb(CHIP[0]), 255), outline=(*_rgb(CHIP[2]), 255))
            else:
                img = self.art.pill(bw, bh, grad=ACC_HI) if filled else self.art.pill(
                    bw, bh, outline=(*INK, 40))
            self.c.itemconfigure(self.badge, image=img)
            self.c.coords(self.badge, right, p(CAP_H / 2))
            self.c.coords(self.badge_t, right - bw / 2, p(CAP_H / 2))
            self._text(self.badge_t, badge)
            self._fill(self.badge_t, ACC_INK if filled else CHIP[1] if CHIP else MUTED)
            self._badge_left = right - bw
        else:
            self._badge_left = right + p(17)
        if self._cap_hover:                              # the minimize button takes the badge's place
            self._badge_left = min(self._badge_left, right - p(24))
        if self.mode == "cap":
            self.c.itemconfigure("badge", state="normal" if badge and not self._cap_hover else "hidden")
        self._cap_track_end = self._badge_left - p(10) if badge else right - p(4)

        # orb glyph
        self.c.itemconfigure(self.orb_g, text=self.glyph("pause" if cur and not st["paused"] else "play"))
        self._fill(self.orb_g, ORB_INK if (cur or q) else EMBER)
        self._fill(self.btn["mute"]["g"], self._btn_color("mute"))
        self._set_glyph("mute", "mute" if self.vq.muted else "volume")

        # capsule text
        if show:
            name = self._where(show)
            line = show.get("text", "") if show.get("ready", True) else "Summarizing the reply…"
            if st["paused"] and cur:
                line = "Paused · " + line
        elif self._calls:
            n = len(self._calls)
            name = self._calls_names(n)
            decs = decisions_of(self._calls[0])
            many = f" · {len(decs)} questions" if len(decs) > 1 else ""
            line = self._where(self._calls[0], "{}" + f"{many}: {decs[0]['question']}")
        else:
            last = self.vq.history.recent(1)
            name = "All caught up"
            line = self._last_lines(last)
        nmax = self._badge_left - p(66) - p(10)
        self._text(self.cap_name, self._fit(name, self.F["name"], nmax))
        if not toast:
            self._text(self.cap_line, self._fit(line, self.F["line"], self._cap_line_w()))
            self._fill(self.cap_line, MUTED)
        if self.mode == "cap":
            st_play = "normal" if cur else "hidden"
            self.c.itemconfigure(self.cap_track, state=st_play)
            self.c.itemconfigure(self.cap_fill, state=st_play)
            if not cur:
                pass
            elif not self._prog[3]:
                pos, dur = self._prog[0], self._prog[1]
                self._draw_progress(pos / dur if dur else 0, dur)
        else:
            self._panel(show, cur, q, st, toast, force)

        self._live(time.perf_counter())
        if self._prog[3] or self._anims:
            self._kick()
        try:
            self.vq.window["geometry"] = [self.root.winfo_x(), self.root.winfo_y(), self.Wp, self.h]
        except self.tk.TclError:
            pass

    # ---------------------------------------------------------- panel layout
    def _panel(self, show, cur, q, st, toast, force):
        c, p, Wp = self.c, self.p, self.Wp
        if self.view == "settings":
            return self._settings_panel(force)
        call = self._call()
        held = self._engaged()
        lanes = self._lanes()
        if held and not lanes:
            show = None  # audio still plays; the call he is answering stays put (Two lanes: its own lane)
        playing = bool(show)
        body_text = ""
        if show:
            body_text = show.get("text", "") if show.get("ready", True) else "Summarizing the reply…"
            if len(body_text) > 420:
                body_text = body_text[:417].rstrip() + "…"
        lib_rows, lib_sig, bg_count = self._library_rows(q) if self.lib else ([], None, 0)
        key = (playing, body_text, show.get("id") if show else None,
               self._call_id(call) if call else None, self._call_ix, len(self._calls),
               self._draft_sig(call), self.lib, lib_sig, self.mode, held, self._held_label(), lanes)
        # header (cheap, every tick)
        if show:
            name = self._where(show)
            sid = (show.get("session_id") or "")[:8]
            host = (show.get("host") or {}).get("kind")
            where = {"desktop": "Claude desktop", "vscode": "VS Code", "cursor": "Cursor",
                     "terminal": "Terminal"}.get(host, "")
            meta = " · ".join(x for x in (when(show["ts"]), where,
                                               "replay" if show.get("replay_of") else "",
                                               "paused" if st["paused"] and cur else "") if x)
        else:
            last = self.vq.history.recent(1)
            n = len(self._calls)
            name = ("Ready" if lanes else self._calls_names(n)) if n else "All caught up"
            meta = self._last_lines(last)
        nmax = self._head_w() - p(18)  # room for the ↗
        shown_name = self._fit(name, self.F["title"], nmax)
        if self._text(self.pan_name, shown_name) or force:
            c.coords(self.pan_arrow, p(PAD + ORB + 14) + self.F["title"].measure(shown_name) + p(6), p(31))
        if not toast:
            self._text(self.pan_meta, self._fit(meta, self.F["meta"], self._head_w()))  # clear of the buttons
            self._fill(self.pan_meta, MUTED)
        self._text(self.next_t, self._ellipsize(f"Next: {q[0].get('project')}" if q else "Nothing after this",
                                                self.F["meta"], p(150)))
        if key == self._layout_key and not force:
            c.itemconfigure(self.pan_arrow, state="normal" if show else "hidden")
            return
        self._layout_key = key
        self._end_slides()

        # full layout: positions for everything below the header
        y = p(PAD + ORB + 16)
        state = lambda on: "normal" if on else "hidden"
        c.itemconfigure("pan", state="normal")
        lane = lanes and bool(call)
        if playing or lane:
            txt = body_text if playing else "Nothing playing. New replies play here without moving your calls."
            if lane:  # a fixed-height lane: three lines, so the calls lane below never moves
                self._lane_text(txt, Wp - 2 * p(PAD))
            else:
                c.itemconfigure(self.body, width=Wp - 2 * p(PAD))
                self._text(self.body, txt)
            self._fill(self.body, BODY if playing else FAINT)
            c.coords(self.body, p(PAD), y)
            if lane:
                y += 3 * self.F["body"].metrics("linespace") + p(16)
            else:
                bb = c.bbox(self.body)
                y = (bb[3] if bb else y) + p(16)
            self._bar_y = y if playing else 0
            c.coords(self.bar_hit, p(PAD) - p(4), y - p(10), Wp - p(PAD) + p(4), y + p(10))
            y += p(22)
            cy = y + p(17)
            c.coords(self.skip_bg, p(PAD) + p(17), cy)
            c.coords(self.skip_g, p(PAD) + p(17), cy)
            c.coords(self.times, p(PAD) + p(34) + p(12), cy)
            c.coords(self.next_t, Wp - p(PAD), cy)
            y += p(34) + p(4)
            if playing:
                pos, dur = self._prog[0], self._prog[1]
                self._draw_progress(pos / dur if dur else 0, dur)
                if not cur:
                    self._text(self.times, "up next")
        else:
            self._bar_y = 0
        c.itemconfigure("play", state=state(playing))
        if lane:
            c.itemconfigure(self.body, state="normal")
            c.coords(self.lane_rule, p(PAD), y + p(2), Wp - p(PAD), y + p(2))
            y += p(8)
        c.itemconfigure(self.lane_rule, state=state(lane))
        if not call:
            self._call_band = None

        # calls
        self._ctx_shown = False
        for ids in self.chips:
            for i in ids:
                c.delete(i)
        self.chips = []
        if call:
            y += p(14)
            band_top = y - p(16)
            c.coords(self.call_rule, p(PAD), y, p(PAD) + p(20), y)
            c.coords(self.call_eyebrow, p(PAD) + p(28), y)
            eyebrow = sent_label(call) or "APP CALL" if call.get("kind") == "project" or sent_label(call) \
                else (f"YOUR CALLS · {len(self._calls)}" if lanes else "YOUR CALL")  # from a cloud Project thread
            self._text(self.call_eyebrow, eyebrow)
            # fixed slots from the right edge: Dismiss, next, counter, prev. Nothing here depends on the text.
            right = Wp - p(PAD)
            c.coords(self.call_dismiss, right, y)
            nx = right - self.F["mono"].measure("Dismiss") - p(12) - p(14)
            cw = self.F["mono"].measure("00/00")
            cx = nx - p(14) - p(4) - cw / 2
            px_ = cx - cw / 2 - p(4) - p(14)
            many = len(self._calls) > 1
            for tag, x in (("callprev", px_), ("callnext", nx)):
                c.coords(self._nav_bg[tag], x, y)
            c.coords(self.call_prev, px_, y)
            c.coords(self.call_next, nx, y)
            self._text(self.call_nav, f"{self._call_ix + 1}/{len(self._calls)}")
            c.coords(self.call_nav, cx, y)
            for it in (self.call_nav, self.call_prev, self.call_next, *self._nav_bg.values()):
                c.itemconfigure(it, state=state(many))
            new = self._held_label()
            nx0 = p(PAD) + p(28) + self.F["eye"].measure(eyebrow) + p(10)
            room_new = (px_ if many else right - self.F["mono"].measure("Dismiss")) - p(14 + 10) - nx0
            self._text(self.call_new, self._ellipsize(f"NEW · {new}", self.F["mono_s"], room_new) if new else "")
            c.coords(self.call_new, nx0, y)
            c.itemconfigure(self.call_new, state=state(bool(new)))
            # line 2: project · thread, the whole width, cut in the middle; star and the active dot after it
            y += p(22)
            pin = self._pinned_state(call)
            active = not pin and self._priority(call) == 2
            room = Wp - 2 * p(PAD) - p(22) - (p(14) if active else 0)
            thread = self._thread(call)
            if lanes:  # project on its own line in the title face, the thread under it
                f = self.F["name"]
                room -= self.F["mono_s"].measure("● HELD") + p(12) if held else 0
                frm = self._ellipsize(call.get("project") or "?", f, room)
                self._fill(self.call_from, FG)
            else:
                f = self.F["mono"]
                full = " · ".join(x for x in (call.get("project") or "?", thread) if x)
                frm = self._ellipsize_mid(full, f, room)
                self._fill(self.call_from, MUTED)
            c.itemconfigure(self.call_from, font=f)
            self._text(self.call_from, frm)
            c.coords(self.call_from, p(PAD), y)
            c.coords(self.call_hold, Wp - p(PAD), y)
            self._lane_hold = lanes and held
            px = p(PAD) + f.measure(frm) + p(8)
            self._text(self.call_pin, "★" if pin else "☆")
            self._fill(self.call_pin, EMBER if pin else FAINT)
            c.coords(self.call_pin, px, y)
            c.coords(self.call_act, px + self.F["mono"].measure("★") + p(6), y)
            self._call_active = active
            self._lane_thread = bool(lanes and thread)
            if self._lane_thread:
                y += p(19)
                self._text(self.call_thread, self._ellipsize_mid(thread, self.F["meta"], Wp - 2 * p(PAD)))
                c.coords(self.call_thread, p(PAD), y)
            self._call_band = (band_top, y + p(10))
            y += p(16)
            decs, d = self._draft(call)
            n, ix = len(decs), d["ix"]
            review = n > 1 and ix >= n
            if n > 1:
                y = self._call_steps(call, decs, d, y)
            if review:
                y = self._call_review(call, decs, d, y)
                c.itemconfigure(self.question, state="hidden")
            else:
                dec = decs[ix]
                self._text(self.question, dec["question"])
                c.coords(self.question, p(PAD), y)
                bb = c.bbox(self.question)
                y = (bb[3] if bb else y) + p(10)
                y = self._call_context(call, dec, d, y)
                y = self._call_chips(call, dec, d["answers"][ix] if d["done"][ix] else
                                     call.get("sent_answer") or call.get("copied_answer"), y)
                self._set_hint("Type your answer" if not dec["options"] else
                               ("Another answer, or ask a follow-up" if n > 1 else "Another option, or ask a follow-up"))
                c.itemconfigure(self.entry_bg, image=self._entry_img(self.root.focus_get() is self.entry))
                c.coords(self.entry_bg, p(PAD), y)
                c.coords(self.entry_win, p(PAD) + p(18), y + p(21))
                c.coords(self.send_bg, Wp - p(PAD) - p(5) - p(16), y + p(21))
                c.coords(self.send_g, Wp - p(PAD) - p(5) - p(16), y + p(21))
                y += p(42) + p(4)
            c.tag_raise("ask")
        c.itemconfigure("ask", state=state(bool(call)))
        if call:
            c.itemconfigure(self.call_act, state="normal" if getattr(self, "_call_active", False) else "hidden")
            c.itemconfigure(self.call_new, state="normal" if self._held_label() else "hidden")
            c.itemconfigure(self.call_thread, state="normal" if getattr(self, "_lane_thread", False) else "hidden")
            c.itemconfigure(self.call_hold, state="normal" if getattr(self, "_lane_hold", False) else "hidden")
            decs, d = self._draft(call)
            in_review = len(decs) > 1 and d["ix"] >= len(decs)
            for i in (self.entry_bg, self.entry_win, self.send_bg, self.send_g):
                c.itemconfigure(i, state="hidden" if in_review else "normal")
            c.itemconfigure(self.note_win, state="normal" if in_review else "hidden")
            if not in_review and self.root.focus_get() is self.note:
                self.root.focus_set()
            c.itemconfigure(self.question, state="hidden" if in_review else "normal")
            c.tag_lower("askhit", self.glow_cap)
        c.itemconfigure(self.ctx_win, state="normal" if (call and self._ctx_shown) else "hidden")
        if call and len(self._calls) < 2:
            for it in (self.call_nav, self.call_prev, self.call_next, *self._nav_bg.values()):
                c.itemconfigure(it, state="hidden")
        if not call and self.root.focus_get() in (self.entry, self.note):
            self.root.focus_set()

        # library
        y += p(16)
        ly = y + p(7)
        c.coords(self.lib_t, p(PAD), ly)
        c.coords(self.lib_g, p(PAD) + self.F["eye"].measure("QUEUE & HISTORY") + p(6), ly + p(1))
        self._set_lib_glyph()
        c.coords(self.lib_count, Wp - p(PAD), ly)
        today = sum(1 for r in self.vq.history.recent(150)
                    if r.get("status") == "spoken" and day_label(r["ts"]) == "Today")
        self._text(self.lib_count, " · ".join(x for x in (f"{len(q)} up next" if q else "",
                                                                f"{today} today") if x))
        y += p(14)
        if self.lib:
            y += p(10)
            hl = self._render_library(lib_rows, bg_count, q)
            room = self._room() - (y + p(R_PANEL))
            h = max(p(120), min(p(LIST_MAX), hl, room))
            c.coords(self.lst_win, p(PAD), y)
            c.itemconfigure(self.lst_win, height=h, state="normal")
            self._list_sheet()
            y += h
        else:
            c.itemconfigure(self.lst_win, state="hidden")
        y += p(R_PANEL)
        c.tag_raise("orb")
        for b in self.btn.values():
            c.tag_raise(b["tag"])
        for i in self.corner:
            c.tag_raise(i)
        c.itemconfigure("glowpan", state="hidden" if self._sheet_name else "disabled")
        self._place_buttons()
        c.itemconfigure(self.pan_arrow, state="normal" if show else "hidden")
        self._resize(y)

    # ---------------------------------------------------------- settings view
    def _toggle_settings(self):
        self.view = "now" if self.view == "settings" else "settings"
        self.c.delete("set")
        self.c.delete("setmask")
        self._set_off = self._set_max = 0
        self._layout_key = None
        self._fill(self.btn["gear"]["g"], self._btn_color("gear"))
        if self.mode == "cap":
            self._set_mode("panel")  # resets view to now; open settings after
            self.view = "settings"
            self._layout_key = None
        self._tick_once(force=True)
        self._reveal("set" if self.view == "settings" else "pan")
        if self.view == "settings":
            self._glide("set", self.p(14), 0, dur=0.22)
        else:
            for tag in ("play", "ask"):
                self._glide(tag, -self.p(10), 0, dur=0.18)

    def _set(self, key, value):
        """Change one setting and apply it right away."""
        self.cfg.update(**{key: value})
        if key == "theme" and value in ("madefire", "daylight"):  # the MadeFire themes pulse in Flame
            self.cfg.update(rim_color="#FF6B2C" if value == "madefire" else "#B8320C")
        if key in ("text_size", "player_width", "theme", "spotlight"):
            self.root.after(10, self._rebuild)
            return
        if key == "opacity" and self._visible:
            try:
                self._set_alpha(float(value))
            except self.tk.TclError:
                pass
        self._layout_key = None
        self._tick_once(force=True)
        if key in ("rim_color", "glow_size", "pulse_with_voice"):
            self._preview_pulse()

    def _preview_pulse(self):
        """Two pulses in the chosen colour and glow size, so a change is visible without a voiceover."""
        rim = self.cfg.get("rim_color") or AMBER

        def step(t):
            k = abs(math.sin(2 * math.pi * t))
            self._glow_rings(k)
            self._set_shape(self._radius, mix(HAIR, rim, 0.25 + 0.75 * k))

        def done():
            self._level = -1  # the live loop redraws the real state
            self._glow_rings(0.0)
            self._set_shape(self._radius, HAIR)
            self._kick()
        self._anim("rimpreview", 1.4, step, ease=lambda t: t, done=done)

    def _settings_panel(self, force):
        c, p, Wp = self.c, self.p, self.Wp
        cfg = self.cfg
        key = ("settings", getattr(cfg, "version", 0), self.mode)
        self._text(self.pan_name, "Settings")
        c.itemconfigure(self.pan_arrow, state="hidden")
        if time.time() >= self._toast_until:
            self._text(self.pan_meta, "Changes save as you go")
            self._fill(self.pan_meta, MUTED)
        if key == self._layout_key and not force:
            return
        self._layout_key = key
        self._end_slides()
        c.itemconfigure("pan", state="normal")
        c.itemconfigure(self.lane_rule, state="hidden")
        for tag in ("play", "ask", "libtoggle"):
            c.itemconfigure(tag, state="hidden")
        c.itemconfigure(self.pan_arrow, state="hidden")
        c.itemconfigure(self.lst_win, state="hidden")
        for ids in self.chips:
            for i in ids:
                c.delete(i)
        self.chips = []
        if self.root.focus_get() is self.entry:
            self.root.focus_set()
        c.delete("set")
        self._sliders = {}
        x0, x1 = p(PAD), Wp - p(PAD)
        y = p(PAD + ORB + 18)

        def eyebrow(text, y, link=None):
            c.create_line(x0, y, x0 + p(20), y, fill=LINE or ACC[0], tags=("set",))
            c.create_text(x0 + p(28), y, anchor="w", text=text, font=self.F["eye"], fill=EMBER, tags=("set",))
            if link:
                label, fn = link
                tag = f"setlink{text}"
                t = c.create_text(x1, y, anchor="e", text=label, font=self.F["mono"], fill=MUTED, tags=("set", tag))
                c.tag_bind(tag, "<Button-1>", lambda e: fn())
                c.tag_bind(tag, "<Enter>", lambda e: (self._tint(t, FG), c.configure(cursor="hand2")))
                c.tag_bind(tag, "<Leave>", lambda e: (self._tint(t, MUTED), c.configure(cursor="")))
            return y + p(22)

        def slider(key, title, stops, names, y):
            val = cfg.get(key)
            ix = stops.index(val) if val in stops else 0
            c.create_text(x0, y + p(8), anchor="w", text=title, font=self.F["label"], fill=BODY, tags=("set",))
            vt = c.create_text(x1, y + p(8), anchor="e", text=names[ix], font=self.F["mono"], fill=EMBER,
                               tags=("set",))
            ty = y + p(34)
            a, b = x0 + p(10), x1 - p(10)
            xs = [a + (b - a) * i / (len(stops) - 1) for i in range(len(stops))]
            tag = f"sl_{key}"
            c.tag_lower(c.create_rectangle(x0, ty - p(14), x1, ty + p(14), fill=CARD, width=0, tags=("set", "sethit", tag)),
                        self.glow_cap)  # hit area under the (mouse-transparent) ambient light
            c.create_line(a, ty, b, ty, fill=HAIR, width=max(1, p(3)), capstyle="round", tags=("set", tag))
            fill = c.create_line(a, ty, xs[ix], ty, fill=LINE or ACC[0], width=max(1, p(3)), capstyle="round",
                                 tags=("set", tag))
            dots = []
            for i, x in enumerate(xs):
                d = c.create_image(x, ty, image=self.art.circle(7, fill=Art._rgba((LINE or ACC[0]) if i <= ix else HAIR)),
                                   tags=("set", tag))
                dots.append(d)
                c.create_text(x, ty + p(18), text=self._short(key, stops[i]), font=self.F["mono_s"],
                              fill=EMBER if i == ix else FAINT, tags=("set", tag))
            knob = c.create_image(xs[ix], ty, image=self.art.knob(), tags=("set", tag))
            self._sliders[key] = {"xs": xs, "stops": stops, "names": names, "knob": knob, "fill": fill,
                                  "dots": dots, "vt": vt, "a": a, "ty": ty, "ix": ix}
            c.tag_bind(tag, "<ButtonPress-1>", lambda e, k=key: self._slide(k, e.x))
            c.tag_bind(tag, "<B1-Motion>", lambda e, k=key: self._slide(k, e.x))
            c.tag_bind(tag, "<ButtonRelease-1>", lambda e, k=key: self._slide_end(k))
            c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"))
            c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""))
            return ty + p(34)

        def pinned(y):
            """Pinned projects and threads, each with a Remove link."""
            items = [("pinned_projects", v, v) for v in cfg.get("pinned_projects")]
            items += [("pinned_threads", v, (thread_title(v, wait=False) or next((r.get("thread") for r in self.vq.history.recent(500) if r.get("session_id") == v and r.get("thread")), None) or "a thread") + " (thread)") for v in cfg.get("pinned_threads")]
            c.create_text(x0, y + p(8), anchor="w", text="Pinned (their calls come first)", font=self.F["label"],
                          fill=BODY, tags=("set",))
            y += p(26)
            if not items:
                c.create_text(x0, y + p(6), anchor="w", text="Star a call or a history row to pin its project",
                              font=self.F["meta"], fill=FAINT, tags=("set",))
                return y + p(24)
            for n, (key, val, label) in enumerate(items):
                c.create_text(x0, y + p(8), anchor="w", text="★  " + self._ellipsize(label, self.F["meta"], x1 - x0 - p(90)),
                              font=self.F["meta"], fill=FG, tags=("set",))
                tag = f"unpin{n}"
                t = c.create_text(x1, y + p(8), anchor="e", text="Remove", font=self.F["mono"], fill=MUTED,
                                  tags=("set", tag))
                c.tag_bind(tag, "<Button-1>", lambda e, k=key, v=val: self._set(k, [x for x in cfg.get(k) if x != v]))
                c.tag_bind(tag, "<Enter>", lambda e, t=t: (self._tint(t, FG), c.configure(cursor="hand2")))
                c.tag_bind(tag, "<Leave>", lambda e, t=t: (self._tint(t, MUTED), c.configure(cursor="")))
                y += p(24)
            return y + p(6)

        def toggle(key, title, hint, y):
            on = bool(cfg.get(key))
            tag = f"tg_{key}"
            h = p(40) if hint else p(32)
            c.tag_lower(c.create_rectangle(x0 - p(6), y, x1 + p(6), y + h, fill=CARD, width=0, tags=("set", "sethit", tag)),
                        self.glow_cap)
            c.create_text(x0, y + p(11), anchor="w", text=title, font=self.F["label"], fill=BODY, tags=("set", tag))
            if hint:
                c.create_text(x0, y + p(29), anchor="w", text=hint, font=self.F["meta"], fill=FAINT, tags=("set", tag))
            sw, sh = p(36), p(20)
            img = self.art.pill(sw, sh, grad=ACC) if on else self.art.pill(sw, sh, outline=(*INK, 50))
            cy = y + p(11) if not hint else y + p(16)
            c.create_image(x1, cy, anchor="e", image=img, tags=("set", tag))
            kx = x1 - p(10) if on else x1 - sw + p(10)
            c.create_image(kx, cy, image=self.art.circle(14, fill=Art._rgba(SW_KNOB if on else MUTED)), tags=("set", tag))
            c.tag_bind(tag, "<Button-1>", lambda e: self._set(key, not on))
            c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"))
            c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""))
            return y + h + p(6)

        def swatches(key, title, y):
            """Colour dots; the chosen one has a ring. Hover shows the colour's name."""
            cur = cfg.get(key)
            vt = c.create_text(x1, y + p(8), anchor="e", text=RIM_NAMES.get(cur, cur), font=self.F["mono"],
                               fill=EMBER, tags=("set",))
            c.create_text(x0, y + p(8), anchor="w", text=title, font=self.F["label"], fill=BODY, tags=("set",))
            y += p(24)
            d, gap = 22, p(10)
            dp = p(d)
            cols = list(RIM_NAMES)
            for n, col in enumerate(cols):
                cx = x0 + dp / 2 + p(3) + n * (dp + gap)
                cy = y + dp / 2 + p(3)
                tag = f"sw_{n}"
                if col == cur:
                    c.create_image(cx, cy, image=self.art.circle(d + 8, fill=(0, 0, 0, 0), outline=Art._rgba(col)),
                                   tags=("set", tag))
                c.create_image(cx, cy, image=self.art.circle(d, fill=Art._rgba(col)), tags=("set", tag))
                c.tag_bind(tag, "<Button-1>", lambda e, col=col: self._set(key, col))
                c.tag_bind(tag, "<Enter>", lambda e, col=col: (c.configure(cursor="hand2"),
                                                               c.itemconfigure(vt, text=RIM_NAMES[col])))
                c.tag_bind(tag, "<Leave>", lambda e: (c.configure(cursor=""),
                                                      c.itemconfigure(vt, text=RIM_NAMES.get(cfg.get(key), ""))))
            return y + dp + p(14)

        def themes(y):
            """Theme cards: a small swatch of each theme's card, text and light; the chosen one has a ring."""
            cur = cfg.get("theme")
            c.create_text(x0, y + p(8), anchor="w", text="Theme", font=self.F["label"], fill=BODY, tags=("set",))
            vt = c.create_text(x1, y + p(8), anchor="e", text=THEME_NAMES.get(cur, ""), font=self.F["mono"],
                               fill=EMBER, tags=("set",))
            y += p(24)
            gap = p(8)
            n = len(THEMES)
            tw = (x1 - x0 - gap * (n - 1)) / n
            th = p(46)
            for i, (name, t) in enumerate(THEMES.items()):
                tx = x0 + i * (tw + gap)
                tag = f"th_{name}"
                img = self.art.theme_card(int(tw), th, t, name == cur)
                c.create_image(tx, y, anchor="nw", image=img, tags=("set", tag))
                c.create_text(tx + p(10), y + th - p(12), anchor="w", text=THEME_NAMES[name], font=self.F["mono_s"],
                              fill=t["FG"], tags=("set", tag))
                c.tag_bind(tag, "<Button-1>", lambda e, v=name: self._set("theme", v))
                c.tag_bind(tag, "<Enter>", lambda e, v=name: (c.configure(cursor="hand2"),
                                                              c.itemconfigure(vt, text=THEME_NAMES[v])))
                c.tag_bind(tag, "<Leave>", lambda e: (c.configure(cursor=""),
                                                      c.itemconfigure(vt, text=THEME_NAMES.get(cfg.get("theme"), ""))))
            return y + th + p(16)

        def choice(key, title, opts, hints, y):
            """A row of pills, one selected (a setting with a few named values)."""
            cur = cfg.get(key)
            c.create_text(x0, y + p(8), anchor="w", text=title, font=self.F["label"], fill=BODY, tags=("set",))
            y += p(22)
            x, ch = x0, p(32)
            for v, label in opts:
                w = self.F["chip"].measure(label) + p(26)
                if x > x0 and x + w > x1:
                    x, y = x0, y + ch + p(8)
                sel = v == cur
                base = self.art.pill(w, ch, grad=ACC) if sel else self.art.pill(w, ch, outline=(*INK, 36))
                hover = self.art.pill(w, ch, grad=ACC_HI) if sel else self.art.pill(
                    w, ch, fill=(*INK, 14), outline=(*ACC_RGB, 120))
                tag = f"ch_{key}_{v}"
                img = c.create_image(x, y, anchor="nw", image=base, tags=("set", tag))
                c.create_text(x + w / 2, y + ch / 2, text=label, font=self.F["chip"], fill=ACC_INK if sel else FG,
                              tags=("set", tag))
                c.tag_bind(tag, "<Button-1>", lambda e, v=v: self._set(key, v))
                c.tag_bind(tag, "<Enter>", lambda e, i=img, h=hover: (c.itemconfigure(i, image=h), c.configure(cursor="hand2")))
                c.tag_bind(tag, "<Leave>", lambda e, i=img, b=base: (c.itemconfigure(i, image=b), c.configure(cursor="")))
                x += w + p(8)
            y += ch + p(8)
            if hints.get(cur):
                t = c.create_text(x0, y, anchor="nw", text=hints[cur], font=self.F["meta"], fill=FAINT, width=x1 - x0,
                                  tags=("set",))
                bb = c.bbox(t)  # a long hint wraps: the next row starts below its last line
                y += max(p(18), (bb[3] - bb[1]) if bb else 0)
            return y + p(6)

        # appearance
        y = eyebrow("APPEARANCE", y)
        y = themes(y)
        y = choice("layout", "Panel layout", [("classic", "Classic"), ("lanes", "Two lanes")],
                   {"classic": "Playback and your calls share one column",
                    "lanes": "Playback on top, calls below: replies never move a call"}, y)
        y = slider("text_size", "Text size", [0.85, 1.0, 1.15, 1.3, 1.5],
                   [SIZE_NAMES[v] for v in (0.85, 1.0, 1.15, 1.3, 1.5)], y)
        y = slider("player_width", "Player width", list(WIDTH_NAMES), list(WIDTH_NAMES.values()), y)
        y = slider("opacity", "Opacity", [0.7, 0.8, 0.9, 1.0], ["70%", "80%", "90%", "100%"], y)
        y = swatches("rim_color", "Pulse color", y)
        y = slider("glow_size", "Glow size", [0, 6, 12, 18, 24], ["Rim only", "Small", "Medium", "Large", "Largest"], y)
        y = toggle("pulse_with_voice", "Pulse with the voice", "Off: a slow, steady breath while speaking", y)
        y = choice("spotlight", "Spotlight & shimmer",
                   [("madefire", "MadeFire themes"), ("all", "All themes"), ("off", "Off")],
                   {"madefire": "A light follows the pointer along the edges; titles catch fire while speaking",
                    "all": "Every theme, each in its own colour",
                    "off": "No pointer light and no shimmer"}, y)
        y = toggle("reduce_motion", "Reduce motion", "Panels change at once; fades stay", y)
        y += p(14)

        # voice
        y = eyebrow("VOICE", y, ("Play a sample", self._preview))
        voices = list(VOICE_NAMES)
        cur_v = cfg.get("voice")
        x, ch = x0, p(32)
        for v in voices:
            label = VOICE_NAMES[v]
            w = self.F["chip"].measure(label) + p(26)
            if x > x0 and x + w > x1:
                x, y = x0, y + ch + p(8)
            sel = v == cur_v
            base = self.art.pill(w, ch, grad=ACC) if sel else self.art.pill(w, ch, outline=(*INK, 36))
            hover = self.art.pill(w, ch, grad=ACC_HI) if sel else self.art.pill(
                w, ch, fill=(*INK, 14), outline=(*ACC_RGB, 120))
            tag = f"vc_{v}"
            img = c.create_image(x, y, anchor="nw", image=base, tags=("set", tag))
            c.create_text(x + w / 2, y + ch / 2, text=label, font=self.F["chip"], fill=ACC_INK if sel else FG,
                          tags=("set", tag))
            c.tag_bind(tag, "<Button-1>", lambda e, v=v: (self._set("voice", v), self._preview()))
            c.tag_bind(tag, "<Enter>", lambda e, i=img, h=hover: (c.itemconfigure(i, image=h), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda e, i=img, b=base: (c.itemconfigure(i, image=b), c.configure(cursor="")))
            x += w + p(8)
        y += ch + p(14)
        y = slider("speed", "Speaking speed", [0.9, 1.0, 1.1, 1.25, 1.4], ["0.9\u00d7", "Normal", "1.1\u00d7",
                                                                          "1.25\u00d7", "1.4\u00d7"], y)
        y = toggle("say_source", "Say which project first", "\u201cFrom my app.\u201d before each reply", y)
        y = toggle("summaries", "Summarize replies", "Off: read a cleaned-up excerpt instead", y)
        y = toggle("speak_background", "Speak background runs", "Batch and headless runs (always in history)", y)
        y = toggle("speak_remote_sessions", "Speak project sessions",
                   "Sessions a project starts; its thread relays their calls", y)
        y += p(14)

        # behavior
        y = eyebrow("BEHAVIOR", y)
        y = toggle("auto_open_calls", "Open the panel when a call arrives", None, y)
        y = toggle("hide_when_idle", "Hide when nothing is playing", "Comes back with the next reply or call", y)
        y = slider("calls_hours", "Keep calls waiting for", [6, 12, 24, 72, 168], ["6 hours", "12 hours", "1 day", "3 days", "1 week"], y)
        y = choice("desktop_answers", "Answers to Claude app threads",
                   [("send", "Type and send"), ("paste", "Paste only"), ("background", "Background")],
                   {"send": "Typed into the thread and sent, so it shows there",
                    "paste": "Typed into the thread; you press Enter",
                    "background": "Resumed out of sight; the app's thread won't show it"}, y)
        y = slider("active_hours", "Put threads you worked in first", [0, 1, 2, 4, 24],
                   ["Off", "Last hour", "Last 2 hours", "Last 4 hours", "Last day"], y)
        y = pinned(y)

        # footer
        y += p(10)
        c.create_line(x0, y, x1, y, fill=HAIR, tags=("set",))
        fy = y + p(20)
        for label, fn, anchor, x in (("Restore defaults", self._restore_defaults, "w", x0),
                                     ("Reset position", self._reset_position, "e", x1)):
            tag = f"ft{label}"
            t = c.create_text(x, fy, anchor=anchor, text=label, font=self.F["link"], fill=EMBER, tags=("set", tag))
            c.tag_bind(tag, "<Button-1>", lambda e, fn=fn: fn())
            c.tag_bind(tag, "<Enter>", lambda e, t=t: (self._tint(t, FG), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda e, t=t: (self._tint(t, EMBER), c.configure(cursor="")))
        y = self._made_by(fy + p(22))
        y += p(R_PANEL)
        c.tag_raise("set")
        c.tag_lower("sethit", self.glow_cap)  # hit areas stay under the ambient light
        y = self._set_scroll_setup(y)
        c.tag_raise("orb")
        for b in self.btn.values():
            c.tag_raise(b["tag"])
        for i in self.corner:
            c.tag_raise(i)
        c.itemconfigure("glowpan", state="hidden" if self._sheet_name else "disabled")
        self._place_buttons()
        self._fill(self.btn["gear"]["g"], self._btn_color("gear"))
        self._resize(y)

    MADEFIRE_URL = "https://madefire.ai"

    def _made_by(self, y: int) -> int:
        """Settings sign-off: the MadeFire V2 wordmark (light or dark by the card), one line, a link to the site."""
        c, p = self.c, self.p
        x0, x1 = p(PAD), self.Wp - p(PAD)
        mid = (x0 + x1) / 2
        c.create_line(x0, y, x1, y, fill=HAIR, tags=("set",))
        y += p(22)
        light = sum(int(CARD[i:i + 2], 16) for i in (1, 3, 5)) > 384
        try:  # wordmark at the brand minimum width (120 px), crisp on scaled displays
            from PIL import Image, ImageTk
            im = Image.open(_HERE / "assets" / f"madefire-wordmark-{'light' if light else 'dark'}.png")
            w = max(p(120), 120)
            self._mf_logo = ImageTk.PhotoImage(im.resize((w, round(im.height * w / im.width)), Image.LANCZOS))
            c.create_image(mid, y, anchor="n", image=self._mf_logo, tags=("set", "madeby"))
            y += self._mf_logo.height() + p(12)
        except Exception as e:  # cosmetic: the text below still says it
            self.api.log(f"wordmark: {e!r}")
        c.create_text(mid, y, anchor="n", text="Claude VoicePlayer is made by MadeFire AI", font=self.F["meta"],
                      fill=MUTED, tags=("set",))
        y += self.F["meta"].metrics("linespace") + p(6)
        t = c.create_text(mid, y, anchor="n", text="madefire.ai ↗", font=self.F["link"], fill=EMBER,
                          tags=("set", "madeby"))
        c.tag_bind("madeby", "<Button-1>", lambda e: self._open_url(self.MADEFIRE_URL))
        # Hover must never change what is under the pointer. A font swap moved the link's hit area, so after a
        # scroll left the pointer on an edge pixel, Tk's re-pick flipped Enter/Leave forever and froze the UI.
        # The underline is a separate line shown as "disabled": Tk never picks a disabled item, so it cannot
        # steal the pointer from the link (a pickable underline made the same loop).
        bb = c.bbox(t)
        u = bb and c.create_line(bb[0] + 1, bb[3] - 1, bb[2] - 1, bb[3] - 1, fill=EMBER, width=max(1, p(1)),
                                 state="hidden", tags=("set",))
        line = lambda state: u and c.itemconfigure(u, state=state)
        c.tag_bind("madeby", "<Enter>", lambda e: (line("disabled"), c.configure(cursor="hand2")))
        c.tag_bind("madeby", "<Leave>", lambda e: (line("hidden"), c.configure(cursor="")))
        self._tipify("madeby", lambda: "Open madefire.ai in your browser")
        return y + self.F["link"].metrics("linespace") + p(16)

    @staticmethod
    def _open_url(url: str) -> None:
        import webbrowser
        webbrowser.open(url)

    def _set_scroll_setup(self, total: int) -> int:
        """When Settings is taller than the screen allows, the body scrolls under a fixed header and a fixed,
        rounded bottom. Returns the height to show."""
        c, p, Wp = self.c, self.p, self.Wp
        c.delete("setmask")
        room = self._room()
        self._set_max = max(0, total - room)
        if not self._set_max:
            self._set_off = 0
            return total
        top, bot = p(PAD + ORB + 8), room - p(R_PANEL)
        self._set_band = (top, bot)
        off, self._set_off = min(self._set_off, self._set_max), 0
        # header: the card and its ambient light, cropped to the header band
        c.create_rectangle(0, 0, Wp, top, fill=CARD, width=0, tags=("setmask", "bg"))
        if self._sheet_name:
            pil = self.art.sheet(self._sheet_name, Wp, room)
            self._mask_imgs = [self.art.TK.PhotoImage(pil.crop(b)) for b in ((0, 0, Wp, top), (0, bot, Wp, room))]
        src = self.art.glow(Wp, p(240), "pan")
        key = ("glowtop", Wp, top, str(src))
        if key not in self.art._cache:
            im = self.tk.PhotoImage(width=Wp, height=top)
            im.tk.call(im, "copy", str(src), "-from", 0, 0, Wp, top, "-to", 0, 0)
            self.art._cache[key] = im
        c.create_image(0, 0, anchor="nw", image=self._mask_imgs[0] if self._sheet_name else self.art._cache[key],
                       tags=("setmask", "bg"), state="disabled")
        c.create_line(p(PAD), top - 1, Wp - p(PAD), top - 1, fill=HAIR, tags=("setmask", "setedge"))
        c.create_rectangle(0, bot, Wp, room, fill=CARD, width=0, tags=("setmask", "bg"))
        if self._sheet_name:
            c.create_image(0, bot, anchor="nw", image=self._mask_imgs[1], tags=("setmask", "bg"), state="disabled")
        c.create_line(p(PAD), bot, Wp - p(PAD), bot, fill=HAIR, tags=("setmask", "setedge"))
        self._set_bar = c.create_line(0, 0, 0, 0, fill=MUTED, width=max(2, p(3)), capstyle="round",
                                      tags=("setmask",), state="hidden")
        c.tag_raise("setmask")
        for it in (self.pan_name, self.pan_meta, self.rim_l, self.rim_r, self.rim_b, self.rim_top):
            c.tag_raise(it)
        c.tag_raise("ring")
        c.tag_raise("edge")
        for i in self.corner:
            c.tag_raise(i)
        self._set_scroll(off)
        return room

    def _set_scroll(self, to: float):
        """Move the settings body to offset `to` (clamped) and redraw the thin scrollbar."""
        to = max(0, min(self._set_max, int(to)))
        d = to - self._set_off
        if d:
            self.c.move("set", 0, -d)
            self._set_off = to
        if self._set_max:
            p, (top, bot) = self.p, self._set_band
            span = bot - top - p(16)
            seen = span * span / (span + self._set_max)
            y0 = top + p(8) + (span - seen) * to / self._set_max
            x = self.Wp - p(7)
            self.c.coords(self._set_bar, x, y0, x, y0 + seen)
            self.c.itemconfigure(self._set_bar, state="disabled" if self._set_bar_on else "hidden")

    def _on_wheel(self, e):
        if self.view != "settings" or not getattr(self, "_set_max", 0):
            return
        self._set_bar_on = True
        step = -e.delta / 120 * self.p(48)
        start, end = self._set_off, max(0, min(self._set_max, self._set_off + step + self._set_goal_left()))
        self._set_goal = end
        self._anim("setscroll", 0.18, lambda t: self._set_scroll(start + (end - start) * t), ease=ease_out,
                   done=self._bar_later)

    def _set_goal_left(self):
        # wheel ticks during a scroll add up instead of restarting from where the motion is now
        if "setscroll" in self._anims and getattr(self, "_set_goal", None) is not None:
            return self._set_goal - self._set_off
        return 0

    def _bar_later(self):
        if self._bar_job:
            self.root.after_cancel(self._bar_job)

        def off():
            self._bar_job = None
            self._set_bar_on = False
            if getattr(self, "_set_bar", None):
                try:
                    self.c.itemconfigure(self._set_bar, state="hidden")
                except self.tk.TclError:
                    pass
        self._bar_job = self.root.after(900, off)

    @staticmethod
    def _short(key, v):
        if key == "text_size":
            return {0.85: "S", 1.0: "M", 1.15: "L", 1.3: "XL", 1.5: "XXL"}[v]
        if key == "glow_size":
            return {0: "off", 6: "S", 12: "M", 18: "L", 24: "XL"}[v]
        if key == "opacity":
            return f"{int(v * 100)}"
        if key == "speed":
            return f"{v:g}\u00d7"
        if key == "calls_hours":
            return "3d" if v == 72 else "1w" if v == 168 else f"{v}h"
        if key == "active_hours":
            return "off" if v == 0 else "1d" if v == 24 else f"{v}h"
        if key == "player_width":
            return {0.85: "N", 1.0: "M", 1.2: "W", 1.4: "XW"}[v]
        return str(v)

    def _slide(self, key, x):
        sl = self._sliders.get(key)
        if not sl:
            return
        c = self.c
        xs = sl["xs"]
        ix = min(range(len(xs)), key=lambda i: abs(xs[i] - x))
        kx = min(max(x, xs[0]), xs[-1])
        c.coords(sl["knob"], kx, (sl["ty"] - self._set_off))
        c.coords(sl["fill"], sl["a"], (sl["ty"] - self._set_off), kx, (sl["ty"] - self._set_off))
        c.itemconfigure(sl["vt"], text=sl["names"][ix])
        for i, d in enumerate(sl["dots"]):
            c.itemconfigure(d, image=self.art.circle(7, fill=Art._rgba((LINE or ACC[0]) if xs[i] <= kx + 1 else HAIR)))
        sl["ix"] = ix

    def _slide_end(self, key):
        sl = self._sliders.get(key)
        if not sl:
            return
        ix, xs = sl["ix"], sl["xs"]
        x0 = self.c.coords(sl["knob"])[0]

        def snap(t):
            x = x0 + (xs[ix] - x0) * t
            self.c.coords(sl["knob"], x, (sl["ty"] - self._set_off))
            self.c.coords(sl["fill"], sl["a"], (sl["ty"] - self._set_off), x, (sl["ty"] - self._set_off))
        self._anim("snap", 0.12, snap, done=lambda: (
            self._set(key, sl["stops"][ix]) if sl["stops"][ix] != self.cfg.get(key) else None))

    def _preview(self):
        if hasattr(self.vq, "preview"):
            if self.vq.muted:
                self.vq.set_muted(False)
            self.vq.preview()
            self._toast("Playing a sample")

    def _restore_defaults(self):
        size = self._look()
        self.cfg.reset()
        if self._look() != size:
            self.root.after(10, self._rebuild)
            return
        try:
            self._set_alpha(self._alpha())
        except self.tk.TclError:
            pass
        self._layout_key = None
        self._tick_once(force=True)

    def _reset_position(self):
        x = self.root.winfo_screenwidth() - self.Wp - self.p(24)
        self._xy = (x, self.p(24))
        self.root.geometry(f"+{x}+{self.p(24)}")

    def _set_lib_glyph(self):
        self._text(self.lib_g, self.glyph("up" if self.lib else "down"))

    # ---------------------------------------------------------- library (one canvas, drawn items only)
    def _library_rows(self, q):
        rows = self.vq.history.recent(150)
        keep, bg_count = [], 0
        for r in rows:
            if r.get("status") in BACKGROUND:
                bg_count += 1
                continue
            keep.append(r)
        keep = keep[:60]
        sig = (tuple((r["id"], r.get("status"), bool(r.get("answer"))) for r in keep),
               tuple(i["id"] for i in q), self._open_row, bg_count // 25,
               tuple(self.cfg.get("pinned_projects")), tuple(self.cfg.get("pinned_threads")))
        return keep, sig, bg_count

    def _render_library(self, rows, bg_count, q) -> int:
        l, p = self.lst, self.p
        w = self.Wp - 2 * p(PAD)
        l.delete("all")
        y = 0

        def eyebrow(text, y):
            l.create_text(0, y + p(8), anchor="w", text=text, font=self.F["mono"], fill=MUTED)
            return y + p(22)
        if q:
            y = eyebrow("UP NEXT", y)
            for it in q[:6]:
                y = self._list_row(it, "queue", y, w)
            y += p(8)
        day = None
        for r in rows:
            d = day_label(r["ts"])
            if d != day:
                if day is not None:
                    y += p(6)
                day = d
                y = eyebrow(d.upper(), y)
            y = self._list_row(r, "history", y, w)
        if not rows and not q:
            l.create_text(0, y + p(12), anchor="w", text="Nothing yet. Voiceovers from the last 7 days show up here.",
                          font=self.F["snip"], fill=FAINT)
            y += p(28)
        if bg_count:
            l.create_text(0, y + p(14), anchor="w", font=self.F["mono_s"], fill=FAINT,
                          text=f"{bg_count} background runs logged, not spoken")
            y += p(28)
        l.configure(scrollregion=(0, 0, w, y))
        return y

    def _list_row(self, it, kind, y, w) -> int:
        l, p = self.lst, self.p
        tag = f"r{it['id']}"
        h = p(48)
        rect = l.create_rectangle(0, y, w, y + h, fill=CARD, width=0, tags=(tag, "rowbg"))
        if kind == "history":
            l.create_text(p(8), y + p(16), anchor="w", text=when(it["ts"]), font=self.F["mono_s"], fill=FAINT,
                          tags=(tag,))
        nx = p(70) if kind == "history" else p(8)
        st = it.get("status", "")
        label = STATUS_TAGS.get(st, "" if st in ("spoken", "queued", "") else st.split(":")[0][:14])
        if it.get("answer"):
            label = "answered"
        elif it.get("decision") and not it.get("dismissed") and kind == "history":
            label = "your call"
        room = w - nx - p(32) - (self.F["mono_s"].measure(label.upper()) + p(8) if label else 0)
        name = self._fit(self._where(it), self.F["row"], max(p(60), room))
        room -= p(22)
        name = self._fit(self._where(it), self.F["row"], max(p(60), room))
        l.create_text(nx, y + p(16), anchor="w", text=name, font=self.F["row"], fill=FG, tags=(tag,))
        if it.get("project"):
            pin = self._pinned_state(it)
            ptag = f"pin{it['id']}"
            star = l.create_text(w - p(36), y + h / 2, text="★" if pin else "☆", font=self.F["row"],
                                 fill=EMBER if pin else FAINT, tags=(ptag,))
            l.tag_bind(ptag, "<Button-1>", lambda e, it=it: (self._toggle_pin(it), self._lib_redraw()))
            l.tag_bind(ptag, "<Shift-Button-1>", lambda e, it=it: (self._toggle_pin(it, thread=True),
                                                                    self._lib_redraw(), "break")[2])
            l.tag_bind(ptag, "<Enter>", lambda e, s_=star: (l.configure(cursor="hand2"), l.itemconfigure(s_, fill=EMBER)))
            l.tag_bind(ptag, "<Leave>", lambda e, s_=star, on=bool(pin): (
                l.configure(cursor=""), l.itemconfigure(s_, fill=EMBER if on else FAINT)))
        if label:
            lx = nx + self.F["row"].measure(name) + p(8)
            l.create_text(lx, y + p(16), anchor="w", text=label.upper(), font=self.F["mono_s"],
                          fill=EMBER if label == "your call" else FAINT, tags=(tag,))
        snip = self._ellipsize(it.get("text", ""), self.F["snip"], w - nx - p(32))
        l.create_text(nx, y + p(34), anchor="w", text=snip, font=self.F["snip"], fill=MUTED, tags=(tag,))
        act = l.create_text(w - p(14), y + h / 2, text=self.glyph("play" if kind == "history" else "close"),
                            font=self.F["icon_s"], fill="" if self._sheet_name else CARD, tags=(tag, "act"))

        def hover(on):
            l.itemconfigure(rect, fill=HOVER if on else CARD)
            if self._sheet_name and l.find_withtag("sheet"):  # at rest it lies under the (mouse-transparent) sheet
                l.tag_raise(rect, "sheet") if on else l.tag_lower(rect)
            l.itemconfigure(act, fill=FG if on else "" if self._sheet_name else CARD)
            l.configure(cursor="hand2" if on else "")

        def click(_e):
            cur = l.find_withtag("current")
            if cur and "act" in l.gettags(cur[0]):
                if kind == "history":
                    self._replay(it["id"])
                else:
                    self.vq.remove(it["id"])
                    self._tick_once()
            elif kind == "history":
                self._open_row = None if self._open_row == it["id"] else it["id"]
                self._layout_key = None
                self._tick_once()
        l.tag_bind(tag, "<Enter>", lambda e: hover(True))
        l.tag_bind(tag, "<Leave>", lambda e: hover(False))
        l.tag_bind(tag, "<Button-1>", click)
        l.tag_bind(tag, "<Double-Button-1>", lambda e: kind == "history" and self._replay(it["id"]))
        l.tag_bind(tag, "<Button-3>", lambda e: self._row_menu(e, it))
        y += h
        if kind == "history" and self._open_row == it["id"]:
            y = self._row_detail(it, y, w)
        return y

    def _row_detail(self, it, y, w) -> int:
        l, p = self.lst, self.p
        top = y
        bg = l.create_rectangle(0, y, w, y, fill=CARD_HI, width=0)
        y += p(10)
        t = l.create_text(p(12), y, anchor="nw", text=it.get("text", ""), font=self.F["snip"], fill=BODY,
                          width=w - p(24))
        bb = l.bbox(t)
        y = (bb[3] if bb else y) + p(6)
        sid = (it.get("session_id") or "")[:8]
        where = (it.get("cwd") or "unknown folder") + (f"  ·  session {sid}" if sid else "")
        t2 = l.create_text(p(12), y, anchor="nw", text=where, font=self.F["mono_s"], fill=FAINT, width=w - p(24))
        bb = l.bbox(t2)
        y = (bb[3] if bb else y) + p(10)
        x = p(12)
        links = [("Replay", lambda: self._replay(it["id"])), ("Open session", lambda: self._open(it))]
        if it.get("decision") and not it.get("answer"):
            links.append(("Answer", lambda: self._reopen_call(it)))
        if it.get("session_id"):
            links.append(("Copy resume", lambda: self._copy(self._resume_cmd(it), "Resume command copied")))
        if it.get("answer"):
            answers = it.get("answers")
            text = ("You answered:\n" + "\n".join(f"{n}. {a or 'Skipped (the agent decides)'}"
                                                   for n, a in enumerate(answers, 1))
                    if answers else f"You answered: {it['answer']}")
            t3 = l.create_text(p(12), y, anchor="nw", text=text, font=self.F["snip"], fill=EMBER, width=w - p(24))
            bb = l.bbox(t3)
            y = (bb[3] if bb else y + p(14)) + p(8)
        for i, (text, fn) in enumerate(links):
            tag = f"lnk{it['id']}{i}"
            item = l.create_text(x, y, anchor="nw", text=text, font=self.F["link"], fill=EMBER, tags=(tag,))
            l.tag_bind(tag, "<Button-1>", lambda e, fn=fn: fn())
            l.tag_bind(tag, "<Enter>", lambda e, i=item: (l.itemconfigure(i, fill=FG), l.configure(cursor="hand2")))
            l.tag_bind(tag, "<Leave>", lambda e, i=item: (l.itemconfigure(i, fill=EMBER), l.configure(cursor="")))
            x += self.F["link"].measure(text) + p(16)
        y += p(28)
        l.coords(bg, 0, top, w, y)
        l.tag_lower(bg)
        return y + p(4)

    def _reopen_call(self, it):
        self.answered.discard(it["id"])
        self.vq.history.update(it["id"], dismissed=False)
        self._tick_once()
        ids = [self._call_id(i) for i in self._calls]
        if it["id"] in ids:
            self._call_ix = ids.index(it["id"])
            self._layout_key = None
            self._tick_once()

    def _row_menu(self, e, it):
        m = self.tk.Menu(self.root, tearoff=0)
        m.add_command(label="Replay", command=lambda: self._replay(it["id"]))
        m.add_command(label="Open session", command=lambda: self._open(it))
        if it.get("session_id"):
            m.add_command(label="Copy resume command", command=lambda: self._copy(self._resume_cmd(it)))
        if it.get("cwd"):
            m.add_command(label="Copy folder path", command=lambda: self._copy(it["cwd"]))
        if it.get("project") and hasattr(self.vq, "quiet_project"):
            m.add_command(label=f"Mute {it['project']} for 1 hour",
                          command=lambda: self.vq.quiet_project(it["project"], 3600))
        self._pin_menu(m, it)
        m.tk_popup(e.x_root, e.y_root)

    def _pin_menu(self, m, it):
        if not it or not it.get("project"):
            return
        m.add_separator()
        on = it["project"] in self.cfg.get("pinned_projects")
        m.add_command(label=f"{'Unpin' if on else 'Pin'} project {it['project']}",
                      command=lambda: (self._toggle_pin(it), self._lib_redraw()))
        if it.get("session_id"):
            ton = it["session_id"] in self.cfg.get("pinned_threads")
            m.add_command(label="Unpin this thread" if ton else "Pin this thread only",
                          command=lambda: (self._toggle_pin(it, thread=True), self._lib_redraw()))

    def _lib_redraw(self):
        self._lib_sig = None
        self._layout_key = None

    def run(self):
        self._hang_watch()
        self.root.mainloop()

    def _hang_watch(self):
        """A frozen player can't report itself, so a side thread watches a heartbeat the UI thread sets twice a
        second. When it stops for HANG_S, every thread's stack goes to hang-<time>.txt (once per freeze)."""
        import faulthandler
        self._beat_at = time.monotonic()

        def beat():
            self._beat_at = time.monotonic()
            try:
                self.root.after(500, beat)
            except self.tk.TclError:
                pass  # closing

        self._hang_stop = stop = threading.Event()

        def watch():
            stuck = False
            while not self.vq._stop:
                t0 = time.monotonic()
                if stop.wait(1):
                    break
                if time.monotonic() - t0 > 5:  # this 1 s wait took over 5 s: the machine slept, not a hang
                    self._beat_at = time.monotonic()
                    continue
                late = time.monotonic() - self._beat_at
                if late < HANG_S:
                    if stuck:
                        self.api.log("player responsive again after the freeze")
                    stuck = False
                elif not stuck:
                    stuck = True
                    try:  # data_dir() inside too: an error here must not end this thread
                        path = data_dir() / time.strftime("hang-%Y%m%d-%H%M%S.txt")
                        with open(path, "w", encoding="utf-8") as f:
                            f.write(f"player UI thread stuck {late:.1f}s; view={self.view} mode={self.mode}\n")
                            f.flush()  # faulthandler writes to the fd directly
                            faulthandler.dump_traceback(f, all_threads=True)
                        where = f"stacks in {path.name}"
                    except OSError as e:
                        write_failed("hang-*.txt", e)  # one name for every dump, so the once-a-minute note applies
                        where = "no stack file (see write-errors.txt)"
                    try:
                        for old in sorted(data_dir().glob("hang-*.txt"))[:-20]:  # keep the newest 20
                            try:
                                old.unlink(missing_ok=True)
                            except OSError:
                                pass  # an old dump that stays is harmless; the next pass tries again
                    except OSError:
                        pass  # the folder cannot be listed: the next freeze tries again
                    self.api.log(f"player froze ({late:.0f}s): {where}")
        beat()
        threading.Thread(target=watch, daemon=True, name="hang-watch").start()
