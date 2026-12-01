"""Portrait (1080x1920) themes 沉浸歌词 and 唱机: still layers and lyric motion for export.

Mirrors web/js/lib/portrait-themes.js (geometry, scrolling, word fill) and
web/js/app/render-portrait.js (drawing). Change both sides together.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import ImageChops, Image, ImageColor, ImageDraw, ImageFilter, ImageOps

from . import hydrogen

WIDTH, HEIGHT = 1080, 1920
THEMES = ("immersive-lyrics", "turntable-player")
SANS = "Microsoft YaHei"

# Fixed artwork of 唱机 (the deck, record and arm move / scale as whole elements).
TURNTABLE = {
    "deck": {"x": 83, "y": 130, "width": 914, "height": 880, "radius": 46},
    "platter": {"cx": 540, "cy": 567, "ring": 384, "vinyl": 356, "rim": 212},
    "label": {"cx": 540, "cy": 567, "radius": 200, "x": 340, "y": 367, "size": 400},
    "arm": {"pivotX": 884, "pivotY": 282, "elbowY": 770, "headX": 800, "headY": 900},
}
COVER_RADIUS = 14   # 沉浸歌词 cover corners
MAX_ROWS = 3


def is_portrait(theme: str) -> bool:
    return theme in THEMES


def ease(value: float) -> float:
    return 1 - (1 - max(0.0, min(1.0, value))) ** 3


# ---------------------------------------------------------------- geometry ----
# Mirrors infoLayout / lyricFrame / progressLayout / controlsLayout / footerLayout in
# portrait-themes.js. `box` is (x, y, width, height) of the element's layout area.

def info_layout(theme: str, box, sizes: dict) -> dict:
    x, y, w, _ = box
    gap = 41 if theme == "turntable-player" else 20
    title = y + 10 + sizes["title"]
    return {"x": x, "width": w, "title_baseline": title, "artist_baseline": title + gap + sizes["artist"]}


def lyric_frame(theme: str, box, sizes: dict, options: dict | None = None) -> dict:
    x, y, w, h = box
    main, translation = sizes["main"], sizes["translation"]
    if theme == "turntable-player":
        baseline = y + 19 + main
        return {"x": x, "width": w, "baseline": baseline, "size": main,
                "translationBaseline": baseline + main * 29 / 46 + translation, "translationSize": translation}
    options = options or {}
    zoom = options.get("activeScale", 100) / 100
    spacing = options.get("lineSpacing", 100) / 100
    active = main * zoom
    return {"x": x + 20, "width": max(0, w - 40), "clipTop": y, "clipBottom": y + h, "focus": y + h * 200 / 1080,
            "size": main, "activeSize": active, "row": active * 96 / 76, "ascent": active * 80 / 76,
            "maxRows": MAX_ROWS, "translationSize": translation, "translationRow": translation * 54 / 38,
            "translationOffset": translation * 44 / 38, "gap": main * 64 / 76 * spacing, "fade": min(160, h / 4)}


def progress_layout(theme: str, box, sizes: dict) -> dict:
    x, y, w, _ = box
    if theme == "turntable-player":
        top = y + 30
        return {"x": x + 12, "width": max(0, w - 24), "y": top, "height": 4, "knob": 12,
                "timeBaseline": top + 4 + 32 + max(sizes["current"], sizes["total"]),
                "currentSize": sizes["current"], "endSize": sizes["total"]}
    top = y + 40
    return {"x": x, "width": w, "y": top, "height": 10, "knob": 0,
            "timeBaseline": top + 10 + 22 + max(sizes["current"], sizes["remaining"]),
            "currentSize": sizes["current"], "endSize": sizes["remaining"]}


def controls_layout(theme: str, box) -> dict:
    x, y, w, h = box
    turntable = theme == "turntable-player"
    scale = min(w / 640, h / (184 if turntable else 130))
    play, spread = x + w / 2, (222 if turntable else 250) * w / 640
    return {"y": y + h / 2, "prev": play - spread, "play": play, "next": play + spread, "scale": scale,
            "playRadius": 92 * scale}


def footer_layout(box, size: float) -> dict:
    x, y, w, _ = box
    return {"right": x + w, "baseline": y + 10 + size, "width": w}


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


def immersive_blocks(lines, parse_time, measure_main, measure_translation, frame: dict):
    offset, blocks = 0, []
    for index, line in enumerate(lines):
        rows = hydrogen.wrap_text(line.get("text") or "（空白歌词）", measure_main, frame["width"], frame["maxRows"])
        translation = hydrogen.wrap_text(line.get("translation"), measure_translation, frame["width"], 1)[0] \
            if line.get("translation") else ""
        height = len(rows) * frame["row"] + (frame["translationRow"] if translation else 0)
        blocks.append({"index": index, "time": parse_time(line.get("time", 0)), "rows": rows,
                       "translation": translation, "height": height, "offset": offset})
        offset += height + frame["gap"]
    return blocks


CROSSFADE = 0.3   # seconds the brightness / blur of lines take to change after a new line starts


def dim_alpha(distance: int) -> float:
    return 0.3 if distance < 0 else max(0.28, 0.5 - 0.06 * (distance - 1))


def dim_blur(distance: int) -> float:
    return 5 if distance < 0 else min(10, 2 + 2.5 * (distance - 1))


def line_state(index: int, selected: int) -> dict:
    if index == selected:
        return {"active": 1.0, "alpha": dim_alpha(1), "blur": 0.0}
    distance = index + 1 if selected < 0 else index - selected
    return {"active": 0.0, "alpha": dim_alpha(distance), "blur": dim_blur(distance)}


def immersive_layout(blocks, seconds: float, duration: float, frame: dict) -> dict:
    """Mirror of immersiveLayout (portrait-themes.js): scroll, cross-fade, word fill."""
    selected, previous, start, origin, target = -1, -1, 0.0, 0.0, 0.0
    for block in blocks:
        if block["time"] > seconds + 0.02:
            break
        origin += (target - origin) * ease((block["time"] - start) / 0.3)
        target, start, previous, selected = block["offset"], block["time"], selected, block["index"]
    anchor = origin + (target - origin) * ease((seconds - start) / 0.3)
    mixing = 1.0 if selected < 0 else ease((seconds - start) / CROSSFADE)
    times = [block["time"] for block in blocks]
    visible = []
    for block in blocks:
        top = frame["focus"] + block["offset"] - anchor
        if top + block["height"] <= frame["clipTop"] or top >= frame["clipBottom"]:
            continue
        center = top + block["height"] / 2
        edge = max(0.0, min(1.0, (center - frame["clipTop"]) / frame["fade"], (frame["clipBottom"] - center) / frame["fade"]))
        before, after = line_state(block["index"], previous), line_state(block["index"], selected)
        lerp = lambda key: before[key] + (after[key] - before[key]) * mixing
        index = block["index"]
        fill = (line_fill(times, index, seconds, duration) if index == selected else 1.0) if index <= selected else 0.0
        visible.append({**block, "top": top, "edge": edge, "active": lerp("active"), "dimAlpha": lerp("alpha"),
                        "blur": lerp("blur"), "current": index == selected, "fill": fill})
    return {"selected": selected, "anchor": anchor, "blocks": visible}


def lyrics_mask(frame: dict) -> Image.Image:
    """Opacity of the dim lyric layer: feathered at the top / bottom of the lyric area (lyricsMask)."""
    column = Image.new("L", (1, HEIGHT))
    for y in range(HEIGHT):
        centre = y + 0.5
        if frame["clipTop"] <= centre < frame["clipBottom"]:
            value = min(1.0, (centre - frame["clipTop"]) / frame["fade"], (frame["clipBottom"] - centre) / frame["fade"])
            column.putpixel((0, y), round(255 * max(0.0, value)))
    return column.resize((WIDTH, HEIGHT), Image.Resampling.NEAREST)


# ---- 沉浸歌词 background: slowly flowing colour field (fluidColor in portrait-themes.js) ----
FLUID_BLOBS = [
    {"color": 0, "cx": 0.2, "ax": 0.18, "fx": 0.21, "px": 0, "cy": 0.15, "ay": 0.1, "fy": 0.17, "py": 0, "r": 0.38, "k": 2.2},
    {"color": 1, "cx": 0.8, "ax": 0.16, "fx": 0.13, "px": 1, "cy": 0.5, "ay": 0.14, "fy": 0.11, "py": 0.5, "r": 0.42, "k": 2},
    {"color": 2, "cx": 0.3, "ax": 0.2, "fx": 0.09, "px": 2, "cy": 0.88, "ay": 0.08, "fy": 0.19, "py": 1, "r": 0.4, "k": 2.2},
    {"color": 1, "cx": 0.25, "ax": 0.12, "fx": 0.16, "px": 3, "cy": 0.55, "ay": 0.16, "fy": 0.07, "py": 2, "r": 0.3, "k": 1.2},
]
FLUID_SHADE = 0.82
FLUID_SIZE = (45, 80)   # 1/24 size: the field has no fine detail
FLUID_FPS = 15


def immersive_colors(project: dict) -> list[tuple]:
    return [_rgb(c) for c in hydrogen.display_colors({**project, "hydrogenAppearance": "dark"})]


def fluid_color(colors, u: float, v: float, t: float) -> list[float]:
    base = [(colors[0][i] + colors[2][i]) / 2 * 0.7 for i in range(3)]
    total, weights = list(base), 1.0
    for blob in FLUID_BLOBS:
        x = blob["cx"] + blob["ax"] * math.sin(blob["fx"] * t + blob["px"])
        y = blob["cy"] + blob["ay"] * math.cos(blob["fy"] * t + blob["py"])
        dx, dy = (u - x) * WIDTH / HEIGHT, v - y
        weight = blob["k"] * math.exp(-(dx * dx + dy * dy) / (blob["r"] ** 2))
        weights += weight
        for i in range(3):
            total[i] += weight * colors[blob["color"]][i]
    return [value / weights * FLUID_SHADE for value in total]


def fluid_geq(colors, flowing: bool) -> str:
    """FFmpeg geq filter computing fluid_color on a 16-bit frame of FLUID_SIZE (X, Y, W, H, T)."""
    t = "T" if flowing else "0"
    weights = []
    for i, blob in enumerate(FLUID_BLOBS, start=1):
        x = f"({blob['cx']}+{blob['ax']}*sin({blob['fx']}*{t}+{blob['px']}))"
        y = f"({blob['cy']}+{blob['ay']}*cos({blob['fy']}*{t}+{blob['py']}))"
        dx = f"(((X+0.5)/W-{x})*{WIDTH / HEIGHT:.6f})"
        dy = f"((Y+0.5)/H-{y})"
        weights.append(f"st({i},{blob['k']}*exp(-({dx}*{dx}+{dy}*{dy})/{blob['r'] ** 2:.6f}))")
    prefix = ";".join(weights) + ";"
    total = "(1+" + "+".join(f"ld({i})" for i in range(1, len(FLUID_BLOBS) + 1)) + ")"
    scale = 65535 / 255 * FLUID_SHADE
    planes = {}
    for channel, name in ((0, "r"), (1, "g"), (2, "b")):
        base = (colors[0][channel] + colors[2][channel]) / 2 * 0.7
        mix = "+".join(f"ld({i})*{colors[blob['color']][channel]}" for i, blob in enumerate(FLUID_BLOBS, start=1))
        planes[name] = f"{prefix}({base:.4f}+{mix})/{total}*{scale:.6f}"
    return "geq=" + ":".join(f"{name}='{expression}'" for name, expression in planes.items())


def backdrop_blur(project: dict) -> int:
    """沉浸歌词 background blur in px at full size (0-200, default 80); see backdropBlur."""
    try:
        value = float(project.get("immersiveBackdropBlur", 80))
    except (TypeError, ValueError):
        return 80
    return max(0, min(200, round(value))) if math.isfinite(value) else 80


def dim_tint(colors) -> tuple:
    """Colour of non-current lyrics: the background's middle colour, lifted towards white."""
    return tuple(round(value + (255 - value) * 0.62) for value in colors[1][:3])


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
        # The colour field itself is computed by FFmpeg in 16 bits (fluid_geq); this layer only
        # holds the blurred cover on top of it, darkened like the field, with a faint dither.
        image = Image.new("RGBA", (WIDTH, HEIGHT))
        if cover is not None and not use_video:
            # Blurred at half size by blur / 2, like the preview (the video backdrop is FFmpeg's).
            blur = backdrop_blur(project)
            small = ImageOps.fit(cover.convert("RGB"), (WIDTH // 2, HEIGHT // 2), Image.Resampling.LANCZOS)
            if blur:
                small = small.filter(ImageFilter.GaussianBlur(blur / 2))
            blurred = small.resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)
            blurred = blurred.point(lambda value: value * FLUID_SHADE)
            noise = Image.effect_noise((WIDTH, HEIGHT), 0.7).point(lambda value: 128 + round((value - 128)))
            blurred = Image.merge("RGB", [ImageChops.add(band, noise, 1, -128) for band in blurred.split()])
            blurred.putalpha(round(255 * .45))
            image = blurred
        return image
    tint = _mix(_rgb(hydrogen.normalize_settings(project)["hydrogenBackgroundColors"][2]), (255, 255, 255), .5)
    return _vertical_gradient([(0, (247, 247, 248)), (.5, (242, 241, 240)), (1, tint)])


def _canvas():
    image = Image.new("RGBA", (WIDTH, HEIGHT))
    return image, ImageDraw.Draw(image, "RGBA")


def area_cover(artwork, width, height, radius: int) -> Image.Image:
    """Cover for a width x height area: centre of the square picture, rounded corners."""
    width, height = max(1, round(width)), max(1, round(height))
    side = max(width, height)
    square = Image.new("RGBA", (side, side), (23, 38, 49, 255))
    square.alpha_composite(artwork.resize((side, side), Image.Resampling.LANCZOS))
    left, top = (side - width) // 2, (side - height) // 2
    art = square.crop((left, top, left + width, top + height))
    mask = Image.new("L", (width, height))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    art.putalpha(mask)
    return art


def _play_pause(draw, x, y, scale, color, playing=True):
    """The export plays, so it shows the pause symbol (as the preview does while playing)."""
    if playing:
        for left in (x - 30 * scale, x + 8 * scale):
            draw.rounded_rectangle((left, y - 44 * scale, left + 22 * scale, y + 44 * scale), radius=5 * scale, fill=color)
    else:
        draw.polygon(((x - 34 * scale, y - 46 * scale), (x - 34 * scale, y + 46 * scale), (x + 46 * scale, y)), fill=color)


def paint(theme: str, key: str, project: dict, artwork, box, sizes, text_font, label) -> Image.Image:
    """One still layer of a portrait theme (lyrics / progress fill / times come from ASS).

    box(key) -> (x, y, w, h) of an element's area; sizes(key) -> {text: px};
    text_font(key, text, bold) -> Pillow font in the element's chosen family.
    """
    image, draw = _canvas()
    immersive = theme == "immersive-lyrics"
    if key == "info":
        g = info_layout(theme, box("info"), sizes("info"))
        colors = ((255, 255, 255, 242), (255, 255, 255, 153)) if immersive else ("#141414", "#5f5f5f")
        label(draw, (g["x"], g["title_baseline"]), project.get("title") or "未命名歌曲", text_font("info", "title", True),
              colors[0], g["width"])
        label(draw, (g["x"], g["artist_baseline"]), project.get("artist") or "未填写主播", text_font("info", "artist"),
              colors[1], g["width"])
        return image
    if key == "footer":
        if project.get("footer"):
            g = footer_layout(box("footer"), sizes("footer")["footer"])
            label(draw, (g["right"], g["baseline"]), project["footer"], text_font("footer", "footer"),
                  (255, 255, 255, 140) if immersive else "#8a8a8a", g["width"], anchor="rs")
        return image
    if key == "controls":
        c = controls_layout(theme, box("controls"))
        k, cy = c["scale"], c["y"]
        if immersive:
            for x, direction in ((c["prev"], -1), (c["next"], 1)):
                for shift in (0, 52):
                    tip, back = x + direction * (52 - shift) * k, x - direction * shift * k
                    draw.polygon(((back, cy - 30 * k), (back, cy + 30 * k), (tip, cy)), fill="#ffffff")
            _play_pause(draw, c["play"], cy, k, "#ffffff")
        else:
            r = c["playRadius"]
            draw.ellipse((c["play"] - r, cy - r, c["play"] + r, cy + r), fill="#151515")
            _play_pause(draw, c["play"], cy, .8 * k, "#ffffff")
            prev, nxt = c["prev"], c["next"]
            draw.rectangle((prev - 34 * k, cy - 32 * k, prev - 24 * k - 1, cy + 32 * k - 1), fill="#151515")
            draw.polygon(((prev + 30 * k, cy - 34 * k), (prev + 30 * k, cy + 34 * k), (prev - 22 * k, cy)), fill="#151515")
            draw.rectangle((nxt + 24 * k, cy - 32 * k, nxt + 34 * k - 1, cy + 32 * k - 1), fill="#151515")
            draw.polygon(((nxt - 30 * k, cy - 34 * k), (nxt - 30 * k, cy + 34 * k), (nxt + 22 * k, cy)), fill="#151515")
        return image
    if immersive:
        if key == "cover":
            x, y, w, h = (round(v) for v in box("cover"))
            shadow, sd = _canvas()
            sd.rounded_rectangle((x, y + 8, x + w, y + 8 + h), radius=COVER_RADIUS, fill=(0, 0, 0, 90))
            image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)))
            image.alpha_composite(area_cover(artwork, w, h, COVER_RADIUS), (x, y))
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
    return image


def progress_layer(theme: str, box, sizes: dict) -> Image.Image:
    """Static progress track (the moving fill and the times are ASS)."""
    image, draw = _canvas()
    g = progress_layout(theme, box, sizes)
    if g["width"] <= 0:
        return image
    if theme == "immersive-lyrics":
        draw.rounded_rectangle((g["x"], g["y"], g["x"] + g["width"] - 1, g["y"] + g["height"] - 1),
                               radius=g["height"] // 2, fill=(255, 255, 255, 56))
    else:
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
