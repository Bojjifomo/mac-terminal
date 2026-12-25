"""A pretend Mac for trying the app without one (`python3 server.py --demo`) and for the tests.

The screen is drawn with Pillow: a desktop, a notes window that shows what you type, and the pointer.
"""
from __future__ import annotations

import io
import threading
import time

import display as displib

W, H = 1512, 982                                      # a 14" MacBook Pro, in points
DEMO_MODES = [
    {"w": 3840, "h": 2160, "hidpi": False, "hz": 60.0, "usable": True},
    {"w": 2560, "h": 1440, "hidpi": True, "hz": 60.0, "usable": True},
    {"w": 1920, "h": 1080, "hidpi": True, "hz": 60.0, "usable": True},
    {"w": 1600, "h": 900, "hidpi": True, "hz": 60.0, "usable": True},
    {"w": 1512, "h": 982, "hidpi": True, "hz": 120.0, "usable": True},
    {"w": 1280, "h": 720, "hidpi": True, "hz": 60.0, "usable": True},
]


class DemoInput:
    def __init__(self, width: int = W, height: int = H):
        self.w, self.h = float(width), float(height)
        self._orig_res: dict | None = None
        self.x, self.y = self.w / 2, self.h / 2
        self.text_buf = "Ketik dari HP, muncul di sini.\n"
        self.log: list[tuple] = []
        self.lock = threading.Lock()
        self.changed = time.monotonic()

    def _touch(self, *row):
        with self.lock:
            self.log.append(row)
            self.log = self.log[-200:]
            self.changed = time.monotonic()

    def pos(self):
        return self.x, self.y

    def displays(self):
        return [{"id": 1, "x": 0.0, "y": 0.0, "w": self.w, "h": self.h}]

    def display_modes(self, display_id: int):
        modes = displib.dedupe_modes(DEMO_MODES)
        return [displib.public_mode(m, self.w, self.h) for m in modes]

    def original_resolution(self, display_id: int):
        return dict(self._orig_res) if self._orig_res else None

    def set_resolution(self, display_id: int, *, w: int | None = None, h: int | None = None,
                       preset: str | None = None, restore: bool = False) -> dict:
        if restore or preset in ("original", "restore"):
            if not self._orig_res:
                return {"changed": False, "restored": True, "w": int(self.w), "h": int(self.h), "hidpi": True}
            orig = self._orig_res
            self._orig_res = None
            self.w, self.h = float(orig["w"]), float(orig["h"])
            self.x, self.y = min(self.x, self.w - 1), min(self.y, self.h - 1)
            self._touch("res", int(self.w), int(self.h))
            return {"changed": True, "restored": True, "w": int(self.w), "h": int(self.h), "hidpi": bool(orig["hidpi"])}
        modes = displib.dedupe_modes(DEMO_MODES)
        target = displib.pick_mode(modes, w=w, h=h, preset=preset, cur_w=self.w, cur_h=self.h)
        if target is None:
            raise ValueError("resolusi tidak tersedia")
        if int(self.w) == target["w"] and int(self.h) == target["h"]:
            return {"changed": False, "restored": False, "w": target["w"], "h": target["h"], "hidpi": target["hidpi"]}
        if self._orig_res and target["w"] == self._orig_res["w"] and target["h"] == self._orig_res["h"]:
            self._orig_res = None
            restored = True
        else:
            if self._orig_res is None:
                self._orig_res = {"w": int(self.w), "h": int(self.h), "hidpi": True}
            restored = False
        self.w, self.h = float(target["w"]), float(target["h"])
        self.x, self.y = min(self.x, self.w - 1), min(self.y, self.h - 1)
        self._touch("res", int(self.w), int(self.h))
        return {"changed": True, "restored": restored, "w": int(self.w), "h": int(self.h), "hidpi": bool(target["hidpi"])}

    def restore_resolutions(self) -> bool:
        if not self._orig_res:
            return False
        self.set_resolution(1, restore=True)
        return True

    def move(self, x, y, held):
        self.x, self.y = x, y
        self._touch("move", round(x), round(y), held)

    def button(self, name, down, x, y, clicks, flags):
        self._touch("button", name, down, clicks, flags)

    def scroll(self, dx, dy):
        self._touch("scroll", dx, dy)

    def key(self, code, down, flags):
        if down:
            from keys import KEYCODES
            name = next((k for k, v in KEYCODES.items() if v == code), str(code))
            if name == "delete":
                self.text_buf = self.text_buf[:-1]
            elif name == "return":
                self.text_buf += "\n"
            elif name == "space":
                self.text_buf += " "
            elif len(name) == 1 and not flags & 0x1C0000:      # no cmd / ctrl / option
                self.text_buf += name.upper() if flags & 0x20000 else name
        self._touch("key", code, down, flags)

    def text(self, s):
        self.text_buf += s
        self._touch("text", s)

    def action(self, name):
        self._touch("action", name)

    clip = (1, "teks yang di-copy di Mac demo")
    app = {"id": "com.apple.Notes", "name": "Notes"}

    def clipboard(self):
        return self.clip

    def set_clipboard(self, text):
        self.clip = (self.clip[0] + 1, str(text))
        return self.clip[0]

    def front_app(self):
        return self.app


class DemoCapture:
    cursor_in_image = False                           # like the Mac: the phone draws the pointer

    def __init__(self, inp: DemoInput, clock: bool = True):
        self.inp = inp
        self.clock = clock                             # tests turn the menu-bar clock off: a still screen stays still

    def reset(self):
        self._wall = None

    def grab(self, display_id: int, width: int, quality: float):
        from PIL import Image, ImageDraw
        dw, dh = self.inp.w, self.inp.h
        w = max(64, min(int(width), int(dw) * 2))
        h = int(round(w * dh / dw))
        s = w / dw
        if getattr(self, "_wall", None) is None or self._wall[0] != (w, h):       # wallpaper, drawn once per size
            wall = Image.new("RGB", (w, h))
            wd = ImageDraw.Draw(wall)
            for i in range(h):
                t = i / h
                wd.line([(0, i), (w, i)], fill=(int(30 + 60 * t), int(40 + 30 * t), int(90 + 80 * (1 - t))))
            self._wall = ((w, h), wall)
        im = self._wall[1].copy()
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, w, 24 * s], fill=(235, 235, 240))  # menu bar
        d.text((14 * s, 5 * s), f"  Finder   File   Edit   View   Go   Window   Help   [{int(dw)}x{int(dh)}]", fill=(20, 20, 20))
        if self.clock:
            d.text((w - 120 * s, 5 * s), time.strftime("%a %H:%M"), fill=(20, 20, 20))
        x0, y0, x1, y1 = min(160, dw * 0.1) * s, min(110, dh * 0.1) * s, min(1100, dw * 0.85) * s, min(720, dh * 0.78) * s
        d.rounded_rectangle([x0, y0, x1, y1], radius=12 * s, fill=(250, 250, 250))
        d.rounded_rectangle([x0, y0, x1, y0 + 34 * s], radius=12 * s, fill=(225, 225, 230))
        for k, c in enumerate([(255, 95, 87), (254, 188, 46), (40, 200, 64)]):
            cx = x0 + (20 + 20 * k) * s
            d.ellipse([cx - 6 * s, y0 + 11 * s, cx + 6 * s, y0 + 23 * s], fill=c)
        d.text((x0 + 90 * s, y0 + 11 * s), f"Notes — demo Mac Remote · {len(self.inp.text_buf)} huruf", fill=(60, 60, 60))
        lines = self.inp.text_buf.split("\n")[-22:]
        for i, line in enumerate(lines):
            d.text((x0 + 24 * s, y0 + (54 + i * 24) * s), line[-120:], fill=(25, 25, 25))
        d.rounded_rectangle([w / 2 - 300 * s, h - 70 * s, w / 2 + 300 * s, h - 12 * s], radius=16 * s, fill=(60, 60, 70))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=int(max(10, min(95, quality * 100))))
        return buf.getvalue(), w, h

    def grab_region(self, display_id: int, x: float, y: float, side: float, out_px: int, quality: float) -> bytes:
        """The magnifier's piece: drawn at Retina size (2 px per point) and cut out, like the Mac does."""
        from PIL import Image
        dw = self.inp.w
        full, w, h = self.grab(display_id, int(dw) * 2, 0.95)
        im = Image.open(io.BytesIO(full))
        s = w / dw
        box = tuple(int(round(v * s)) for v in (x, y, x + side, y + side))
        crop = im.crop(box).resize((int(out_px), int(out_px)), Image.LANCZOS)
        buf = io.BytesIO()
        crop.save(buf, "JPEG", quality=int(max(10, min(95, quality * 100))))
        return buf.getvalue()


class FaultyCapture:
    """The demo with a screen that goes missing, to try the recovery: "sleep:8" = no display for the first 8 seconds
    someone watches, "stuck" = never comes back until the app restarts itself."""

    def __init__(self, cap: DemoCapture, fault: str):
        import os
        kind, _, arg = fault.partition(":")
        if kind not in ("sleep", "stuck"):
            raise ValueError(f"unknown fault {fault!r}")
        self.cap = cap
        self.cursor_in_image = cap.cursor_in_image
        self.for_s = float(arg or 8) if kind == "sleep" else float("inf")
        if kind == "stuck" and os.environ.get("MAC_REMOTE_HEALED_AT"):
            self.for_s = 0.0
        self.first = None

    def _check(self):
        self.first = self.first or time.monotonic()
        if time.monotonic() - self.first < self.for_s:
            raise LookupError("display 2 not found")

    def grab(self, *a):
        self._check()
        return self.cap.grab(*a)

    def grab_region(self, *a):
        self._check()
        return self.cap.grab_region(*a)
