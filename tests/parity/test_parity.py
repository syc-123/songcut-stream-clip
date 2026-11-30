"""Preview ↔ export parity.

The preview (JS canvas, web/js/app/render-*.js) and the export (Python layers + ASS,
studio/) draw every theme twice. This test renders the same project at the same
moment both ways and compares them region by region, so a change made on only
one side shows up as a failing region instead of a surprise in the final video.

How it works
  1. Start the local service and open the page in headless Chrome (Playwright).
  2. window.SongcutStudio.render(project, t) returns the canvas as PNG.
  3. Export the same project with the real pipeline (studio.export.render_job)
     on a silent audio track and grab the frame at t with FFmpeg.
  4. Downscale both to 480x270 (270x480 for 9:16 themes) and compare the mean colour difference in each
     layout region (cover, info, lyrics, ...). Text antialiasing and font hinting
     differ between Chrome and libass/Pillow, so small differences are expected;
     moved, missing or recoloured elements are not.

Run:  python -m unittest discover -s tests/parity -v
Needs FFmpeg and `pip install playwright` + `python -m playwright install chromium`
(or a local Chrome / Edge). Diff images are written to tests/parity/output/.
"""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "py"))

from helpers import FFMPEG, frame_at, split_cover  # noqa: E402
from studio import server  # noqa: E402
from studio.export import render_job  # noqa: E402
from studio.layers import group_box  # noqa: E402
from studio.common import system_fonts  # noqa: E402

OUTPUT = Path(__file__).resolve().parent / "output"
SCALE = 4                 # compare at 480x270
# Mean absolute difference (0-255, averaged over RGB) allowed per region.
# Override with SONGCUT_PARITY_TOLERANCE when calibrating on a new machine.
TOLERANCE = float(os.environ.get("SONGCUT_PARITY_TOLERANCE", "10"))
DURATION = 2.0
LYRICS = [
    {"time": "00:00.00", "text": "第一句歌词 Preview", "translation": "first line"},
    {"time": "00:00.60", "text": "第二句歌词 Export", "translation": "second line"},
    {"time": "00:01.40", "text": "第三句歌词", "translation": ""},
]
# Regions are (x, y, width, height) in 1920x1080 canvas pixels.
REGIONS = {
    "flow-player": {"cover": (94, 126, 560, 560), "info": (90, 700, 580, 80), "progress": (86, 786, 580, 180),
                    "lyrics": (760, 120, 1100, 840), "footer": (90, 1006, 535, 35)},
    "vinyl-player": {"record": (300, 260, 500, 500), "arm": (420, 155, 365, 205), "info": (1040, 110, 700, 165),
                     "lyrics": (1030, 296, 730, 520), "progress": (100, 896, 1720, 66), "controls": (838, 970, 250, 72)},
    "hydrogen-player": {"cover": (60, 112, 456, 456), "header": (44, 20, 720, 48), "info": (74, 580, 430, 88),
                        "progress": (74, 690, 430, 56), "lyrics": (574, 116, 1294, 884), "volume": (74, 902, 430, 50)},
    "center-record": {"record": (700, 150, 520, 520), "arm": (930, 15, 200, 280), "info": (460, 700, 1000, 110),
                      "lyrics": (260, 840, 1400, 120), "background": (0, 0, 400, 1080)},
}
# Portrait themes are 1080x1920.
REGIONS["immersive-lyrics"] = {"cover": (86, 120, 190, 190), "info": (316, 140, 678, 130),
                               "lyrics": (86, 380, 908, 1040), "progress": (86, 1530, 908, 90),
                               "controls": (220, 1680, 640, 130), "footer": (594, 1840, 400, 60)}
REGIONS["turntable-player"] = {"deck": (83, 130, 914, 880), "label": (360, 387, 360, 360), "info": (83, 1110, 914, 170),
                               "lyrics": (83, 1330, 914, 140), "progress": (83, 1590, 914, 100),
                               "controls": (240, 1690, 600, 200), "footer": (640, 1840, 357, 60)}
# Moments to compare: a still line, the middle of a 0.3 s transition, and later.
MOMENTS = (0.3, 0.72, 1.6)


def browser_executable() -> str | None:
    for candidate in (os.environ.get("SONGCUT_CHROME"), shutil.which("google-chrome"), shutil.which("chromium"),
                      r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                      r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def playwright_available() -> bool:
    return importlib.util.find_spec("playwright") is not None


def projects():
    cover = split_cover()
    yield "flow-player", {"theme": "flow-player", "title": "测试歌曲", "artist": "主播", "footer": "FOOTER",
                          "coverData": cover, "visualSource": "cover", "lyrics": LYRICS, "lyricDisplay": "scroll"}
    yield "vinyl-player", {"theme": "vinyl-player", "title": "测试歌曲", "artist": "主播", "album": "出处",
                           "coverData": cover, "visualSource": "cover", "lyrics": LYRICS, "lyricDisplay": "scroll"}
    yield "hydrogen-player", {"theme": "hydrogen-player", "title": "测试歌曲", "artist": "主播",
                              "coverData": cover, "visualSource": "cover", "lyrics": LYRICS, "lyricDisplay": "scroll"}
    yield "center-record", {"theme": "center-record", "title": "测试歌曲", "artist": "主播",
                            "coverData": cover, "visualSource": "cover", "lyrics": LYRICS}
    for theme in ("immersive-lyrics", "turntable-player"):
        yield theme, {"theme": theme, "title": "测试歌曲", "artist": "主播", "footer": "页脚 FOOTER",
                      "coverData": cover, "visualSource": "cover", "lyrics": LYRICS}


def silent_audio(folder: Path) -> Path:
    target = folder / "silence.m4a"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                    "-t", str(DURATION), "-c:a", "aac", str(target)], check=True)
    return target


def export_frames(project: dict, folder: Path, moments) -> list[Image.Image]:
    job = {"path": folder, "source": silent_audio(folder), "duration": DURATION, "use_video": False,
           "project": project, "placement": None, "lock": threading.Lock(), "state": "preparing-overlay",
           "progress": 0, "process": None}
    render_job(job, FFMPEG, lambda job, process: None, lambda job, keep_output=False: None)
    if job["state"] != "done":
        raise AssertionError(job.get("error"))
    return [frame_at(folder / "output.mp4", t) for t in moments]


def region_difference(a: Image.Image, b: Image.Image, box) -> float:
    x, y, w, h = (round(v / SCALE) for v in box)
    size = (a.width // SCALE, a.height // SCALE)   # 1920x1080 or 1080x1920 (portrait)
    small = lambda image: image.resize(size, Image.Resampling.BOX).crop((x, y, x + w, y + h))
    return sum(ImageStat.Stat(ImageChops.difference(small(a), small(b))).mean) / 3


@unittest.skipUnless(FFMPEG, "FFmpeg not installed")
@unittest.skipUnless(playwright_available(), "pip install playwright")
class ParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.server = server.SingleInstanceServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.playwright = sync_playwright().start()
        executable = browser_executable()
        try:
            cls.browser = cls.playwright.chromium.launch(executable_path=executable) if executable \
                else cls.playwright.chromium.launch()
        except Exception as exc:  # no bundled browser and no local Chrome / Edge
            cls.playwright.stop()
            cls.server.shutdown()
            raise unittest.SkipTest(f"no Chromium available: {exc}")
        cls.page = cls.browser.new_page(viewport={"width": 1600, "height": 1000})
        errors = []
        cls.page.on("pageerror", lambda error: errors.append(str(error)))
        cls.page.goto(f"http://127.0.0.1:{cls.server.server_port}/")
        cls.page.wait_for_function("window.SongcutStudio !== undefined", timeout=15000)
        if errors:
            raise AssertionError("page errors: " + "; ".join(errors))
        OUTPUT.mkdir(exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def preview(self, project: dict, seconds: float) -> tuple[Image.Image, dict]:
        result = self.page.evaluate(
            """async ([project, seconds]) => {
                const png = await window.SongcutStudio.render(project, seconds);
                return {png, project: window.SongcutStudio.project()};
            }""", [project, seconds])
        data = base64.b64decode(result["png"].split(",", 1)[1])
        return Image.open(io.BytesIO(data)).convert("RGB"), result["project"]

    def test_preview_matches_export(self):
        self.compare(projects(), "report.json")

    def test_custom_flow_layout_matches_export(self):
        """流光播放器 with resized areas, other text sizes and a chosen font."""
        installed = system_fonts()
        family = next((f for f in ("KaiTi", "SimHei", "Noto Serif CJK SC") if f in installed), "")
        custom = {"cover": {"width": 420, "height": 300}, "info": {"y": 30, "width": 440, "height": 120, "font": family,
                                                                     "sizes": {"title": 32, "artist": 22}},
                  "lyrics": {"width": 1050, "font": family, "sizes": {"main": 34, "translation": 18},
                             "options": {"activeScale": 150, "lineSpacing": 130}},
                  "progress": {"y": 40, "width": 460, "height": 200, "sizes": {"current": 24, "remaining": 22}},
                  "footer": {"font": family, "sizes": {"footer": 20}}}
        project = dict(next(projects())[1], layouts={"flow-player": custom})
        boxes = {key: group_box(project, key) for key in ("cover", "info", "lyrics", "progress", "footer")}
        offsets = {key: (value.get("x", 0), value.get("y", 0)) for key, value in custom.items()}
        regions = {key: (x + offsets[key][0], y + offsets[key][1], w, h) for key, (x, y, w, h) in boxes.items()}
        self.compare([("flow-player", project)], "report-custom.json", regions, tag="custom")

    def test_custom_portrait_layouts_match_export(self):
        """竖屏主题 with moved / resized areas, other text sizes, a chosen font and options."""
        installed = system_fonts()
        family = next((f for f in ("KaiTi", "SimHei", "Noto Serif CJK SC") if f in installed), "")
        layouts = {
            "immersive-lyrics": {
                "cover": {"width": 260, "height": 160}, "info": {"x": 40, "font": family, "sizes": {"title": 56, "artist": 30}},
                "lyrics": {"y": 60, "width": 800, "height": 900, "font": family, "sizes": {"main": 60, "translation": 30},
                           "options": {"activeScale": 130, "lineSpacing": 150}},
                "progress": {"y": -40, "width": 700, "sizes": {"current": 40, "remaining": 28}},
                "controls": {"width": 480, "height": 100}, "footer": {"x": -300, "font": family, "sizes": {"footer": 36}}},
            "turntable-player": {
                "deck": {"x": 40, "y": 30, "scale": .9}, "cover": {"x": 40, "y": 30, "scale": .9},
                "arm": {"visible": False},
                "info": {"y": -60, "font": family, "sizes": {"title": 60, "artist": 40}},
                "lyrics": {"y": -40, "width": 700, "font": family, "sizes": {"main": 54, "translation": 28}},
                "progress": {"width": 700, "sizes": {"current": 28, "total": 40}},
                "controls": {"width": 480, "height": 140}, "footer": {"x": -500, "sizes": {"footer": 34}}},
        }
        items = []
        for theme, project in projects():
            if theme in layouts:
                items.append((theme, dict(project, footer="页脚 FOOTER", layouts={theme: layouts[theme]})))
        regions = {}
        for theme, project in items:
            regions[theme] = {}
            for key, value in layouts[theme].items():
                if value.get("visible") is False:
                    continue
                x, y, w, h = group_box(project, key)
                scale = value.get("scale", 1)
                regions[theme][key] = (x + value.get("x", 0), y + value.get("y", 0), w * scale, h * scale)
        self.compare(items, "report-custom-portrait.json", regions, tag="custom", per_theme=True)

    def compare(self, items, report_name, regions=None, tag="", per_theme=False):
        report = {}
        for theme, project in items:
            with self.subTest(theme=theme):
                project = {**project, "duration": DURATION}
                previews, resolved = [], None
                for seconds in MOMENTS:
                    image, resolved = self.preview(project, seconds)
                    previews.append(image)
                # The page samples cover colours into the project; export exactly what it shows.
                with tempfile.TemporaryDirectory() as folder:
                    exports = export_frames(resolved, Path(folder), MOMENTS)
                failures = []
                for seconds, preview, exported in zip(MOMENTS, previews, exports):
                    name = f"{theme}{'-' + tag if tag else ''}-{seconds:.2f}"
                    preview.save(OUTPUT / f"{name}-preview.png")
                    exported.save(OUTPUT / f"{name}-export.png")
                    ImageChops.difference(preview, exported).save(OUTPUT / f"{name}-diff.png")
                    boxes = (regions[theme] if per_theme else regions) if regions else REGIONS[theme]
                    for region, box in boxes.items():
                        score = region_difference(preview, exported, box)
                        report[f"{name}/{region}"] = round(score, 2)
                        if score > TOLERANCE:
                            failures.append(f"{region} @ {seconds}s: {score:.1f} > {TOLERANCE}")
                self.assertFalse(failures, f"{theme} preview and export differ:\n  " + "\n  ".join(failures)
                                 + f"\nSee {OUTPUT}")
        (OUTPUT / report_name).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
