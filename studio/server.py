"""Local HTTP service: serves the editor page and runs FFmpeg exports.

Run with `python -m studio` (the .bat launcher does this). Listens on 127.0.0.1 only.

Export API (one job type):
  POST /api/exports                   JSON {duration, useVideo, placement, filename, project} -> {id}
  POST /api/exports/<id>/background   raw bytes of the dynamic background (optional)
  POST /api/exports/<id>/media        raw bytes of the song audio / video
  POST /api/exports/<id>/finish       start rendering
  GET  /api/exports/<id>/status       {state, progress, error}
  GET  /api/exports/<id>/download     the MP4 (job is removed afterwards)
  POST /api/exports/<id>/cancel
Other: GET /api/status, POST /api/gif-preview, POST /api/shutdown
"""

from __future__ import annotations

import atexit
import base64
import binascii
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time as clock
from functools import lru_cache
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlparse

from .common import FONT_LABELS, THEMES, bundled_fonts, parse_time, system_fonts
from .export import render_job

ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = ROOT / "web"
DEFAULT_PORT = 8765
# Returned by /api/status so the launcher can tell this tool from older versions.
APP_ID = "songcut-stream-clip"
APP_VERSION = 2
MAX_DURATION = 3600
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
KNOWN_FFMPEG = [
    ROOT / "ffmpeg" / "bin" / "ffmpeg.exe",   # portable copy next to the tool
    ROOT / "ffmpeg" / "ffmpeg.exe",
    Path(r"C:\Program Files\Shutter Encoder\app\Library\ffmpeg.exe"),
    Path(r"C:\Program Files (x86)\Lenovo\LegionZone\2.0.29.9292\SEGamingAI\services\editor\ffmpeg.exe"),
]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TERMINAL_STATES = {"done", "error", "cancelled", "delivered"}


# ---------------------------------------------------------------- FFmpeg ----

def find_ffmpeg() -> str | None:
    configured = os.environ.get("SONGCUT_FFMPEG")
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    return next((str(path) for path in KNOWN_FFMPEG if path.is_file()), None)


@lru_cache(maxsize=4)
def ffmpeg_supports_ass(ffmpeg: str) -> bool:
    try:
        result = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=10, creationflags=NO_WINDOW)
        return result.returncode == 0 and any(
            len(parts := line.split()) > 1 and parts[1] == "ass" for line in result.stdout.splitlines())
    except (OSError, subprocess.TimeoutExpired):
        return False


def require_ffmpeg() -> str:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise ValueError("找不到 FFmpeg，请安装或设置 SONGCUT_FFMPEG")
    if not ffmpeg_supports_ass(ffmpeg):
        raise ValueError("当前 FFmpeg 缺少 ASS 字幕（libass）功能，请换用完整版 FFmpeg")
    return ffmpeg


def probe_video_source(path: Path, ffmpeg: str) -> tuple[int, int]:
    executable = Path(ffmpeg)
    sibling = executable.with_name("ffprobe.exe" if executable.suffix.lower() == ".exe" else "ffprobe")
    ffprobe = str(sibling) if sibling.is_file() else shutil.which("ffprobe")
    if not ffprobe:
        raise ValueError("当前 FFmpeg 缺少 ffprobe，无法检查导入视频")
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=NO_WINDOW)
        streams = json.loads(result.stdout).get("streams", []) if result.returncode == 0 else []
        width = int(streams[0].get("width", 0)) if streams else 0
        height = int(streams[0].get("height", 0)) if streams else 0
        if width <= 0 or height <= 0:
            raise ValueError("导入的素材没有可用的视频画面，请重新选择视频文件")
        decoded = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v:0",
             "-frames:v", "1", "-f", "null", os.devnull],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=NO_WINDOW)
        if decoded.returncode != 0:
            raise ValueError("导入的视频无法解码，请换一个可正常播放的视频文件")
        return width, height
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, TypeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("导入"):
            raise
        raise ValueError("视频检查失败，请确认文件完整且格式可播放") from exc


# ------------------------------------------------------------------ jobs ----

def clean_job_files(job: dict, keep_output: bool = False) -> None:
    path = job["path"]
    if not keep_output:
        shutil.rmtree(path, ignore_errors=True)
        return
    for item in path.iterdir():
        if item.name != "output.mp4":
            shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)


def cancel_job(job: dict) -> None:
    with job["lock"]:
        if job["state"] in TERMINAL_STATES:
            return
        job["state"] = "cancelled"
        job["terminal_at"] = clock.monotonic()
        process = job.get("process")
        cleanup_now = not job.get("thread") and not job.get("uploading")
    if process and process.poll() is None:
        process.terminate()
    if cleanup_now:
        clean_job_files(job)


def attach_process(job: dict, process: subprocess.Popen) -> None:
    with job["lock"]:
        job["process"] = process
        cancelled = job["state"] == "cancelled"
    if cancelled and process.poll() is None:
        process.terminate()


def shutdown_studio(server: ThreadingHTTPServer) -> None:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    for job in jobs:
        cancel_job(job)
    server.shutdown()


def font_list() -> list[dict]:
    """Installed fonts for the layout editor: Chinese-named common fonts first, then A-Z."""
    fonts = [{"family": family, "label": entry["label"], "bundled": bool(entry.get("bundled"))}
             for family, entry in system_fonts().items()]
    # Bundled fonts first (in fonts.json order), then Chinese-named common fonts, then A-Z.
    order = {item["family"]: index for index, item in enumerate(bundled_fonts())}
    return sorted(fonts, key=lambda item: (not item["bundled"], order.get(item["family"], 0),
                                           item["family"] not in FONT_LABELS, item["label"].lower()))


def safe_filename(value) -> str:
    return "".join(ch for ch in str(value or "歌切视频") if ch not in '\\/:*?"<>|')[:60] or "歌切视频"


def validate_export_request(value: dict) -> dict:
    """Check the JSON body of POST /api/exports and return the normalized fields."""
    duration = float(value["duration"])
    if not math.isfinite(duration) or not 0 < duration <= MAX_DURATION:
        raise ValueError("歌曲时长不在支持范围内（最长 60 分钟）")
    project = value.get("project")
    if not isinstance(project, dict) or not isinstance(project.get("lyrics", []), list):
        raise ValueError("项目信息无效")
    if project.get("theme") not in THEMES:
        raise ValueError("不支持的主题")
    for line in project.get("lyrics", []):
        if not isinstance(line, dict) or not re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d{1,3})?", str(line.get("time", ""))):
            raise ValueError("歌词时间格式无效，请检查时间戳")
    # Lines after the end of the song can never be shown; drop them instead of failing.
    project = {**project, "lyrics": [line for line in project.get("lyrics", []) if parse_time(line["time"]) < duration]}
    use_video = value.get("useVideo") is True
    placement = None
    if use_video:
        try:
            placement = {key: float(value["placement"][key]) for key in ("dx", "dy", "dw", "dh")}
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("视频位置无效") from exc
        if (any(not math.isfinite(number) for number in placement.values())
                or not 643 <= placement["dw"] <= 20000 or not 643 <= placement["dh"] <= 20000):
            raise ValueError("视频位置无效")
    embed = value.get("embedCover") or ""
    embed_cover = None
    if embed:
        prefix = "data:image/jpeg;base64,"
        if not isinstance(embed, str) or not embed.startswith(prefix):
            raise ValueError("视频封面格式无效")
        try:
            embed_cover = base64.b64decode(embed[len(prefix):], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("视频封面格式无效") from exc
        if not embed_cover.startswith(b"\xff\xd8") or len(embed_cover) > 20_000_000:
            raise ValueError("视频封面格式无效")
    return {"duration": duration, "project": project, "use_video": use_video,
            "placement": placement, "filename": safe_filename(value.get("filename")), "embed_cover": embed_cover}


def new_job(fields: dict) -> dict:
    job_id = secrets.token_hex(12)
    job = {
        **fields, "id": job_id, "path": Path(tempfile.mkdtemp(prefix="songcut-")),
        "state": "preparing", "progress": 0, "process": None, "lock": threading.Lock(),
        "thread": None, "uploading": False, "created_at": clock.monotonic(), "terminal_at": None,
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    return job


def reap_stale_jobs() -> None:
    while True:
        clock.sleep(60)
        now = clock.monotonic()
        with JOBS_LOCK:
            jobs = list(JOBS.values())
        for job in jobs:
            with job["lock"]:
                terminal_at = job.get("terminal_at")
                stale = ((job["state"] in {"done", "error", "cancelled"} and terminal_at is not None
                          and now - terminal_at > 900)
                         or (job["state"] == "preparing" and now - job["created_at"] > 1800))
                thread = job.get("thread")
                if not stale or job.get("uploading") or job.get("downloading") or (thread and thread.is_alive()):
                    continue
                job["state"] = "expired"
            with JOBS_LOCK:
                if JOBS.get(job["id"]) is job:
                    JOBS.pop(job["id"], None)
            clean_job_files(job)


def cleanup_jobs() -> None:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    for job in jobs:
        shutil.rmtree(job["path"], ignore_errors=True)


atexit.register(cleanup_jobs)


# ------------------------------------------------------------------ HTTP ----

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_ROOT), **kwargs)

    def end_headers(self) -> None:
        # The page is local and changes with each update; never serve stale scripts.
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _send_json(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length < 1 or length > 32_000_000:
            raise ValueError("请求数据大小无效")
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise ValueError("请求格式无效")
        return value

    def _job(self, job_id: str) -> dict:
        with JOBS_LOCK:
            job = JOBS.get(job_id)
        if job is None:
            raise ValueError("合成任务不存在")
        return job

    def _local_origin(self) -> bool:
        origin = self.headers.get("Origin", "")
        port = self.server.server_port
        return not origin or origin in {f"http://localhost:{port}", f"http://127.0.0.1:{port}"}

    # GET ----------------------------------------------------------------
    def do_GET(self) -> None:
        parts = urlparse(self.path).path.strip("/").split("/")
        if parts == ["api", "status"]:
            ffmpeg = find_ffmpeg()
            return self._send_json(200, {"app": APP_ID, "version": APP_VERSION, "available": bool(ffmpeg),
                                         "ass": bool(ffmpeg and ffmpeg_supports_ass(ffmpeg))})
        if parts == ["api", "fonts"]:
            return self._send_json(200, {"fonts": font_list()})
        if len(parts) == 4 and parts[:2] == ["api", "exports"]:
            try:
                job = self._job(parts[2])
                if parts[3] == "status":
                    return self._send_json(200, {"state": job["state"], "progress": job["progress"],
                                                 "error": job.get("error", "")})
                if parts[3] == "download":
                    return self._download(job)
            except ValueError as exc:
                return self._send_json(404, {"error": str(exc)})
        if parts[0] == "api":
            return self._send_json(404, {"error": "接口不存在"})
        return super().do_GET()

    def _download(self, job: dict) -> None:
        with job["lock"]:
            if job["state"] != "done":
                return self._send_json(410, {"error": "视频尚未完成或下载已过期，请重新合成"})
            if job.get("downloading"):
                return self._send_json(409, {"error": "视频正在下载"})
            job["downloading"] = True
        completed = False
        try:
            output = job["path"] / "output.mp4"
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(output.stat().st_size))
            self.send_header("Content-Disposition",
                             f"attachment; filename*=UTF-8''{quote(job['filename'] + '-歌词视频.mp4')}")
            self.end_headers()
            with output.open("rb") as stream:
                shutil.copyfileobj(stream, self.wfile)
            completed = True
        finally:
            if completed:
                with job["lock"]:
                    job["state"] = "delivered"
                clean_job_files(job)
                with JOBS_LOCK:
                    JOBS.pop(job["id"], None)
            else:
                with job["lock"]:
                    job["downloading"] = False

    # POST ---------------------------------------------------------------
    def do_POST(self) -> None:
        if not self._local_origin():
            return self._send_json(403, {"error": "只允许本机页面调用合成服务"})
        parts = urlparse(self.path).path.strip("/").split("/")
        try:
            if parts == ["api", "gif-preview"]:
                return self._convert_gif_preview()
            if parts == ["api", "shutdown"]:
                self._send_json(200, {"state": "stopping"})
                threading.Thread(target=shutdown_studio, args=(self.server,), daemon=True).start()
                return
            if parts == ["api", "exports"]:
                require_ffmpeg()
                job = new_job(validate_export_request(self._read_json()))
                return self._send_json(200, {"id": job["id"]})
            if len(parts) == 4 and parts[:2] == ["api", "exports"]:
                job = self._job(parts[2])
                action = parts[3]
                if action == "background":
                    if job["project"].get("theme") not in ("flow-player", "vinyl-player"):
                        raise ValueError("动态背景仅支持流光播放器和黑胶歌词")
                    return self._upload(job, "background", "background.media", check_video=True)
                if action == "media":
                    return self._upload(job, "source", "source.media")
                if action == "finish":
                    return self._finish(job)
                if action == "cancel":
                    cancel_job(job)
                    return self._send_json(200, {"state": job["state"]})
            return self._send_json(404, {"error": "接口不存在"})
        except (ValueError, KeyError, TypeError) as exc:
            return self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            return self._send_json(500, {"error": "本机服务出错：" + str(exc)})

    def _upload(self, job: dict, key: str, filename: str, check_video: bool = False) -> None:
        """Stream a request body to the job folder (素材 may be several GB)."""
        with job["lock"]:
            if job["state"] != "preparing" or job["uploading"]:
                raise ValueError("合成任务已开始或已结束")
            job["uploading"] = True
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 8_000_000_000:
                raise ValueError("素材文件大小无效")
            target = job["path"] / filename
            with target.open("wb") as stream:
                remaining = length
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("素材上传中断")
                    stream.write(chunk)
                    remaining -= len(chunk)
            if check_video:
                probe_video_source(target, require_ffmpeg())
            with job["lock"]:
                if job["state"] == "cancelled":
                    raise ValueError("合成已停止")
                job[key] = target
            self._send_json(200, {"received": length})
        finally:
            with job["lock"]:
                job["uploading"] = False
                cancelled = job["state"] == "cancelled"
            if cancelled:
                clean_job_files(job)

    def _finish(self, job: dict) -> None:
        ffmpeg = require_ffmpeg()
        with job["lock"]:
            if job["state"] != "preparing" or "source" not in job or job["uploading"]:
                raise ValueError("请先完整上传素材")
            job["state"] = "validating"
        if job["use_video"]:
            try:
                probe_video_source(job["source"], ffmpeg)
            except ValueError as exc:
                with job["lock"]:
                    if job["state"] != "cancelled":
                        job["state"] = "error"
                        job["terminal_at"] = clock.monotonic()
                        job["error"] = str(exc)
                clean_job_files(job)
                raise
        with job["lock"]:
            if job["state"] == "cancelled":
                raise ValueError("合成已停止")
            job["state"] = "preparing-overlay"
            job["thread"] = threading.Thread(target=render_job, args=(job, ffmpeg, attach_process, clean_job_files),
                                             daemon=True)
            job["thread"].start()
        self._send_json(200, {"state": "preparing-overlay"})

    def _convert_gif_preview(self) -> None:
        """Browsers cannot seek GIFs like video; convert to MP4 for the preview."""
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise ValueError("需要 FFmpeg 才能读取 GIF 背景")
        length = int(self.headers.get("Content-Length", "0"))
        if not 1 <= length <= 256 * 1024 * 1024:
            raise ValueError("GIF 文件大小无效或超过 256 MB")
        data = self.rfile.read(length)
        if len(data) != length or data[:6] not in (b"GIF87a", b"GIF89a"):
            raise ValueError("GIF 文件无效")
        with tempfile.TemporaryDirectory(prefix="songcut-gif-") as temp:
            source = Path(temp) / "background.gif"
            output = Path(temp) / "preview.mp4"
            source.write_bytes(data)
            result = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ignore_loop", "1", "-i", str(source), "-an",
                 "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast",
                 "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)],
                capture_output=True, timeout=120, creationflags=NO_WINDOW)
            if result.returncode != 0 or not output.exists():
                raise ValueError("GIF 转换失败，请检查文件")
            payload = output.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)


class SingleInstanceServer(ThreadingHTTPServer):
    # Only one studio may listen on the port. On Windows SO_REUSEADDR would let a second
    # server bind the same port, so it stays off there; on POSIX it only skips TIME_WAIT
    # (needed to restart right after the launcher closes an older studio).
    allow_reuse_address = sys.platform != "win32"


def main(argv: list[str] | None = None) -> None:
    # pythonw.exe has no console streams; http.server needs stderr for request logging.
    for stream_name in ("stdout", "stderr"):
        if getattr(sys, stream_name) is None:
            setattr(sys, stream_name, open(os.devnull, "w", encoding="utf-8"))
    import argparse
    parser = argparse.ArgumentParser(description="歌切制作台本机服务")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    server = SingleInstanceServer(("127.0.0.1", args.port), Handler)
    threading.Thread(target=reap_stale_jobs, daemon=True).start()
    threading.Thread(target=system_fonts, daemon=True).start()   # warm the font list
    print(f"歌切制作台已启动：http://localhost:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
