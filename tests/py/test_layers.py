"""Still layers: layout normalization, transforms and per-theme painters."""
import unittest

from PIL import Image

from helpers import solid_cover, split_cover, transparent_cover  # noqa: F401  (sets sys.path)
from studio.common import cover_image, theme_of
from studio.layers import LayoutRenderer, normalize_layout, transform_layer

THEMES = ("flow-player", "vinyl-player", "hydrogen-player", "center-record")


class LayoutTests(unittest.TestCase):
    def test_bad_values_fall_back_to_identity(self):
        layout = normalize_layout({"theme": "flow-player", "layouts": {"flow-player": {
            "cover": {"scale": float("inf"), "x": float("nan")}, "info": {"visible": False}}}})
        self.assertEqual(layout["cover"], {"x": 0, "y": 0, "scale": 1, "visible": True})
        self.assertFalse(layout["info"]["visible"])

    def test_scale_is_clamped(self):
        layout = normalize_layout({"theme": "flow-player", "layouts": {"flow-player": {"cover": {"scale": 9}}}})
        self.assertEqual(layout["cover"]["scale"], 2)

    def test_legacy_vinyl_cover_transform_moves_arm_with_it(self):
        layout = normalize_layout({"theme": "vinyl-player", "layouts": {"vinyl-player": {
            "cover": {"x": 100, "y": -30, "scale": 1.5, "visible": False}}}})
        self.assertEqual(layout["arm"], {"x": 175, "y": -30.5, "scale": 1.5, "visible": False})

    def test_removed_themes_open_as_flow_player(self):
        for legacy in ("paper", "rainy-night", None):
            self.assertEqual(theme_of({"theme": legacy}), "flow-player")
        self.assertIn("footer", normalize_layout({"theme": "paper"}))

    def test_transform_moves_and_scales_only_ink(self):
        image = Image.new("RGBA", (1920, 1080))
        image.putpixel((100, 100), (255, 0, 0, 255))
        moved = transform_layer(image, {"x": 100, "y": 100}, {"x": 50, "y": 20, "scale": 2, "visible": True})
        self.assertEqual(moved.getpixel((10, 10)), (0, 0, 0, 0))
        self.assertGreater(moved.getpixel((150, 120))[3], 0)
        self.assertEqual(moved.getpixel((100, 100))[3], 0)


class PainterTests(unittest.TestCase):
    def test_every_theme_paints_every_still_group(self):
        for theme in THEMES:
            with self.subTest(theme=theme):
                renderer = LayoutRenderer({"theme": theme, "title": "歌名", "artist": "主播", "footer": "页脚"}, 3, False)
                self.assertEqual(renderer.background.size, (1920, 1080))
                self.assertNotIn("lyrics", renderer.painters)
                self.assertNotIn("progress", renderer.painters)
                for key, painter in renderer.painters.items():
                    self.assertIsNotNone(painter(0).getchannel("A").getbbox(), f"{theme}/{key} painted nothing")

    def test_flow_background_follows_cover_colours(self):
        warm = LayoutRenderer({"theme": "flow-player", "coverData": solid_cover("#d42e1c"),
                               "hydrogenBackgroundColors": ["#4a1516", "#51221e", "#392321"]}, 3, False)
        cool = LayoutRenderer({"theme": "flow-player", "coverData": solid_cover("#183bd4"),
                               "hydrogenBackgroundColors": ["#101c49", "#1b2550", "#262d52"]}, 3, False)
        w, c = warm.background.getpixel((1700, 150)), cool.background.getpixel((1700, 150))
        self.assertGreater(w[0], w[2])
        self.assertGreater(c[2], c[0])

    def test_transparent_cover_keeps_solid_backing(self):
        flow = LayoutRenderer({"theme": "flow-player", "coverData": transparent_cover()}, 3, False)
        self.assertEqual(flow.painters["cover"](0).getpixel((374, 406)), (23, 38, 49, 255))
        hydrogen = LayoutRenderer({"theme": "hydrogen-player", "coverData": transparent_cover()}, 3, False)
        self.assertEqual(hydrogen.painters["cover"](0).getpixel((288, 340)), (23, 38, 49, 255))

    def test_cover_transform_changes_the_crop(self):
        centered = cover_image(split_cover())
        shifted = cover_image(split_cover(), {"x": 1, "y": 0, "scale": 3})
        self.assertEqual(centered.size, shifted.size)
        self.assertNotEqual(centered.tobytes(), shifted.tobytes())

    def test_vinyl_custom_background_image(self):
        image = solid_cover("#20c060", 32)
        renderer = LayoutRenderer({"theme": "vinyl-player", "vinylBackgroundMode": "custom-image",
                                   "vinylBackgroundData": image}, 3, False)
        r, g, b, _ = renderer.background.getpixel((1800, 60))
        self.assertGreater(g, r)
        self.assertGreater(g, b)

    def test_hydrogen_light_appearance_uses_dark_ink(self):
        dark = LayoutRenderer({"theme": "hydrogen-player"}, 3, False).background.getpixel((1200, 600))
        light = LayoutRenderer({"theme": "hydrogen-player", "hydrogenAppearance": "light"}, 3, False).background.getpixel((1200, 600))
        self.assertGreater(sum(light[:3]), sum(dark[:3]))


if __name__ == "__main__":
    unittest.main()
