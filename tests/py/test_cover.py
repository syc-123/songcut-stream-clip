"""视频封面 on the service side: embedding the cover JPEG in the MP4, bundled fonts."""
import base64
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from helpers import FFMPEG, FFPROBE, LYRICS
from studio import server
from studio.common import BUNDLED_FONT_DIR, bundled_fonts, font_face, system_fonts
from studio.export import embed_cover


def jpeg(size=(320, 180)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 40, 90)).save(buffer, "JPEG")
    return buffer.getvalue()


def request(**extra):
    return {"duration": 3, "filename": "a", "useVideo": False, "project": {"theme": "flow-player", "lyrics": LYRICS}, **extra}


class EmbedRequestTests(unittest.TestCase):
    def test_no_cover_by_default(self):
        self.assertIsNone(server.validate_export_request(request())["embed_cover"])

    def test_jpeg_cover_is_decoded(self):
        data = jpeg()
        fields = server.validate_export_request(request(embedCover="data:image/jpeg;base64," + base64.b64encode(data).decode()))
        self.assertEqual(fields["embed_cover"], data)

    def test_other_payloads_are_refused(self):
        png = io.BytesIO(); Image.new("RGB", (4, 4)).save(png, "PNG")
        for value in ("data:image/png;base64," + base64.b64encode(png.getvalue()).decode(),
                      "data:image/jpeg;base64,not base64!!", "data:image/jpeg;base64," + base64.b64encode(b"hello").decode(), 42):
            with self.subTest(value=str(value)[:30]), self.assertRaises(ValueError):
                server.validate_export_request(request(embedCover=value))


@unittest.skipUnless(FFMPEG and FFPROBE, "FFmpeg not installed")
class EmbedTests(unittest.TestCase):
    def test_cover_becomes_the_mp4_thumbnail(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:d=1", "-f", "lavfi", "-i",
                            "sine=d=1", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(folder / "output.mp4")], check=True)
            embed_cover(FFMPEG, folder, jpeg((640, 360)))
            streams = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json",
                                                 str(folder / "output.mp4")], capture_output=True, text=True,
                                                check=True).stdout)["streams"]
            kinds = [(s["codec_type"], s.get("disposition", {}).get("attached_pic", 0)) for s in streams]
            self.assertEqual(kinds, [("video", 0), ("audio", 0), ("video", 1)])
            self.assertEqual((streams[2]["width"], streams[2]["height"]), (640, 360))
            self.assertFalse((folder / "output-cover.mp4").exists())


class BundledFontTests(unittest.TestCase):
    def test_manifest_files_and_licenses_exist(self):
        fonts = bundled_fonts()
        self.assertGreaterEqual(len(fonts), 20)
        for item in fonts:
            self.assertTrue((BUNDLED_FONT_DIR / item["file"]).is_file(), item["file"])
            stem = item["file"].rsplit(".", 1)[0]
            self.assertTrue((BUNDLED_FONT_DIR / "licenses" / f"{stem}-OFL.txt").is_file(), stem)
        css = (BUNDLED_FONT_DIR / "fonts.css").read_text(encoding="utf-8")
        for item in fonts:
            self.assertIn(f'font-family:"{item["family"]}"', css)

    def test_fixed_weight_fonts_are_available_to_the_video_export(self):
        installed = system_fonts()
        self.assertIn("ZCOOL KuaiLe", installed)
        self.assertEqual(installed["ZCOOL KuaiLe"]["label"], "站酷快乐体")
        self.assertTrue(font_face("ZCOOL KuaiLe")[0].endswith("ZCOOLKuaiLe-Regular.ttf"))
        self.assertTrue(font_face("Zen Maru Gothic", bold=True)[0].endswith("ZenMaruGothic-Bold.ttf"))
        # Variable fonts would render their thinnest instance in Pillow / libass: cover editor only.
        self.assertNotIn(str(BUNDLED_FONT_DIR / "NotoSansSC-VF.ttf"), [e["regular"] and e["regular"][0] for e in installed.values()])

    def test_font_list_starts_with_bundled_fonts(self):
        fonts = server.font_list()
        self.assertTrue(fonts[0]["bundled"])
        self.assertEqual(fonts[0]["family"], next(i["family"] for i in bundled_fonts() if " " not in i["weight"]))


if __name__ == "__main__":
    unittest.main()
