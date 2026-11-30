"""Start the studio from 启动制作台.bat: python -m studio.launch

Before starting, look at what is already listening on the port:
  - this version            -> just open the page
  - an older 歌切制作台       -> offer to close it, then start this version
  - something else / no answer -> explain and stop (never open the wrong page)
Only opens the browser once the new service answers.
"""
from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .server import APP_ID, APP_VERSION, DEFAULT_PORT

ROOT = Path(__file__).resolve().parent.parent

THIS = "this"        # this version is running
OLDER = "older"      # an earlier 歌切制作台 (has /api/status without our app id)
OTHER = "other"      # the port is busy, but not with a studio we recognise
FREE = "free"        # nothing is listening


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def detect(port: int) -> str:
    if not port_open(port):
        return FREE
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/status", timeout=3) as response:
            value = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, HTTPError, URLError):
        return OTHER
    if not isinstance(value, dict):
        return OTHER
    if value.get("app") == APP_ID and value.get("version") == APP_VERSION:
        return THIS
    # Every earlier studio answered /api/status with an FFmpeg "available" flag.
    return OLDER if "available" in value else OTHER


def request_shutdown(port: int) -> bool:
    request = Request(f"http://127.0.0.1:{port}/api/shutdown", data=b"", method="POST",
                      headers={"Origin": f"http://localhost:{port}"})
    try:
        with urlopen(request, timeout=5) as response:
            return response.status == 200
    except (OSError, HTTPError, URLError):
        return False


def wait_until(predicate, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(.2)
    return predicate()


def start_service(port: int) -> subprocess.Popen:
    """Start `python -m studio` in the background, without a console window."""
    executable = Path(sys.executable)
    windowless = executable.with_name("pythonw.exe")
    if windowless.is_file():
        executable = windowless
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    return subprocess.Popen([str(executable), "-B", "-m", "studio", "--port", str(port)], cwd=ROOT,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=flags, close_fds=True)


def ask_yes(question: str) -> bool:
    try:
        answer = input(question + " [Y/n] ").strip().lower()
    except EOFError:
        return False
    return answer in ("", "y", "yes", "是")


def launch(port: int = DEFAULT_PORT, *, open_browser: bool = True, ask=ask_yes) -> int:
    url = f"http://localhost:{port}/"
    state = detect(port)
    if state == THIS:
        print(f"歌切制作台已经在运行：{url}")
    else:
        if state == OLDER:
            print(f"检测到旧版歌切制作台正在运行，它占用了端口 {port}。")
            if not ask("关闭旧版（会停止它正在进行的合成）并启动新版吗？"):
                print("已取消。旧版仍在运行；如需使用新版，请先在旧版页面点“关闭制作台”。")
                return 1
            if not request_shutdown(port) or not wait_until(lambda: not port_open(port), 10):
                print("没能自动关闭旧版。请在旧版页面右上角点“关闭制作台”，")
                print("或在任务管理器里结束 python.exe / pythonw.exe，然后重新运行启动脚本。")
                return 1
            print("旧版已关闭。")
        elif state == OTHER:
            print(f"端口 {port} 被其他程序占用，无法启动歌切制作台。")
            print("请关闭占用该端口的程序（或在任务管理器里结束残留的 python.exe）后重试。")
            return 1
        print("正在启动歌切制作台……")
        process = start_service(port)
        if not wait_until(lambda: detect(port) == THIS or process.poll() is not None, 20) or detect(port) != THIS:
            print("歌切制作台没能启动。可以在本文件夹打开命令行运行 `python -m studio` 查看错误信息。")
            return 1
        print(f"已启动：{url}")
    if open_browser:
        webbrowser.open(url)
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="启动歌切制作台")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    raise SystemExit(launch(args.port, open_browser=not args.no_browser))


if __name__ == "__main__":
    main()
