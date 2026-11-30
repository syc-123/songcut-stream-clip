"""Shared fixtures for the Python tests."""
from __future__ import annotations

import base64
import io
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def data_uri(image: Image.Image) -> str:
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode()


def solid_cover(color: str, size: int = 64) -> str:
    return data_uri(Image.new("RGB", (size, size), color))


def split_cover() -> str:
    """Red cover with a blue top-left quarter: rotation and crops change pixels."""
    image = Image.new("RGB", (300, 300), "#d02c20")
    ImageDraw.Draw(image).rectangle((0, 0, 140, 140), fill="#233d91")
    return data_uri(image)


def transparent_cover() -> str:
    return data_uri(Image.new("RGBA", (32, 32), (255, 0, 0, 0)))


def make_media(folder: Path, *, video: bool, duration: float = 1.0) -> Path:
    """A short test clip: testsrc video + sine audio, or sine audio only."""
    target = folder / ("source.mp4" if video else "source.m4a")
    inputs = (["-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=30:duration={duration}"] if video else [])
    inputs += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"]
    codecs = (["-c:v", "libx264", "-pix_fmt", "yuv420p"] if video else []) + ["-c:a", "aac"]
    subprocess.run([FFMPEG, "-v", "error", "-y", *inputs, *codecs, str(target)], check=True)
    return target


def frame_at(video: Path, seconds: float) -> Image.Image:
    result = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(video), "-frames:v", "1",
                             "-f", "image2pipe", "-vcodec", "png", "pipe:1"], capture_output=True, check=True)
    return Image.open(io.BytesIO(result.stdout)).convert("RGB")


LYRICS = [
    {"time": "00:00.00", "text": "第一句歌词", "translation": "first line"},
    {"time": "00:00.50", "text": "第二句歌词", "translation": "second line"},
    {"time": "00:01.20", "text": "第三句歌词", "translation": ""},
]


def quiet_server_logs() -> None:
    """Silence per-request logging of the local service during tests."""
    from studio import server
    server.Handler.log_message = lambda *args: None


quiet_server_logs()
