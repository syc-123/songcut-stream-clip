"""The one video export: still Pillow layers + ASS animation composed by FFmpeg.

Python paints each still theme element once (layers.py) and writes the lyric and
progress animation as ASS (ass.py). FFmpeg then stacks background, video or
rotating cover, layers and ASS in layout order. No video frame passes through Python.

Used for every project: audio + cover or video source, default or custom layout,
with or without a dynamic background (flow-player / vinyl-player).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageDraw

from .ass import write_alpha_ass, write_ass
from .common import canvas_size, font_face, theme_of, vinyl_seconds_per_turn
from .contrast import background_blur, sample_background_groups
from . import portrait
from .portrait import COVER_RADIUS
from .layers import (SCHEMA, LayoutRenderer, ambient_blur, clip_to_box, group_box, group_option, group_size,
                     normalize_layout, transform_layer)

VIDEO_FPS = 60   # source video drives the cover: keep its motion smooth
STILL_FPS = 30   # audio + cover: only ASS and the rotating record move

# Where the animated cover sits for each theme: (x, y, width, height), radius (-1 = circle).
# 流光播放器 and 沉浸歌词 take their cover area from the free layout instead.
COVER_BOXES = {
    "hydrogen-player": ((78, 130, 420, 420), 0),
    "center-record": ((800, 250, 320, 320), -1),
    "vinyl-player": ((400, 360, 300, 300), -1),
    "turntable-player": ((340, 367, 400, 400), -1),
}
ROTATING_COVER = ("vinyl-player", "center-record", "turntable-player")


def cover_box(project: dict, layout: dict) -> tuple[tuple[int, int, int, int], int]:
    theme = theme_of(project)
    if theme == "flow-player":
        return tuple(round(v) for v in group_box(project, "cover", layout)), 12
    if theme == "immersive-lyrics":
        return tuple(round(v) for v in group_box(project, "cover", layout)), COVER_RADIUS
    return COVER_BOXES[theme]


def copy_fonts(project: dict, layout: dict, folder: Path) -> bool:
    """Copy the font files chosen in the free layout so libass uses exactly those fonts."""
    copied = False
    for key, transform in layout.items():
        family = transform.get("font")
        if not family:
            continue
        for bold in (False, True):
            face = font_face(family, bold)
            if face:
                folder.mkdir(exist_ok=True)
                target = folder / Path(face[0]).name
                if not target.exists():
                    shutil.copyfile(face[0], target)
                copied = True
    return copied


def export_fps(job: dict) -> int:
    return VIDEO_FPS if job["use_video"] else STILL_FPS


def build_assets(job: dict, contrast: list[float] | None = None) -> dict:
    path = Path(job["path"])
    project = job["project"]
    theme = theme_of(project)
    renderer = LayoutRenderer(project, job["duration"], job["use_video"])
    layout = renderer.layout
    bounds = SCHEMA[theme]
    renderer.background.save(path / "layout-background.png")
    for key in ("lyrics", "progress"):
        source = write_ass(project, job["duration"], path / f"layout-{key}.ass", only=key,
                           contrast=contrast if key == "lyrics" else None)
        write_alpha_ass(source, path / f"layout-{key}-alpha.ass")
    immersive = None
    if theme == "immersive-lyrics":
        # Non-current lines: their own ASS layer, feathered at the area's edges by a mask.
        dim = write_ass(project, job["duration"], path / "layout-lyrics-dim.ass", only="lyrics-dim")
        write_alpha_ass(dim, path / "layout-lyrics-dim-alpha.ass")
        sizes = {text: group_size(project, "lyrics", text, layout) for text in SCHEMA[theme]["lyrics"]["texts"]}
        options = {name: group_option(project, "lyrics", name, layout) for name in ("activeScale", "lineSpacing")}
        frame = portrait.lyric_frame(theme, group_box(project, "lyrics", layout), sizes, options)
        portrait.lyrics_mask(frame).save(path / "layout-lyrics-mask.png")
        lyrics_box = group_box(project, "lyrics", layout)
        immersive = {"geq": portrait.fluid_geq(portrait.immersive_colors(project), project.get("immersiveFlow") is not False),
                     "ten_bit": project.get("immersive10bit") is True,
                     "backdrop": renderer.background.getchannel("A").getbbox() is not None,
                     "video_backdrop": bool(job["use_video"] and project.get("immersiveVideoBackdrop") is not False),
                     "backdrop_blur": portrait.backdrop_blur(project),
                     "lyrics_box": lyrics_box}

    dynamic_cover = bool(layout["cover"]["visible"] and (job["use_video"] or theme in ROTATING_COVER))
    box = None
    if dynamic_cover:
        box, radius = cover_box(project, layout)
        width, height = box[2], box[3]
        mask = Image.new("L", (width, height))
        draw = ImageDraw.Draw(mask)
        if radius < 0:
            draw.ellipse((0, 0, width - 1, height - 1), fill=255)
        elif radius:
            draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
        else:
            draw.rectangle((0, 0, width - 1, height - 1), fill=255)
        mask.save(path / "layout-cover-mask.png")
        if not job["use_video"]:
            backing = Image.new("RGBA", (width, height), "#172631")
            backing.alpha_composite(renderer.artwork.resize((width, height), Image.Resampling.LANCZOS))
            backing.convert("RGB").save(path / "layout-cover-source.png")

    layers = {}
    for key, transform in layout.items():
        if not transform["visible"] or key == "lyrics":
            continue
        image = renderer.progress_layer() if key == "progress" else renderer.painters[key](0)
        if key == "cover" and dynamic_cover:
            x, y, width, height = box
            mask = Image.open(path / "layout-cover-mask.png").convert("L")
            image.paste((0, 0, 0, 0), (x, y, x + width, y + height), mask)
            if theme == "vinyl-player":
                ImageDraw.Draw(image).ellipse((399, 359, 701, 661), outline=(241, 230, 208, 188), width=5)
        if bounds[key].get("resizable") and bounds[key].get("clip", True):
            image = clip_to_box(image, group_box(project, key, layout))
        name = f"layout-layer-{key}.png"
        transform_layer(image, bounds[key], transform).save(path / name)
        layers[key] = name

    adaptive_groups = job.get("adaptive_groups", {})
    for group, values in adaptive_groups.items():
        (path / f"layout-contrast-{group}.raw").write_bytes(
            b"".join(bytes([round(max(0, min(1, v)) * 255)]) * 4 for v in values))

    # Pre-combine consecutive still layers once, keeping their order. The animated
    # cover, the ASS overlays and contrast-adaptive groups stay at their own depth.
    # Still layers below every moving element go straight into the background image when
    # the background is that still image.
    static_base = not (theme == "immersive-lyrics" or job.get("background")
                       or (theme == "flow-player" and job["use_video"]))
    background = renderer.background.convert("RGBA") if static_base else None
    state = {"moving_seen": False}
    batches, pending = {}, []

    def flush():
        if not pending:
            return
        if background is not None and not state["moving_seen"]:
            for item in pending:
                with Image.open(path / layers[item]) as layer:
                    background.alpha_composite(layer.convert("RGBA"))
            pending.clear()
            return
        if len(pending) == 1:
            batches[pending[0]] = layers[pending[0]]
        else:
            combined = Image.new("RGBA", canvas_size(theme))
            for item in pending:
                with Image.open(path / layers[item]) as layer:
                    combined.alpha_composite(layer.convert("RGBA"))
            name = f"layout-batch-{len(batches)}.png"
            combined.save(path / name)
            batches[pending[-1]] = name
        pending.clear()

    for key, transform in layout.items():
        if not transform["visible"]:
            continue
        if (key == "cover" and dynamic_cover) or key in adaptive_groups or key in ("lyrics", "progress"):
            flush()
            state["moving_seen"] = True
        if key in layers:
            pending.append(key)
        if key == "progress" or key in adaptive_groups:
            flush()
    flush()
    if background is not None:
        background.save(path / "layout-background.png")

    # Each still layer keeps only the rectangle that has content (plus a margin, on even
    # pixels so chroma subsampling lines up), overlaid at its place; empty ones are dropped.
    # Contrast-adaptive layers stay full size: their brightness mask is full size.
    offsets = {}
    canvas_w, canvas_h = canvas_size(theme)
    for key, name in list(batches.items()):
        if key in adaptive_groups:
            continue
        with Image.open(path / name) as image:
            content = image.getchannel("A").getbbox() if image.mode == "RGBA" else (0, 0, *image.size)
            if content is None:
                del batches[key]
                continue
            left, top = max(0, (content[0] - 8) // 2 * 2), max(0, (content[1] - 8) // 2 * 2)
            right, bottom = min(canvas_w, -(-(content[2] + 8) // 2) * 2), min(canvas_h, -(-(content[3] + 8) // 2) * 2)
            if (left, top, right, bottom) != (0, 0, canvas_w, canvas_h):
                cropped = image.crop((left, top, right, bottom))
                name = name.replace(".png", "-crop.png")
                cropped.save(path / name)
                batches[key] = name
        offsets[key] = (left, top)
    fonts = copy_fonts(project, layout, path / "fonts")
    return {"layout": layout, "bounds": bounds, "layers": batches, "offsets": offsets, "cover_box": box, "fonts": fonts,
            "dynamic_cover": dynamic_cover, "adaptive_groups": list(adaptive_groups), "immersive": immersive}


def export_threads() -> int:
    """Threads for the filter graph and the source / background video decoders: one per CPU
    core (2-16). The looped still images keep one decoder thread each: they are tiny to
    decode, and per-input thread pools would only cost memory."""
    return max(2, min(16, os.cpu_count() or 2))


def build_command(job: dict, ffmpeg: str, fps: int, assets: dict) -> list[str]:
    path = Path(job["path"])
    project = job["project"]
    theme = theme_of(project)
    duration = job["duration"]
    canvas_w, canvas_h = canvas_size(theme)
    threads = str(export_threads())
    # Still images are read as one frame and decoded once: overlays repeat that frame
    # (eof_action=repeat), and hold() turns it into a stream where one is needed.
    still = ["-threads", "1", "-i"]
    # Exception: with a video source the still background stays a looped image input.
    # Built from one frame with hold(), the ASS layers came out one frame early at 60 fps
    # (frame-by-frame comparison with the previous export), so this case keeps the old way.
    looped_base = job["use_video"] and not job.get("background") and theme not in ("flow-player", "immersive-lyrics")
    base_input = (["-loop", "1", "-framerate", str(fps), "-t", f"{duration:.6f}", "-threads", "1", "-i"]
                  if looped_base else still)
    cmd = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-filter_complex_threads", threads,
           *base_input, str(path / "layout-background.png"), "-threads", threads, "-i", str(job["source"])]
    index = 2
    inputs = {}
    if job.get("background"):
        inputs["background_video"] = index; index += 1
        cmd += ["-stream_loop", "-1", "-t", f"{duration:.6f}", "-threads", threads, "-i", str(job["background"])]
    for group in assets.get("adaptive_groups", []):
        inputs["contrast_" + group] = index; index += 1
        cmd += ["-f", "rawvideo", "-pixel_format", "gray", "-video_size", "2x2", "-framerate", "5",
                "-i", str(path / f"layout-contrast-{group}.raw")]
    for key, name in assets["layers"].items():
        inputs[key] = index; index += 1
        cmd += [*still, str(path / name)]
    immersive = assets.get("immersive")
    ten_bit = bool(immersive and immersive["ten_bit"])
    if immersive:
        inputs["lyrics_mask"] = index; index += 1
        cmd += [*still, str(path / "layout-lyrics-mask.png")]
    if assets["dynamic_cover"]:
        inputs["mask"] = index; index += 1
        cmd += [*still, str(path / "layout-cover-mask.png")]
        if not job["use_video"]:
            inputs["cover_source"] = index; index += 1
            cmd += [*still, str(path / "layout-cover-source.png")]

    graph = []

    def hold(index: int, pixel_format: str) -> str:
        """A one-frame still input as a full-length stream at the export frame rate
        (converted once, then the same frame repeated)."""
        # settb first: a PNG's own time base (1/25) cannot hold 1/30 or 1/60 s steps.
        return (f"[{index}:v]format={pixel_format},loop=loop=-1:size=1,settb=1/{fps},setpts=N,"
                f"trim=duration={duration:.6f}")

    if theme in ("flow-player", "vinyl-player") and job.get("background"):
        radius = background_blur(project)
        blur_filter = f",gblur=sigma={radius:g}" if radius else ""
        graph.append(f"[{inputs['background_video']}:v]fps={fps},scale=1920:1080:force_original_aspect_ratio=increase,"
                     f"crop=1920:1080,setsar=1{blur_filter},format=rgba[base0]")
        if assets["dynamic_cover"] and job["use_video"]:
            graph.append("[1:v]null[cover_src]")
    elif theme == "flow-player" and job["use_video"]:
        graph.append("[1:v]split=2[ambient_src][cover_src]" if assets["dynamic_cover"] else "[1:v]null[ambient_src]")
        blur = ambient_blur(project)   # px at full size; blurred at half size like the preview
        blur_filter = f"gblur=sigma={blur / 2:g}," if blur else ""
        graph.append(f"[ambient_src]tpad=stop_mode=clone:stop_duration={duration:.6f},fps={fps},"
                     "scale=960:540:force_original_aspect_ratio=increase:flags=bilinear,crop=960:540,"
                     f"{blur_filter}scale=1920:1080:flags=bilinear,eq=saturation=0.75[ambient]")
        graph.append("[ambient][0:v]overlay=0:0:format=auto[base0]")
    elif immersive:
        # 沉浸歌词: the colour field in 16 bits at 1/24 size and 15 fps, scaled up smoothly.
        # 8-bit output: converting to YUV dithers it (RGB conversions would not), so the slow
        # gradient has no visible steps; 10-bit output keeps the precision all the way.
        fw, fh = portrait.FLUID_SIZE
        # Conversions run before fps= duplicates the 15 fps frames up to the output rate.
        graph.append(f"color=c=black:s={fw}x{fh}:r={portrait.FLUID_FPS}:d={duration:.6f},format=gbrp16le,"
                     f"{immersive['geq']},scale={canvas_w}:{canvas_h}:flags=bicubic,"
                     + ("format=yuv444p10le" if ten_bit else "format=yuv444p,format=rgba") + f",fps={fps}[field]")
        overlay_fmt = "yuv444p10" if ten_bit else "auto"
        if immersive["video_backdrop"]:
            # The playing video, blurred at half size (blur / 2) and darkened like the field,
            # 45 % over it: the same as the preview.
            if assets["dynamic_cover"]:
                graph.append("[1:v]split=2[backdrop_src][cover_src]")
            else:
                graph.append("[1:v]null[backdrop_src]")
            half_w, half_h, blur = canvas_w // 2, canvas_h // 2, immersive["backdrop_blur"]
            graph.append(f"[backdrop_src]tpad=stop_mode=clone:stop_duration={duration:.6f},fps={fps},"
                         f"scale={half_w}:{half_h}:force_original_aspect_ratio=increase:flags=bilinear,crop={half_w}:{half_h},"
                         + (f"gblur=sigma={blur / 2:g}," if blur else "")
                         + f"scale={canvas_w}:{canvas_h}:flags=bilinear,format=rgba,"
                         f"colorchannelmixer=rr={portrait.FLUID_SHADE}:gg={portrait.FLUID_SHADE}:bb={portrait.FLUID_SHADE}:aa=0.45[backdrop]")
            graph.append(f"[field][backdrop]overlay=0:0:format={overlay_fmt}[base0]")
        elif immersive["backdrop"]:   # the blurred cover over the field
            graph.append(f"[field][0:v]overlay=0:0:format={overlay_fmt}[base0]")
        else:
            graph.append("[field]null[base0]")
        if assets["dynamic_cover"] and job["use_video"] and not immersive["video_backdrop"]:
            graph.append("[1:v]null[cover_src]")
    else:
        graph.append("[0:v]format=rgba[base0]" if looped_base else hold(0, "rgba") + "[base0]")
        if assets["dynamic_cover"] and job["use_video"]:
            graph.append("[1:v]null[cover_src]")

    for group in assets.get("adaptive_groups", []):
        count = 2 if group == "progress" and group in assets["layers"] else 1
        graph.append(f"[{inputs['contrast_' + group]}:v]scale=1920:1080:flags=neighbor,format=gray,split={count}"
                     + "".join(f"[contrast_{group}_{i}]" for i in range(count)))
    contrast_count = {group: 0 for group in assets.get("adaptive_groups", [])}

    def adapt(layer: str, group: str) -> str:
        """Blend a light layer with its inverted copy following the sampled brightness."""
        if group not in contrast_count:
            return layer
        number = contrast_count[group]; contrast_count[group] += 1
        base = f"contrast_layer_{group}_{number}"
        graph.append(f"[{layer}]format=gbrap,split=2[{base}_light][{base}_tmp]")
        graph.append(f"[{base}_tmp]lutrgb=r=negval:g=negval:b=negval[{base}_dark]")
        graph.append(f"[{base}_light][{base}_dark][contrast_{group}_{number}]maskedmerge,format=rgba[{base}_out]")
        return base + "_out"

    state = {"current": "base0", "counter": 0}

    overlay_format = "yuv444p10" if ten_bit else "auto"

    def overlay(layer: str, x: int = 0, y: int = 0) -> None:
        state["counter"] += 1
        out = f"base{state['counter']}"
        graph.append(f"[{state['current']}][{layer}]overlay={x}:{y}:format={overlay_format}:eof_action=repeat[{out}]")
        state["current"] = out

    def placement(key: str) -> tuple[int, int, int, int]:
        """Size and position of a full-canvas layer after the element's layout transform."""
        transform = assets["layout"][key]
        box = assets["bounds"][key]
        scale = transform["scale"]
        return (max(2, round(canvas_w * scale)), max(2, round(canvas_h * scale)),
                round(box["x"] + transform["x"] - box["x"] * scale), round(box["y"] + transform["y"] - box["y"] * scale))

    def add_dim_lyrics() -> None:
        """沉浸歌词 non-current lines: background-tinted text whose alpha is feathered per pixel
        at the lyric area's edges. They are always blurred (2-10 px), so they are rendered at
        half size and only the lyric area is scaled up and overlaid."""
        transform, bounds = assets["layout"]["lyrics"], assets["bounds"]["lyrics"]
        scale = transform["scale"]
        bx, by, bw, bh = immersive["lyrics_box"]
        # Lyric area in half-size pixels (even, inside the canvas).
        left, top = max(0, int(bx // 2)), max(0, int(by // 2))
        right, bottom = min(canvas_w // 2, int(-(-(bx + bw) // 2))), min(canvas_h // 2, int(-(-(by + bh) // 2)))
        crop_w, crop_h = max(2, right - left), max(2, bottom - top)
        out_w, out_h = max(2, round(crop_w * 2 * scale)), max(2, round(crop_h * 2 * scale))
        x = round(bounds["x"] + transform["x"] + (left * 2 - bounds["x"]) * scale)
        y = round(bounds["y"] + transform["y"] + (top * 2 - bounds["y"]) * scale)
        canvas = f"color=c=black:s={canvas_w // 2}x{canvas_h // 2}:r={fps}:d={duration:.6f},format=rgb24"
        fonts = ":fontsdir=fonts" if assets.get("fonts") else ""
        crop = f"crop={crop_w}:{crop_h}:{left}:{top}"
        graph.append(f"{canvas},ass=layout-lyrics-dim.ass{fonts},{crop}[dim_color]")
        graph.append(f"{canvas},ass=layout-lyrics-dim-alpha.ass{fonts},{crop},format=gray[dim_alpha_raw]")
        graph.append(f"[{inputs['lyrics_mask']}:v]scale={canvas_w // 2}:{canvas_h // 2}:flags=area,{crop},format=gray[dim_mask]")
        graph.append("[dim_alpha_raw][dim_mask]blend=all_mode=multiply[dim_alpha]")
        graph.append(f"[dim_color][dim_alpha]alphamerge,unpremultiply=inplace=1,format=rgba,"
                     f"scale={out_w}:{out_h}:flags=bilinear[dim_layer]")
        overlay("dim_layer", x, y)

    def add_ass(key: str) -> None:
        width, height, x, y = placement(key)
        # Render on opaque black twice (real colours, then all white) and rebuild straight
        # alpha: drawing on a transparent canvas would square the alpha of faded text.
        canvas = f"color=c=black:s={canvas_w}x{canvas_h}:r={fps}:d={duration:.6f},format=rgb24"
        fonts = ":fontsdir=fonts" if assets.get("fonts") else ""
        graph.append(f"{canvas},ass=layout-{key}.ass{fonts}[ass_{key}_color]")
        graph.append(f"{canvas},ass=layout-{key}-alpha.ass{fonts},format=gray[ass_{key}_alpha]")
        graph.append(f"[ass_{key}_color][ass_{key}_alpha]alphamerge,unpremultiply=inplace=1,format=rgba,"
                     f"scale={width}:{height}:flags=bilinear[ass_{key}]")
        overlay(adapt("ass_" + key, key), x, y)

    for key, transform in assets["layout"].items():
        if not transform["visible"]:
            continue
        if key == "cover" and assets["dynamic_cover"]:
            x, y, width, height = assets["cover_box"]
            side = max(width, height)
            bounds = assets["bounds"]["cover"]
            if job["use_video"]:
                # Same placement as the preview: the square 643 px crop, scaled to the
                # larger side of the area, then the centre width x height of it.
                pos = job["placement"]
                w = max(643, round(pos["dw"])); h = max(643, round(pos["dh"]))
                cx = min(w - 643, max(0, round(-pos["dx"]))); cy = min(h - 643, max(0, round(-pos["dy"])))
                graph.append(f"[cover_src]tpad=stop_mode=clone:stop_duration={duration:.6f},fps={fps},"
                             f"scale={w}:{h}:flags=lanczos,setsar=1,crop=643:643:{cx}:{cy},"
                             f"scale={side}:{side}:flags=lanczos,crop={width}:{height}:{(side - width) // 2}:{(side - height) // 2},"
                             f"format=rgb24[cover_pixels]")
            else:
                graph.append(hold(inputs["cover_source"], "rgb24") + "[cover_pixels]")
            src = "cover_pixels"
            period = vinyl_seconds_per_turn(project.get("vinylSecondsPerTurn"))
            if theme in ROTATING_COVER and period:
                graph.append(f"[{src}]rotate=2*PI*t/{period:g}:ow={width}:oh={height}:fillcolor=black[cover_rotated]")
                src = "cover_rotated"
            graph.append(f"[{inputs['mask']}:v]format=gray[cover_mask]")
            scaled_w = max(2, round(width * transform["scale"])); scaled_h = max(2, round(height * transform["scale"]))
            graph.append(f"[{src}][cover_mask]alphamerge,format=rgba,scale={scaled_w}:{scaled_h}:flags=lanczos[cover_video]")
            px = round(bounds["x"] + transform["x"] + (x - bounds["x"]) * transform["scale"])
            py = round(bounds["y"] + transform["y"] + (y - bounds["y"]) * transform["scale"])
            overlay("cover_video", px, py)
        if key in inputs:
            overlay(adapt(f"{inputs[key]}:v", key), *assets.get("offsets", {}).get(key, (0, 0)))
        if key == "lyrics" and immersive:
            add_dim_lyrics()
        if key in ("lyrics", "progress"):
            add_ass(key)
    pixel_format = "yuv420p10le" if ten_bit else "yuv420p"
    graph.append(f"[{state['current']}]format={pixel_format}[v]")
    # 沉浸歌词's large dark gradients get more bits: lower CRF, adaptive quantisation for dark flat areas.
    quality = (["-crf", "16", "-x264-params", "aq-mode=3:aq-strength=1.0:deblock=-2,-2:psy-rd=1.0,0.15"]
               if immersive else ["-crf", "18"])
    profile = ["-profile:v", "high10"] if ten_bit else []
    cmd += ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "1:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", *quality, *profile, "-pix_fmt", pixel_format, "-r", str(fps),
            "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.6f}", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", str(path / "output.mp4")]
    return cmd


def embed_cover(ffmpeg: str, folder: Path, jpeg: bytes) -> None:
    """Attach the 视频封面 JPEG to output.mp4 as its thumbnail (streams are copied, not re-encoded)."""
    (folder / "cover-embed.jpg").write_bytes(jpeg)
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", "output.mp4", "-i", "cover-embed.jpg",
               "-map", "0", "-map", "1", "-c", "copy", "-c:v:1", "mjpeg", "-disposition:v:1", "attached_pic",
               "-movflags", "+faststart", "output-cover.mp4"]
    result = subprocess.run(command, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode or not (folder / "output-cover.mp4").is_file():
        raise ValueError("嵌入视频封面失败：" + result.stderr.strip()[-600:])
    (folder / "output-cover.mp4").replace(folder / "output.mp4")


def render_job(job: dict, ffmpeg: str, attach_process, clean_job_files) -> None:
    """Run one export job to completion, updating job['state'] / job['progress']."""
    process = None
    tail: list[str] = []
    try:
        if job["state"] == "cancelled":
            return
        contrast = None
        if job.get("background") and theme_of(job["project"]) in ("flow-player", "vinyl-player"):
            layout = normalize_layout(job["project"])
            groups = ["lyrics"] + [g for g in ("info", "progress", "controls", "footer") if layout.get(g, {}).get("visible")]
            samples = sample_background_groups(ffmpeg, job["background"], job["duration"], job["project"], groups)
            contrast = samples.pop("lyrics")
            job["adaptive_groups"] = samples
        assets = build_assets(job, contrast)
        with job["lock"]:
            if job["state"] == "cancelled":
                return
            job["state"] = "rendering"
            job["progress"] = .03
        command = build_command(job, ffmpeg, export_fps(job), assets)
        process = subprocess.Popen(command, cwd=job["path"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace",
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        attach_process(job, process)
        for raw in process.stdout:
            line = raw.strip()
            tail = (tail + [line])[-10:]
            if line.startswith("out_time_us="):
                try:
                    job["progress"] = .03 + .97 * min(1, int(line.split("=", 1)[1]) / 1_000_000 / job["duration"])
                except ValueError:
                    pass
        if process.wait() or not (Path(job["path"]) / "output.mp4").is_file():
            raise ValueError("FFmpeg 合成失败：" + " ".join(tail[-5:])[-900:])
        if job.get("embed_cover") and job["state"] != "cancelled":
            embed_cover(ffmpeg, Path(job["path"]), job["embed_cover"])
        with job["lock"]:
            if job["state"] == "cancelled":
                return
            job["state"] = "done"
            job["progress"] = 1
            job["terminal_at"] = time.monotonic()
        clean_job_files(job, keep_output=True)
    except Exception as exc:  # reported to the page through job['error']
        with job["lock"]:
            if job["state"] != "cancelled":
                job["state"] = "error"
                job["terminal_at"] = time.monotonic()
                job["error"] = "视频合成失败：" + str(exc)[-900:]
    finally:
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if process and process.stdout:
            process.stdout.close()
        with job["lock"]:
            job["process"] = None
            done = job["state"] == "done"
        if not done:
            clean_job_files(job)
