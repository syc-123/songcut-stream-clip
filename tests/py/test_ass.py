"""ASS animation: lyrics and progress written for libass."""
import re
import tempfile
import unittest
from pathlib import Path

from helpers import LYRICS
from studio.ass import ass_size, escape_ass, write_alpha_ass, write_ass
from studio.center_record import lyric_motion
from studio.common import parse_time


def ass_text(project, duration=3, **kwargs):
    with tempfile.TemporaryDirectory() as folder:
        return write_ass(project, duration, Path(folder) / "out.ass", **kwargs).read_text(encoding="utf-8")


class AssTests(unittest.TestCase):
    def test_every_theme_writes_each_lyric(self):
        for theme in ("flow-player", "vinyl-player", "hydrogen-player", "center-record"):
            with self.subTest(theme=theme):
                text = ass_text({"theme": theme, "lyrics": LYRICS, "lyricDisplay": "scroll"}, only="lyrics")
                for line in LYRICS:
                    self.assertIn(line["text"], text)
                self.assertTrue(text.startswith("[Script Info]"))

    def test_progress_only_file_has_no_lyrics(self):
        text = ass_text({"theme": "vinyl-player", "lyrics": LYRICS}, only="progress")
        self.assertNotIn("第一句歌词", text)
        self.assertIn("\\t(0,3000,\\fscx100)", text)

    def test_user_text_cannot_inject_override_tags(self):
        self.assertEqual(escape_ass("{\\b1}a\nb"), "\\{\\\\b1\\}a\\Nb")

    def test_millisecond_timestamps_are_kept(self):
        project = {"theme": "center-record", "lyrics": [
            {"time": "00:01.001", "text": "甲"}, {"time": "00:02.001", "text": "乙"}, {"time": "00:03.001", "text": "丙"}]}
        text = ass_text(project, 4, only="lyrics")
        for value in ("甲", "乙", "丙"):
            self.assertIn(value, text)
        self.assertIn("0:00:01.01", text)

    def test_scroll_mode_adds_transition_samples(self):
        timeline = ass_text({"theme": "flow-player", "lyrics": LYRICS}, only="lyrics")
        scroll = ass_text({"theme": "flow-player", "lyrics": LYRICS, "lyricDisplay": "scroll"}, only="lyrics")
        self.assertGreater(scroll.count("Dialogue:"), timeline.count("Dialogue:"))

    def test_hydrogen_white_strip_sweeps_in(self):
        text = ass_text({"theme": "hydrogen-player", "lyrics": LYRICS}, only="lyrics")
        strips = [line for line in text.splitlines() if "\\p1" in line and "&HF3F1EF&" in line]
        widths = {line.split(" l ")[1].split(" ")[0] for line in strips}
        self.assertGreater(len(widths), 3, "the white bar should grow over several samples")

    def test_center_record_lines_cross_fade(self):
        rows = lyric_motion(LYRICS, 0.6, parse_time)
        self.assertEqual(len(rows), 2)
        self.assertTrue(0 < rows[0]["alpha"] < 1 and rows[0]["offset"] < 0)
        self.assertTrue(0 < rows[1]["alpha"] < 1 and rows[1]["offset"] > 0)

    def test_empty_lyrics_show_a_hint(self):
        self.assertIn("导入歌词后", ass_text({"theme": "flow-player", "lyrics": []}, only="lyrics"))

    def test_alpha_copy_turns_every_colour_white(self):
        with tempfile.TemporaryDirectory() as folder:
            source = write_ass({"theme": "hydrogen-player", "lyrics": LYRICS}, 2, Path(folder) / "a.ass")
            text = write_alpha_ass(source, Path(folder) / "b.ass").read_text(encoding="utf-8")
            colours = set(re.findall(r"\\c(&H[0-9A-F]{6}&)", text))
            self.assertEqual(colours, {"&HFFFFFF&"})
            self.assertIn("\\alpha&H", text)   # transparency is kept

    def test_ass_size_converts_em_to_line_height(self):
        self.assertGreater(ass_size(30), 30 * 1.2)   # every CJK UI font is taller than 1.2 em
        self.assertLess(ass_size(30), 30 * 1.6)

    def test_current_lyric_zoom_and_line_spacing(self):
        def events(options):
            project = {"theme": "flow-player", "lyrics": LYRICS[:2],
                       "layouts": {"flow-player": {"lyrics": {"options": options}}}}
            lines = ass_text(project, 3, only="lyrics").splitlines()
            at_start = [line for line in lines if line.startswith("Dialogue") and ",0:00:00.00," in line]
            return {text: line for text in ("第一句歌词", "第二句歌词") for line in at_start if text in line}
        size = lambda line: float(re.search(r"\\fs([\d.]+)", line).group(1))
        top = lambda line: float(re.search(r"\\pos\([\d.]+,([\d.-]+)\)", line).group(1))
        default, big, wide = events({}), events({"activeScale": 200}), events({"lineSpacing": 200})
        self.assertIn("\\b1", default["第一句歌词"])                     # the current line stays bold
        self.assertAlmostEqual(size(big["第一句歌词"]) / size(default["第一句歌词"]), 200 / 118, delta=.02)
        gap = lambda e: top(e["第二句歌词"]) - top(e["第一句歌词"])
        self.assertAlmostEqual(gap(wide) - gap(default), 148 * 33 * 1.18 / 39, delta=2)

    def test_missing_font_falls_back_to_theme_font(self):
        project = {"theme": "flow-player", "lyrics": LYRICS,
                   "layouts": {"flow-player": {"lyrics": {"font": "这台电脑没有的字体"}}}}
        text = ass_text(project, only="lyrics")
        self.assertNotIn("这台电脑没有的字体", text)
        self.assertIn("\\fnMicrosoft YaHei", text)

    def test_legacy_theme_falls_back_to_flow_layout(self):
        legacy = ass_text({"theme": "paper", "lyrics": LYRICS}, only="lyrics")
        flow = ass_text({"theme": "flow-player", "lyrics": LYRICS}, only="lyrics")
        self.assertEqual(legacy, flow)


if __name__ == "__main__":
    unittest.main()
