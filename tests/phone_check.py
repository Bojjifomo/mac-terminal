"""Harness: a phone-sized browser against the running demo app while its screen is missing.

    pip install pillow playwright && python -m playwright install chromium
    python tests/phone_check.py [folder for screenshots]

sleep:  no display for a few seconds -> the picture must appear on the same connection, without a restart.
stuck:  the display never comes back -> the app must restart itself, and the phone must reconnect by itself.
button: "Restart app di Mac" and the report in the settings.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
PICTURE = "() => document.querySelector('#status').classList.contains('hide') && document.querySelector('#frame').width > 300"


class App:
    def __init__(self, fault="", heal_s=45):
        self.home = tempfile.mkdtemp()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        env = {**os.environ, "MAC_REMOTE_HOME": self.home, "MAC_REMOTE_HEAL_S": str(heal_s)}
        env.pop("MAC_REMOTE_HEALED_AT", None)
        self.p = subprocess.Popen([sys.executable, str(ROOT / "server.py"), "--demo", "--port", str(self.port),
                                   *(["--fault", fault] if fault else [])], env=env, stdout=subprocess.DEVNULL)
        for _ in range(100):
            try:
                self.token = json.loads((Path(self.home) / "config.json").read_text())["token"]
                self.health()
                return
            except (OSError, ValueError):
                time.sleep(0.1)
        raise SystemExit("the app did not start")

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}?token={self.token}"

    def health(self):
        return json.load(urllib.request.urlopen(self.url("/api/health"), timeout=5))

    def log(self):
        return (Path(self.home) / "mac-remote.log").read_text()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.p.terminate()
        self.p.wait()


def check(name, ok, note=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name} {note}", flush=True)
    if not ok:
        raise SystemExit(1)


def shot(page, name):
    if SHOTS:
        page.screenshot(path=str(SHOTS / f"{name}.png"))


def main():
    with sync_playwright() as pw:
        exe = os.environ.get("CHROMIUM")
        browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))

        def phone(app):
            page = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True).new_page()
            page.sockets = []
            page.on("websocket", lambda w: page.sockets.append(w))
            page.on("pageerror", lambda e: check("no script error", False, str(e)))
            page.goto(app.url("/"))
            return page

        with App("sleep:4") as app:
            page = phone(app)
            page.wait_for_function("() => document.querySelector('#status').textContent.includes('not found')", timeout=5000)
            before = len(page.sockets)                 # the page itself opens a few while loading
            shot(page, "sleep-error")
            page.wait_for_function(PICTURE, timeout=15000)
            check("sleep: picture comes back", True)
            check("sleep: same connection", len(page.sockets) == before, f"({before} -> {len(page.sockets)} sockets)")
            check("sleep: no restart", "restart app" not in app.log())

        with App("stuck", heal_s=3) as app:
            page = phone(app)
            page.wait_for_function(PICTURE, timeout=30000)
            check("stuck: app restarted itself, phone is back", "restart app" in app.log())
            check("stuck: still on the fast connection", page.evaluate("live.mode") == "ws")
            check("stuck: same process", app.p.poll() is None)

        with App() as app:
            page = phone(app)
            page.wait_for_function(PICTURE, timeout=15000)
            page.click("#gearBtn")
            page.click("#diagBtn")
            page.wait_for_function("() => document.querySelector('#diagOut').textContent.includes('uptimeS')")
            report = page.text_content("#diagOut")
            check("report: has the log, not the token", "mulai v" in report and app.token not in report)
            page.locator("#diagBtn").scroll_into_view_if_needed()
            shot(page, "settings")
            page.on("dialog", lambda d: d.accept())
            n = len(page.sockets)
            page.click("#restartBtn")
            deadline = time.time() + 20
            while len(page.sockets) <= n and time.time() < deadline:
                page.wait_for_timeout(200)
            page.wait_for_function(PICTURE, timeout=20000)
            page.wait_for_function("() => live.mode === 'ws' && live.ws && live.ws.readyState === 1", timeout=20000)
            check("button: restarted and reconnected", app.log().count("mulai v") == 2)
        browser.close()


if __name__ == "__main__":
    main()
