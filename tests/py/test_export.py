"""The single export pipeline: assets, FFmpeg graph, and real end-to-end renders."""
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from helpers import FFMPEG, FFPROBE, LYRICS, frame_at, make_media, split_cover, transparent_cover
from studio.export import build_assets, build_command, export_fps, render_job

THEMES = ("flow-player", "vinyl-player", "hydrogen-player", "center-record", "immersive-lyrics", "turntable-player")
PORTRAIT = ("immersive-lyrics", "turntable-player")
PLACEMENT = {"dx": -250, "dy": 0, "dw": 1143, "dh": 643}


def job_for(path, project, *, use_video, duration=1.0, source=None, background=None):
    job = {"path": path, "source": source or path / "source.media", "duration": duration, "use_video": use_video,
           "project": project, "placement": PLACEMENT if use_video else None,
           "lock": threading.Lock(), "state": "preparing-overlay", "progress": 0, "process": None}
    if background:
        job["background"] = background
    return job


def graph_of(command):
    return command[command.index("-filter_complex") + 1]


def any_installed_font():
    from studio.common import system_fonts
    fonts = system_fonts()
    for family in ("SimHei", "KaiTi", "Noto Serif CJK SC", "Noto Sans CJK SC"):
        if family in fonts:
            return family
    return next(iter(fonts), None)


CUSTOM_FLOW = {"cover": {"width": 400, "height": 300}, "info": {"width": 420, "height": 120, "sizes": {"title": 30}},
               "lyrics": {"width": 1000, "sizes": {"main": 50, "translation": 26}},
               "progress": {"width": 460, "height": 220, "sizes": {"current": 24, "remaining": 20}},
               "footer": {"sizes": {"footer": 20}}}


class CommandTests(unittest.TestCase):
    def test_assets_and_graph_for_every_theme_and_source(self):
        for theme in THEMES:
            for use_video in (True, False):
                with self.subTest(theme=theme, video=use_video), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder)
                    job = job_for(path, {"theme": theme, "lyrics": LYRICS, "coverData": split_cover()}, use_video=use_video)
                    assets = build_assets(job)
                    command = build_command(job, "ffmpeg", export_fps(job), assets)
                    graph = graph_of(command)
                    self.assertIn("ass=layout-lyrics.ass", graph)
                    self.assertTrue((path / "layout-background.png").is_file())
                    self.assertIn("1:a:0?", command)
                    self.assertEqual(command[command.index("-r") + 1], "60" if use_video else "30")
                    if theme in ("vinyl-player", "center-record"):
                        self.assertIn("rotate=2*PI*t/40", graph)

    def test_immersive_export_options(self):
        """沉浸歌词: 16-bit flowing field, stronger encoder settings, optional 10-bit output."""
        for ten_bit, flow in ((False, True), (True, False)):
            with self.subTest(ten_bit=ten_bit), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)
                job = job_for(path, {"theme": "immersive-lyrics", "lyrics": LYRICS, "coverData": split_cover(),
                                     "immersive10bit": ten_bit, "immersiveFlow": flow}, use_video=False)
                command = build_command(job, "ffmpeg", export_fps(job), build_assets(job))
                graph = graph_of(command)
                self.assertIn("format=gbrp16le,geq=", graph)
                self.assertEqual("*T" in graph, flow, "the field only moves when 背景流动 is on")
                self.assertIn("layout-lyrics-dim.ass", graph)
                self.assertEqual(command[command.index("-crf") + 1], "16")
                self.assertIn("aq-mode=3", command[command.index("-x264-params") + 1])
                self.assertEqual(command[command.index("-pix_fmt") + 1], "yuv420p10le" if ten_bit else "yuv420p")
                self.assertEqual("-profile:v" in command, ten_bit)
        with tempfile.TemporaryDirectory() as folder:
            job = job_for(Path(folder), {"theme": "flow-player", "lyrics": LYRICS}, use_video=False)
            command = build_command(job, "ffmpeg", export_fps(job), build_assets(job))
            self.assertEqual(command[command.index("-crf") + 1], "18", "other themes keep their settings")

    def test_immersive_video_backdrop(self):
        """Video source: the playing video, blurred by the chosen amount, under everything (optional)."""
        cases = ((True, None, 80), (True, False, None), (True, 30, 30), (False, None, None))
        for use_video, option, blur in cases:
            with self.subTest(video=use_video, option=option), tempfile.TemporaryDirectory() as folder:
                project = {"theme": "immersive-lyrics", "lyrics": LYRICS, "coverData": split_cover()}
                if option is False:
                    project["immersiveVideoBackdrop"] = False
                elif option is not None:
                    project["immersiveBackdropBlur"] = option
                job = job_for(Path(folder), project, use_video=use_video)
                graph = graph_of(build_command(job, "ffmpeg", export_fps(job), build_assets(job)))
                self.assertEqual("[backdrop_src]" in graph, blur is not None)
                if blur is not None:
                    self.assertIn(f"gblur=sigma={blur / 2:g}", graph)
                    self.assertIn("split=2[backdrop_src][cover_src]", graph, "the cover keeps showing the video")

    def test_still_layers_are_cropped_merged_and_decoded_once(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            job = job_for(path, {"theme": "vinyl-player", "lyrics": LYRICS, "footer": "页脚"}, use_video=False)
            assets = build_assets(job)
            command = build_command(job, "ffmpeg", export_fps(job), assets)
            self.assertNotIn("-loop", command, "still images are read once, not every frame")
            self.assertIn("loop=loop=-1:size=1,settb=1/30,setpts=N", graph_of(command))
            for key, name in assets["layers"].items():
                with Image.open(path / name) as image:
                    self.assertLess(image.size[0] * image.size[1], 1920 * 1080, f"{key} is cropped to its content")
                    x, y = assets["offsets"][key]
                    self.assertEqual((x % 2, y % 2, image.size[0] % 2, image.size[1] % 2), (0, 0, 0, 0))
                self.assertIn(f"overlay={x}:{y}:", graph_of(command))
            # Still layers below every moving element are part of the background image.
            self.assertNotIn("arm", assets["layers"])
        with tempfile.TemporaryDirectory() as folder:
            job = job_for(Path(folder), {"theme": "vinyl-player", "lyrics": LYRICS}, use_video=True)
            command = build_command(job, "ffmpeg", export_fps(job), build_assets(job))
            self.assertEqual(command.count("-loop"), 1, "video source: the background stays a looped input")

    def test_compositing_uses_several_threads(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as folder:
            job = job_for(Path(folder), {"theme": "flow-player", "lyrics": LYRICS}, use_video=False)
            for cores, expected in ((None, "2"), (1, "2"), (8, "8"), (64, "16")):
                with self.subTest(cores=cores), mock.patch("studio.export.os.cpu_count", return_value=cores):
                    command = build_command(job, "ffmpeg", export_fps(job), build_assets(job))
                    self.assertEqual(command[command.index("-filter_complex_threads") + 1], expected)
                    source = command.index(str(job["source"]))
                    self.assertEqual(command[source - 3:source], ["-threads", expected, "-i"], "the source decodes in parallel")

    def test_still_record_has_no_rotation(self):
        for theme in ("vinyl-player", "center-record", "turntable-player"):
            for speed, rotates in ((40, True), (0, False)):
                with self.subTest(theme=theme, speed=speed), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder)
                    job = job_for(path, {"theme": theme, "lyrics": LYRICS, "coverData": split_cover(),
                                         "vinylSecondsPerTurn": speed}, use_video=False)
                    graph = graph_of(build_command(job, "ffmpeg", export_fps(job), build_assets(job)))
                    self.assertEqual("rotate=" in graph, rotates)

    def test_custom_layout_moves_cover_and_hides_groups(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            project = {"theme": "flow-player", "lyrics": LYRICS,
                       "layouts": {"flow-player": {"cover": {"x": 60, "scale": .5}, "progress": {"visible": False}}}}
            job = job_for(path, project, use_video=True)
            assets = build_assets(job)
            graph = graph_of(build_command(job, "ffmpeg", 60, assets))
            self.assertNotIn("layout-progress.ass", graph)
            self.assertIn("scale=280:280", graph)          # 560 px cover at 50 %
            self.assertIn("overlay=154:126", graph)         # 94+60 = 154: moved by the layout transform

    def test_flow_rectangular_cover_and_chosen_font(self):
        family = any_installed_font()
        if family is None:
            self.skipTest("no fonts installed")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            layouts = {"flow-player": {**CUSTOM_FLOW, "lyrics": {**CUSTOM_FLOW["lyrics"], "font": family}}}
            job = job_for(path, {"theme": "flow-player", "lyrics": LYRICS, "layouts": layouts}, use_video=True)
            assets = build_assets(job)
            graph = graph_of(build_command(job, "ffmpeg", 60, assets))
            self.assertIn("scale=400:400:flags=lanczos,crop=400:300:0:50", graph)
            self.assertIn("fontsdir=fonts", graph)
            self.assertTrue(any((path / "fonts").iterdir()))
            self.assertIn(family, (path / "layout-lyrics.ass").read_text(encoding="utf-8"))

    def test_video_backdrop_blur_follows_the_setting(self):
        for blur, expected in ((None, "gblur=sigma=20,"), (0, None), (60, "gblur=sigma=30,")):
            with self.subTest(blur=blur), tempfile.TemporaryDirectory() as folder:
                project = {"theme": "flow-player", "lyrics": []}
                if blur is not None:
                    project["flowAmbientBlur"] = blur
                job = job_for(Path(folder), project, use_video=True)
                graph = graph_of(build_command(job, "ffmpeg", 60, build_assets(job)))
                ambient = graph.split("[ambient_src]tpad", 1)[1].split("[ambient]")[0]
                if expected:
                    self.assertIn(expected, ambient)
                else:
                    self.assertNotIn("gblur", ambient)

    def test_dynamic_background_loops_and_blurs(self):
        for blur in (0, 12):
            with self.subTest(blur=blur), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)
                job = job_for(path, {"theme": "flow-player", "lyrics": [], "flowBackgroundBlur": blur},
                              use_video=False, background=path / "bg.mp4")
                command = build_command(job, "ffmpeg", 30, build_assets(job))
                self.assertIn("-stream_loop", command)
                self.assertEqual("gblur=sigma=12" in graph_of(command), blur == 12)

    def test_transparent_record_cover_keeps_backing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            build_assets(job_for(path, {"theme": "vinyl-player", "lyrics": [], "coverData": transparent_cover()}, use_video=False))
            with Image.open(path / "layout-cover-source.png") as image:
                self.assertEqual(image.getpixel((150, 150)), (23, 38, 49))


@unittest.skipUnless(FFMPEG and FFPROBE, "FFmpeg not installed")
class EndToEndTests(unittest.TestCase):
    """Run the real pipeline on a 1 s clip for every theme and both source kinds."""

    def render(self, root, name, project, use_video, background=None):
        path = root / name
        path.mkdir()
        source = make_media(path, video=use_video)
        job = job_for(path, project, use_video=use_video, source=source, background=background)
        cleaned = []
        render_job(job, FFMPEG, lambda job, process: None,
                   lambda job, keep_output=False: cleaned.append(keep_output))
        self.assertEqual(job["state"], "done", job.get("error"))
        return path / "output.mp4"

    def probe(self, output):
        result = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(output)],
                                capture_output=True, text=True, check=True)
        return json.loads(result.stdout)["streams"]

    def test_every_theme_exports_video_and_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for theme in THEMES:
                for use_video in (True, False):
                    with self.subTest(theme=theme, video=use_video):
                        project = {"theme": theme, "lyrics": LYRICS, "title": "测试", "coverData": split_cover(),
                                   "lyricDisplay": "scroll"}
                        output = self.render(root, f"{theme}-{use_video}", project, use_video)
                        streams = self.probe(output)
                        video = next(s for s in streams if s["codec_type"] == "video")
                        self.assertEqual((video["width"], video["height"]),
                                         (1080, 1920) if theme in PORTRAIT else (1920, 1080))
                        self.assertEqual(video["r_frame_rate"], "60/1" if use_video else "30/1")
                        self.assertTrue(any(s["codec_type"] == "audio" for s in streams))

    def test_lyrics_change_the_picture_over_time(self):
        with tempfile.TemporaryDirectory() as folder:
            output = self.render(Path(folder), "flow", {"theme": "flow-player", "lyrics": LYRICS}, False)
            before, after = frame_at(output, .2), frame_at(output, .9)
            diff = ImageChops.difference(before.crop((780, 300, 1800, 800)), after.crop((780, 300, 1800, 800)))
            changed = sum(1 for value in diff.convert("L").getdata() if value > 40)
            self.assertGreater(changed, 500, "the highlighted line should move between 0.2 s and 0.9 s")

    def test_hidden_arm_is_absent_from_the_video(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            frames = []
            for visible in (True, False):
                project = {"theme": "vinyl-player", "lyrics": [], "layouts": {"vinyl-player": {"arm": {"visible": visible}}}}
                frames.append(frame_at(self.render(root, f"arm-{visible}", project, True), .1))
            diff = ImageChops.difference(frames[0], frames[1]).crop((430, 160, 770, 345))
            self.assertGreater(max(ImageStat.Stat(diff).mean), 1.0)

    def test_custom_flow_layout_exports(self):
        family = any_installed_font()
        layouts = {"flow-player": {key: {**value, **({"font": family} if family and key != "cover" else {})}
                                   for key, value in CUSTOM_FLOW.items()}}
        with tempfile.TemporaryDirectory() as folder:
            for use_video in (True, False):
                output = self.render(Path(folder), f"custom-{use_video}",
                                     {"theme": "flow-player", "lyrics": LYRICS, "layouts": layouts}, use_video)
                self.assertEqual(frame_at(output, .5).size, (1920, 1080))

    def test_dynamic_background_export(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "bg").mkdir()
            background = make_media(root / "bg", video=True, duration=.5)
            output = self.render(root, "bg-flow", {"theme": "flow-player", "lyrics": LYRICS}, False, background)
            self.assertEqual(frame_at(output, .3).size, (1920, 1080))

    def test_immersive_video_backdrop_export(self):
        with tempfile.TemporaryDirectory() as folder:
            output = self.render(Path(folder), "vb", {"theme": "immersive-lyrics", "lyrics": LYRICS,
                                                      "coverData": split_cover(), "immersiveBackdropBlur": 20}, True)
            frame = frame_at(output, .5)
            # The colour bars of the test video show through behind the lyrics (blurred, 45 %).
            colours = {frame.getpixel((x, 1200)) for x in range(0, 1080, 60)}
            self.assertGreater(len(colours), 6)

    def test_immersive_10bit_export(self):
        with tempfile.TemporaryDirectory() as folder:
            output = self.render(Path(folder), "ten", {"theme": "immersive-lyrics", "lyrics": LYRICS,
                                                       "coverData": split_cover(), "immersive10bit": True}, False)
            video = next(s for s in self.probe(output) if s["codec_type"] == "video")
            self.assertEqual((video["pix_fmt"], video["profile"]), ("yuv420p10le", "High 10"))

    def test_immersive_word_fill_moves_over_time(self):
        with tempfile.TemporaryDirectory() as folder:
            lyrics = [{"time": "00:00.00", "text": "一二三四五六七八", "translation": ""}]
            output = self.render(Path(folder), "fill", {"theme": "immersive-lyrics", "lyrics": lyrics}, False)
            box = (86, 480, 994, 640)   # the current line sits at the focus row
            early, late = frame_at(output, .15).crop(box), frame_at(output, .85).crop(box)
            bright = lambda image: sum(1 for value in image.convert("L").getdata() if value > 200)
            self.assertGreater(bright(late), bright(early) + 300, "more of the line is white later")


if __name__ == "__main__":
    unittest.main()
