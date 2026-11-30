"""9:16 portrait themes: 沉浸歌词 (immersive-lyrics) and 唱机 (turntable-player)."""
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
        lines = [{"time": t, "text": f"第{t}句"} for t in (0, 2, 4, 6)]
        blocks = portrait.immersive_blocks(lines, float, lambda text: 100, lambda text: 50)
        layout = portrait.immersive_layout(blocks, 2.5, 10)
        current = next(b for b in layout["blocks"] if b["current"])
        self.assertEqual(current["index"], 1)
        self.assertEqual(round(current["top"]), portrait.IMMERSIVE["lyrics"]["focus"])
        self.assertEqual(current["fill"], .25)
        self.assertTrue(all(b["blur"] > 0 for b in layout["blocks"] if not b["current"]))


class LayerTests(unittest.TestCase):
    def test_every_group_paints_on_a_portrait_canvas(self):
        for theme in PORTRAIT:
            for use_video in (False, True):
                with self.subTest(theme=theme, video=use_video):
                    renderer = LayoutRenderer({"theme": theme, "title": "歌名", "artist": "主播",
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

    def test_server_accepts_portrait_themes(self):
        for theme in PORTRAIT:
            fields = server.validate_export_request({"duration": 3, "filename": "a", "useVideo": False,
                                                     "project": {"theme": theme, "lyrics": LYRICS}})
            self.assertEqual(fields["project"]["theme"], theme)


if __name__ == "__main__":
    unittest.main()
