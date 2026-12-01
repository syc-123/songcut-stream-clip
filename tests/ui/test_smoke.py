"""UI smoke test: use the real page like a person would and export an MP4.

Opens the editor in headless Chrome, imports a short audio clip and the sample
lyrics, switches themes and the lyric style, then clicks 导出视频 and waits for
the downloaded file. Catches broken wiring between the page and the service.

Run:  python -m unittest discover -s tests/ui -v
Needs FFmpeg, `pip install playwright` and Chromium / Chrome / Edge.
"""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "py"))
sys.path.insert(0, str(ROOT / "tests" / "parity"))

from helpers import FFMPEG, make_media  # noqa: E402
from studio import server  # noqa: E402
from test_parity import browser_executable, playwright_available  # noqa: E402


@unittest.skipUnless(FFMPEG, "FFmpeg not installed")
@unittest.skipUnless(playwright_available(), "pip install playwright")
class SmokeTests(unittest.TestCase):
    def test_import_edit_and_export(self):
        from playwright.sync_api import sync_playwright
        instance = server.SingleInstanceServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=instance.serve_forever, daemon=True).start()
        errors: list[str] = []
        try:
            with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
                folder = Path(folder)
                audio = make_media(folder, video=False, duration=2.0)
                video = make_media(folder, video=True, duration=2.0)
                executable = browser_executable()
                try:
                    browser = playwright.chromium.launch(executable_path=executable) if executable \
                        else playwright.chromium.launch()
                except Exception as exc:
                    self.skipTest(f"no Chromium available: {exc}")
                page = browser.new_page(accept_downloads=True, viewport={"width": 1500, "height": 950})
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{instance.server_port}/")
                page.wait_for_function("window.SongcutStudio !== undefined")

                page.set_input_files("#media-input", str(audio))
                page.wait_for_function("document.querySelector('#song-duration').value === '00:02'")
                page.set_input_files("#lyrics-file-input", str(ROOT / "examples" / "示例歌词.txt"))
                page.wait_for_function("document.querySelectorAll('.lyric-row').length > 0")
                page.fill("#song-title", "冒烟测试")
                for theme in ("vinyl-player", "hydrogen-player", "center-record", "flow-player"):
                    page.select_option("#theme-select", theme)
                page.click("#lyric-style-scroll")

                # Background blur slider: without a dynamic background it adjusts the cover backdrop.
                page.eval_on_selector("#flow-bg-blur", "e => { e.value = 12; e.dispatchEvent(new Event('input')); }")
                self.assertEqual(page.evaluate("window.SongcutStudio.project().flowAmbientBlur"), 12)
                self.assertEqual(page.evaluate("window.SongcutStudio.project().flowBackgroundBlur"), 0)
                self.assertIn("柔焦背景", page.text_content("#flow-bg-blur-target"))

                # Free layout: enter edit mode and drag the cover; the layout must change.
                page.click("#layout-edit")
                box = page.query_selector("#preview").bounding_box()
                overlay = page.query_selector("#layout-overlay").bounding_box()
                for key in ("x", "y", "width", "height"):   # the drag layer must sit exactly on the canvas
                    self.assertAlmostEqual(overlay[key], box[key], delta=2, msg=f"layout overlay {key}")
                scale = box["width"] / 1920
                start = (box["x"] + 300 * scale, box["y"] + 400 * scale)
                page.mouse.move(*start)
                page.mouse.down()
                page.mouse.move(start[0] + 60, start[1] + 30, steps=6)
                page.mouse.up()
                cover = page.evaluate("window.SongcutStudio.project().layouts['flow-player'].cover")
                self.assertGreater(cover["x"], 20)
                self.assertGreater(cover["y"], 10)
                self.assertNotEqual(page.input_value("#layout-x"), "0")

                # Width / height, font and per-text size controls of the selected element.
                page.select_option("#layout-group", "info")
                self.assertTrue(page.is_visible("#layout-width"))
                page.fill("#layout-width", "420")
                page.wait_for_function("document.querySelectorAll('#layout-font option').length > 1")
                font_value = page.eval_on_selector_all("#layout-font option", "o => o[1].value")
                page.select_option("#layout-font", font_value)
                page.fill("#layout-text-sizes input[data-text='title']", "30")
                info = page.evaluate("window.SongcutStudio.project().layouts['flow-player'].info")
                self.assertEqual((info["width"], info["font"], info["sizes"]["title"]), (420, font_value, 30))

                # Current-lyric options of 歌词与翻译.
                page.select_option("#layout-group", "lyrics")
                self.assertEqual(page.query_selector_all("#layout-text-options input[type='checkbox']"), [])
                page.fill("#layout-text-options input[data-option='activeScale']", "150")
                page.fill("#layout-text-options input[data-option='lineSpacing']", "130")
                options = page.evaluate("window.SongcutStudio.project().layouts['flow-player'].lyrics.options")
                self.assertEqual(options, {"activeScale": 150, "lineSpacing": 130})

                # Elements without text have no font controls; controls are part of progress.
                page.select_option("#layout-group", "cover")
                self.assertFalse(page.is_visible("#layout-font"))
                groups = page.eval_on_selector_all("#layout-group option", "o => o.map(x => x.value)")
                self.assertNotIn("controls", groups)
                self.assertIn("progress", groups)
                page.click("#layout-edit")
                page.click("#play-toggle")
                page.wait_for_timeout(300)
                page.click("#play-toggle")

                with page.expect_download(timeout=120_000) as download_info:
                    page.click("#export-video")
                target = folder / "out.mp4"
                download_info.value.save_as(target)
                self.assertGreater(target.stat().st_size, 10_000)
                self.assertEqual(target.read_bytes()[4:8], b"ftyp")
                page.wait_for_function("document.querySelector('#export-status').textContent.includes('MP4')")

                # Video source: 60 fps path through the same button.
                page.set_input_files("#video-input", str(video))
                page.wait_for_function("document.querySelector('#visual-source-video').getAttribute('aria-pressed') === 'true'")
                with page.expect_download(timeout=120_000) as download_info:
                    page.click("#export-video")
                download_info.value.save_as(folder / "video.mp4")
                self.assertGreater((folder / "video.mp4").stat().st_size, 10_000)

                # 9:16 portrait themes: the canvas turns tall and the same button exports them.
                for theme in ("turntable-player", "immersive-lyrics"):
                    page.select_option("#theme-select", theme)
                    self.assertEqual(page.evaluate("[preview.width, preview.height]"), [1080, 1920])
                    self.assertEqual(page.evaluate("document.body.dataset.orientation"), "portrait")
                    if theme == "turntable-player":
                        # 不旋转: speed 0, slider disabled; unticking restores the slider speed.
                        page.check("#center-record-still")
                        self.assertEqual(page.evaluate("window.SongcutStudio.project().vinylSecondsPerTurn"), 0)
                        self.assertTrue(page.is_disabled("#center-record-speed"))
                        self.assertEqual(page.text_content("#center-record-speed-value"), "不旋转")
                        page.uncheck("#center-record-still")
                        self.assertGreater(page.evaluate("window.SongcutStudio.project().vinylSecondsPerTurn"), 0)
                        page.check("#center-record-still")

                # 沉浸歌词 panel: flowing background (on by default) and 10-bit export (off by default).
                self.assertTrue(page.is_visible("#immersive-controls"))
                self.assertTrue(page.is_checked("#immersive-flow"))
                self.assertFalse(page.is_checked("#immersive-10bit"))
                page.uncheck("#immersive-flow")
                page.check("#immersive-10bit")
                settings = page.evaluate("[window.SongcutStudio.project().immersiveFlow, window.SongcutStudio.project().immersive10bit]")
                self.assertEqual(settings, [False, True])
                page.check("#immersive-flow")
                page.uncheck("#immersive-10bit")
                # The video (picture source here) is blurred behind the lyrics by default; it can be turned off.
                self.assertTrue(page.is_checked("#immersive-video-backdrop"))
                backdrop = "Array.from(preview.getContext('2d').getImageData(20, 1200, 1, 1).data.slice(0, 3))"
                page.eval_on_selector("#immersive-backdrop-blur", "e => { e.value = 30; e.dispatchEvent(new Event('input')); }")
                self.assertEqual(page.evaluate("window.SongcutStudio.project().immersiveBackdropBlur"), 30)
                page.eval_on_selector("#seek", "e => { e.value = 0.5; e.dispatchEvent(new Event('input')); }")
                page.wait_for_timeout(500)
                # Headless Chromium may not decode this H.264 clip: compare pixels only if it can.
                drawable = page.evaluate("""(() => { const c = document.createElement('canvas'); c.width = c.height = 8;
                    const g = c.getContext('2d'); g.drawImage(document.getElementById('video-source'), 0, 0, 8, 8);
                    return g.getImageData(4, 4, 1, 1).data[3] > 0; })()""")
                with_video = page.evaluate(backdrop)
                page.uncheck("#immersive-video-backdrop")
                without_video = page.evaluate(backdrop)
                if drawable:
                    self.assertNotEqual(with_video, without_video)
                self.assertFalse(page.evaluate("window.SongcutStudio.project().immersiveVideoBackdrop"))
                page.check("#immersive-video-backdrop")

                # Portrait free layout: the drag layer covers the tall canvas and moves the cover.
                page.fill("#song-footer", "页脚测试")
                page.click("#layout-edit")
                box = page.query_selector("#preview").bounding_box()
                overlay = page.query_selector("#layout-overlay").bounding_box()
                for key in ("x", "y", "width", "height"):
                    self.assertAlmostEqual(overlay[key], box[key], delta=2, msg=f"portrait layout overlay {key}")
                scale = box["width"] / 1080
                start = (box["x"] + 180 * scale, box["y"] + 215 * scale)   # middle of the 沉浸歌词 cover
                page.mouse.move(*start)
                page.mouse.down()
                page.mouse.move(start[0] + 40, start[1] + 50, steps=6)
                page.mouse.up()
                cover = page.evaluate("window.SongcutStudio.project().layouts['immersive-lyrics'].cover")
                self.assertGreater(cover["x"], 20)
                self.assertGreater(cover["y"], 20)
                page.select_option("#layout-group", "lyrics")
                page.fill("#layout-width", "700")
                lyrics = page.evaluate("window.SongcutStudio.project().layouts['immersive-lyrics'].lyrics")
                self.assertEqual(lyrics["width"], 700)
                self.assertIn("activeScale", lyrics["options"])
                page.click("#layout-edit")
                with page.expect_download(timeout=120_000) as download_info:
                    page.click("#export-video")
                download_info.value.save_as(folder / "portrait.mp4")
                self.assertGreater((folder / "portrait.mp4").stat().st_size, 10_000)
                page.select_option("#theme-select", "flow-player")
                self.assertEqual(page.evaluate("[preview.width, preview.height]"), [1920, 1080])
                browser.close()
        finally:
            instance.shutdown()
            instance.server_close()
        self.assertEqual(errors, [], "JavaScript errors on the page")

    def test_video_cover(self):
        """视频封面: picture / video frame, sizes, presets, free layout, PNG / JPG, embedding in the MP4."""
        import json
        import subprocess
        from PIL import Image
        from playwright.sync_api import sync_playwright
        from helpers import FFPROBE
        instance = server.SingleInstanceServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=instance.serve_forever, daemon=True).start()
        errors: list[str] = []
        try:
            with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
                folder = Path(folder)
                video = make_media(folder, video=True, duration=2.0)
                picture = folder / "bg.png"
                Image.new("RGB", (1200, 900), (90, 60, 140)).save(picture)
                executable = browser_executable()
                try:
                    browser = playwright.chromium.launch(executable_path=executable) if executable \
                        else playwright.chromium.launch()
                except Exception as exc:
                    self.skipTest(f"no Chromium available: {exc}")
                page = browser.new_page(accept_downloads=True, viewport={"width": 1500, "height": 950})
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{instance.server_port}/")
                page.wait_for_function("window.SongcutStudio !== undefined")
                page.set_input_files("#video-input", str(video))
                page.wait_for_function("document.querySelector('#song-duration').value === '00:02'")
                page.fill("#song-title", "封面测试")
                page.fill("#song-artist", "主播")
                project = lambda: page.evaluate("window.SongcutStudio.project()")

                page.click("#mode-cover")
                self.assertEqual(page.evaluate("document.body.dataset.mode"), "cover")
                self.assertTrue(page.is_hidden("#theme-select"))
                for aspect, size in (("4x3", [1440, 1080]), ("3x4", [1080, 1440]), ("9x16", [1080, 1920]), ("16x9", [1920, 1080])):
                    page.select_option("#cover-aspect", aspect)
                    self.assertEqual(page.evaluate("[preview.width, preview.height]"), size)

                # Picture source: uploaded image, then a video frame remembered with its time.
                page.set_input_files("#cover-image-input", str(picture))
                page.wait_for_function("window.SongcutStudio.project().cover.imageData.length > 100")
                page.click("#cover-source-video")
                page.eval_on_selector("#seek", "e => { e.value = 1.1; e.dispatchEvent(new Event('input')); }")
                page.wait_for_function("Math.abs(window.SongcutStudio.project().cover.frameTime - 1.1) < .05")
                self.assertGreater(len(project()["cover"]["frameData"]), 1000)

                # Text, artist line and a preset (font + style for title / artist / extra).
                page.fill("#cover-title", "第一行\n第二行")
                page.fill("#cover-extra", "原唱：某某")
                page.click("#cover-presets button[data-preset=neon]")
                cover = project()["cover"]
                self.assertEqual(cover["title"], "第一行\n第二行")
                self.assertEqual(cover["preset"], "neon")
                self.assertEqual(cover["styles"]["title"]["fillOpacity"], 0)
                self.assertEqual(project()["layouts"]["cover-16x9"]["title"]["font"], "Noto Sans SC")
                page.select_option("#cover-style-target", "artist")
                page.eval_on_selector("#cover-style-fields input[data-key=glowSize]",
                                      "e => { e.value = 33; e.dispatchEvent(new Event('input')); }")
                self.assertEqual(project()["cover"]["styles"]["artist"]["glowSize"], 33)
                page.uncheck("#cover-show-artist")
                self.assertFalse(project()["cover"]["showArtist"])
                page.check("#cover-show-artist")

                # Free layout on the cover: the drag layer covers the canvas and moves the title.
                page.click("#layout-edit")
                box = page.query_selector("#preview").bounding_box()
                overlay = page.query_selector("#layout-overlay").bounding_box()
                for key in ("x", "y", "width", "height"):
                    self.assertAlmostEqual(overlay[key], box[key], delta=2, msg=f"cover layout overlay {key}")
                scale = box["width"] / 1920
                start = (box["x"] + 960 * scale, box["y"] + 760 * scale)
                page.mouse.move(*start); page.mouse.down()
                page.mouse.move(start[0] - 60, start[1] - 80, steps=6); page.mouse.up()
                title = project()["layouts"]["cover-16x9"]["title"]
                self.assertLess(title["y"], -20)
                fonts = page.eval_on_selector_all("#layout-font option", "o => o.map(x => x.textContent)")
                self.assertTrue(any("站酷快乐体" in label for label in fonts), "bundled fonts are offered")
                page.click("#layout-edit")

                # PNG and JPG are exactly the cover size.
                for fmt, kind in (("png", "PNG"), ("jpeg", "JPEG")):
                    page.select_option("#cover-format", fmt)
                    with page.expect_download() as download_info:
                        page.click("#cover-export")
                    target = folder / f"cover.{fmt}"
                    download_info.value.save_as(target)
                    with Image.open(target) as image:
                        self.assertEqual((image.format, image.size), (kind, (1920, 1080)))

                # Back to the lyric video; embed the cover in the MP4.
                page.click("#mode-video")
                self.assertEqual(page.evaluate("[preview.width, preview.height]"), [1920, 1080])
                self.assertFalse(page.is_checked("#cover-embed"), "embedding is off by default")
                page.check("#cover-embed")
                with page.expect_download(timeout=120_000) as download_info:
                    page.click("#export-video")
                output = folder / "embedded.mp4"
                download_info.value.save_as(output)
                browser.close()
                if FFPROBE:
                    streams = json.loads(subprocess.run(
                        [FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(output)],
                        capture_output=True, text=True, check=True).stdout)["streams"]
                    pictures = [s for s in streams if s.get("disposition", {}).get("attached_pic")]
                    self.assertEqual(len(pictures), 1)
                    self.assertEqual((pictures[0]["width"], pictures[0]["height"]), (1920, 1080))
        finally:
            instance.shutdown()
            instance.server_close()
        self.assertEqual(errors, [], "JavaScript errors on the page")


if __name__ == "__main__":
    unittest.main()
