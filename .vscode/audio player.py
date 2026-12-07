"""Local audio player with a play queue, a CD-player-style spinning disc, and skins + light/dark mode.

tkinter (window) + pygame (audio) + Pillow (images) + mutagen (cover art, song length)
+ numpy and soundfile (the spectrum analyzer view).

Install:  pip install pygame pillow mutagen numpy soundfile
Run:      python player.py
"""
import colorsys
import ctypes
import io
import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog

import pygame
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageTk

# Tell Windows we handle our own DPI scaling so bitmap fonts (Fixedsys) render sharp instead of blurry.
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

# Optional metadata readers; if missing, tracks still play with default disc art and "--:--" duration.
try:
    from mutagen.flac import FLAC
    from mutagen.id3 import ID3
    from mutagen.mp3 import MP3
except ImportError:
    FLAC = None
    ID3 = None
    MP3 = None

# Optional DSP dependencies for the spectrum view; disc view works without them.
try:
    import numpy as np
except ImportError:
    np = None
try:
    import soundfile as sf
except Exception:           # ImportError if missing, OSError if libsndfile binary fails to load
    sf = None

AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".flac")
UI_FONT = ("Fixedsys", 10)

# --- Deck & Disc Geometry (pixels inside the 380x340 canvas) ----------------
DISC_SIZE = 240                  # diameter of the spinning CD artwork
DECK_W, DECK_H = 380, 340        # canvas dimensions for the player chassis
DISC_CX, DISC_CY = 190, 160      # center point of the disc bay / spectrum screen
LCD_Y = 319                      # vertical center of the scrolling LCD readout

# --- Animation & Physics Constants ------------------------------------------
SPIN_MS = 16              # ~60 FPS frame interval (1000 ms / 60)
SPIN_START = 375.0        # deg/sec at track start (inner tracks spin faster, mimicking CLV CD drives)
SPIN_END = 175.0          # deg/sec near track end (outer tracks spin slower)
SPIN_UP = 0.15            # motor spin-up damping factor (normalized to a 40 ms reference step)
SPIN_DOWN = 0.12          # coasting friction factor when paused/stopped
LCD_SCROLL_SPEED = 50.0   # horizontal marquee speed in px/sec
UI_INTERVAL = 0.030       # throttle seek bar & LCD updates to ~33 Hz so rendering gets more frame budget

# --- Spectrum Analyzer Constants --------------------------------------------
SPECTRUM_BANDS = (31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)   # ISO 10-band octave centers (Hz)
SPECTRUM_FFT = 8192          # FFT window size (~185 ms at 44.1 kHz; wide enough to resolve 31.5 Hz bass)
SPECTRUM_DB_MIN = -80.0      # noise floor / bottom of LED meter (dBFS)
SPECTRUM_DB_MAX = 0.0        # digital full-scale ceiling (0 dBFS)
SPECTRUM_FALL = 45.0         # bar decay rate in dB/sec
SPECTRUM_PEAK_HOLD = 0.8     # seconds a peak LED stays frozen before dropping
SPECTRUM_PEAK_FALL = 25.0    # peak LED drop rate in dB/sec after hold expires
SPECTRUM_MAX_SECONDS = 900   # skip decoding tracks > 15 min to cap float32 PCM memory usage
SPECTRUM_VALUES_EVERY = 0.1  # refresh numeric dB readouts at 10 Hz so digits stay legible

# Spectrum viewport coordinates inside the 380x340 deck canvas
SPEC_RECT = (30, 30, 350, 288)     # inner screen bounds (x0, y0, x1, y1)
SPEC_PLOT_X = (80, 344)            # horizontal bounds for the 10 bar columns
SPEC_PLOT_Y = (72, 252)            # vertical bounds: top = 0 dB, bottom = -80 dB
SPEC_PITCH = 4                     # 3 px LED height + 1 px dark gap per segment
SPEC_SEGMENTS = (SPEC_PLOT_Y[1] - SPEC_PLOT_Y[0]) // SPEC_PITCH
SPEC_TITLE_Y, SPEC_VALUES_Y, SPEC_XLABEL_Y, SPEC_STATUS_Y = 42, 60, 263, 278

# --- Theme Palettes (each skin defines UI widget colors + Pillow deck RGBs) -
SKINS = {
    "default": {
        "label": "DEFAULT",
        "light": {
            "bg": "#f0f0f0", "fg": "#1a1a1a",
            "list_bg": "#ffffff", "list_fg": "#1a1a1a",
            "select_bg": "#0078d7", "select_fg": "#ffffff",
            "button_bg": "#e1e1e1", "button_active": "#cfcfcf",
            "trough": "#c4c4c4",
            "lcd_bg": "#a9b99b", "lcd_fg": "#1e2a1b",
            "deck": {
                "body_top": (222, 225, 230), "body_bottom": (160, 164, 172), "texture": 16,
                "edge": (112, 116, 125), "groove": (128, 132, 141), "groove_hi": (240, 242, 245),
                "screw": (196, 199, 206), "screw_edge": (104, 108, 116), "screw_slot": (96, 100, 108),
                "hinge": (92, 95, 103), "hinge_edge": (58, 60, 66), "hinge_line": (150, 154, 162),
                "lcd_recess": (30, 32, 36), "lcd_edge": (108, 112, 120),
                "shadow_alpha": 120,
                "frame": (66, 69, 76), "rim": (198, 201, 208), "wall": (44, 46, 52),
                "gap": (24, 25, 29), "floor": (58, 61, 68), "arc": (250, 251, 253),
            },
        },
        "dark": {
            "bg": "#202226", "fg": "#e6e6e6",
            "list_bg": "#16171a", "list_fg": "#e6e6e6",
            "select_bg": "#2f6fb2", "select_fg": "#ffffff",
            "button_bg": "#34373d", "button_active": "#464a52",
            "trough": "#3a3d44",
            "lcd_bg": "#0e1a14", "lcd_fg": "#59f59a",
            "deck": {
                "body_top": (78, 82, 92), "body_bottom": (36, 38, 44), "texture": 10,
                "edge": (104, 108, 118), "groove": (18, 19, 22), "groove_hi": (92, 96, 106),
                "screw": (92, 96, 106), "screw_edge": (20, 21, 24), "screw_slot": (24, 25, 29),
                "hinge": (58, 61, 68), "hinge_edge": (20, 21, 24), "hinge_line": (104, 108, 118),
                "lcd_recess": (10, 11, 13), "lcd_edge": (70, 74, 82),
                "shadow_alpha": 170,
                "frame": (30, 31, 35), "rim": (120, 124, 134), "wall": (24, 25, 29),
                "gap": (10, 10, 12), "floor": (40, 42, 48), "arc": (210, 214, 222),
            },
        },
    },
    "aero": {
        "label": "AERO",
        "light": {
            "bg": "#cbeeff", "fg": "#07345c",
            "list_bg": "#f5fcff", "list_fg": "#07345c",
            "select_bg": "#0095e8", "select_fg": "#ffffff",
            "button_bg": "#9eddff", "button_active": "#72cbff",
            "trough": "#84d198",
            "lcd_bg": "#0a2f47", "lcd_fg": "#7df8ff",
            "deck": {
                "body_top": (202, 244, 255), "body_bottom": (48, 174, 228), "texture": 6,
                "edge": (255, 255, 255), "groove": (28, 126, 180), "groove_hi": (230, 252, 255),
                "screw": (160, 232, 148), "screw_edge": (46, 138, 72), "screw_slot": (255, 255, 255),
                "hinge": (118, 206, 86), "hinge_edge": (44, 130, 56), "hinge_line": (220, 255, 205),
                "lcd_recess": (6, 30, 48), "lcd_edge": (175, 242, 255),
                "shadow_alpha": 95,
                "frame": (18, 114, 178), "rim": (235, 252, 255), "wall": (14, 86, 140),
                "gap": (8, 44, 78), "floor": (56, 178, 142), "arc": (255, 255, 255),
            },
        },
        "dark": {
            "bg": "#0b2234", "fg": "#9ee8ff",
            "list_bg": "#061522", "list_fg": "#b8f0ff",
            "select_bg": "#007bc2", "select_fg": "#ffffff",
            "button_bg": "#143b57", "button_active": "#1e5278",
            "trough": "#1b4d3e",
            "lcd_bg": "#041824", "lcd_fg": "#5ef2ff",
            "deck": {
                "body_top": (32, 92, 134), "body_bottom": (10, 38, 62), "texture": 6,
                "edge": (92, 198, 240), "groove": (6, 22, 36), "groove_hi": (66, 168, 214),
                "screw": (58, 152, 92), "screw_edge": (14, 48, 30), "screw_slot": (168, 245, 192),
                "hinge": (44, 132, 76), "hinge_edge": (12, 42, 26), "hinge_line": (150, 236, 178),
                "lcd_recess": (4, 16, 26), "lcd_edge": (74, 182, 224),
                "shadow_alpha": 165,
                "frame": (12, 56, 92), "rim": (118, 214, 248), "wall": (8, 36, 62),
                "gap": (4, 18, 34), "floor": (24, 96, 86), "arc": (190, 248, 255),
            },
        },
    },
    "winamp": {
        "label": "WINAMP",
        "light": {
            "bg": "#c4cbd9", "fg": "#182418",
            "list_bg": "#eef2f7", "list_fg": "#104a1c",
            "select_bg": "#2b528c", "select_fg": "#ffffff",
            "button_bg": "#aeb7c9", "button_active": "#98a3b8",
            "trough": "#8d97ab",
            "lcd_bg": "#182218", "lcd_fg": "#39ff5a",
            "deck": {
                "body_top": (196, 204, 220), "body_bottom": (136, 146, 168), "texture": 16,
                "edge": (88, 98, 122), "groove": (92, 102, 124), "groove_hi": (224, 230, 242),
                "screw": (176, 184, 202), "screw_edge": (78, 86, 106), "screw_slot": (72, 80, 98),
                "hinge": (86, 102, 138), "hinge_edge": (46, 56, 80), "hinge_line": (222, 186, 74),
                "lcd_recess": (14, 20, 16), "lcd_edge": (88, 98, 122),
                "shadow_alpha": 125,
                "frame": (52, 62, 86), "rim": (208, 216, 232), "wall": (38, 46, 66),
                "gap": (20, 24, 36), "floor": (64, 74, 98), "arc": (236, 198, 84),
            },
        },
        "dark": {
            "bg": "#1e222d", "fg": "#00e640",
            "list_bg": "#0a0c10", "list_fg": "#00e640",
            "select_bg": "#1c3f73", "select_fg": "#ffffff",
            "button_bg": "#363c4f", "button_active": "#4c546e",
            "trough": "#10131a",
            "lcd_bg": "#06080b", "lcd_fg": "#00ff44",
            "deck": {
                "body_top": (64, 72, 94), "body_bottom": (30, 34, 46), "texture": 18,
                "edge": (110, 122, 152), "groove": (14, 16, 22), "groove_hi": (88, 98, 124),
                "screw": (132, 142, 168), "screw_edge": (20, 24, 32), "screw_slot": (24, 28, 38),
                "hinge": (46, 56, 84), "hinge_edge": (16, 20, 30), "hinge_line": (212, 178, 72),
                "lcd_recess": (4, 6, 8), "lcd_edge": (88, 98, 122),
                "shadow_alpha": 185,
                "frame": (26, 32, 48), "rim": (154, 166, 194), "wall": (18, 22, 32),
                "gap": (6, 8, 12), "floor": (34, 40, 56), "arc": (232, 198, 88),
            },
        },
    },
    "wmp": {
        "label": "WMP",
        "light": {
            "bg": "#dce8f8", "fg": "#102d5c",
            "list_bg": "#f7faff", "list_fg": "#102d5c",
            "select_bg": "#2b6ed6", "select_fg": "#ffffff",
            "button_bg": "#bdd4f2", "button_active": "#9ec0eb",
            "trough": "#9ab8e2",
            "lcd_bg": "#0b2244", "lcd_fg": "#5ce1ff",
            "deck": {
                "body_top": (214, 230, 250), "body_bottom": (134, 170, 222), "texture": 12,
                "edge": (96, 134, 192), "groove": (102, 138, 194), "groove_hi": (236, 246, 255),
                "screw": (192, 212, 240), "screw_edge": (84, 118, 172), "screw_slot": (78, 110, 162),
                "hinge": (88, 132, 202), "hinge_edge": (46, 78, 132), "hinge_line": (196, 228, 255),
                "lcd_recess": (10, 26, 52), "lcd_edge": (110, 152, 212),
                "shadow_alpha": 115,
                "frame": (52, 88, 148), "rim": (224, 238, 255), "wall": (36, 66, 118),
                "gap": (18, 36, 72), "floor": (68, 112, 178), "arc": (160, 238, 255),
            },
        },
        "dark": {
            "bg": "#1c3664", "fg": "#e2f0ff",
            "list_bg": "#0f1e3a", "list_fg": "#cfe6ff",
            "select_bg": "#2b6ed6", "select_fg": "#ffffff",
            "button_bg": "#2a4e8c", "button_active": "#3c6ab8",
            "trough": "#122444",
            "lcd_bg": "#07152b", "lcd_fg": "#47d7ff",
            "deck": {
                "body_top": (124, 164, 224), "body_bottom": (34, 68, 132), "texture": 12,
                "edge": (196, 220, 252), "groove": (22, 46, 92), "groove_hi": (164, 198, 244),
                "screw": (182, 204, 236), "screw_edge": (30, 54, 102), "screw_slot": (42, 72, 128),
                "hinge": (48, 88, 158), "hinge_edge": (20, 42, 84), "hinge_line": (156, 212, 255),
                "lcd_recess": (6, 16, 34), "lcd_edge": (132, 178, 238),
                "shadow_alpha": 150,
                "frame": (28, 56, 110), "rim": (210, 228, 252), "wall": (20, 42, 86),
                "gap": (10, 22, 46), "floor": (44, 82, 148), "arc": (130, 232, 255),
            },
        },
    },
}

SKIN_ORDER = ["default", "aero", "winamp", "wmp"]
BASE_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)) #Points to temporary folder that saves the skin settings after program is closed
SETTINGS_FILE = os.path.join(BASE_DIR, "player_settings.json")


def load_settings():
    """Load persisted UI settings (skin, light/dark mode, view) from disk."""
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(settings):
    """Persist UI settings next to the script; silently ignore read-only locations."""
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except OSError:
        pass


def system_theme():
    """Detect Windows app light/dark preference via registry, defaulting to 'light'."""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if value else "dark"
    except Exception:
        return "light"


def hex_to_rgb(color):
    """Convert '#rrggbb' hex string to an (r, g, b) integer tuple."""
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


# --- Track Models -----------------------------------------------------------
class Track:
    """Base audio item for formats without specialized metadata readers (.wav, .ogg)."""
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)

    def info(self):
        return self.name

    def get_cover(self):
        return None

    def get_length(self):
        return None


class FlacTrack(Track):
    """FLAC track handler: extracts Vorbis picture blocks and stream duration."""
    def info(self):
        return f"{self.name} [lossless]"

    def get_cover(self):
        if FLAC is None:
            return None
        try:
            pictures = FLAC(self.path).pictures
        except Exception:
            return None
        if not pictures:
            return None
        # Prefer picture type 3 (Front Cover), otherwise fall back to first embedded image
        front = [p for p in pictures if p.type == 3]
        return (front or pictures)[0].data

    def get_length(self):
        if FLAC is None:
            return None
        try:
            return FLAC(self.path).info.length
        except Exception:
            return None


class Mp3Track(Track):
    """MP3 track handler: extracts ID3 APIC cover frames and MPEG duration."""
    def info(self):
        return f"{self.name} [compressed]"

    def get_cover(self):
        if ID3 is None:
            return None
        try:
            frames = ID3(self.path).getall("APIC")
        except Exception:
            return None
        return frames[0].data if frames else None

    def get_length(self):
        if MP3 is None:
            return None
        try:
            return MP3(self.path).info.length
        except Exception:
            return None


def make_track(path):
    """Instantiate the appropriate Track subclass based on file extension."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".flac":
        return FlacTrack(path)
    if ext == ".mp3":
        return Mp3Track(path)
    return Track(path)


def list_audio_files(folder, recursive=False):
    """Collect sorted audio file paths from `folder` (optionally walking subdirectories)."""
    found = []
    if recursive:
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                if name.lower().endswith(AUDIO_EXTS):
                    found.append(os.path.join(root, name))
    else:
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if os.path.isfile(path) and name.lower().endswith(AUDIO_EXTS):
                found.append(path)
    return found


def format_time(seconds):
    """Format non-negative seconds as MM:SS."""
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


# --- Pixel-Art Icon Generator -----------------------------------------------
def make_pixel_icons(fg_hex):
    """Render 16x16 bitmap transport/queue icons and nearest-neighbor upscale to 24x24."""
    fg = hex_to_rgb(fg_hex)
    icons = {}

    def build(name, draw_fn):
        img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        draw_fn(ImageDraw.Draw(img))
        icons[name] = ImageTk.PhotoImage(img.resize((24, 24), Image.NEAREST))

    def draw_prev(d):
        d.rectangle((2, 3, 4, 12), fill=fg)
        d.polygon([(13, 3), (13, 12), (6, 7), (6, 8)], fill=fg)

    def draw_play_pause(d):
        d.polygon([(1, 3), (1, 12), (7, 7), (7, 8)], fill=fg)
        d.rectangle((9, 3, 11, 12), fill=fg)
        d.rectangle((13, 3, 15, 12), fill=fg)

    def draw_next(d):
        d.polygon([(2, 3), (2, 12), (9, 7), (9, 8)], fill=fg)
        d.rectangle((11, 3, 13, 12), fill=fg)

    def draw_stop(d):
        d.rectangle((3, 3, 12, 12), fill=fg)

    def draw_folder(d):
        d.rectangle((2, 3, 7, 5), fill=fg)
        d.rectangle((2, 5, 13, 12), outline=fg, width=1)
        d.line((8, 7, 8, 10), fill=fg)
        d.line((6, 9, 10, 9), fill=fg)

    def draw_files(d):
        d.rectangle((6, 2, 12, 4), fill=fg)
        d.line((6, 4, 6, 11), fill=fg)
        d.line((12, 4, 12, 10), fill=fg)
        d.rectangle((4, 10, 6, 12), fill=fg)
        d.rectangle((10, 9, 12, 11), fill=fg)
        d.line((2, 4, 2, 8), fill=fg)
        d.line((0, 6, 4, 6), fill=fg)

    def draw_remove(d):
        d.rectangle((3, 7, 12, 9), fill=fg)

    def draw_clear(d):
        d.line((3, 3, 12, 12), fill=fg, width=2)
        d.line((12, 3, 3, 12), fill=fg, width=2)

    build("prev", draw_prev)
    build("play_pause", draw_play_pause)
    build("next", draw_next)
    build("stop", draw_stop)
    build("folder", draw_folder)
    build("files", draw_files)
    build("remove", draw_remove)
    build("clear", draw_clear)
    return icons


# --- CD Disc & Deck Layer Rendering (Pillow) --------------------------------
def make_default_cover(size):
    """Generate a procedural silver CD surface with radial iridescent diffraction bands."""
    img = Image.new("RGB", (size, size), (200, 203, 210))
    draw = ImageDraw.Draw(img)
    for angle in range(0, 360, 4):
        hue = (angle * 2 / 360) % 1.0
        r, g, b = colorsys.hsv_to_rgb(hue, 0.22, 0.93)
        draw.pieslice((-size, -size, 2 * size, 2 * size), angle, angle + 4,
                      fill=(int(r * 255), int(g * 255), int(b * 255)))
    return img


def make_disc_image(cover_bytes, size):
    """Composite cover art into an anti-aliased RGBA CD with mirror ring, translucent hub, and spindle hole."""
    cover = None
    if cover_bytes:
        try:
            cover = Image.open(io.BytesIO(cover_bytes)).convert("RGB")
        except Exception:
            cover = None
    if cover is None:
        cover = make_default_cover(size)

    cover = ImageOps.fit(cover, (size, size), Image.LANCZOS).convert("RGBA")

    # Draw hub rings and alpha mask at 4x supersampling so circular edges downsample cleanly
    big = size * 4
    c = big / 2

    hub = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hub)

    def ring(fraction, fill):
        r = big * fraction
        hd.ellipse((c - r, c - r, c + r, c + r), fill=fill)

    ring(0.171, (206, 209, 216, 255))     # outer reflective mirror ring
    ring(0.163, (166, 170, 178, 255))     # stacking ring groove
    ring(0.157, (216, 219, 226, 255))     # inner mirror ring
    ring(0.1417, (232, 235, 240, 255))    # clear polycarbonate clamping area
    cover.alpha_composite(hub.resize((size, size), Image.LANCZOS))

    # Alpha mask: 255 = printed label, 70 = semi-transparent polycarbonate hub, 0 = center spindle hole
    mask = Image.new("L", (big, big), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse((0, 0, big - 1, big - 1), fill=255)
    r = big * 0.1417
    md.ellipse((c - r, c - r, c + r, c + r), fill=70)
    r = big * 0.0625
    md.ellipse((c - r, c - r, c + r, c + r), fill=0)
    cover.putalpha(mask.resize((size, size), Image.LANCZOS))
    return cover


def make_deck_layers(page_bg=(240, 240, 240), pal=None, bay=True):
    """Pre-render static chassis background and foreground glass/clamp overlay at 3x supersampling.

    bay=True  builds the circular CD well + center spindle clamp (disc mode).
    bay=False builds a recessed rectangular display bezel without the clamp (spectrum mode).
    """
    pal = pal or SKINS["default"]["light"]["deck"]
    ss = 3
    W, H = DECK_W * ss, DECK_H * ss
    cx, cy = DISC_CX * ss, DISC_CY * ss
    half = DISC_SIZE / 2

    # Brushed metal chassis: vertical linear gradient blended with stretched horizontal noise
    grad = Image.linear_gradient("L").resize((W, H))
    body = Image.composite(Image.new("RGB", (W, H), pal["body_bottom"]),
                           Image.new("RGB", (W, H), pal["body_top"]), grad)
    streaks = Image.effect_noise((24, H), pal["texture"]).resize((W, H), Image.BILINEAR).convert("RGB")
    body = ImageChops.overlay(body, streaks)
    corner_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(corner_mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=22 * ss, fill=255)
    img = Image.new("RGB", (W, H), tuple(page_bg))
    img.paste(body, (0, 0), corner_mask)

    d = ImageDraw.Draw(img)
    d.rounded_rectangle((ss, ss, W - 1 - ss, H - 1 - ss), radius=21 * ss,
                        outline=pal["edge"], width=2 * ss)
    d.line((22 * ss, 298 * ss, (DECK_W - 22) * ss, 298 * ss), fill=pal["groove"], width=ss)
    d.line((22 * ss, 299 * ss + 1, (DECK_W - 22) * ss, 299 * ss + 1), fill=pal["groove_hi"], width=ss)

    # Corner slotted screws
    for sx, sy in ((14, 14), (DECK_W - 14, 14), (14, DECK_H - 14), (DECK_W - 14, DECK_H - 14)):
        r = 5 * ss
        d.ellipse((sx * ss - r, sy * ss - r, sx * ss + r, sy * ss + r),
                  fill=pal["screw"], outline=pal["screw_edge"], width=ss)
        d.line((sx * ss - r * 0.6, sy * ss, sx * ss + r * 0.6, sy * ss), fill=pal["screw_slot"], width=ss)

    # Top lid hinge & bottom LCD bezel recess
    d.rounded_rectangle((cx - 48 * ss, 5 * ss, cx + 48 * ss, 16 * ss), radius=4 * ss,
                        fill=pal["hinge"], outline=pal["hinge_edge"], width=ss)
    d.line((cx - 40 * ss, 10 * ss, cx + 40 * ss, 10 * ss), fill=pal["hinge_line"], width=ss)

    d.rounded_rectangle((60 * ss, 304 * ss, 320 * ss, 334 * ss), radius=6 * ss,
                        fill=pal["lcd_recess"], outline=pal["lcd_edge"], width=ss)

    # Drop shadow cast by the lid bezel onto the brushed chassis
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if bay:
        sr = (half + 16) * ss
        ImageDraw.Draw(shadow).ellipse((cx - sr + 2 * ss, cy - sr + 5 * ss, cx + sr + 2 * ss, cy + sr + 5 * ss),
                                       fill=(0, 0, 0, pal["shadow_alpha"]))
    else:
        sx0, sy0, sx1, sy1 = SPEC_RECT
        ImageDraw.Draw(shadow).rounded_rectangle(((sx0 - 8 + 2) * ss, (sy0 - 8 + 5) * ss,
                                                  (sx1 + 8 + 2) * ss, (sy1 + 8 + 5) * ss),
                                                 radius=16 * ss, fill=(0, 0, 0, pal["shadow_alpha"]))
    shadow = shadow.filter(ImageFilter.GaussianBlur(6 * ss))
    img = Image.alpha_composite(img.convert("RGBA"), shadow).convert("RGB")
    d = ImageDraw.Draw(img)

    if bay:
        # Concentric rings forming the recessed CD tray (outer frame -> inner floor visible through hub)
        def circle(radius, fill):
            d.ellipse((cx - radius * ss, cy - radius * ss, cx + radius * ss, cy + radius * ss), fill=fill)

        circle(half + 16, pal["frame"])
        circle(half + 13, pal["rim"])
        circle(half + 10, pal["wall"])
        circle(half + 1.5, pal["gap"])
        circle(half - 4, pal["floor"])
        d.arc((cx - (half + 14.5) * ss, cy - (half + 14.5) * ss, cx + (half + 14.5) * ss, cy + (half + 14.5) * ss),
              start=190, end=268, fill=pal["arc"], width=2 * ss)
    else:
        sx0, sy0, sx1, sy1 = SPEC_RECT

        def frame(grow, fill):
            d.rounded_rectangle(((sx0 - grow) * ss, (sy0 - grow) * ss, (sx1 + grow) * ss, (sy1 + grow) * ss),
                                radius=(6 + grow) * ss, fill=fill)

        frame(8, pal["frame"])
        frame(6, pal["rim"])
        frame(3.5, pal["wall"])
        frame(1.5, pal["gap"])
        frame(0, pal["floor"])
    deck_bg = img.resize((DECK_W, DECK_H), Image.LANCZOS).convert("RGBA")

    # Foreground layer 1: center spindle hub clamp (only shown in CD disc mode)
    hub = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hub)

    def hub_circle(radius, fill, outline=None, dx=0.0, dy=0.0):
        hd.ellipse(((cx + dx * ss) - radius * ss, (cy + dy * ss) - radius * ss,
                    (cx + dx * ss) + radius * ss, (cy + dy * ss) + radius * ss),
                   fill=fill, outline=outline, width=ss)

    hub_circle(13.5, (150, 154, 162, 255), (70, 73, 81, 255))
    hub_circle(10.5, (206, 209, 216, 255))
    hub_circle(7, (236, 238, 242, 255), (150, 154, 162, 255))
    hub_circle(2.6, (96, 100, 108, 255))
    hub_circle(1.6, (255, 255, 255, 255), dx=-5, dy=-5)
    hub = hub.resize((DECK_W, DECK_H), Image.LANCZOS)
    if not bay:
        hub = Image.new("RGBA", (DECK_W, DECK_H), (0, 0, 0, 0))

    # Foreground layer 2: angled glass glare clipped to the lid window
    lid_r = half + 13

    def lid_shape(draw, fill):
        if bay:
            draw.ellipse((DISC_CX - lid_r, DISC_CY - lid_r, DISC_CX + lid_r, DISC_CY + lid_r), fill=fill)
        else:
            draw.rounded_rectangle(SPEC_RECT, radius=6, fill=fill)

    lid_area = Image.new("L", (DECK_W, DECK_H), 0)
    lid_shape(ImageDraw.Draw(lid_area), 255)

    stripes = Image.new("RGBA", (460, 460), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stripes)
    sd.rectangle((150, 0, 205, 460), fill=(255, 255, 255, 48))
    sd.rectangle((222, 0, 236, 460), fill=(255, 255, 255, 30))
    stripes = stripes.rotate(32, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(2))
    glass = Image.new("RGBA", (DECK_W, DECK_H), (255, 255, 255, 0))
    glass.paste(stripes, (DISC_CX - 230, DISC_CY - 230))
    tint = Image.new("RGBA", (DECK_W, DECK_H), (0, 0, 0, 0))
    lid_shape(ImageDraw.Draw(tint), (255, 255, 255, 12))
    glass = Image.alpha_composite(tint, glass)
    glass.putalpha(ImageChops.multiply(glass.getchannel("A"), lid_area))

    top_layer = Image.alpha_composite(glass, hub)
    return deck_bg, top_layer


def render_scene(deck_bg, disc, angle, top_layer):
    """Composite one frame of the CD view: chassis -> rotated disc -> glass & spindle clamp."""
    scene = deck_bg.copy()
    turned = disc.rotate(-angle, resample=Image.BICUBIC)         # negative angle = clockwise spin
    scene.alpha_composite(turned, (DISC_CX - DISC_SIZE // 2, DISC_CY - DISC_SIZE // 2))
    scene.alpha_composite(top_layer)
    return scene.convert("RGB")


# --- Real-Time FFT Spectrum Analyzer ----------------------------------------
def format_hz(freq):
    """Compact axis tick label: 31.5 -> '31.5', 1000 -> '1k'."""
    return f"{freq:g}" if freq < 1000 else f"{freq / 1000:g}k"


def format_freq(freq):
    """Detailed status readout: 250 -> '250 Hz', 4000 -> '4 kHz'."""
    return f"{freq:g} Hz" if freq < 1000 else f"{freq / 1000:g} kHz"


def mix(c1, c2, t):
    """Linearly interpolate between two RGB tuples by factor t in [0, 1]."""
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


def db_fraction(db):
    """Normalize a dBFS level into [0.0, 1.0] across [SPECTRUM_DB_MIN, SPECTRUM_DB_MAX]."""
    return max(0.0, min(1.0, (db - SPECTRUM_DB_MIN) / (SPECTRUM_DB_MAX - SPECTRUM_DB_MIN)))


def db_to_y(db):
    """Map a dBFS value to its vertical pixel coordinate on the spectrum plot."""
    top, bottom = SPEC_PLOT_Y
    return round(bottom - db_fraction(db) * (bottom - top))


def bar_x_range(i, count):
    """Compute (left_x, right_x) pixel bounds for frequency band column i."""
    x0, x1 = SPEC_PLOT_X
    slot = (x1 - x0) / count
    return int(x0 + i * slot + 3), int(x0 + (i + 1) * slot - 4)


SPEC_BAR_X = [bar_x_range(i, len(SPECTRUM_BANDS)) for i in range(len(SPECTRUM_BANDS))]


def segment_box(i, s):
    """Return (x0, y0, x1, y1) rectangle for LED block `s` (0 = bottom) in column `i`."""
    left, right = SPEC_BAR_X[i]
    y2 = SPEC_PLOT_Y[1] - s * SPEC_PITCH - 1
    return left, y2 - (SPEC_PITCH - 2), right, y2


def decode_mono(path):
    """Decode an audio file into a mono float32 numpy array normalized to [-1.0, 1.0].

    Executed in a background thread because decoding full lossless tracks takes ~0.5–2 s.
    """
    if np is None:
        return None
    if sf is not None:                         # primary decoder: libsndfile (handles FLAC/WAV/OGG/MP3)
        try:
            data, rate = sf.read(path, dtype="float32", always_2d=True)
            return data.mean(axis=1), rate
        except Exception:
            pass
    try:                                       # fallback: decode uncompressed PCM via pygame.mixer.Sound
        init = pygame.mixer.get_init()
        if init is None or init[1] != -16:     # only signed 16-bit mixer buffers are supported here
            return None
        rate, _, channels = init
        raw = pygame.mixer.Sound(path).get_raw()
        data = np.frombuffer(raw, dtype=np.int16).reshape(-1, channels)
        return data.mean(axis=1, dtype=np.float32) / 32768.0, rate
    except Exception:
        return None


class SpectrumAnalyzer:
    """Computes 10 octave-band dBFS levels around a given playback timestamp."""

    def __init__(self, rate):
        self.rate = rate
        self.window = np.hanning(SPECTRUM_FFT).astype(np.float32)   # Hann taper reduces spectral leakage
        self.scale = 2.0 / float(self.window.sum())                 # coherent gain normalization (0 dBFS sine -> 0 dB)
        freqs = np.fft.rfftfreq(SPECTRUM_FFT, 1.0 / rate)
        self.slices = []
        for centre in SPECTRUM_BANDS:
            # Standard 1-octave bandwidth: [fc / sqrt(2), fc * sqrt(2)]
            low, high = centre / math.sqrt(2), centre * math.sqrt(2)
            first = int(np.searchsorted(freqs, low))
            last = int(np.searchsorted(freqs, high))
            self.slices.append((first, last))

    def analyze(self, samples, position):
        """Return a list of 10 dBFS values centered at `position` seconds."""
        n = SPECTRUM_FFT
        start = int(position * self.rate) - n // 2
        lo, hi = max(start, 0), min(start + n, len(samples))
        chunk = np.zeros(n, dtype=np.float32)                       # zero-pad out-of-bounds edges
        if hi > lo:
            chunk[lo - start:hi - start] = samples[lo:hi]
        strength = np.abs(np.fft.rfft(chunk * self.window)) * self.scale
        power = strength * strength
        result = []
        for first, last in self.slices:
            if last <= first:                                       # band exceeds Nyquist frequency
                result.append(SPECTRUM_DB_MIN)
                continue
            # Divide summed bin power by 1.5 to compensate for Hann window noise-power bandwidth
            level = math.sqrt(float(power[first:last].sum()) / 1.5)
            db = 20 * math.log10(level + 1e-9)
            result.append(max(SPECTRUM_DB_MIN, min(SPECTRUM_DB_MAX, db)))
        return result


def make_spectrum_background(deck_bg, theme, font):
    """Pre-render static spectrum backdrop: dB grid lines, unlit LED slots, and axis labels."""
    fg, bg = hex_to_rgb(theme["lcd_fg"]), hex_to_rgb(theme["lcd_bg"])
    dim, grid, label = mix(bg, fg, 0.10), mix(bg, fg, 0.25), mix(bg, fg, 0.80)
    img = deck_bg.copy()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(SPEC_RECT, radius=6, fill=bg)
    x0, x1 = SPEC_PLOT_X
    count = len(SPECTRUM_BANDS)

    # Horizontal dBFS scale markers every 20 dB
    db = SPECTRUM_DB_MAX
    while db >= SPECTRUM_DB_MIN:
        y = db_to_y(db)
        d.line((x0 - 4, y, x1, y), fill=grid)
        d.text((x0 - 8, y), f"{db:.0f} dB", fill=label, font=font, anchor="rm")
        db -= 20

    # Unlit LED matrix background
    for i in range(count):
        for s in range(SPEC_SEGMENTS):
            d.rectangle(segment_box(i, s), fill=dim)

    # Frequency tick labels and header captions
    for i, centre in enumerate(SPECTRUM_BANDS):
        left, right = SPEC_BAR_X[i]
        d.text(((left + right) / 2, SPEC_XLABEL_Y), format_hz(centre), fill=label, font=font, anchor="mm")
    d.text((x0 - 8, SPEC_XLABEL_Y), "Hz", fill=label, font=font, anchor="rm")
    d.text((x0 - 8, SPEC_VALUES_Y), "dB", fill=label, font=font, anchor="rm")
    d.text((SPEC_RECT[0] + 10, SPEC_TITLE_Y), "SPECTRUM", fill=fg, font=font, anchor="lm")
    d.text((SPEC_RECT[2] - 10, SPEC_TITLE_Y), "LEVEL IN dBFS", fill=label, font=font, anchor="rm")
    return img


def make_spectrum_overlay(values, status, font, fg):
    """Render dynamic text layer (per-band dB numbers + bottom peak status) updated at 10 Hz."""
    img = Image.new("RGBA", (DECK_W, DECK_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = tuple(fg) + (255,)
    for i, value in enumerate(values):
        left, right = SPEC_BAR_X[i]
        text = "--" if value is None else f"{value:.0f}"
        d.text(((left + right) / 2, SPEC_VALUES_Y), text, fill=color, font=font, anchor="mm")
    d.text((DECK_W // 2, SPEC_STATUS_Y), status, fill=color, font=font, anchor="mm")
    return img


def render_spectrum(spec_bg, top_layer, levels, peaks, overlay, fg):
    """Composite one frame of the spectrum view: grid -> lit LEDs -> peak hold -> text -> glass."""
    scene = spec_bg.copy()
    d = ImageDraw.Draw(scene)
    color = tuple(fg) + (255,)
    for i, (level, peak) in enumerate(zip(levels, peaks)):
        lit = int(db_fraction(level) * SPEC_SEGMENTS)
        for s in range(lit):
            d.rectangle(segment_box(i, s), fill=color)
        if peak > SPECTRUM_DB_MIN + 1:
            s = min(SPEC_SEGMENTS - 1, int(db_fraction(peak) * SPEC_SEGMENTS))
            if s >= lit:
                d.rectangle(segment_box(i, s), fill=color)
    scene.alpha_composite(overlay)
    scene.alpha_composite(top_layer)
    return scene.convert("RGB")


# --- Main Application Window ------------------------------------------------
class Player(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Local Audio Player")
        self.geometry("600x820")
        self.resizable(False, False)
        pygame.mixer.init()

        self.tracks = []            # active playback queue (list of Track instances)
        self.index = 0              # current queue cursor
        self.current_track = None   # currently loaded Track (None when stopped)
        self.track_length = None    # duration in seconds (None if unknown)
        self.paused = False
        self.seek_offset = 0.0      # manual seek baseline because pygame.mixer.music.get_pos() resets on play(start=...)
        self.seeking = False        # True while dragging the seek slider

        # Disc rotation & LCD marquee state
        self.angle = 0.0
        self.speed = 0.0
        self.last_tick = time.perf_counter()
        self.ui_accum = 0.0
        self.dirty = False          # forces immediate canvas redraw on cover/theme/view change
        self.lcd_text = ""
        self.lcd_scroll_x = 0
        self.lcd_key = None         # cache key to reset marquee scroll only when track or theme changes

        # Restore persisted skin, light/dark mode, and disc/spectrum view
        saved = load_settings()
        self.skin_name = saved.get("skin") if saved.get("skin") in SKINS else "default"
        self.mode_name = saved.get("mode") if saved.get("mode") in ("light", "dark") else system_theme()
        self.view_mode = saved.get("view") if saved.get("view") in ("disc", "spectrum") else "disc"
        theme = self.current_palette()
        self.icons = make_pixel_icons(theme["fg"])

        # Spectrum visualizer state & async decoder queue
        bands = len(SPECTRUM_BANDS)
        self.spec_levels = [SPECTRUM_DB_MIN] * bands
        self.spec_peaks = [SPECTRUM_DB_MIN] * bands
        self.spec_peak_age = [0.0] * bands
        self.spec_overlay = None
        self.spec_overlay_age = 0.0
        self.audio_samples = None
        self.analyzer = None
        self.audio_state = "none"                        # none | loading | ready | failed | toolong | nonumpy
        self.audio_token = 0                             # incremented on track change to discard stale worker results
        self.analysis_queue = queue.SimpleQueue()
        try:
            self.spec_font = ImageFont.truetype("lucon.ttf", 10)
        except OSError:
            self.spec_font = ImageFont.load_default(size=10)

        # Pre-render static chassis layers (cached per view mode until skin/theme changes)
        self.layer_cache = {}
        self.use_layers()
        self.refresh_spec_overlay()
        self.disc = make_disc_image(None, DISC_SIZE)

        # Top row: deck canvas on the left, vertical volume fader on the right
        top_row = tk.Frame(self)
        top_row.pack(pady=(10, 0))

        self.scene_photo = ImageTk.PhotoImage(self.make_scene())
        self.canvas = tk.Canvas(top_row, width=DECK_W, height=DECK_H, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", padx=(28, 6))
        self.canvas.create_image(0, 0, image=self.scene_photo, anchor="nw")

        # Anti-aliased bitmap image item embedded inside the deck's LCD recess
        try:
            self.lcd_font = ImageFont.truetype("lucon.ttf", 16)
        except OSError:
            self.lcd_font = ImageFont.load_default(size=18)
        self.lcd_photo = None
        self.lcd_item = self.canvas.create_image(DECK_W // 2, LCD_Y, anchor="center")

        vol_box = tk.Frame(top_row)
        vol_box.pack(side="left", fill="y", padx=(4, 0))
        tk.Label(vol_box, text="VOL").pack(pady=(4, 2))
        self.volume = tk.Scale(vol_box, from_=100, to=0, orient="vertical",
                               length=DECK_H - 36, command=self.set_volume)
        self.volume.set(50)
        self.volume.pack(fill="y", expand=True)

        # Timeline scrubber
        seek_bar = tk.Frame(self)
        seek_bar.pack(fill="x", padx=8, pady=(6, 0))
        self.seek_elapsed_lbl = tk.Label(seek_bar, text="00:00", width=6, anchor="w")
        self.seek_elapsed_lbl.pack(side="left")
        self.seek_scale = tk.Scale(seek_bar, from_=0, to=100, orient="horizontal",
                                   showvalue=False, sliderlength=16, command=self.on_seek_drag)
        self.seek_scale.pack(side="left", fill="x", expand=True, padx=4)
        self.seek_scale.bind("<ButtonPress-1>", self.on_seek_press)
        self.seek_scale.bind("<ButtonRelease-1>", self.on_seek_release)
        self.seek_total_lbl = tk.Label(seek_bar, text="--:--", width=6, anchor="e")
        self.seek_total_lbl.pack(side="right")

        # Play queue listbox + scrollbar
        queue_frame = tk.Frame(self)
        queue_frame.pack(fill="both", expand=True, padx=8, pady=6)

        self.scrollbar = tk.Scrollbar(queue_frame, orient="vertical")
        self.listbox = tk.Listbox(queue_frame, activestyle="none", selectmode="extended",
                                  height=6, yscrollcommand=self.scrollbar.set)
        self.scrollbar.config(command=self.listbox.yview)

        self.listbox.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.listbox.bind("<Double-Button-1>", lambda e: self.play_selected())

        self.now_playing = tk.Label(self, text="Nothing playing", anchor="w")
        self.now_playing.pack(fill="x", padx=8)

        info_bar = tk.Frame(self)
        info_bar.pack(fill="x", padx=8, pady=(4, 0))
        self.recursive = tk.BooleanVar(value=False)
        tk.Checkbutton(info_bar, text="Include subfolders", variable=self.recursive).pack(side="left")
        self.queue_label = tk.Label(info_bar, text="Queue is empty")
        self.queue_label.pack(side="right")

        # Bottom control bar: queue management, transport buttons, skin/theme/view toggles
        action_bar = tk.Frame(self)
        action_bar.pack(pady=(6, 10))

        self.btn_folder = tk.Button(action_bar, image=self.icons["folder"], width=30, height=28,
                                    command=self.add_folder)
        self.btn_folder.grid(row=0, column=0, padx=2)

        self.btn_files = tk.Button(action_bar, image=self.icons["files"], width=30, height=28,
                                   command=self.add_files)
        self.btn_files.grid(row=0, column=1, padx=2)

        self.btn_remove = tk.Button(action_bar, image=self.icons["remove"], width=30, height=28,
                                    command=self.remove_selected)
        self.btn_remove.grid(row=0, column=2, padx=2)

        self.btn_clear = tk.Button(action_bar, image=self.icons["clear"], width=30, height=28,
                                   command=self.clear_queue)
        self.btn_clear.grid(row=0, column=3, padx=(2, 8))

        self.btn_prev = tk.Button(action_bar, image=self.icons["prev"], width=30, height=28,
                                  command=self.prev_track)
        self.btn_prev.grid(row=0, column=4, padx=2)

        self.btn_play = tk.Button(action_bar, image=self.icons["play_pause"], width=38, height=28,
                                  command=self.toggle_pause)
        self.btn_play.grid(row=0, column=5, padx=2)

        self.btn_next = tk.Button(action_bar, image=self.icons["next"], width=30, height=28,
                                  command=self.next_track)
        self.btn_next.grid(row=0, column=6, padx=2)

        self.btn_stop = tk.Button(action_bar, image=self.icons["stop"], width=30, height=28,
                                  command=self.stop)
        self.btn_stop.grid(row=0, column=7, padx=(2, 8))

        self.skin_button = tk.Button(action_bar, text="", width=8, command=self.cycle_skin)
        self.skin_button.grid(row=0, column=8, padx=2, ipady=3)

        self.mode_button = tk.Button(action_bar, text="", width=6, command=self.toggle_mode)
        self.mode_button.grid(row=0, column=9, padx=2, ipady=3)

        self.view_button = tk.Button(action_bar, text="", width=5, command=self.toggle_view)
        self.view_button.grid(row=0, column=10, padx=2, ipady=3)

        self.apply_widget_theme()
        self.set_view(self.view_mode)
        self.after(100, self.update_title_bar)
        self.update_lcd()
        self.check_track_end()
        self.spin()

    # --- Skins, Mode & View Switching ---------------------------------------
    def current_palette(self):
        return SKINS[self.skin_name][self.mode_name]

    def save_appearance(self):
        settings = load_settings()
        settings["skin"] = self.skin_name
        settings["mode"] = self.mode_name
        settings["view"] = self.view_mode
        save_settings(settings)

    def use_layers(self):
        """Fetch or build cached (deck_bg, top_layer) images for the active view."""
        if self.view_mode not in self.layer_cache:
            theme = self.current_palette()
            bay = self.view_mode == "disc"
            deck_bg, top_layer = make_deck_layers(hex_to_rgb(theme["bg"]), theme["deck"], bay=bay)
            if not bay:
                deck_bg = make_spectrum_background(deck_bg, theme, self.spec_font)
            self.layer_cache[self.view_mode] = (deck_bg, top_layer)
        self.deck_bg, self.top_layer = self.layer_cache[self.view_mode]

    def refresh_appearance(self):
        """Invalidate cached deck renders and re-theme all widgets."""
        self.layer_cache = {}
        self.use_layers()
        self.refresh_spec_overlay()
        self.dirty = True
        self.apply_widget_theme()
        self.save_appearance()

    def toggle_view(self):
        self.set_view("spectrum" if self.view_mode == "disc" else "disc")

    def set_view(self, mode):
        self.view_mode = mode
        self.use_layers()
        if mode == "spectrum":
            self.start_analysis()
            self.refresh_spec_overlay()
        self.dirty = True
        self.view_button.config(text="SPEC" if mode == "disc" else "DISC")
        self.save_appearance()

    # --- Spectrum Analyzer Lifecycle ----------------------------------------
    def reset_analysis(self):
        """Invalidate any in-flight decode job and release decoded PCM samples."""
        self.audio_token += 1
        self.audio_samples = None
        self.analyzer = None
        self.audio_state = "none"

    def begin_analysis(self):
        """Reset bars on track change and kick off background decoding if spectrum view is active."""
        self.reset_analysis()
        for i in range(len(SPECTRUM_BANDS)):
            self.spec_levels[i] = self.spec_peaks[i] = SPECTRUM_DB_MIN
        if self.view_mode == "spectrum":
            self.start_analysis()

    def start_analysis(self):
        """Spawn a daemon thread to decode the current track without blocking the Tk event loop."""
        track = self.current_track
        if track is None or self.audio_state in ("loading", "ready"):
            return
        if np is None:
            self.audio_state = "nonumpy"
            return
        if self.track_length and self.track_length > SPECTRUM_MAX_SECONDS:
            self.audio_state = "toolong"
            return
        self.audio_state = "loading"
        token = self.audio_token

        def work():
            self.analysis_queue.put((token, decode_mono(track.path)))

        threading.Thread(target=work, daemon=True).start()

    def collect_analysis(self):
        """Drain completed decode jobs from the worker queue on the main UI thread."""
        while True:
            try:
                token, decoded = self.analysis_queue.get_nowait()
            except queue.Empty:
                return
            if token != self.audio_token:
                continue
            if decoded is None:
                self.audio_state = "failed"
            else:
                self.audio_samples, rate = decoded
                self.analyzer = SpectrumAnalyzer(rate)
                self.audio_state = "ready"

    def update_spectrum(self, dt, playing):
        """Apply exponential attack and linear decay ballistics to bars and peak markers."""
        count = len(SPECTRUM_BANDS)
        if playing and self.audio_state == "ready":
            target = self.analyzer.analyze(self.audio_samples, self.current_elapsed())
        else:
            target = [SPECTRUM_DB_MIN] * count
        attack = 1 - math.exp(-dt / 0.03)               # ~30 ms exponential rise time
        for i in range(count):
            level = self.spec_levels[i]
            if target[i] > level:
                level += (target[i] - level) * attack
            else:
                level = max(target[i], level - SPECTRUM_FALL * dt)
            self.spec_levels[i] = level
            if level >= self.spec_peaks[i]:
                self.spec_peaks[i] = level
                self.spec_peak_age[i] = 0.0
            else:
                self.spec_peak_age[i] += dt
                if self.spec_peak_age[i] > SPECTRUM_PEAK_HOLD:
                    self.spec_peaks[i] = max(level, self.spec_peaks[i] - SPECTRUM_PEAK_FALL * dt)
        self.spec_overlay_age += dt
        if self.spec_overlay_age >= SPECTRUM_VALUES_EVERY:
            self.refresh_spec_overlay()

    def spectrum_busy(self):
        """Return True while bars or peak indicators are still decaying toward the noise floor."""
        floor = SPECTRUM_DB_MIN + 0.05
        return any(v > floor for v in self.spec_levels) or any(v > floor for v in self.spec_peaks)

    def spectrum_status(self):
        """Build the bottom status caption for the spectrum viewport."""
        if self.current_track is None:
            return "PRESS PLAY"
        if self.audio_state == "loading":
            return "ANALYZING..."
        if self.audio_state == "nonumpy":
            return "INSTALL NUMPY: pip install numpy"
        if self.audio_state == "toolong":
            return "TRACK TOO LONG TO ANALYZE"
        if self.audio_state == "failed":
            return "CAN'T ANALYZE THIS FILE"
        if self.paused:
            return "PAUSED"
        loudest = max(range(len(self.spec_levels)), key=lambda i: self.spec_levels[i])
        if self.spec_levels[loudest] <= SPECTRUM_DB_MIN + 0.5:
            return "NO SIGNAL"
        return f"PEAK {format_freq(SPECTRUM_BANDS[loudest])}  {self.spec_levels[loudest]:.0f} dB"

    def refresh_spec_overlay(self):
        fg = hex_to_rgb(self.current_palette()["lcd_fg"])
        values = [None if v <= SPECTRUM_DB_MIN + 0.5 else v for v in self.spec_levels]
        self.spec_overlay = make_spectrum_overlay(values, self.spectrum_status(), self.spec_font, fg)
        self.spec_overlay_age = 0.0

    def cycle_skin(self):
        idx = (SKIN_ORDER.index(self.skin_name) + 1) % len(SKIN_ORDER)
        self.skin_name = SKIN_ORDER[idx]
        self.refresh_appearance()

    def toggle_mode(self):
        self.mode_name = "dark" if self.mode_name == "light" else "light"
        self.refresh_appearance()

    def apply_widget_theme(self):
        theme = self.current_palette()
        self.configure(bg=theme["bg"])
        self.icons = make_pixel_icons(theme["fg"])
        self.btn_folder.config(image=self.icons["folder"])
        self.btn_files.config(image=self.icons["files"])
        self.btn_remove.config(image=self.icons["remove"])
        self.btn_clear.config(image=self.icons["clear"])
        self.btn_prev.config(image=self.icons["prev"])
        self.btn_play.config(image=self.icons["play_pause"])
        self.btn_next.config(image=self.icons["next"])
        self.btn_stop.config(image=self.icons["stop"])
        self.style_tree(self, theme)
        self.lcd_text = ""
        self.lcd_key = None
        self.skin_button.config(text=SKINS[self.skin_name]["label"])
        self.mode_button.config(text="LIGHT" if self.mode_name == "dark" else "DARK")
        self.update_title_bar()

    def style_tree(self, widget, theme):
        """Recursively apply the active skin colors and pixel font to all child Tkinter widgets."""
        for child in widget.winfo_children():
            kind = child.winfo_class()
            if kind == "Frame":
                child.configure(bg=theme["bg"])
            elif kind == "Label":
                child.configure(bg=theme["bg"], fg=theme["fg"], font=UI_FONT)
            elif kind == "Button":
                child.configure(bg=theme["button_bg"], fg=theme["fg"], font=UI_FONT,
                                activebackground=theme["button_active"], activeforeground=theme["fg"],
                                highlightbackground=theme["bg"])
            elif kind == "Checkbutton":
                child.configure(bg=theme["bg"], fg=theme["fg"], font=UI_FONT,
                                activebackground=theme["bg"], activeforeground=theme["fg"],
                                selectcolor=theme["list_bg"], highlightbackground=theme["bg"])
            elif kind == "Listbox":
                child.configure(bg=theme["list_bg"], fg=theme["list_fg"], font=UI_FONT,
                                selectbackground=theme["select_bg"], selectforeground=theme["select_fg"],
                                highlightbackground=theme["bg"])
            elif kind == "Scale":
                child.configure(bg=theme["bg"], fg=theme["fg"], font=UI_FONT, troughcolor=theme["trough"],
                                activebackground=theme["button_active"], highlightbackground=theme["bg"])
            elif kind == "Scrollbar":
                child.configure(bg=theme["button_bg"], troughcolor=theme["trough"],
                                activebackground=theme["button_active"])
            elif kind == "Canvas":
                child.configure(bg=theme["bg"])
            self.style_tree(child, theme)

    def update_title_bar(self):
        """Use Windows DWM API attributes 20 (Win11/20H1+) or 19 (older Win10) to theme the title bar."""
        if sys.platform != "win32":
            return
        try:
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            value = ctypes.c_int(1 if self.mode_name == "dark" else 0)
            for attribute in (20, 19):
                result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
                if result == 0:
                    break
        except Exception:
            pass

    # --- Main 60 FPS Render & Physics Loop ----------------------------------
    def make_scene(self):
        if self.view_mode == "spectrum":
            fg = hex_to_rgb(self.current_palette()["lcd_fg"])
            return render_spectrum(self.deck_bg, self.top_layer,
                                   self.spec_levels, self.spec_peaks, self.spec_overlay, fg)
        return render_scene(self.deck_bg, self.disc, self.angle, self.top_layer)

    def redraw(self):
        self.scene_photo.paste(self.make_scene())

    def set_cover(self, cover_bytes):
        self.disc = make_disc_image(cover_bytes, DISC_SIZE)
        self.dirty = True

    def current_elapsed(self):
        """Return true track position in seconds (seek_offset + pygame mixer delta)."""
        if self.current_track is None:
            return 0.0
        pos_ms = pygame.mixer.music.get_pos()
        if pos_ms < 0:
            return self.seek_offset
        elapsed = self.seek_offset + (pos_ms / 1000.0)
        if self.track_length:
            return min(float(self.track_length), elapsed)
        return elapsed

    def song_fraction(self):
        """Return playback progress in [0.0, 1.0]."""
        if self.current_track is None or not self.track_length:
            return 0.0
        return min(1.0, self.current_elapsed() / self.track_length)

    def spin(self):
        """Main animation tick: advances disc inertia or spectrum bars, then updates LCD/seek at 33 Hz."""
        now = time.perf_counter()
        dt = min(now - self.last_tick, 0.1)             # clamp dt to 100 ms to avoid jumps after window drags
        self.last_tick = now

        self.collect_analysis()
        playing = (not self.paused) and pygame.mixer.music.get_busy()

        if self.view_mode == "spectrum":
            self.update_spectrum(dt, playing)
            if playing or self.spectrum_busy() or self.dirty:
                self.redraw()
                self.dirty = False
        else:
            target = (SPIN_START + (SPIN_END - SPIN_START) * self.song_fraction()) if playing else 0.0
            # Frame-rate-independent exponential smoothing normalized to a 40 ms step
            base = SPIN_UP if target > self.speed else SPIN_DOWN
            rate = 1 - (1 - base) ** (dt / 0.040)
            self.speed += (target - self.speed) * rate
            if target == 0.0 and self.speed < 1.0:
                self.speed = 0.0
            self.angle = (self.angle + self.speed * dt) % 360

            if self.speed > 0 or self.dirty:
                self.redraw()
                self.dirty = False

        self.ui_accum += dt
        if self.ui_accum >= UI_INTERVAL:
            self.update_seek_bar()
            self.update_lcd(self.ui_accum)
            self.ui_accum = 0.0
        self.after(SPIN_MS, self.spin)

    # --- Seek Bar & LCD Readout ---------------------------------------------
    def on_seek_press(self, _event):
        if self.current_track and self.track_length:
            self.seeking = True

    def on_seek_drag(self, value):
        if self.seeking and self.track_length:
            self.seek_elapsed_lbl.config(text=format_time(float(value)))

    def on_seek_release(self, _event):
        if not self.seeking:
            return
        self.seeking = False
        if self.current_track is None or not self.track_length:
            return
        target_sec = max(0.0, min(float(self.track_length) - 0.2, float(self.seek_scale.get())))
        self.seek_to(target_sec)

    def seek_to(self, seconds):
        if self.current_track is None:
            return
        self.seek_offset = seconds
        try:  #Reads .ogg, .wav, .mp3, .flac title files (song name attached to the audio file)
            pygame.mixer.music.play(start=seconds)
        except pygame.error:
            return
        if self.paused:
            pygame.mixer.music.pause()

    def update_seek_bar(self):
        if self.current_track is None or not self.track_length:
            if not self.seeking:
                self.seek_scale.config(to=100)
                self.seek_scale.set(0)
                self.seek_elapsed_lbl.config(text="00:00")
                self.seek_total_lbl.config(text="--:--")
            return

        total = int(self.track_length)
        if int(self.seek_scale.cget("to")) != total:
            self.seek_scale.config(to=max(1, total))
        self.seek_total_lbl.config(text=format_time(total))

        if not self.seeking:
            elapsed = self.current_elapsed()
            self.seek_scale.set(int(elapsed))
            self.seek_elapsed_lbl.config(text=format_time(elapsed))

    def update_lcd(self, dt=0.0):
        """Render the 254x24 LCD bitmap with seamless horizontal marquee wrapping."""
        w, h = 254, 24
        theme = self.current_palette()
        bg_rgb = hex_to_rgb(theme["lcd_bg"])
        fg_rgb = hex_to_rgb(theme["lcd_fg"])

        if self.current_track is None:
            text = f"STOP  00/{len(self.tracks):02d}  00:00 / --:--"
            key = ("STOP", len(self.tracks), self.skin_name, self.mode_name)
            if key != self.lcd_key:
                self.lcd_key = key
                self.lcd_scroll_x = 0
                img = Image.new("RGB", (w, h), bg_rgb)
                draw = ImageDraw.Draw(img)
                draw.text((w // 2, h // 2), text, fill=fg_rgb, font=self.lcd_font, anchor="mm")
                self.lcd_photo = ImageTk.PhotoImage(img)
                self.canvas.itemconfig(self.lcd_item, image=self.lcd_photo)
            return

        state = "PAUSE" if self.paused else "PLAY"
        number = self.index + 1
        elapsed = int(self.seek_scale.get()) if self.seeking else int(self.current_elapsed())
        total = format_time(self.track_length) if self.track_length else "--:--"
        title = os.path.splitext(self.current_track.name)[0]
        text = f"{state}  {number:02d}/{len(self.tracks):02d}  {title}  [{format_time(elapsed)} / {total}]     "

        track_key = (self.current_track.path, self.skin_name, self.mode_name)
        if track_key != self.lcd_key:
            self.lcd_key = track_key
            self.lcd_scroll_x = 0

        img = Image.new("RGB", (w, h), bg_rgb)
        draw = ImageDraw.Draw(img)
        bbox = draw.textbbox((0, 0), text, font=self.lcd_font)
        text_w = max(1, bbox[2] - bbox[0])

        # Draw two copies end-to-end at integer x coordinates to prevent subpixel font blur
        x = -int(self.lcd_scroll_x)
        draw.text((x, h // 2), text, fill=fg_rgb, font=self.lcd_font, anchor="lm")
        draw.text((x + text_w, h // 2), text, fill=fg_rgb, font=self.lcd_font, anchor="lm")

        if not self.paused:
            self.lcd_scroll_x = (self.lcd_scroll_x + LCD_SCROLL_SPEED * dt) % text_w

        self.lcd_photo = ImageTk.PhotoImage(img)
        self.canvas.itemconfig(self.lcd_item, image=self.lcd_photo)

    # --- Queue Management ---------------------------------------------------
    def update_queue_label(self, note=""):
        text = f"{len(self.tracks)} in queue"
        if note:
            text += f"  ({note})"
        self.queue_label.config(text=text if self.tracks or note else "Queue is empty")

    def add_paths(self, paths):
        """Add valid audio files to the queue while deduplicating normalized paths."""
        known = {os.path.normcase(os.path.abspath(t.path)) for t in self.tracks}
        added = 0
        for path in paths:
            key = os.path.normcase(os.path.abspath(path))
            if key in known or not path.lower().endswith(AUDIO_EXTS):
                continue
            track = make_track(path)
            self.tracks.append(track)
            self.listbox.insert("end", track.info())
            known.add(key)
            added += 1
        skipped = len(paths) - added
        note = f"+{added} added"
        if skipped:
            note += f", {skipped} skipped"
        self.update_queue_label(note)
        return added

    def add_folder(self):
        folder = filedialog.askdirectory()
        if not folder:
            return
        self.add_paths(list_audio_files(folder, self.recursive.get()))

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="Add audio files",
            filetypes=[("Audio files", "*.mp3 *.wav *.ogg *.flac"), ("All files", "*.*")])
        if paths:
            self.add_paths(paths)

    def remove_selected(self):
        for i in reversed(self.listbox.curselection()):
            track = self.tracks.pop(i)
            self.listbox.delete(i)
            if track is self.current_track:
                self.stop()
            if i < self.index:
                self.index -= 1
        if self.index >= len(self.tracks):
            self.index = max(0, len(self.tracks) - 1)
        self.update_queue_label()

    def clear_queue(self):
        self.stop()
        self.tracks = []
        self.index = 0
        self.listbox.delete(0, "end")
        self.now_playing.config(text="Nothing playing")
        self.set_cover(None)
        self.update_queue_label()

    # --- Transport Controls -------------------------------------------------
    def play_index(self, i):
        if not self.tracks:
            return
        self.index = i % len(self.tracks)
        track = self.tracks[self.index]
        self.seek_offset = 0.0
        self.seeking = False
        pygame.mixer.music.load(track.path)
        pygame.mixer.music.play()
        self.current_track = track
        self.track_length = track.get_length()
        self.paused = False
        self.now_playing.config(text=f"Playing: {track.name}")
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(self.index)
        self.set_cover(track.get_cover())
        self.begin_analysis()

    def play_selected(self):
        sel = self.listbox.curselection()
        if sel:
            self.play_index(sel[0])

    def toggle_pause(self):
        if not pygame.mixer.music.get_busy() and not self.paused:
            self.play_selected() if self.listbox.curselection() else self.play_index(self.index)
        elif self.paused:
            pygame.mixer.music.unpause()
            self.paused = False
        else:
            pygame.mixer.music.pause()
            self.paused = True

    def next_track(self):
        self.play_index(self.index + 1)

    def prev_track(self):
        self.play_index(self.index - 1)

    def stop(self):
        pygame.mixer.music.stop()
        self.current_track = None
        self.track_length = None
        self.seek_offset = 0.0
        self.seeking = False
        self.paused = False
        self.now_playing.config(text="Stopped")
        self.reset_analysis()

    def set_volume(self, value):
        pygame.mixer.music.set_volume(int(value) / 100)

    def check_track_end(self):
        """Poll mixer busy state every 500 ms to auto-advance when a track finishes naturally."""
        if self.tracks and not self.paused and not self.seeking and not pygame.mixer.music.get_busy() \
                and self.now_playing.cget("text").startswith("Playing"):
            self.next_track()
        self.after(500, self.check_track_end)


if __name__ == "__main__":
    Player().mainloop()