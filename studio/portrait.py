"""Portrait (1080x1920) themes 沉浸歌词 and 唱机: still layers and lyric motion for export.

Mirrors web/js/lib/portrait-themes.js (geometry, scrolling, word fill) and
web/js/app/render-portrait.js (drawing). Change both sides together.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageOps

from . import hydrogen

WIDTH, HEIGHT = 1080, 1920
THEMES = ("immersive-lyrics", "turntable-player")
SANS = "Microsoft YaHei"

IMMERSIVE = {
    "cover": {"x": 86, "y": 120, "size": 190, "radius": 14},
    "title": {"x": 316, "baseline": 196, "size": 46, "width": 678},
    "artist": {"x": 316, "baseline": 256, "size": 40, "width": 678},
    "lyrics": {"x": 86, "width": 908, "clipTop": 360, "clipBottom": 1440, "focus": 560, "size": 76, "row": 96,
               "ascent": 80, "maxRows": 3, "translationSize": 38, "translationRow": 54, "gap": 64, "fade": 120},
    "progress": {"x": 86, "y": 1540, "width": 908, "height": 10, "timeBaseline": 1606, "timeSize": 34},
    "controls": {"y": 1745, "prev": 290, "play": 540, "next": 790},
}
TURNTABLE = {
    "deck": {"x": 83, "y": 130, "width": 914, "height": 880, "radius": 46},
    "platter": {"cx": 540, "cy": 567, "ring": 384, "vinyl": 356, "rim": 212},
    "label": {"cx": 540, "cy": 567, "radius": 200, "x": 340, "y": 367, "size": 400},
    "arm": {"pivotX": 884, "pivotY": 282, "elbowY": 770, "headX": 800, "headY": 900},
    "title": {"x": 83, "baseline": 1175, "size": 72, "width": 914},
    "artist": {"x": 83, "baseline": 1262, "size": 46, "width": 914},
    "lyric": {"x": 83, "baseline": 1385, "size": 46, "width": 914, "translationBaseline": 1448, "translationSize": 34},
    "progress": {"x": 83, "y": 1610, "width": 914, "height": 4, "knob": 12, "timeBaseline": 1680, "timeSize": 34},
    "controls": {"y": 1790, "prev": 318, "play": 540, "next": 762, "playRadius": 92},
}
# Layer order for export (bottom to top); lyrics and progress are animated by ASS.
GROUPS = {
    "immersive-lyrics": ("cover", "info", "lyrics", "progress", "controls"),
    "turntable-player": ("deck", "cover", "arm", "info", "lyrics", "progress", "controls"),
}


def is_portrait(theme: str) -> bool:
    return theme in THEMES


def ease(value: float) -> float:
    return 1 - (1 - max(0.0, min(1.0, value))) ** 3


def line_fill(times: list[float], index: int, seconds: float, duration: float) -> float:
    """Fraction of a line already sung: linear from its start to the next line (or the song end)."""
    if not 0 <= index < len(times):
        return 0.0
    start = times[index]
    end = times[index + 1] if index + 1 < len(times) else duration
    if not end > start:
        return 1.0 if seconds >= start else 0.0
    return max(0.0, min(1.0, (seconds - start) / (end - start)))


def active_line(times: list[float], seconds: float) -> int:
    index = -1
    for i, value in enumerate(times):
        if value <= seconds + 0.02:
            index = i
        else:
            break
    return index


def immersive_blocks(lines, parse_time, measure_main, measure_translation):
    lyric = IMMERSIVE["lyrics"]
    offset, blocks = 0, []
    for index, line in enumerate(lines):
        rows = hydrogen.wrap_text(line.get("text") or "（空白歌词）", measure_main, lyric["width"], lyric["maxRows"])
        translation = hydrogen.wrap_text(line.get("translation"), measure_translation, lyric["width"], 1)[0] \
            if line.get("translation") else ""
        height = len(rows) * lyric["row"] + (lyric["translationRow"] if translation else 0)
        blocks.append({"index": index, "time": parse_time(line.get("time", 0)), "rows": rows,
                       "translation": translation, "height": height, "offset": offset})
        offset += height + lyric["gap"]
    return blocks


def immersive_layout(blocks, seconds: float, duration: float) -> dict:
    lyric = IMMERSIVE["lyrics"]
    selected, start, origin, target = -1, 0.0, 0.0, 0.0
    for block in blocks:
        if block["time"] > seconds + 0.02:
            break
        origin += (target - origin) * ease((block["time"] - start) / 0.3)
        target, start, selected = block["offset"], block["time"], block["index"]
    anchor = origin + (target - origin) * ease((seconds - start) / 0.3)
    times = [block["time"] for block in blocks]
    visible = []
    for block in blocks:
        top = lyric["focus"] + block["offset"] - anchor
        if top + block["height"] <= lyric["clipTop"] or top >= lyric["clipBottom"]:
            continue
        center = top + block["height"] / 2
        edge = max(0.0, min(1.0, (center - lyric["clipTop"]) / lyric["fade"], (lyric["clipBottom"] - center) / lyric["fade"]))
        distance = block["index"] - selected
        current = distance == 0
        alpha = edge * (1 if current else 0.22 if distance < 0 else max(0.2, 0.42 - 0.05 * (distance - 1)))
        blur = 0 if current else 5 if distance < 0 else min(10, 2 + 2.5 * (distance - 1))
        visible.append({**block, "top": top, "alpha": alpha, "blur": blur, "current": current,
                        "fill": line_fill(times, block["index"], seconds, duration) if current else 0.0})
    return {"selected": selected, "anchor": anchor, "blocks": visible}


def row_fills(widths: list[float], fill: float) -> list[float]:
    remaining = sum(widths) * fill
    result = []
    for width in widths:
        result.append(max(0.0, min(width, remaining)))
        remaining -= width
    return result


# ---------------------------------------------------------------- drawing ----

def _rgb(value):
    return ImageColor.getrgb(value) if isinstance(value, str) else tuple(value[:3])


def _mix(a, b, f):
    return tuple(round(x + (y - x) * f) for x, y in zip(a, b))


def _vertical_gradient(stops: list[tuple[float, tuple]], width=WIDTH, height=HEIGHT) -> Image.Image:
    column = Image.new("RGB", (1, 480))
    for y in range(480):
        t = y / 479
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if t <= b:
                column.putpixel((0, y), _mix(ca, cb, (t - a) / (b - a) if b > a else 0))
                break
    return column.resize((width, height), Image.Resampling.BILINEAR).convert("RGBA")


def background(theme: str, project: dict, use_video: bool, cover) -> Image.Image:
    if theme == "immersive-lyrics":
        colors = [_rgb(c) for c in hydrogen.display_colors({**project, "hydrogenAppearance": "dark"})]
        image = _vertical_gradient([(0, colors[0]), (.55, colors[1]), (1, colors[2])])
        if cover is not None and not use_video:
            # The preview blurs a half-size copy by 40 px: 80 px at full size.
            small = ImageOps.fit(cover.convert("RGBA"), (WIDTH // 2, HEIGHT // 2), Image.Resampling.LANCZOS)
            blurred = small.filter(ImageFilter.GaussianBlur(40)).resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)
            blurred.putalpha(round(255 * .45))
            image.alpha_composite(blurred)
        image.alpha_composite(Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, round(255 * .18))))
        return image
    tint = _mix(_rgb(hydrogen.normalize_settings(project)["hydrogenBackgroundColors"][2]), (255, 255, 255), .5)
    return _vertical_gradient([(0, (247, 247, 248)), (.5, (242, 241, 240)), (1, tint)])


def _canvas():
    image = Image.new("RGBA", (WIDTH, HEIGHT))
    return image, ImageDraw.Draw(image, "RGBA")


def _rounded_art(artwork, size: int, radius: int) -> Image.Image:
    art = Image.new("RGBA", (size, size), (23, 38, 49, 255))
    art.alpha_composite(artwork.resize((size, size), Image.Resampling.LANCZOS))
    mask = Image.new("L", (size, size))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    art.putalpha(mask)
    return art


def _play_pause(draw, x, y, scale, color, playing=True):
    """The export plays, so it shows the pause symbol (as the preview does while playing)."""
    if playing:
        for left in (x - 30 * scale, x + 8 * scale):
            draw.rounded_rectangle((left, y - 44 * scale, left + 22 * scale, y + 44 * scale), radius=5 * scale, fill=color)
    else:
        draw.polygon(((x - 34 * scale, y - 46 * scale), (x - 34 * scale, y + 46 * scale), (x + 46 * scale, y)), fill=color)


def paint(theme: str, key: str, project: dict, artwork, text_font, label, fit_text) -> Image.Image:
    """One still layer of a portrait theme (lyrics / progress fill / times come from ASS)."""
    image, draw = _canvas()
    if theme == "immersive-lyrics":
        layout = IMMERSIVE
        if key == "cover":
            c = layout["cover"]
            shadow, sd = _canvas()
            sd.rounded_rectangle((c["x"], c["y"] + 8, c["x"] + c["size"], c["y"] + 8 + c["size"]), radius=c["radius"],
                                 fill=(0, 0, 0, 90))
            image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)))
            image.alpha_composite(_rounded_art(artwork, c["size"], c["radius"]), (c["x"], c["y"]))
        elif key == "info":
            t, a = layout["title"], layout["artist"]
            label(draw, (t["x"], t["baseline"]), project.get("title") or "未命名歌曲", text_font(t["size"], True),
                  (255, 255, 255, 242), t["width"])
            label(draw, (a["x"], a["baseline"]), project.get("artist") or "未填写主播", text_font(a["size"]),
                  (255, 255, 255, 153), a["width"])
        elif key == "controls":
            c = layout["controls"]
            for x, direction in ((c["prev"], -1), (c["next"], 1)):
                for shift in (0, 52):
                    tip, back = x + direction * (52 - shift), x - direction * shift
                    draw.polygon(((back, c["y"] - 30), (back, c["y"] + 30), (tip, c["y"])), fill="#ffffff")
            _play_pause(draw, c["play"], c["y"], 1, "#ffffff")
        return image
    layout = TURNTABLE
    if key == "deck":
        d = layout["deck"]
        shadow, sd = _canvas()
        sd.rounded_rectangle((d["x"], d["y"] + 18, d["x"] + d["width"], d["y"] + 18 + d["height"]), radius=d["radius"],
                             fill=(0, 0, 0, 46))
        image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(20)))
        deck = _diagonal_gradient(d["width"], d["height"], (220, 221, 223), (185, 187, 190))
        mask = Image.new("L", deck.size)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, d["width"] - 1, d["height"] - 1), radius=d["radius"], fill=255)
        deck.putalpha(mask)
        image.alpha_composite(deck, (d["x"], d["y"]))
        draw = ImageDraw.Draw(image, "RGBA")   # "RGBA" blends translucent ink instead of replacing pixels
        draw.rounded_rectangle((d["x"], d["y"], d["x"] + d["width"], d["y"] + d["height"]), radius=d["radius"],
                               outline=(0, 0, 0, 20), width=2)
        platter = layout["platter"]
        ring = _diagonal_gradient(platter["ring"] * 2, platter["ring"] * 2, (198, 200, 203), (143, 145, 148))
        ring_mask = Image.new("L", ring.size)
        ImageDraw.Draw(ring_mask).ellipse((0, 0, ring.size[0] - 1, ring.size[1] - 1), fill=255)
        ring.putalpha(ring_mask)
        image.alpha_composite(ring, (platter["cx"] - platter["ring"], platter["cy"] - platter["ring"]))
        # Lever, light and pitch slider.
        draw.ellipse((152 - 18, 830 - 18, 152 + 18, 830 + 18), fill="#44b553")
        draw.rounded_rectangle((136, 864, 168, 956), radius=16, fill="#2b2b2b")
        draw.rounded_rectangle((872, 860, 920, 980), radius=10, fill="#2f2f2f")
        draw.rectangle((880, 900, 911, 921), fill="#5a5a5c")
    elif key == "cover":
        p, l = layout["platter"], layout["label"]
        image.alpha_composite(_vinyl(), (p["cx"] - p["vinyl"], p["cy"] - p["vinyl"]))
        draw = ImageDraw.Draw(image, "RGBA")
        draw.ellipse((p["cx"] - p["rim"], p["cy"] - p["rim"], p["cx"] + p["rim"], p["cy"] + p["rim"]), fill="#1b1b1d")
        art = artwork.resize((l["size"], l["size"]), Image.Resampling.LANCZOS)
        backing = Image.new("RGBA", art.size, (23, 38, 49, 255))
        backing.alpha_composite(art)
        mask = Image.new("L", art.size)
        ImageDraw.Draw(mask).ellipse((0, 0, l["size"] - 1, l["size"] - 1), fill=255)
        image.paste(backing, (l["x"], l["y"]), mask)
    elif key == "arm":
        a = layout["arm"]
        draw.rounded_rectangle((a["pivotX"] - 26, 100, a["pivotX"] + 26, 148), radius=8, fill="#6c6e71")
        points = [(a["pivotX"], a["pivotY"]), (a["pivotX"], a["elbowY"]), (a["headX"], a["headY"])]
        shadow, sd = _canvas()
        sd.line([(x, y + 6) for x, y in points], fill=(0, 0, 0, 77), width=16, joint="curve")
        image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(5)))
        draw = ImageDraw.Draw(image, "RGBA")
        draw.line(points, fill="#a9abae", width=16, joint="curve")
        for x, y in points[1:]:
            draw.ellipse((x - 8, y - 8, x + 8, y + 8), fill="#a9abae")
        head = Image.new("RGBA", (76, 40))
        ImageDraw.Draw(head).rounded_rectangle((0, 0, 75, 39), radius=6, fill="#3a3a3c")
        head = head.rotate(math.degrees(math.pi * 0.18), expand=True, resample=Image.Resampling.BICUBIC)
        image.alpha_composite(head, (round(a["headX"] - head.width / 2), round(a["headY"] - head.height / 2)))
        draw = ImageDraw.Draw(image, "RGBA")
        for radius, color in ((72, "#2c2c2e"), (46, "#9b9da0"), (22, "#c9cbce")):
            draw.ellipse((a["pivotX"] - radius, a["pivotY"] - radius, a["pivotX"] + radius, a["pivotY"] + radius), fill=color)
    elif key == "info":
        t, a = layout["title"], layout["artist"]
        label(draw, (t["x"], t["baseline"]), project.get("title") or "未命名歌曲", text_font(t["size"], True),
              "#141414", t["width"])
        label(draw, (a["x"], a["baseline"]), project.get("artist") or "未填写主播", text_font(a["size"]),
              "#5f5f5f", a["width"])
    elif key == "controls":
        c = layout["controls"]
        draw.ellipse((c["play"] - c["playRadius"], c["y"] - c["playRadius"], c["play"] + c["playRadius"],
                      c["y"] + c["playRadius"]), fill="#151515")
        _play_pause(draw, c["play"], c["y"], .8, "#ffffff")
        draw.rectangle((c["prev"] - 34, c["y"] - 32, c["prev"] - 25, c["y"] + 31), fill="#151515")
        draw.polygon(((c["prev"] + 30, c["y"] - 34), (c["prev"] + 30, c["y"] + 34), (c["prev"] - 22, c["y"])), fill="#151515")
        draw.rectangle((c["next"] + 24, c["y"] - 32, c["next"] + 33, c["y"] + 31), fill="#151515")
        draw.polygon(((c["next"] - 30, c["y"] - 34), (c["next"] - 30, c["y"] + 34), (c["next"] + 22, c["y"])), fill="#151515")
    return image


def progress_layer(theme: str) -> Image.Image:
    """Static progress track (the moving fill and the times are ASS)."""
    image, draw = _canvas()
    if theme == "immersive-lyrics":
        g = IMMERSIVE["progress"]
        draw.rounded_rectangle((g["x"], g["y"], g["x"] + g["width"] - 1, g["y"] + g["height"] - 1),
                               radius=g["height"] // 2, fill=(255, 255, 255, 56))
    else:
        g = TURNTABLE["progress"]
        draw.rectangle((g["x"], g["y"], g["x"] + g["width"] - 1, g["y"] + g["height"] - 1), fill="#cfcfcf")
    return image


def _diagonal_gradient(width: int, height: int, start, end) -> Image.Image:
    small = Image.new("RGB", (64, 64))
    for y in range(64):
        for x in range(64):
            small.putpixel((x, y), _mix(start, end, (x + y) / 126))
    return small.resize((width, height), Image.Resampling.BILINEAR).convert("RGBA")


@lru_cache(maxsize=1)
def _vinyl() -> Image.Image:
    r = TURNTABLE["platter"]["vinyl"]
    disc = Image.new("RGBA", (r * 2, r * 2))
    draw = ImageDraw.Draw(disc)
    draw.ellipse((0, 0, r * 2 - 1, r * 2 - 1), fill="#121214")
    # Grooves go on their own layer: ImageDraw replaces pixels, it does not blend,
    # so faint outlines drawn on the disc itself would punch see-through rings.
    grooves = Image.new("RGBA", disc.size)
    groove_draw = ImageDraw.Draw(grooves)
    for radius in range(222, r - 6, 6):
        alpha = round(255 * (.07 if radius % 30 == 0 else .03))
        groove_draw.ellipse((r - radius, r - radius, r + radius, r + radius), outline=(255, 255, 255, alpha), width=1)
    return Image.alpha_composite(disc, grooves)
