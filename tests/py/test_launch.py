"""Launcher: recognise what already runs on the port before starting."""
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import helpers
from studio import launch, server

assert helpers.ROOT  # importing helpers sets sys.path and silences request logs


class OldStudio(BaseHTTPRequestHandler):
    """Answers like earlier 歌切制作台 versions and honours /api/shutdown."""
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"available": True, "engine": "FFmpeg 直合 / 浏览器实时录制"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()
        def stop(instance=self.server):  # like the real studio: stop serving, then free the port
            instance.shutdown()
            instance.server_close()
        threading.Thread(target=stop, daemon=True).start()


class OtherApp(OldStudio):
    def do_GET(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def serve(handler):
    instance = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    return instance, thread


class LaunchTests(unittest.TestCase):
    def test_detects_free_this_older_and_other(self):
        self.assertEqual(launch.detect(free_port()), launch.FREE)
        current = server.SingleInstanceServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=current.serve_forever, daemon=True).start()
        try:
            self.assertEqual(launch.detect(current.server_port), launch.THIS)
        finally:
            current.shutdown()
            current.server_close()
        for handler, expected in ((OldStudio, launch.OLDER), (OtherApp, launch.OTHER)):
            instance, _ = serve(handler)
            try:
                self.assertEqual(launch.detect(instance.server_port), expected)
            finally:
                instance.shutdown()
                instance.server_close()

    def test_refusing_keeps_the_old_studio_running(self):
        instance, thread = serve(OldStudio)
        try:
            code = launch.launch(instance.server_port, open_browser=False, ask=lambda question: False)
            self.assertEqual(code, 1)
            self.assertTrue(thread.is_alive())
        finally:
            instance.shutdown()
            instance.server_close()

    def test_other_program_on_the_port_is_reported(self):
        instance, _ = serve(OtherApp)
        try:
            self.assertEqual(launch.launch(instance.server_port, open_browser=False, ask=lambda q: True), 1)
        finally:
            instance.shutdown()
            instance.server_close()

    def test_replaces_old_studio_with_this_version(self):
        instance, thread = serve(OldStudio)
        port = instance.server_port
        try:
            code = launch.launch(port, open_browser=False, ask=lambda question: True)
            instance.server_close()
            self.assertEqual(code, 0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(launch.detect(port), launch.THIS)
            # Running the launcher again just reuses the running service.
            self.assertEqual(launch.launch(port, open_browser=False, ask=lambda q: self.fail("asked")), 0)
        finally:
            launch.request_shutdown(port)
            launch.wait_until(lambda: not launch.port_open(port), 5)


if __name__ == "__main__":
    unittest.main()
