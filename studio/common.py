"""Shared helpers for the export pipeline: fonts, time parsing, palettes, artwork."""

from __future__ import annotations

import base64
import io
import math
import json
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import hydrogen

WIDTH, HEIGHT = 1920, 1080
THEMES = ("flow-player", "vinyl-player", "hydrogen-player", "center-record", "immersive-lyrics", "turntable-player")
PORTRAIT_THEMES = ("immersive-lyrics", "turntable-player")
DEFAULT_THEME = "flow-player"
LEGACY_THEMES = ("paper", "rainy-night")

# Windows ships these fonts. SONGCUT_FONT_DIR lets tests and development
# machines point at another folder; the fallbacks keep Linux CI usable.
FONT_FILES = {
    "sans": ("msyh.ttc", "NotoSansCJK-Regular.ttc"),
    "sans_bold": ("msyhbd.ttc", "NotoSansCJK-Bold.ttc"),
    "serif": ("NotoSerifSC-VF.ttf", "NotoSerifCJK-Bold.ttc"),
    "english": ("georgiab.ttf", "DejaVuSerif-Bold.ttf"),
    "time": ("consolab.ttf", "DejaVuSansMono-Bold.ttf"),
}
FONT_DIRS = [
    Path(os.environ["SONGCUT_FONT_DIR"]) if os.environ.get("SONGCUT_FONT_DIR") else None,
    Path(r"C:\Windows\Fonts"),
    Path("/usr/share/fonts/opentype/noto"),
    Path("/usr/share/fonts/truetype/dejavu"),
]

PALETTES = {
    "center-record": hydrogen.PALETTE,
    "hydrogen-player": hydrogen.PALETTE,
    "vinyl-player": {
        "background": "#102553", "cover_start": (30, 55, 101), "cover_middle": (156, 85, 75),
        "cover_end": (228, 196, 156), "cover_ring": (255, 244, 224, 165),
        "cover_text": "#fff7e9", "title": "#fffaf4", "artist": "#d7e2f4",
        "album": "#c7d7f2", "muted": "#c7d5ed", "empty": "#d7e4f2",
        "progress": "#f2d99f", "active_text": "#fffaf4", "idle_text": "#c9d5e7",
        "active_translation": "#f0e3cf", "idle_translation": "#b9cbe1",
    },
    "flow-player": {
        "background": "#493b46", "title": "#fff8f4", "artist": "#e0d2d1", "album": "#e7d9d4",
        "progress": "#fff8f3", "muted": "#e0d3d4", "empty": "#e1d6d6",
        "active_text": "#fffaf7", "idle_text": "#c8b9bd", "active_translation": "#ded1d3",
        "idle_translation": "#a99ba1", "cover_start": (85, 58, 80), "cover_middle": (152, 103, 125),
        "cover_end": (208, 161, 155), "cover_ring": (255, 245, 238, 128), "cover_text": "#fff6f0",
        "cover_border": "#e8d4d8",
    },
}


# Chinese names for common Windows fonts (the font files report English family names).
FONT_LABELS = {
    "Microsoft YaHei": "微软雅黑", "Microsoft YaHei UI": "微软雅黑 UI", "SimHei": "黑体", "SimSun": "宋体",
    "NSimSun": "新宋体", "KaiTi": "楷体", "FangSong": "仿宋", "DengXian": "等线", "YouYuan": "幼圆",
    "LiSu": "隶书", "STXihei": "华文细黑", "STKaiti": "华文楷体", "STSong": "华文宋体", "STFangsong": "华文仿宋",
    "STZhongsong": "华文中宋", "STXingkai": "华文行楷", "STLiti": "华文隶书", "STHupo": "华文琥珀",
    "STCaiyun": "华文彩云", "STXinwei": "华文新魏", "FZShuTi": "方正舒体", "FZYaoTi": "方正姚体",
    "Microsoft JhengHei": "微軟正黑體", "MingLiU": "細明體", "PMingLiU": "新細明體",
    "Source Han Sans SC": "思源黑体", "Source Han Serif SC": "思源宋体",
    "Noto Sans CJK SC": "思源黑体 (Noto)", "Noto Serif CJK SC": "思源宋体 (Noto)",
}
# Open-source fonts shipped with the studio (web/fonts, listed in fonts.json).
BUNDLED_FONT_DIR = Path(__file__).resolve().parent.parent / "web" / "fonts"


@lru_cache(maxsize=1)
def bundled_fonts() -> list[dict]:
    """fonts.json entries: family, label (Chinese), file, weight ("400" or a variable range), category."""
    try:
        return json.loads((BUNDLED_FONT_DIR / "fonts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


FONT_SCAN_DIRS = [
    BUNDLED_FONT_DIR,
    Path(os.environ["SONGCUT_FONT_DIR"]) if os.environ.get("SONGCUT_FONT_DIR") else None,
    Path(r"C:\Windows\Fonts"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts" if os.environ.get("LOCALAPPDATA") else None,
    Path("/usr/share/fonts"),
]
BOLD_STYLES = ("bold", "粗体", "semibold", "demibold", "heavy", "black")


@lru_cache(maxsize=1)
def system_fonts() -> dict[str, dict]:
    """Installed font families: {family: {"label", "regular": (path, index), "bold": (path, index) | None}}."""
    found: dict[str, dict] = {}
    # Bundled fonts: names come from fonts.json. Variable fonts (-VF) are left out here because
    # Pillow and libass would draw their thinnest default instance; the cover editor uses them.
    for item in bundled_fonts():
        path = BUNDLED_FONT_DIR / item["file"]
        if path.is_file() and " " not in item["weight"]:
            face = (str(path), 0)
            bold = int(item["weight"]) >= 600
            found[item["family"]] = {"label": item["label"], "regular": None if bold else face, "bold": face if bold else None,
                                     "bundled": True}
    for folder in filter(None, FONT_SCAN_DIRS):
        if not folder.is_dir() or folder == BUNDLED_FONT_DIR:
            continue
        for path in sorted(folder.rglob("*")):
            if path.suffix.lower() not in (".ttf", ".ttc", ".otf", ".otc"):
                continue
            for index in range(16):
                try:
                    family, style = ImageFont.truetype(str(path), 12, index=index).getname()
                except (OSError, ValueError):
                    break
                if not family:
                    continue
                entry = found.setdefault(family, {"label": FONT_LABELS.get(family, family), "regular": None, "bold": None})
                if entry.get("bundled"):
                    continue
                lower = (style or "").lower()
                face = (str(path), index)
                boldish = any(word in lower for word in BOLD_STYLES)
                if lower == "bold" or (boldish and entry["bold"] is None):
                    entry["bold"] = face
                elif lower in ("regular", "normal", "book", "roman") or (not boldish and entry["regular"] is None):
                    if entry["regular"] is None or lower in ("regular", "normal", "book", "roman"):
                        entry["regular"] = face
                if path.suffix.lower() not in (".ttc", ".otc"):
                    break
    return {family: entry for family, entry in found.items() if entry["regular"] or entry["bold"]}


def font_face(family: str, bold: bool = False) -> tuple[str, int] | None:
    """(path, index) of an installed family, preferring the bold face when asked."""
    entry = system_fonts().get(family) if family else None
    if not entry:
        return None
    return (entry["bold"] if bold else None) or entry["regular"] or entry["bold"]


@lru_cache(maxsize=64)
def family_font(family: str, size: int, bold: bool = False, fallback: str = "sans") -> ImageFont.FreeTypeFont:
    """Pillow font for a chosen family; falls back to the theme font when it is not installed."""
    face = font_face(family, bold)
    if face is None:
        return font(fallback + ("_bold" if bold and fallback == "sans" else ""), size)
    return ImageFont.truetype(face[0], size, index=face[1])


# The portrait themes draw their own colours; the vinyl palette provides the cover placeholder.
PALETTES["immersive-lyrics"] = PALETTES["turntable-player"] = PALETTES["vinyl-player"]


def canvas_size(theme: str) -> tuple[int, int]:
    """Output size: portrait themes are 1080x1920, all others 1920x1080."""
    return (1080, 1920) if theme in PORTRAIT_THEMES else (WIDTH, HEIGHT)


def decode_image(data_uri: str) -> Image.Image | None:
    """The full picture of a data URI (no crop), or None."""
    if not data_uri or "," not in data_uri:
        return None
    try:
        with Image.open(io.BytesIO(base64.b64decode(data_uri.split(",", 1)[1], validate=True))) as source:
            return source.convert("RGBA")
    except (ValueError, OSError):
        return None


def theme_of(project: dict) -> str:
    """Return a supported theme; projects from removed themes open as flow-player."""
    theme = project.get("theme")
    return theme if theme in THEMES else DEFAULT_THEME


def _font_path(name: str) -> Path | None:
    for folder in filter(None, FONT_DIRS):
        for filename in FONT_FILES[name]:
            path = folder / filename
            if path.is_file():
                return path
    return None


@lru_cache(maxsize=32)
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    path = _font_path(name)
    if path is None:
        return ImageFont.load_default(size)
    chosen = ImageFont.truetype(str(path), size)
    if path.name == "NotoSerifSC-VF.ttf":
        chosen.set_variation_by_axes([700])
    return chosen


def parse_time(value) -> float:
    if isinstance(value, (int, float)):
        return max(0, float(value))
    try:
        parts = [float(part) for part in str(value or "0").split(":")]
        if len(parts) == 3:
            return max(0, parts[0] * 3600 + parts[1] * 60 + parts[2])
        if len(parts) == 2:
            return max(0, parts[0] * 60 + parts[1])
        return max(0, parts[0])
    except (ValueError, IndexError):
        return 0


def format_time(seconds: float) -> str:
    safe = max(0, math.floor(seconds))
    hours, remainder = divmod(safe, 3600)
    minutes, second = divmod(remainder, 60)
    return (f"{hours:02d}:" if hours else "") + f"{minutes:02d}:{second:02d}"


def vinyl_seconds_per_turn(value) -> float:
    """Seconds per record turn, 5-80; 0 means the record does not turn (不旋转)."""
    if isinstance(value, (int, float, str)) and not isinstance(value, bool) and str(value).strip() in ("0", "0.0"):
        return 0.0
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 40.0
    return min(80.0, max(5.0, seconds)) if math.isfinite(seconds) and seconds > 0 else 40.0


def fit_text(text: str, chosen_font: ImageFont.FreeTypeFont, width: int) -> str:
    text = str(text or "")
    if chosen_font.getlength(text) <= width:
        return text
    while text and chosen_font.getlength(text + "…") > width:
        text = text[:-1]
    return text + "…"


def label(draw: ImageDraw.ImageDraw, xy: tuple[int, int], value: str, chosen_font, color, width=None, anchor="ls") -> None:
    text = fit_text(value, chosen_font, width) if width else str(value)
    draw.text(xy, text, font=chosen_font, fill=color, anchor=anchor)


def cover_image(data_uri: str, transform: dict | None = None) -> Image.Image | None:
    """Decode the project cover and apply the same crop as the browser preview."""
    if not data_uri or "," not in data_uri:
        return None
    try:
        data = base64.b64decode(data_uri.split(",", 1)[1], validate=True)
        with Image.open(io.BytesIO(data)) as source:
            artwork = source.convert("RGBA")
            if not transform:
                return ImageOps.fit(artwork, (643, 643), Image.Resampling.LANCZOS)
            width, height = artwork.size

            def finite_value(key: str, default: float) -> float:
                try:
                    value = float(transform.get(key, default))
                    return value if math.isfinite(value) else default
                except (TypeError, ValueError):
                    return default

            scale = min(3.0, max(1.0, finite_value("scale", 1.0)))
            base = max(643 / width, 643 / height)
            crop = 643 / (base * scale)
            max_x = (width / crop - 1) / 2
            max_y = (height / crop - 1) / 2
            x = min(max_x, max(-max_x, finite_value("x", 0.0)))
            y = min(max_y, max(-max_y, finite_value("y", 0.0)))
            left = width / 2 - crop * (0.5 + x)
            top = height / 2 - crop * (0.5 + y)
            return artwork.crop((left, top, left + crop, top + crop)).resize((643, 643), Image.Resampling.LANCZOS)
    except (ValueError, OSError):
        return None


def placeholder_art(theme: str = DEFAULT_THEME) -> Image.Image:
    # The portrait themes use the vinyl colours in the preview (render-common.js PALETTES).
    colors = PALETTES.get("vinyl-player" if theme in PORTRAIT_THEMES else theme, PALETTES[DEFAULT_THEME])
    top, middle, bottom = colors["cover_start"], colors["cover_middle"], colors["cover_end"]
    art = Image.new("RGBA", (643, 643))
    draw = ImageDraw.Draw(art)
    for y in range(643):
        t = y / 642
        if t < 0.55:
            left, right, fraction = top, middle, t / 0.55
        else:
            left, right, fraction = middle, bottom, (t - 0.55) / 0.45
        color = tuple(round(a + (b - a) * fraction) for a, b in zip(left, right)) + (255,)
        draw.line((0, y, 642, y), fill=color)
    for index in range(4):
        radius = round(643 * (0.16 + index * 0.14))
        cx, cy = round(643 * 0.5), round(643 * 0.55)
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=colors["cover_ring"], width=6)
    if theme != "vinyl-player":
        label(draw, (321, 335), "COVER ART", font("english", 32), colors["cover_text"], anchor="ms")
    return art


def scroll_center_index(lyrics: list[dict], seconds: float) -> float:
    """Fractional row index used by the 0.3 s eased scroll (mirrors the preview)."""
    if not lyrics:
        return 0.0
    times = [parse_time(line.get("time", 0)) for line in lyrics]
    if seconds <= times[0]:
        return 0.0
    target = 0
    for index in range(1, len(times)):
        if times[index] <= seconds:
            target = index
        else:
            break
    if target == 0:
        return 0.0
    transition_start = times[target]
    if transition_start <= times[target - 1]:
        return float(target)
    progress = max(0.0, min(1.0, (seconds - transition_start) / 0.3))
    eased = 1 - (1 - progress) ** 3
    return target - 1 + eased
