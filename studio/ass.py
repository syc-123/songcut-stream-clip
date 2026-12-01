"""Timed ASS overlays: lyrics and progress animated by libass inside FFmpeg."""

from __future__ import annotations

import bisect
import math
import re
from functools import lru_cache
from pathlib import Path

from .common import PALETTES, family_font, fit_text, font_face, font, format_time, parse_time, scroll_center_index, theme_of
from .layers import flow_progress_geometry, group_box, group_font, group_option, group_size, normalize_layout
from . import hydrogen, center_record, portrait
from .common import canvas_size


ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,30,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def escape_ass(value: str) -> str:
    """Keep user text literal inside an ASS Dialogue event."""
    return (str(value).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
            .replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N"))


def _clock(centiseconds: int) -> str:
    centiseconds = max(0, centiseconds)
    hours, remainder = divmod(centiseconds, 360000)
    minutes, remainder = divmod(remainder, 6000)
    seconds, fraction = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{fraction:02d}"


def _ass_color(value) -> str:
    if isinstance(value, str):
        value = value.lstrip("#")
        red, green, blue = (int(value[index:index + 2], 16) for index in (0, 2, 4))
    else:
        red, green, blue = value[:3]
    return f"&H{blue:02X}{green:02X}{red:02X}&"


def _event(events: list[str], start_cs: int, end_cs: int, text: str, layer: int = 2) -> None:
    if end_cs <= start_cs:
        return
    events.append(f"Dialogue: {layer},{_clock(start_cs)},{_clock(end_cs)},Default,,0,0,0,,{text}")


def _label(events: list[str], start_cs: int, end_cs: int, value: str, x: int, y: int,
           size: int, color, alpha: float = 1, *, bold: bool = False, font_name: str = "Microsoft YaHei",
           alignment: int = 7, layer: int = 2, blur: float = 0, clip=None, scale: float = 1) -> None:
    if not value or alpha <= 0:
        return
    inverse_alpha = round((1 - min(1, max(0, alpha))) * 255)
    tags = (f"\\an{alignment}\\pos({x},{y})\\fn{font_name}\\fs{size}"
            f"\\b{1 if bold else 0}\\c{_ass_color(color)}\\alpha&H{inverse_alpha:02X}&")
    if blur > 0:
        tags += f"\\blur{blur:.2f}"
    if clip:
        tags += "\\clip(" + ",".join(str(v) for v in clip) + ")"
    if scale != 1:
        tags += f"\\fscx{scale*100:.2f}\\fscy{scale*100:.2f}"
    _event(events, start_cs, end_cs, "{" + tags + "}" + escape_ass(value), layer)


def _rect(events: list[str], start_cs: int, end_cs: int, x: int, y: int,
          width: int, height: int, color, alpha: float = 1, layer: int = 1, clip=None, blur: float = 0) -> None:
    if width <= 0 or height <= 0 or alpha <= 0:
        return
    inverse_alpha = round((1 - min(1, max(0, alpha))) * 255)
    tags = f"\\an7\\pos({x},{y})\\c{_ass_color(color)}\\alpha&H{inverse_alpha:02X}&\\p1"
    if clip:
        tags += "\\clip(" + ",".join(str(v) for v in clip) + ")"
    if blur > 0:
        tags += f"\\blur{blur:.2f}"
    shape = f"m 0 0 l {width} 0 {width} {height} 0 {height}"
    _event(events, start_cs, end_cs, "{" + tags + "}" + shape + "{\\p0}", layer)


@lru_cache(maxsize=8)
def _font_em(key: str) -> tuple[float, float]:
    """(ascent, ascent + descent) of a font, in em."""
    ascent, descent = font(key, 1000).getmetrics()
    return ascent / 1000, (ascent + descent) / 1000


@lru_cache(maxsize=32)
def _family_em(family: str, bold: bool, fallback: str) -> tuple[float, float]:
    """Like _font_em for a chosen font family (the theme font when it is not installed)."""
    ascent, descent = family_font(family, 1000, bold, fallback).getmetrics()
    return ascent / 1000, (ascent + descent) / 1000


def ass_size(px: float, key: str = "sans") -> float:
    """ASS font size for a canvas font of `px` pixels.

    The canvas (and Pillow) size a font by its em; libass sizes it by its full line
    height (ascent + descent): about 1.32 em for Microsoft YaHei, 1.45 em for Noto CJK.
    """
    return round(px * _font_em(key)[1], 2)


def _text(events: list[str], start_cs: int, end_cs: int, value: str, x: float, baseline: float, px: float,
          color, alpha: float = 1, *, bold: bool = False, key: str = "sans", font_name: str = "Microsoft YaHei",
          family: str | None = None, right: bool = False, layer: int = 2, blur: float = 0, clip=None) -> None:
    """Place text like canvas fillText: (x, baseline) with a px font, left or right aligned.

    `family` selects a user-chosen font (流光播放器 free layout); its metrics set the size.
    """
    ascent, height = _family_em(family, bold, key) if family else _font_em(key)
    top = round(baseline - px * ascent, 2)
    # A font chosen on another computer may be missing here: use the theme font, like the preview.
    name = family if family and font_face(family) else font_name
    if family and not font_face(family) and key == "time":
        name = "Consolas"
    _label(events, start_cs, end_cs, value, x, top, round(px * height, 2), color, alpha, bold=bold,
           font_name=name, alignment=9 if right else 7, layer=layer, blur=blur, clip=clip)


# Lyric colours as (colour, alpha). They mirror the preview:
# web/js/app/render-flow.js, render-vinyl.js and backgrounds.js (createGroupContrast).
FLOW_LYRICS = {"active": ("#fffaf7", 1), "idle": ("#fff8f5", .72),
               "active_translation": ("#fff8f5", .82), "idle_translation": ("#fff8f5", .5)}
VINYL_LYRICS = {"active": ("#fffaf4", 1), "idle": ("#d1dded", 1),
                "active_translation": ("#f0e3cf", 1), "idle_translation": ("#b9cbe1", 1)}
CONTRAST_LYRICS = {"active": ((255, 250, 247), (21, 28, 36), 1), "idle": ((255, 248, 245), (32, 42, 53), .72),
                   "active_translation": ((255, 248, 245), (37, 49, 62), .82),
                   "idle_translation": ((255, 248, 245), (52, 65, 77), .5)}


def contrast_colors(amount: float) -> dict:
    """Lyric colours over a dynamic background: 0 = light text, 1 = dark text."""
    return {key: (tuple(round(a + (b - a) * amount) for a, b in zip(light, dark)), alpha)
            for key, (light, dark, alpha) in CONTRAST_LYRICS.items()}


def _add_progress(events: list[str], duration_cs: int, duration: float, theme: str, colors: dict,
                  project: dict | None = None) -> None:
    total_ms = round(duration * 1000)
    if theme == "center-record":
        for y,height,blur,alpha in [(1073,12,14,.55),(1077,3,2,.9)]:
            inverse_alpha=round((1-alpha)*255)
            tags=(f"\\an7\\pos(0,{y})\\c{_ass_color(colors['progress'])}\\alpha&H{inverse_alpha:02X}&"
                  f"\\blur{blur}\\fscx0\\t(0,{total_ms},\\fscx100)\\p1")
            _event(events,0,duration_cs,"{"+tags+"}"+f"m 0 0 l 1920 0 1920 {height} 0 {height}"+"{\\p0}",3)
        return
    if theme == "flow-player":
        _add_flow_progress(events, duration_cs, duration, project, colors)
        return
    # (x, y, width, height, colour, alpha) of each bar that grows with playback.
    if theme == "vinyl-player":
        bars = [(110, 946, 1700, 3, colors["progress"], 1)]
    else:  # hydrogen-player
        bars = [(79, 725, 418, 15, colors["progress"], 1)]
    for x, y, width, height, color, alpha in bars:
        tags = (f"\\an7\\pos({x},{y})\\c{_ass_color(color)}\\alpha&H{round((1 - alpha) * 255):02X}&"
                f"\\fscx0\\t(0,{total_ms},\\fscx100)\\p1")
        _event(events, 0, duration_cs, "{" + tags + "}" + f"m 0 0 l {width} 0 {width} {height} 0 {height}" + "{\\p0}", 3)
    # Knob that travels with the bar: (start x, end x, top y, diameter, colour, alpha).
    knob = {"vinyl-player": (103, 1803, 940, 14, colors["progress"], 1)}.get(theme)
    if knob:
        x0, x1, y, d, color, alpha = knob
        r = d / 2
        circle = f"m {r:g} 0 b {r*1.5:g} 0 {d:g} {r*.5:g} {d:g} {r:g} b {d:g} {r*1.5:g} {r*1.5:g} {d:g} {r:g} {d:g} " \
                 f"b {r*.5:g} {d:g} 0 {r*1.5:g} 0 {r:g} b 0 {r*.5:g} {r*.5:g} 0 {r:g} 0"
        tags = (f"\\an7\\move({x0},{y},{x1},{y},0,{total_ms})\\c{_ass_color(color)}"
                f"\\alpha&H{round((1 - alpha) * 255):02X}&\\p1")
        _event(events, 0, duration_cs, "{" + tags + "}" + circle + "{\\p0}", 4)
    for second in range(math.ceil(duration)):
        start_cs = second * 100
        end_cs = min(duration_cs, (second + 1) * 100)
        if theme == "vinyl-player":
            time_style = dict(key="time", font_name="Consolas", bold=True, layer=3)
            _text(events, start_cs, end_cs, format_time(second), 110, 922, 20, "#eef6ff", .83, **time_style)
            _text(events, start_cs, end_cs, format_time(duration), 1810, 922, 20, "#eef6ff", .83,
                  right=True, **time_style)
        else:  # hydrogen-player (positions tuned for Consolas on Windows)
            _label(events, start_cs, end_cs, format_time(second), 78, 693, 21, colors["progress"],
                   font_name="Consolas", layer=3, bold=True)
            _label(events, start_cs, end_cs, format_time(duration), 498, 693, 21, colors["progress"],
                   font_name="Consolas", alignment=9, layer=3, bold=True)


def _knob_shape(d: float) -> str:
    r = d / 2
    return (f"m {r:g} 0 b {r*1.5:g} 0 {d:g} {r*.5:g} {d:g} {r:g} b {d:g} {r*1.5:g} {r*1.5:g} {d:g} {r:g} {d:g} "
            f"b {r*.5:g} {d:g} 0 {r*1.5:g} 0 {r:g} b 0 {r*.5:g} {r*.5:g} 0 {r:g} 0")


def _box_clip(box) -> tuple:
    x, y, w, h = box
    return (round(x), round(y), round(x + w), round(y + h))


def _add_flow_progress(events: list[str], duration_cs: int, duration: float, project: dict, colors: dict) -> None:
    """流光播放器 progress: the growing bar and the times inside the element area (see render-flow.js)."""
    layout = normalize_layout(project)
    box = group_box(project, "progress", layout)
    current, remaining_px = (group_size(project, "progress", key, layout) for key in ("current", "remaining"))
    family = group_font(project, "progress", layout)
    g = flow_progress_geometry(box, current, remaining_px)
    clip = _box_clip(box)
    total_ms = round(duration * 1000)
    clip_tag = "\\clip(" + ",".join(map(str, clip)) + ")"
    tags = (f"\\an7\\pos({g['left']:g},{g['bar']:g})\\c&HFFFFFF&\\alpha&H{round(.04 * 255):02X}&"
            f"\\fscx0\\t(0,{total_ms},\\fscx100){clip_tag}\\p1")
    width = g["bar_width"]
    _event(events, 0, duration_cs, "{" + tags + "}" + f"m 0 0 l {width:g} 0 {width:g} 3 0 3" + "{\\p0}", 3)
    style = dict(key="time", family=family, bold=True, layer=3, clip=clip)
    for second in range(math.ceil(duration)):
        _text(events, second * 100, min(duration_cs, (second + 1) * 100), format_time(second),
              g["left"], g["time_baseline"], current, colors["muted"], **style)
    # Remaining time counts down like the preview: floor(duration - t) seconds.
    for remaining in range(math.floor(duration) + 1):
        start_cs = max(0, round((duration - remaining - 1) * 100))
        end_cs = min(duration_cs, round((duration - remaining) * 100))
        _text(events, start_cs, end_cs, "−" + format_time(remaining), g["right"], g["time_baseline"], remaining_px,
              colors["muted"], right=True, **style)


def _flow_lyrics_frame(project: dict) -> dict:
    """Area, font and sizes of the 歌词与翻译 element (mirrors the lyrics group in render-flow.js)."""
    layout = normalize_layout(project)
    x, y, w, h = group_box(project, "lyrics", layout)
    # Sizes are for the other lines; the current line is enlarged by 当前歌词放大 (%).
    # 行间距 (%) multiplies the default line distance, which follows the text size.
    zoom = group_option(project, "lyrics", "activeScale", layout) / 100
    line_spacing = group_option(project, "lyrics", "lineSpacing", layout) / 100
    main = group_size(project, "lyrics", "main", layout)
    translation = group_size(project, "lyrics", "translation", layout)
    return {"x": x + 75, "center": y + h / 2 - 20, "width": max(0, w - 235), "main": main, "zoom": zoom,
            "translation": translation, "spacing": 148 * main * zoom / 39 * line_spacing,
            "gap": 17 * main * zoom / 39 + translation * zoom,
            "family": group_font(project, "lyrics", layout), "clip": _box_clip((x, y, w, h))}


def _add_player_lyrics(events: list[str], start_cs: int, end_cs: int, lyrics: list[dict],
                       times: list[float], seconds: float, colors: dict, scrolling: bool, frame: dict) -> None:
    """流光播放器 lyrics; mirrors the "lyrics" group in render-flow.js."""
    selected = max(0, bisect.bisect_right(times, seconds + 0.02) - 1)
    center = scroll_center_index(lyrics, seconds) if scrolling else float(selected)
    active_progress = max(0.0, min(1.0, center - selected + 1)) if scrolling and selected > 0 else 1.0
    family, clip = frame["family"], frame["clip"]
    for index in range(max(0, math.floor(center) - 3), min(len(lyrics), math.floor(center) + 4)):
        line = lyrics[index]
        y = frame["center"] + (index - center) * frame["spacing"]
        active = index == selected
        distance = abs(index - center)
        opacity = active_progress if active else max(.13, 1 - distance * .25)
        blur = 0 if active else min(5, distance * 1.35)
        px = frame["main"] * (frame["zoom"] if active else 1)
        color, alpha = colors["active" if active else "idle"]
        content = fit_text(line.get("text") or "（空白歌词）", family_font(family, max(1, round(px)), True), frame["width"])
        _text(events, start_cs, end_cs, content, frame["x"], y, px, color, alpha * opacity, bold=True, blur=blur,
              family=family, clip=clip)
        if line.get("translation"):
            px = frame["translation"] * (frame["zoom"] if active else 1)
            color, alpha = colors["active_translation" if active else "idle_translation"]
            translation = fit_text(line["translation"], family_font(family, max(1, round(px))), frame["width"])
            _text(events, start_cs, end_cs, translation, frame["x"] + 2, y + frame["gap"], px, color,
                  alpha * opacity, blur=blur, family=family, clip=clip)


def _add_vinyl_lyrics(events: list[str], start_cs: int, end_cs: int, lyrics: list[dict],
                      times: list[float], seconds: float, colors: dict, scrolling: bool) -> None:
    """黑胶歌词 lyrics; mirrors the "lyrics" group in render-vinyl.js."""
    selected = max(0, bisect.bisect_right(times, seconds + .02) - 1)
    center = scroll_center_index(lyrics, seconds) if scrolling else float(selected)
    first = math.floor(center)
    fraction = center - first
    for offset in range(-3, 4):
        index = first + offset
        if not 0 <= index < len(lyrics):
            continue
        y = 555 + (offset - fraction) * 88
        if not 300 <= y <= 817:
            continue
        active = index == selected
        edge = max(0.0, min(1.0, (y - 300) / 85, (817 - y) / 85))
        entering = max(0.0, min(1.0, center - selected + 1)) if active and scrolling and selected > 0 else 1.0
        opacity = edge * (entering if active else max(.16, .52 - abs(index - center) * .1))
        px = 36 if active else 29
        line = lyrics[index]
        color, alpha = colors["active" if active else "idle"]
        content = fit_text(line.get("text") or "（空白歌词）", font("sans_bold" if active else "sans", px), 650)
        _text(events, start_cs, end_cs, content, 1058, y, px, color, alpha * opacity, bold=active,
              key="sans_bold" if active else "sans")
        if line.get("translation"):
            color, alpha = colors["active_translation" if active else "idle_translation"]
            translation = fit_text(line["translation"], font("sans", 20), 650)
            _text(events, start_cs, end_cs, translation, 1060, y + 30, 20, color, alpha * opacity)


def _add_hydrogen_lyrics(events, start_cs, end_cs, prepared, seconds, scrolling, palette):
    clip = (574, 116, 1868, 1000)
    for row in hydrogen.lyric_layout(prepared, seconds, scrolling)["rows"]:
        top = round(row["top"]-row["lift"])
        fill_width = round(1294 * row["fill"])
        if fill_width > 0:
            depth = row["depth"]
            _rect(events,start_cs,end_cs,574,top+round(10*depth),fill_width,row["height"]-10,
                  "#000000",row["alpha"]*.45*depth,layer=0,clip=clip,blur=8*depth)
            _rect(events,start_cs,end_cs,574,top+row["height"]-10,fill_width,round(3*depth),
                  "#9eabb8",row["alpha"]*depth,clip=clip)
            _rect(events, start_cs, end_cs, 574, top, fill_width, row["height"] - 10,
                  hydrogen.WHITE, row["alpha"], clip=clip)
            _rect(events,start_cs,end_cs,574,top,fill_width,1,"#ffffff",row["alpha"]*depth,clip=clip)
            _rect(events,start_cs,end_cs,574,top+row["height"]-11,fill_width,1,"#7e92a4",row["alpha"]*.35*depth,clip=clip)

        def row_text(dark, text_clip, layer=2):
            for index, line in enumerate(row["main"]):
                y = round(top+10+(index*34-8)*row["scale"],2)
                _label(events, start_cs, end_cs, line, 602, y, ass_size(28, "sans_bold"),
                       "#111820" if dark else palette["idle"], row["alpha"], bold=True, clip=text_clip, layer=layer, blur=row["blur"], scale=row["scale"])
            if row["translation"]:
                y = round(top+10+(len(row["main"])*34-4)*row["scale"],2)
                _label(events, start_cs, end_cs, row["translation"], 602, y, ass_size(18),
                       "#17202a" if dark else palette["sub"], row["alpha"], clip=text_clip, layer=layer, blur=row["blur"], scale=row["scale"])

        row_text(row["fill"] == 1,clip)
        if fill_width > 0 and row["fill"] < 1:
            row_text(True,(574,max(116,top),574+fill_width,min(1000,top+row["height"]-10)),3)


def write_ass(project: dict, duration: float, path: Path, *, only: str | None = None, contrast: list[float] | None = None) -> Path:
    """Write theme-matched timed lyrics and playback indicators as one ASS file."""
    path = Path(path)
    duration_cs = max(1, round(duration * 100))
    theme = theme_of(project)
    width, height = canvas_size(theme)
    header = ASS_HEADER.replace("{width}", str(width)).replace("{height}", str(height))
    if portrait.is_portrait(theme):
        events = []
        if only not in ("lyrics", "lyrics-dim"):
            _add_portrait_progress(events, duration_cs, duration, theme, project)
        if only == "lyrics-dim":   # 沉浸歌词: the non-current lines, a layer of their own
            _add_portrait_lyrics(events, duration_cs, duration, theme, project, layer="dim")
        elif only != "progress":
            _add_portrait_lyrics(events, duration_cs, duration, theme, project)
        path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
        return path
    colors = PALETTES[theme]
    hydrogen_ink = hydrogen.theme_ink(project)
    if theme == "hydrogen-player":
        colors = {**colors,"progress":hydrogen_ink["ink"],"muted":hydrogen_ink["muted"],"empty":hydrogen_ink["muted"]}
    if theme == "center-record":
        colors = {**colors,"progress":center_record.accent(project)}
    lyrics = sorted(project.get("lyrics", []), key=lambda line: parse_time(line.get("time", 0)))
    times = [parse_time(line.get("time", 0)) for line in lyrics]
    scrolling = project.get("lyricDisplay") == "scroll"
    hydrogen_rows = hydrogen.prepare_lyrics(lyrics, parse_time, font) if theme == "hydrogen-player" else []
    events: list[str] = []
    if only != "lyrics":
        _add_progress(events, duration_cs, duration, theme, colors, project)
    if only == "progress":
        path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
        return path
    if not lyrics:
        if theme == "flow-player":
            hint = contrast_colors(contrast[0])["active"] if contrast else (colors["empty"], 1)
            frame = _flow_lyrics_frame(project)
            _text(events, 0, duration_cs, "导入歌词后，会在这里逐句浮现", frame["x"], frame["center"],
                  frame["main"] * frame["zoom"] * 34 / 39, *hint, family=frame["family"], clip=frame["clip"])
        elif theme == "vinyl-player":
            hint = contrast_colors(contrast[0])["active"] if contrast else ("#ecf3ff", .74)
            _text(events, 0, duration_cs, "导入歌词后，会在这里逐句浮现", 1058, 557, 30, *hint)
        elif theme == "hydrogen-player":
            _label(events, 0, duration_cs, "导入歌词后，会在这里逐句显示", 602, 306, ass_size(28), colors["empty"])
    else:
        boundaries = {0, duration_cs}
        if theme in ("flow-player", "vinyl-player") and contrast:
            boundaries.update(range(20, duration_cs, 20))
        for index, value in enumerate(times):
            timestamp = math.ceil(value * 100 - 1e-9) if theme == "center-record" else round(value * 100)
            if 0 < timestamp < duration_cs:
                boundaries.add(timestamp)
            if theme in ("hydrogen-player","center-record") or (scrolling and index > 0):
                for frame in range(1, 19):
                    sample = math.ceil((value + frame / 60) * 100 - 1e-9) if theme == "center-record" else round((value + frame / 60) * 100)
                    if 0 < sample < duration_cs:
                        boundaries.add(sample)
        ordered = sorted(boundaries)
        flow_frame = _flow_lyrics_frame(project) if theme == "flow-player" else None
        for start_cs, end_cs in zip(ordered, ordered[1:]):
            seconds = start_cs / 100
            if theme == "center-record":
                # Positions are tuned for YaHei (canvas uses textBaseline "top").
                for row in center_record.lyric_motion(lyrics,seconds,parse_time):
                    line=row["line"]
                    main=fit_text(line.get("text") or "（空白歌词）",font("sans",31),1400)
                    _label(events,start_cs,end_cs,main,960,round(854+row["offset"],2),ass_size(31),"#ece3e5",row["alpha"],alignment=8)
                    sub=fit_text(line.get("translation",""),font("sans",20),1400)
                    _label(events,start_cs,end_cs,sub,960,round(904+row["offset"],2),ass_size(20),"#b8a9ae",row["alpha"],alignment=8)
            elif theme in ("flow-player", "vinyl-player"):
                if contrast:
                    lyric_colors = contrast_colors(contrast[min(len(contrast) - 1, start_cs // 20)])
                else:
                    lyric_colors = FLOW_LYRICS if theme == "flow-player" else VINYL_LYRICS
                if theme == "flow-player":
                    _add_player_lyrics(events, start_cs, end_cs, lyrics, times, seconds, lyric_colors, scrolling,
                                       flow_frame)
                else:
                    _add_vinyl_lyrics(events, start_cs, end_cs, lyrics, times, seconds, lyric_colors, scrolling)
            else:  # hydrogen-player
                _add_hydrogen_lyrics(events, start_cs, end_cs, hydrogen_rows, seconds, scrolling, hydrogen_ink)
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------- portrait themes ----

def _fill_text(events, start_cs, end_cs, value, x, baseline, px, color, *, bold, family, clip_from, clip_to,
               t0_ms, t1_ms, alpha=1.0):
    """Text revealed left to right: \\clip grows from clip_from to clip_to between t0 and t1 (ms in event)."""
    ascent, height = _family_em(family, bold, "sans")
    top = round(baseline - px * ascent, 2)
    name = family if font_face(family) else portrait.SANS
    tags = (f"\\an7\\pos({x},{top})\\fn{name}\\fs{round(px * height, 2)}\\b{1 if bold else 0}"
            f"\\c{_ass_color(color)}\\alpha&H{round((1 - alpha) * 255):02X}&"
            f"\\clip({','.join(str(round(v, 1)) for v in clip_from)})")
    if clip_to != clip_from:
        tags += f"\\t({max(0, round(t0_ms))},{max(0, round(t1_ms))},\\clip({','.join(str(round(v, 1)) for v in clip_to)}))"
    _event(events, start_cs, end_cs, "{" + tags + "}" + escape_ass(value), 3)


def _row_fill_events(events, a_cs, b_cs, rows, widths, x, baselines, tops, row_height, px, color, bold, family,
                     start, end, area):
    """Word fill of one line over rows, for the event interval [a, b) (seconds start..end = the line).

    The growing clip is also kept inside `area` (x0, y0, x1, y1), the element's layout area."""
    total = sum(widths) or 1
    span = end - start
    before = 0.0
    a, b = a_cs / 100, b_cs / 100
    for row, width, baseline, top in zip(rows, widths, baselines, tops):
        # This row fills linearly between t0 and t1.
        t0 = start + span * before / total if span > 0 else start
        t1 = start + span * (before + width) / total if span > 0 else start
        before += width
        fill_at = lambda t: 0.0 if t <= t0 else width if t >= t1 or t1 <= t0 else width * (t - t0) / (t1 - t0)
        lo, hi = max(a, t0), min(b, t1)
        first, last = fill_at(a), fill_at(b if hi >= lo else a)
        if last <= 0 and first <= 0:
            continue
        y0, y1 = max(top, area[1]), min(top + row_height, area[3])
        if y1 <= y0:
            continue
        clip = lambda filled: (max(x, area[0]), y0, max(min(x + max(0.1, filled), area[2]), max(x, area[0]) + .1), y1)
        _fill_text(events, a_cs, b_cs, row, x, baseline, px, color, bold=bold, family=family, clip_from=clip(first),
                   clip_to=clip(fill_at(hi) if hi > lo else first), t0_ms=(lo - a) * 1000, t1_ms=(hi - a) * 1000)


def _portrait_group(project, key):
    """(box, sizes, family, clip) of a portrait theme element."""
    layout = normalize_layout(project)
    box = group_box(project, key, layout)
    texts = layout[key].get("sizes", {})
    return box, dict(texts), group_font(project, key, layout), _box_clip(box), layout


def _add_portrait_progress(events, duration_cs, duration, theme, project):
    box, sizes, family, clip, _ = _portrait_group(project, "progress")
    g = portrait.progress_layout(theme, box, sizes)
    total_ms = round(duration * 1000)
    if theme == "immersive-lyrics":
        fill, color, alpha, fill_alpha = "#ffffff", "#ffffff", .55, .72
    else:
        fill, color, alpha, fill_alpha = "#1f1f1f", "#707070", 1, 1
    clip_tag = "\\clip(" + ",".join(map(str, clip)) + ")"
    width, height = round(g["width"], 2), g["height"]
    if width > 0:
        tags = (f"\\an7\\pos({g['x']:g},{g['y']:g})\\c{_ass_color(fill)}\\alpha&H{round((1 - fill_alpha) * 255):02X}&"
                f"\\fscx0\\t(0,{total_ms},\\fscx100){clip_tag}\\p1")
        _event(events, 0, duration_cs, "{" + tags + "}" + f"m 0 0 l {width:g} 0 {width:g} {height} 0 {height}" + "{\\p0}", 3)
    knob = g["knob"]
    if knob:
        y = g["y"] + g["height"] / 2 - knob
        tags = (f"\\an7\\move({g['x'] - knob:g},{y:g},{g['x'] + g['width'] - knob:g},{y:g},0,{total_ms})"
                f"\\c&H111111&{clip_tag}\\p1")
        _event(events, 0, duration_cs, "{" + tags + "}" + _knob_shape(knob * 2) + "{\\p0}", 4)
    style = dict(layer=3, family=family, clip=clip)
    right = g["x"] + g["width"]
    for second in range(math.ceil(duration)):
        span = (second * 100, min(duration_cs, (second + 1) * 100))
        _text(events, *span, format_time(second), g["x"], g["timeBaseline"], g["currentSize"], color, alpha, **style)
    if theme == "turntable-player":
        _text(events, 0, duration_cs, format_time(duration), right, g["timeBaseline"], g["endSize"], color, alpha,
              right=True, **style)
    else:
        for remaining in range(math.floor(duration) + 1):
            span = (max(0, round((duration - remaining - 1) * 100)), min(duration_cs, round((duration - remaining) * 100)))
            _text(events, *span, "−" + format_time(remaining), right, g["timeBaseline"], g["endSize"],
                  color, alpha, right=True, **style)


def _add_portrait_lyrics(events, duration_cs, duration, theme, project, layer="current"):
    lyrics = sorted(project.get("lyrics", []), key=lambda line: parse_time(line.get("time", 0)))
    times = [parse_time(line.get("time", 0)) for line in lyrics]
    end_of = lambda index: times[index + 1] if index + 1 < len(times) else duration
    box, sizes, family, clip, layout = _portrait_group(project, "lyrics")
    pil = lambda px, bold=False: family_font(family, max(1, round(px)), bold, "sans")
    if theme == "turntable-player":
        y = portrait.lyric_frame(theme, box, sizes)
        chosen = pil(y["size"])
        style = dict(family=family, clip=clip)
        if not lyrics:
            _text(events, 0, duration_cs, fit_text("导入歌词后，会在这里逐句显示", chosen, y["width"]), y["x"], y["baseline"],
                  y["size"], "#b8b8b8", **style)
        for index, line in enumerate(lyrics):
            a_cs, b_cs = round(times[index] * 100), min(duration_cs, round(end_of(index) * 100))
            if b_cs <= a_cs:
                continue
            text = fit_text(line.get("text") or "（空白歌词）", chosen, y["width"])
            _text(events, a_cs, b_cs, text, y["x"], y["baseline"], y["size"], "#b8b8b8", **style)
            top = y["baseline"] - y["size"] * 1.2
            _row_fill_events(events, a_cs, b_cs, [text], [chosen.getlength(text)], y["x"], [y["baseline"]], [top],
                             y["size"] * 1.6, y["size"], "#141414", False, family, times[index], end_of(index), clip)
            if line.get("translation"):
                _text(events, a_cs, b_cs, fit_text(line["translation"], pil(y["translationSize"]), y["width"]),
                      y["x"], y["translationBaseline"], y["translationSize"], "#8a8a8a", **style)
        return
    options = {name: group_option(project, "lyrics", name, layout) for name in ("activeScale", "lineSpacing")}
    L = portrait.lyric_frame(theme, box, sizes, options)
    active_font, idle_font, small = pil(L["activeSize"], True), pil(L["size"], True), pil(L["translationSize"])
    if not lyrics:
        if layer != "dim":
            _text(events, 0, duration_cs, fit_text("导入歌词后，会在这里逐句显示", idle_font, L["width"]), L["x"],
                  L["focus"] + L["ascent"], L["size"], "#ffffff", .5, bold=True, family=family, clip=clip)
        return
    blocks = portrait.immersive_blocks(lyrics, parse_time, active_font.getlength, small.getlength, L)
    boundaries = {0, duration_cs}
    for value in times:
        for frame in range(0, 19):   # the 0.3 s scroll, sampled at 60 fps
            sample = round((value + frame / 60) * 100)
            if 0 < sample < duration_cs:
                boundaries.add(sample)
    ordered = sorted(boundaries)
    # Two layers, like the preview: the current line, and the dim lines (background tint,
    # blurred; FFmpeg feathers this layer's alpha at the lyric area's edges).
    tint = "#%02x%02x%02x" % portrait.dim_tint(portrait.immersive_colors(project))
    for a_cs, b_cs in zip(ordered, ordered[1:]):
        current_layout = portrait.immersive_layout(blocks, a_cs / 100, duration, L)
        for block in current_layout["blocks"]:
            tops = [block["top"] + r * L["row"] for r in range(len(block["rows"]))]
            baselines = [top + L["ascent"] for top in tops]
            translation_y = block["top"] + len(block["rows"]) * L["row"] + L["translationOffset"]
            if layer == "dim":
                dim = (1 - block["active"]) * block["dimAlpha"]
                if dim <= .001:
                    continue
                # This layer is rendered at half size, where libass's \blur (in output pixels)
                # would count double: halve it so it matches the full-size preview.
                blur = block["blur"] / 2
                for row, baseline in zip(block["rows"], baselines):
                    _text(events, a_cs, b_cs, row, L["x"], baseline, L["size"], tint, dim, bold=True,
                          family=family, blur=blur, clip=clip)
                if block["translation"]:
                    _text(events, a_cs, b_cs, block["translation"], L["x"], translation_y, L["translationSize"], tint, dim,
                          blur=blur, family=family, clip=clip)
                continue
            alpha = block["active"] * block["edge"]
            if alpha <= .001:
                continue
            px = L["activeSize"]
            widths = [active_font.getlength(row) for row in block["rows"]]
            for row, baseline in zip(block["rows"], baselines):
                _text(events, a_cs, b_cs, row, L["x"], baseline, px, "#ffffff", .4 * alpha, bold=True, family=family, clip=clip)
            if block["current"] and alpha >= .999:
                _row_fill_events(events, a_cs, b_cs, block["rows"], widths, L["x"], baselines, tops, L["row"],
                                 px, "#ffffff", True, family, block["time"], end_of(block["index"]), clip)
            else:   # fading (edge of the area or cross-fade): the filled part is drawn statically
                for row, baseline, top, filled in zip(block["rows"], baselines, tops, portrait.row_fills(widths, block["fill"])):
                    y0, y1 = max(top, clip[1]), min(top + L["row"], clip[3])
                    if filled > 0 and y1 > y0:
                        area = (L["x"], y0, round(min(L["x"] + filled, clip[2]), 1), y1)
                        _fill_text(events, a_cs, b_cs, row, L["x"], baseline, px, "#ffffff", bold=True, family=family,
                                   clip_from=area, clip_to=area, t0_ms=0, t1_ms=0, alpha=alpha)
            if block["translation"]:
                _text(events, a_cs, b_cs, block["translation"], L["x"], translation_y, L["translationSize"], "#ffffff",
                      .7 * alpha, family=family, clip=clip)


def write_alpha_ass(source: Path, target: Path) -> Path:
    """Copy of an ASS file with every colour set to white.

    FFmpeg's ass filter squares the alpha of semi-transparent text when it draws on a
    transparent canvas. The exporter therefore renders each ASS file twice on opaque
    black: the original gives colour x coverage, this white copy gives the true alpha.
    """
    text = re.sub(r"\\c&H[0-9A-Fa-f]{6}&", r"\\c&HFFFFFF&", Path(source).read_text(encoding="utf-8"))
    Path(target).write_text(text, encoding="utf-8")
    return Path(target)
