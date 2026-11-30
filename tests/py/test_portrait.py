"""9:16 portrait themes: 沉浸歌词 (immersive-lyrics) and 唱机 (turntable-player)."""
import re
import tempfile
import unittest
from pathlib import Path

from helpers import LYRICS, split_cover
from studio import portrait, server
from studio.ass import write_ass
from studio.common import canvas_size
from studio.layers import LayoutRenderer

PORTRAIT = ("immersive-lyrics", "turntable-player")


def ass_text(project, duration=3, **kwargs):
    with tempfile.TemporaryDirectory() as folder:
        return write_ass(project, duration, Path(folder) / "out.ass", **kwargs).read_text(encoding="utf-8")


class GeometryTests(unittest.TestCase):
    def test_canvas_sizes(self):
        for theme in PORTRAIT:
            self.assertEqual(canvas_size(theme), (1080, 1920))
        self.assertEqual(canvas_size("flow-player"), (1920, 1080))

    def test_fill_and_rows_match_the_preview_rules(self):
        self.assertEqual(portrait.line_fill([1, 3, 4], 0, 2, 6), .5)
        self.assertEqual(portrait.line_fill([1, 3, 4], 2, 5, 6), .5)
        self.assertEqual(portrait.active_line([1, 2], 1.99), 1)
        self.assertEqual(portrait.row_fills([100, 50], .5), [75, 0])

    def test_immersive_layout_focuses_the_current_line(self):
        frame = portrait.lyric_frame("immersive-lyrics", (66, 360, 948, 1080), {"main": 76, "translation": 38})
        self.assertEqual((frame["x"], frame["width"], frame["focus"], frame["row"], frame["gap"]), (86, 908, 560, 96, 64))
        lines = [{"time": t, "text": f"第{t}句"} for t in (0, 2, 4, 6)]
        blocks = portrait.immersive_blocks(lines, float, lambda text: 100, lambda text: 50, frame)
        layout = portrait.immersive_layout(blocks, 2.5, 10, frame)
        current = next(b for b in layout["blocks"] if b["current"])
        self.assertEqual(current["index"], 1)
        self.assertEqual(round(current["top"]), frame["focus"])
        self.assertEqual(current["fill"], .25)
        self.assertTrue(all(b["blur"] > 0 for b in layout["blocks"] if not b["current"]))

    def test_geometry_matches_the_preview_defaults(self):
        g = portrait.progress_layout("turntable-player", (71, 1580, 938, 120), {"current": 34, "total": 34})
        self.assertEqual((g["x"], g["width"], g["y"], g["timeBaseline"]), (83, 914, 1610, 1680))
        c = portrait.controls_layout("immersive-lyrics", (220, 1680, 640, 130))
        self.assertEqual((c["prev"], c["play"], c["next"], c["y"], c["scale"]), (290, 540, 790, 1745, 1))
        i = portrait.info_layout("turntable-player", (83, 1093, 914, 190), {"title": 72, "artist": 46})
        self.assertEqual((i["title_baseline"], i["artist_baseline"]), (1175, 1262))
        f = portrait.footer_layout((594, 1840, 400, 60), 24)
        self.assertEqual((f["right"], f["baseline"]), (994, 1874))


class LayerTests(unittest.TestCase):
    def test_every_group_paints_on_a_portrait_canvas(self):
        for theme in PORTRAIT:
            for use_video in (False, True):
                with self.subTest(theme=theme, video=use_video):
                    renderer = LayoutRenderer({"theme": theme, "title": "歌名", "artist": "主播", "footer": "页脚",
                                               "coverData": split_cover()}, 3, use_video)
                    self.assertEqual(renderer.background.size, (1080, 1920))
                    self.assertNotIn("lyrics", renderer.painters)
                    for key, painter in renderer.painters.items():
                        layer = painter(0)
                        self.assertEqual(layer.size, (1080, 1920))
                        self.assertIsNotNone(layer.getchannel("A").getbbox(), f"{theme}/{key} painted nothing")

    def test_turntable_background_takes_the_cover_tint(self):
        def corner(colors):
            renderer = LayoutRenderer({"theme": "turntable-player", "hydrogenBackgroundColors": colors}, 3, False)
            return renderer.background.getpixel((540, 1900))
        self.assertNotEqual(corner(["#d42e1c"] * 3), corner(["#1c4ed4"] * 3))


    def test_layout_moves_resizes_and_hides(self):
        base = {"theme": "immersive-lyrics", "title": "歌名", "footer": "页脚文字", "coverData": split_cover()}
        moved = dict(base, layouts={"immersive-lyrics": {
            "cover": {"width": 300, "height": 150}, "footer": {"x": -400, "sizes": {"footer": 40}},
            "controls": {"visible": False}}})
        plain, custom = LayoutRenderer(base, 3, False), LayoutRenderer(moved, 3, False)
        cover = custom.painters["cover"](0).getchannel("A").point(lambda a: 255 if a > 200 else 0).getbbox()
        self.assertEqual((cover[2] - cover[0], cover[3] - cover[1]), (300, 150))   # solid art, not the soft shadow
        footer_plain = plain.painters["footer"](0).getchannel("A").getbbox()
        footer_big = custom.painters["footer"](0).getchannel("A").getbbox()
        self.assertGreater(footer_big[3] - footer_big[1], footer_plain[3] - footer_plain[1])
        self.assertFalse(custom.layout["controls"]["visible"])

    def test_footer_sits_bottom_right(self):
        for theme in PORTRAIT:
            renderer = LayoutRenderer({"theme": theme, "footer": "页脚文字"}, 3, False)
            box = renderer.painters["footer"](0).getchannel("A").getbbox()
            self.assertGreater(box[0], 540)
            self.assertGreater(box[1], 1800)
            self.assertIsNone(LayoutRenderer({"theme": theme}, 3, False).painters["footer"](0).getbbox())


class AssTests(unittest.TestCase):
    def test_portrait_header_and_lyrics(self):
        for theme in PORTRAIT:
            with self.subTest(theme=theme):
                text = ass_text({"theme": theme, "lyrics": LYRICS})
                self.assertIn("PlayResX: 1080", text)
                self.assertIn("PlayResY: 1920", text)
                for line in LYRICS:
                    self.assertIn(line["text"], text)
                self.assertIn("\\t(", text, "the word fill animates a clip")
                self.assertIn("\\clip", text)

    def test_progress_only_has_no_lyrics(self):
        for theme in PORTRAIT:
            with self.subTest(theme=theme):
                self.assertNotIn("第一句歌词", ass_text({"theme": theme, "lyrics": LYRICS}, only="progress"))

    def test_lyrics_follow_the_area_font_and_size(self):
        layouts = {"immersive-lyrics": {"lyrics": {"width": 600, "sizes": {"main": 50}, "font": "SomeFont"}}}
        text = ass_text({"theme": "immersive-lyrics", "lyrics": LYRICS, "layouts": layouts}, only="lyrics")
        self.assertIn("\\clip(66,360,666,1440)", text)
        default = ass_text({"theme": "immersive-lyrics", "lyrics": LYRICS}, only="lyrics")
        size = lambda value: max(float(v) for v in re.findall(r"\\fs([0-9.]+)", value))
        self.assertLess(size(text), size(default))

    def test_server_accepts_portrait_themes(self):
        for theme in PORTRAIT:
            fields = server.validate_export_request({"duration": 3, "filename": "a", "useVideo": False,
                                                     "project": {"theme": theme, "lyrics": LYRICS}})
            self.assertEqual(fields["project"]["theme"], theme)


if __name__ == "__main__":
    unittest.main()
