"""Local service: request validation, the export API, shutdown, and headless start."""
import http.client
import json
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen

from helpers import FFMPEG, ROOT, make_media
from studio import close, server
from studio.contrast import sample_rectangle, timeline


class FakeProcess:
    def __init__(self):
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True


class RunningServer:
    def __enter__(self):
        self.instance = server.SingleInstanceServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.instance.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.instance.server_port
        return self

    def request(self, method, path, body=None, headers=None):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Origin": f"http://localhost:{self.port}", **(headers or {})}
        client.request(method, path, body=body, headers=headers)
        response = client.getresponse()
        data = response.read()
        client.close()
        return response.status, data

    def __exit__(self, *exc):
        self.instance.shutdown()
        self.instance.server_close()


class ValidationTests(unittest.TestCase):
    def body(self, **changes):
        value = {"duration": 10, "useVideo": False, "filename": "a/b", "project": {
            "theme": "flow-player", "lyrics": [{"time": "00:01.00", "text": "a"}, {"time": "00:12.00", "text": "late"}]}}
        value.update(changes)
        return value

    def test_lines_after_the_end_are_dropped_and_filename_cleaned(self):
        fields = server.validate_export_request(self.body())
        self.assertEqual([line["text"] for line in fields["project"]["lyrics"]], ["a"])
        self.assertEqual(fields["filename"], "ab")

    def test_rejects_bad_input(self):
        cases = [
            self.body(duration=0),
            self.body(duration=4000),
            self.body(project={"theme": "paper", "lyrics": []}),
            self.body(project={"theme": "flow-player", "lyrics": [{"time": "1:2:3:4", "text": "x"}]}),
            self.body(useVideo=True, placement={"dx": 0, "dy": 0, "dw": 10, "dh": 10}),
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises((ValueError, KeyError)):
                server.validate_export_request(value)

    def test_missing_libass_is_reported(self):
        server.ffmpeg_supports_ass.cache_clear()
        with patch.object(server, "find_ffmpeg", return_value="ffmpeg"), \
                patch.object(server, "ffmpeg_supports_ass", return_value=False):
            with self.assertRaisesRegex(ValueError, "ASS"):
                server.require_ffmpeg()


class ContrastTests(unittest.TestCase):
    def test_brightness_hysteresis(self):
        values = timeline([220, 128, 128, 20], 5)
        self.assertEqual(values[:2], [1, 1])
        self.assertTrue(0 < values[-1] < 1)
        self.assertEqual(timeline([], 5), [])

    def test_sample_rectangles_follow_layout_and_theme(self):
        moved = {"theme": "flow-player", "layouts": {"flow-player": {"info": {"x": 120, "y": 30, "scale": 1}}}}
        self.assertNotEqual(sample_rectangle(moved, "info"), sample_rectangle({"theme": "flow-player"}, "info"))
        self.assertGreater(sample_rectangle({"theme": "vinyl-player"}, "lyrics")[0],
                           sample_rectangle({"theme": "flow-player"}, "lyrics")[0])


class HttpTests(unittest.TestCase):
    def test_serves_page_and_status(self):
        with RunningServer() as running:
            status, page = running.request("GET", "/")
            self.assertEqual(status, 200)
            self.assertIn(b"js/app/main.js", page)
            status, data = running.request("GET", "/api/status")
            self.assertEqual(status, 200)
            status_value = json.loads(data)
            self.assertEqual(status_value["app"], server.APP_ID)
            self.assertEqual(set(status_value), {"app", "version", "available", "ass"})
            self.assertEqual(running.request("GET", "/api/nothing")[0], 404)

    def test_lists_installed_fonts(self):
        with RunningServer() as running:
            status, data = running.request("GET", "/api/fonts")
            self.assertEqual(status, 200)
            fonts = json.loads(data)["fonts"]
            self.assertIsInstance(fonts, list)
            for item in fonts:
                self.assertEqual(set(item), {"family", "label", "bundled"})

    def test_rejects_other_origins(self):
        with RunningServer() as running:
            status, _ = running.request("POST", "/api/exports", b"{}", {"Origin": "http://evil.example"})
            self.assertEqual(status, 403)

    def test_shutdown_stops_server_and_running_export(self):
        process = FakeProcess()
        job = {"id": "shutdown-test", "path": Path("unused"), "lock": threading.Lock(),
               "state": "rendering", "process": process, "thread": threading.current_thread()}
        server.JOBS[job["id"]] = job
        try:
            with RunningServer() as running:
                self.assertEqual(running.request("POST", "/api/shutdown")[0], 200)
                running.thread.join(3)
                self.assertFalse(running.thread.is_alive())
            self.assertEqual(job["state"], "cancelled")
            self.assertTrue(process.terminated)
        finally:
            server.JOBS.pop(job["id"], None)

    def test_close_helper_stops_the_server(self):
        with RunningServer() as running:
            self.assertTrue(close.request_shutdown(running.port))
            running.thread.join(3)
            self.assertFalse(running.thread.is_alive())

    @unittest.skipUnless(FFMPEG, "FFmpeg not installed")
    def test_full_export_round_trip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder, RunningServer() as running:
            media = make_media(Path(folder), video=False, duration=.6).read_bytes()
            body = json.dumps({"duration": .6, "useVideo": False, "filename": "测试",
                               "project": {"theme": "hydrogen-player", "lyrics": [{"time": "00:00.10", "text": "歌词"}]}}).encode()
            status, data = running.request("POST", "/api/exports", body, {"Content-Type": "application/json"})
            self.assertEqual(status, 200, data)
            job_id = json.loads(data)["id"]
            self.assertEqual(running.request("POST", f"/api/exports/{job_id}/media", media)[0], 200)
            self.assertEqual(running.request("POST", f"/api/exports/{job_id}/finish")[0], 200)
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                state = json.loads(running.request("GET", f"/api/exports/{job_id}/status")[1])
                if state["state"] in ("done", "error"):
                    break
                time.sleep(.3)
            self.assertEqual(state["state"], "done", state.get("error"))
            status, video = running.request("GET", f"/api/exports/{job_id}/download")
            self.assertEqual(status, 200)
            self.assertEqual(video[4:8], b"ftyp")
            # The server drops the job right after the last byte is sent.
            deadline = time.monotonic() + 3
            while job_id in server.JOBS and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertNotIn(job_id, server.JOBS)


class HeadlessStartTests(unittest.TestCase):
    def test_starts_without_console_streams(self):
        """pythonw.exe has no stdout/stderr; the server must still answer requests."""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        code = ("import sys; sys.stdout=None; sys.stderr=None; from studio.server import main; "
                "main(['--port', sys.argv[1]])")
        process = subprocess.Popen([sys.executable, "-B", "-c", code, str(port)], cwd=ROOT,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while True:
                try:
                    with urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1) as response:
                        self.assertEqual(response.status, 200)
                    break
                except OSError:
                    if time.monotonic() > deadline or process.poll() is not None:
                        self.fail("server did not start")
                    time.sleep(.1)
        finally:
            process.terminate()
            process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
