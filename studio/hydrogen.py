"""Hydrogen-player theme: colours, background and lyric motion shared by layers and ASS."""
from __future__ import annotations

import base64
import io
import math
import re

from PIL import Image, ImageColor, ImageDraw

ART = {"x": 78, "y": 130, "size": 420}
LYRICS = {"x": 574, "text_x": 602, "width": 1294, "text_width": 1238,
          "top": 116, "bottom": 1000, "focus": 302}
DEFAULT_GRADIENT = ["#14283b", "#293d4c", "#594636"]
WHITE = "#eff1f3"
PALETTE = {
    "background": "#14283b", "cover_start": (8, 20, 35), "cover_middle": (31, 58, 78),
    "cover_end": (89, 70, 54), "cover_ring": (239, 241, 243, 100), "cover_text": WHITE,
    "progress": WHITE, "muted": "#c4ced5", "empty": "#becbd5", "title": WHITE,
    "active_text": "#111820", "idle_text": WHITE,
}


def bounded(value, low, high, fallback):
    try:
        number = float(value)
        return min(high, max(low, number)) if math.isfinite(number) else fallback
    except (TypeError, ValueError):
        return fallback


def normalize_settings(project):
    colors = project.get("hydrogenBackgroundColors")
    return {
        "hydrogenAppearance": "light" if project.get("hydrogenAppearance") == "light" else "dark",
        "hydrogenBackgroundColors": [c.lower() for c in colors]
        if isinstance(colors, list) and len(colors) == 3 and all(isinstance(c, str) and re.fullmatch(r"#[\da-fA-F]{6}", c) for c in colors)
        else list(DEFAULT_GRADIENT),
        "hydrogenBrightness": bounded(project.get("hydrogenBrightness"), .6, 1.4, 1),
        "hydrogenGradientStrength": bounded(project.get("hydrogenGradientStrength"), 0, 1, 1),
    }


def _mix(left, right, fraction):
    return [a + (b - a) * fraction for a, b in zip(left, right)]


def _rounded(values):
    return tuple(min(255, max(0, math.floor(v + .5))) for v in values)


def gradient_colors_from_pixels(pixels):
    all_colors, cool, warm = [], [], []
    for i in range(0, len(pixels) - 3, 4):
        red, green, blue, alpha = pixels[i:i+4]
        light = (red + green + blue) / 3
        if alpha < 180 or light < 12 or light > 244:
            continue
        color = (red, green, blue)
        all_colors.append(color)
        if blue > red * 1.1 or green > red * 1.1:
            cool.append(color)
        if red > blue * 1.1 and red > green * .9:
            warm.append(color)
    if not all_colors:
        return list(DEFAULT_GRADIENT)
    groups = [cool or all_colors, all_colors, warm or all_colors]
    colors = []
    for group, base, amount in zip(groups, [(8, 20, 35), (31, 43, 53), (45, 35, 29)], [.4, .3, .4]):
        average = [sum(c[i] for c in group) / len(group) for i in range(3)]
        colors.append("#" + "".join(f"{c:02x}" for c in _rounded(_mix(base, average, amount))))
    return colors


def sample_cover(project):
    try:
        uri = project.get("coverData", "")
        with Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1], validate=True))) as image:
            pixels = image.convert("RGBA").resize((32, 32), Image.Resampling.BILINEAR).tobytes()
            return gradient_colors_from_pixels(pixels)
    except (IndexError, ValueError, OSError):
        return list(DEFAULT_GRADIENT)


def display_colors(project):
    settings = normalize_settings(project)
    # Older/imported JSON without a saved sample can still use its own cover.
    if "hydrogenBackgroundColors" not in project:
        settings["hydrogenBackgroundColors"] = sample_cover(project)
    if settings["hydrogenAppearance"] == "light":
        return [_rounded([v + (settings["hydrogenBrightness"]-1)*50 for v in
                          _mix((225,241,244),_mix(ImageColor.getrgb(c),(225,241,244),.87),
                               settings["hydrogenGradientStrength"])])
                for c in settings["hydrogenBackgroundColors"]]
    return [_rounded([v * settings["hydrogenBrightness"] for v in
                      _mix((40, 46, 54), ImageColor.getrgb(c), settings["hydrogenGradientStrength"])])
            for c in settings["hydrogenBackgroundColors"]]


def background(project):
    colors = display_colors(project)
    small = Image.new("RGB", (192, 108))
    for y in range(108):
        for x in range(192):
            t = (x * 10 * 1920 + y * 10 * 1080) / (1920**2 + 1080**2)
            left, right, part = (colors[0], colors[1], t / .56) if t < .56 else (colors[1], colors[2], (t - .56) / .44)
            small.putpixel((x, y), _rounded(_mix(left, right, min(1, part))))
    image = small.resize((1920, 1080), Image.Resampling.BILINEAR).convert("RGBA")
    panel = Image.new("RGBA", image.size)
    ImageDraw.Draw(panel).rectangle((48, 92, 533, 1019),
                                   fill=(255,255,255,51) if project.get("hydrogenAppearance") == "light" else (239,241,243,9))
    image.alpha_composite(panel)
    return image


def wrap_text(value, measure, width, max_lines=2):
    rows, line = [], ""
    for char in str(value or "").replace("\r", ""):
        if char != "\n" and measure(line + char) <= width:
            line += char
            continue
        if len(rows) == max_lines - 1:
            while line and measure(line + "…") > width:
                line = line[:-1]
            rows.append(line + "…")
            return rows
        rows.append(line)
        line = "" if char == "\n" else char
    rows.append(line)
    return rows


def prepare_lyrics(lines, parse_time, font):
    rows, offset = [], 0
    for index, line in enumerate(lines):
        main = wrap_text(line.get("text") or "（空白歌词）", font("sans_bold", 28).getlength, LYRICS["text_width"]/1.08)
        translation = wrap_text(line.get("translation", ""), font("sans", 18).getlength, LYRICS["text_width"]/1.08, 1)[0]
        height = max(88, 24 + math.ceil((len(main) * 34 + (24 if translation else 0)) * 1.08))
        rows.append({"index": index, "time": parse_time(line.get("time", 0)), "main": main,
                     "translation": translation, "height": height, "offset": offset})
        offset += height
    return rows


def lyric_layout(prepared, seconds, scrolling=True):
    selected, start, origin, target = -1, 0, 0, 0
    ease = lambda p: 1 - (1 - max(0, min(1, p))) ** 3
    for row in prepared:
        if row["time"] > seconds:
            break
        origin += (target - origin) * ease((row["time"] - start) / .3)
        target, start, selected = row["offset"], row["time"], row["index"]
    anchor = origin + (target - origin) * ease((seconds - start) / .3) if scrolling else target
    visible = []
    for row in prepared:
        top = LYRICS["focus"] + row["offset"] - anchor
        center = top + row["height"] / 2
        alpha = max(0, min(1, (center - LYRICS["top"]) / 55, (LYRICS["bottom"] - center) / 55))
        if top + row["height"] > LYRICS["top"] and top < LYRICS["bottom"] and alpha > 0:
            active = row["index"] == selected
            next_time = prepared[row["index"]+1]["time"] if row["index"]+1 < len(prepared) else None
            fill = ease((seconds - row["time"]) / .3) if active else 0
            if not active and next_time is not None and seconds >= next_time:
                fill = ease((next_time - row["time"]) / .3) * (1 - ease((seconds - next_time) / .3))
            visible.append({**row, "top": top, "alpha": alpha, "active": active,
                            "fill": fill, "blur": 0 if active else 2,
                            "depth": fill, "scale": 1+.08*fill, "lift": 4*fill})
    return {"selected": selected, "anchor": anchor, "rows": visible}


def _text(draw, value, x, y, size, font, width=None, color=WHITE, bold=False, mono=False):
    chosen = font("time" if mono else "sans_bold" if bold else "sans", size)
    value = wrap_text(value, chosen.getlength, width, 1)[0] if width else str(value)
    draw.text((x, y), value, font=chosen, fill=color, anchor="lt")


def _corner(draw, x, y, dx, dy, length=43, color=WHITE):
    draw.line([(x + dx * length, y), (x, y), (x, y + dy * length)], fill=color, width=2)


def theme_ink(project):
    if project.get("hydrogenAppearance") == "light":
        return {"ink":"#101c23","muted":"#4b606a","idle":"#304853","sub":"#5a707a"}
    return {"ink":WHITE,"muted":"#c4ced5","idle":WHITE,"sub":"#c4ced5"}
