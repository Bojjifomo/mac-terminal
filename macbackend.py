"""macOS side: screen capture (ScreenCaptureKit, else CoreGraphics) and input (Quartz events).

Needs: pip3 install pyobjc-framework-Quartz pyobjc-framework-ScreenCaptureKit pyobjc-framework-ApplicationServices
and two permissions for the app that runs python (Terminal / iTerm): Screen Recording and Accessibility
(System Settings > Privacy & Security). `python3 server.py --doctor` checks both.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time

import Quartz as Q

import display as displib
from health import log

MAX_DISPLAYS = 16
_res_lock = threading.Lock()
_orig_modes: dict[int, tuple[object, dict]] = {}        # display_id -> (CGDisplayModeRef, {w, h, hidpi})


def _display_ids() -> list[int]:
    err, ids, n = Q.CGGetActiveDisplayList(MAX_DISPLAYS, None, None)
    if err:
        return [Q.CGMainDisplayID()]
    ids = list(ids[:n]) or [Q.CGMainDisplayID()]        # every display asleep / unplugged: never an empty list
    main = Q.CGMainDisplayID()
    ids.sort(key=lambda i: i != main)                   # main display first
    return ids


def displays() -> list[dict]:
    ids = _display_ids()
    seen = _sck_view[0]
    if seen is not None:
        if seen[0] == ids:
            return [dict(d) for d in seen[1]]
        _sck_view[0] = None                             # CoreGraphics caught up: trust it again
    out = []
    for i in ids:
        r = Q.CGDisplayBounds(i)
        out.append({"id": int(i), "x": float(r.origin.x), "y": float(r.origin.y),
                    "w": float(r.size.width), "h": float(r.size.height)})
    return out


# ---------------------------------------------------------------- display asleep / reconnected
# `caffeinate -is` keeps the Mac awake, not its display. While the display sleeps ScreenCaptureKit does not list it
# ("display 2 not found"), and a monitor that comes back can have another id than the one CoreGraphics still reports.
FIND_TIMEOUT = 6.0                                      # a monitor needs a few seconds to wake up
_sck_view: list = [None]                                # (CoreGraphics ids, displays per ScreenCaptureKit) when they disagree
_awake_lock = threading.Lock()
_awake_proc: list = [None]


def wake_display() -> None:
    """Turn the display on, like touching the mouse."""
    log.info("bangunin layar Mac")
    try:
        subprocess.Popen(["/usr/bin/caffeinate", "-u", "-t", "5"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def keep_display_awake(on: bool) -> None:
    """On while a phone is connected: wake the display and keep it on. Off: macOS may turn it off again."""
    with _awake_lock:
        p = _awake_proc[0]
        if on:
            if p is None or p.poll() is not None:
                wake_display()
                try:                                    # -w: ends with this process, even after a crash
                    _awake_proc[0] = subprocess.Popen(["/usr/bin/caffeinate", "-d", "-w", str(os.getpid())],
                                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    _awake_proc[0] = None
        elif p is not None:
            _awake_proc[0] = None
            p.terminate()
            p.wait()


def _asleep(display_id: int) -> bool:
    """Only for displays CoreGraphics lists. It calls an id it does not know asleep, and every picture of a monitor
    that came back with a new id would then wait FIND_TIMEOUT and start the stream over."""
    return int(display_id) in _display_ids() and bool(Q.CGDisplayIsAsleep(int(display_id)))


def displays_stale() -> bool:
    """CoreGraphics in this process still reports a display that is gone. Pictures work (ScreenCaptureKit knows the
    new one), changing the resolution does not: only a new process gets the right list."""
    seen = _sck_view[0]
    return seen is not None and seen[0] == _display_ids()


def _find_display(SCK, display_id: int):
    """(shareable content, its SCDisplay) for this id, waking the display and asking again for a few seconds."""
    deadline = time.monotonic() + FIND_TIMEOUT
    woken = False
    while True:
        content, err = _wait(lambda h: SCK.SCShareableContent.getShareableContentWithCompletionHandler_(h))
        if err is not None or content is None:
            raise PermissionError(f"Screen Recording not allowed ({err})")
        found = list(content.displays())
        asleep = _asleep(display_id)
        d = next((x for x in found if int(x.displayID()) == int(display_id)), None)
        if d is not None and not asleep:
            return content, d
        if time.monotonic() >= deadline:
            break
        if not woken:
            wake_display()
            woken = True
        time.sleep(0.5)
    if d is not None:
        return content, d                               # still says asleep, but it is there: try it
    if found:
        # the id is gone for good: use the displays ScreenCaptureKit does see, from the next displays() on
        view = []
        for x in found:
            r = x.frame()
            view.append({"id": int(x.displayID()), "x": float(r.origin.x), "y": float(r.origin.y),
                         "w": float(r.size.width), "h": float(r.size.height)})
        view.sort(key=lambda v: (v["x"], v["y"]) != (0.0, 0.0))     # main display first
        _sck_view[0] = (_display_ids(), view)
        log.warning("display %s hilang, pakai %s", display_id, [v["id"] for v in view])
        raise LookupError("layar Mac berubah, nyambung ulang…")
    raise LookupError("layar Mac mati atau kecabut. Lagi dicoba dibangunin…")


# ---------------------------------------------------------------- display resolution
def _mode_info(m) -> dict:
    w = int(Q.CGDisplayModeGetWidth(m))
    h = int(Q.CGDisplayModeGetHeight(m))
    pw = int(Q.CGDisplayModeGetPixelWidth(m))
    ph = int(Q.CGDisplayModeGetPixelHeight(m))
    hz = float(Q.CGDisplayModeGetRefreshRate(m) or 0.0)
    usable = bool(Q.CGDisplayModeIsUsableForDesktopGUI(m)) if hasattr(Q, "CGDisplayModeIsUsableForDesktopGUI") else True
    return {"w": w, "h": h, "pw": pw, "ph": ph, "hz": hz, "hidpi": pw > w or ph > h, "usable": usable, "ref": m}


def _deduped_modes(display_id: int) -> tuple[list[dict], dict | None]:
    cur_ref = Q.CGDisplayCopyDisplayMode(int(display_id))
    cur = _mode_info(cur_ref) if cur_ref is not None else None
    opts = {Q.kCGDisplayShowDuplicateLowResolutionModes: True}
    raw_refs = Q.CGDisplayCopyAllDisplayModes(int(display_id), opts) or []
    raw = [_mode_info(m) for m in raw_refs]
    return displib.dedupe_modes(raw, cur_hz=cur["hz"] if cur else 0.0), cur


def display_modes(display_id: int) -> list[dict]:
    modes, cur = _deduped_modes(int(display_id))
    cw, ch = (cur["w"], cur["h"]) if cur else (0, 0)
    return [displib.public_mode(m, cw, ch) for m in modes]


def original_resolution(display_id: int) -> dict | None:
    with _res_lock:
        entry = _orig_modes.get(int(display_id))
        return dict(entry[1]) if entry else None


def _apply_mode(display_id: int, mode_ref) -> None:
    err, cfg = Q.CGBeginDisplayConfiguration(None)
    if err:
        raise RuntimeError(f"gagal mulai konfigurasi display ({err})")
    err = Q.CGConfigureDisplayWithDisplayMode(cfg, int(display_id), mode_ref, None)
    if err:
        Q.CGCancelDisplayConfiguration(cfg)
        raise RuntimeError(f"resolusi tidak didukung display ({err})")
    err = Q.CGCompleteDisplayConfiguration(cfg, Q.kCGConfigureForSession)
    if err:
        raise RuntimeError(f"gagal terapkan resolusi ({err})")


def set_resolution(display_id: int, *, w: int | None = None, h: int | None = None,
                   preset: str | None = None, restore: bool = False) -> dict:
    did = int(display_id)
    with _res_lock:
        if restore or preset in ("original", "restore"):
            entry = _orig_modes.pop(did, None)
            if entry is None:
                cur = Q.CGDisplayCopyDisplayMode(did)
                ci = _mode_info(cur) if cur else {"w": 0, "h": 0, "hidpi": False}
                return {"changed": False, "restored": True, "w": ci["w"], "h": ci["h"], "hidpi": ci["hidpi"]}
            orig_ref, orig_meta = entry
            _apply_mode(did, orig_ref)
            _sck_content[0] = None
            time.sleep(0.15)
            return {"changed": True, "restored": True, "w": orig_meta["w"], "h": orig_meta["h"], "hidpi": orig_meta["hidpi"]}

        modes, cur = _deduped_modes(did)
        cw, ch = (cur["w"], cur["h"]) if cur else (None, None)
        target = displib.pick_mode(modes, w=w, h=h, preset=preset, cur_w=cw, cur_h=ch)
        if target is None:
            raise ValueError("resolusi yang dipilih tidak tersedia di display ini")
        if cur and target["w"] == cur["w"] and target["h"] == cur["h"]:
            return {"changed": False, "restored": False, "w": cur["w"], "h": cur["h"], "hidpi": cur["hidpi"]}

        # Picking back the original resolution restores the exact original CGDisplayModeRef
        orig = _orig_modes.get(did)
        if orig and target["w"] == orig[1]["w"] and target["h"] == orig[1]["h"]:
            orig_ref, orig_meta = _orig_modes.pop(did)
            _apply_mode(did, orig_ref)
            _sck_content[0] = None
            time.sleep(0.15)
            return {"changed": True, "restored": True, "w": orig_meta["w"], "h": orig_meta["h"], "hidpi": orig_meta["hidpi"]}

        if did not in _orig_modes and cur is not None:
            _orig_modes[did] = (cur["ref"], {"w": cur["w"], "h": cur["h"], "hidpi": cur["hidpi"]})
        _apply_mode(did, target["ref"])
        _sck_content[0] = None
        time.sleep(0.15)
        return {"changed": True, "restored": False, "w": target["w"], "h": target["h"], "hidpi": target["hidpi"]}


def restore_resolutions() -> bool:
    """Restore every display modified during this session back to its original resolution."""
    with _res_lock:
        items = list(_orig_modes.items())
        _orig_modes.clear()
    restored = False
    for did, (orig_ref, _) in items:
        try:
            _apply_mode(did, orig_ref)
            restored = True
        except Exception:                               # noqa: BLE001
            pass
    if restored:
        _sck_content[0] = None
        time.sleep(0.15)
    return restored


# ---------------------------------------------------------------- input
_MOUSE = {
    ("left", True): Q.kCGEventLeftMouseDown, ("left", False): Q.kCGEventLeftMouseUp,
    ("right", True): Q.kCGEventRightMouseDown, ("right", False): Q.kCGEventRightMouseUp,
    ("middle", True): Q.kCGEventOtherMouseDown, ("middle", False): Q.kCGEventOtherMouseUp,
}
_BTN = {"left": Q.kCGMouseButtonLeft, "right": Q.kCGMouseButtonRight, "middle": Q.kCGMouseButtonCenter}


def _post(ev) -> None:
    Q.CGEventPost(Q.kCGHIDEventTap, ev)


class MacInput:
    def pos(self):
        p = Q.CGEventGetLocation(Q.CGEventCreate(None))
        return float(p.x), float(p.y)

    def displays(self):
        return displays()

    def display_modes(self, display_id: int):
        return display_modes(display_id)

    def original_resolution(self, display_id: int):
        return original_resolution(display_id)

    def set_resolution(self, display_id: int, **kwargs):
        return set_resolution(display_id, **kwargs)

    def diagnose(self):
        return diagnose()

    def displays_stale(self):
        return displays_stale()

    def keep_display_awake(self, on: bool):
        keep_display_awake(on)

    def restore_resolutions(self):
        return restore_resolutions()

    def move(self, x, y, held):
        if held == "left":
            kind, btn = Q.kCGEventLeftMouseDragged, Q.kCGMouseButtonLeft
        elif held == "right":
            kind, btn = Q.kCGEventRightMouseDragged, Q.kCGMouseButtonRight
        elif held == "middle":
            kind, btn = Q.kCGEventOtherMouseDragged, Q.kCGMouseButtonCenter
        else:
            kind, btn = Q.kCGEventMouseMoved, Q.kCGMouseButtonLeft
        _post(Q.CGEventCreateMouseEvent(None, kind, (x, y), btn))

    def button(self, name, down, x, y, clicks, flags):
        ev = Q.CGEventCreateMouseEvent(None, _MOUSE[(name, down)], (x, y), _BTN[name])
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, int(clicks))
        if flags:
            Q.CGEventSetFlags(ev, flags)
        _post(ev)

    def scroll(self, dx, dy):
        ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitPixel, 2, int(round(dy)), int(round(dx)))
        _post(ev)

    def key(self, code, down, flags):
        ev = Q.CGEventCreateKeyboardEvent(None, int(code), bool(down))
        Q.CGEventSetFlags(ev, flags)
        _post(ev)

    def text(self, s):
        # CGEventKeyboardSetUnicodeString takes at most ~20 UTF-16 units per event
        chunks, cur = [], ""
        for ch in s:
            if len((cur + ch).encode("utf-16-le")) // 2 > 20:
                chunks.append(cur)
                cur = ""
            cur += ch
        if cur:
            chunks.append(cur)
        for c in chunks:
            n = len(c.encode("utf-16-le")) // 2
            for down in (True, False):
                ev = Q.CGEventCreateKeyboardEvent(None, 0, down)
                Q.CGEventSetFlags(ev, 0)
                Q.CGEventKeyboardSetUnicodeString(ev, n, c)
                _post(ev)

    def action(self, name):
        if name in _MEDIA_KEYS:
            return _media_key(_MEDIA_KEYS[name])
        script = {
            "volup": "set volume output volume ((output volume of (get volume settings)) + 6)",
            "voldown": "set volume output volume ((output volume of (get volume settings)) - 6)",
            "mute": "set volume output muted (not (output muted of (get volume settings)))",
        }[name]
        subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---- clipboard (text) and the app in front
    def clipboard(self):
        """(change count, text): the count goes up on every copy, so the server sends only new copies."""
        from AppKit import NSPasteboard, NSPasteboardTypeString
        pb = NSPasteboard.generalPasteboard()
        return int(pb.changeCount()), (pb.stringForType_(NSPasteboardTypeString) or "")

    def set_clipboard(self, text):
        from AppKit import NSPasteboard, NSPasteboardTypeString
        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(str(text), NSPasteboardTypeString)
        return int(pb.changeCount())

    def front_app(self):
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return {"id": str(app.bundleIdentifier() or ""), "name": str(app.localizedName() or "")} if app else {"id": "", "name": ""}


# Play / next / previous as the media keys of a Mac keyboard: whatever app is playing answers (Music, Spotify, YouTube…)
_MEDIA_KEYS = {"playpause": 16, "nexttrack": 17, "prevtrack": 18}     # NX_KEYTYPE_PLAY / NEXT / PREVIOUS


def _media_key(key: int) -> None:
    from AppKit import NSEvent
    for down in (True, False):
        flags = 0xA00 if down else 0xB00
        ev = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), flags, 0, 0, None, 8, (key << 16) | flags, -1)
        _post(ev.CGEvent())


# ---------------------------------------------------------------- capture
def _jpeg(img, quality: float) -> bytes:
    data = Q.CFDataCreateMutable(None, 0)
    dest = Q.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    Q.CGImageDestinationAddImage(dest, img, {Q.kCGImageDestinationLossyCompressionQuality: float(quality)})
    if not Q.CGImageDestinationFinalize(dest):
        raise RuntimeError("JPEG encode failed")
    return bytes(data)


def _scaled(img, w: int, h: int):
    cs = Q.CGColorSpaceCreateDeviceRGB()
    ctx = Q.CGBitmapContextCreate(None, w, h, 8, 0, cs, Q.kCGImageAlphaNoneSkipFirst)
    Q.CGContextSetInterpolationQuality(ctx, Q.kCGInterpolationMedium)
    Q.CGContextDrawImage(ctx, Q.CGRectMake(0, 0, w, h), img)
    return Q.CGBitmapContextCreateImage(ctx)


def _wait(start, timeout=5.0):
    """Run an Objective-C call that answers through a completion handler; return the handler's arguments."""
    done = threading.Event()
    box = {}

    def handler(*args):
        box["args"] = args
        done.set()

    start(handler)
    if not done.wait(timeout):
        raise TimeoutError("ScreenCaptureKit did not answer")
    return box["args"]


class SCKCapture:
    """ScreenCaptureKit screenshots (macOS 14+), one per frame: scaled on the GPU. The phone draws the pointer."""
    cursor_in_image = False

    def grab_region(self, display_id, x, y, side, out_px, quality):
        return grab_region(display_id, x, y, side, out_px, quality)

    def __init__(self):
        import ScreenCaptureKit as SCK
        self.SCK = SCK
        self._content = None

    def reset(self):
        self._content = None
        _sck_content[0] = None

    def _display(self, display_id: int):
        if self._content is not None and not _asleep(display_id):
            for d in self._content.displays():
                if int(d.displayID()) == int(display_id):
                    return d
        self._content, d = _find_display(self.SCK, display_id)
        return d

    def grab(self, display_id: int, width: int, quality: float) -> tuple[bytes, int, int]:
        d = self._display(display_id)
        dw, dh = int(d.width()), int(d.height())
        w = max(64, min(int(width), dw * 2))
        h = max(40, int(round(w * dh / dw)))
        filt = self.SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(d, [])
        cfg = self.SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setShowsCursor_(False)
        img, err = _wait(lambda hnd: self.SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(filt, cfg, hnd))
        if err is not None or img is None:
            raise RuntimeError(f"capture failed ({err})")
        return _jpeg(img, quality), w, h


_output_cls: list = [None]


def _output_class():
    """The Objective-C class macOS sends the stream's frames to. Made once: a second class with the same name is
    refused, and the capture is set up again when the first try found no display."""
    if _output_cls[0] is None:
        import objc
        from Foundation import NSObject

        class MacRemoteStreamOutput(NSObject, protocols=[objc.protocolNamed("SCStreamOutput"),
                                                         objc.protocolNamed("SCStreamDelegate")]):
            def stream_didOutputSampleBuffer_ofType_(self, stream, sbuf, kind):
                self.owner._on_sample(sbuf, kind)

            def stream_didStopWithError_(self, stream, error):
                self.owner._on_stopped(stream, error)

        _output_cls[0] = MacRemoteStreamOutput
    return _output_cls[0]


class SCKStreamCapture:
    """ScreenCaptureKit stream (macOS 13+): macOS hands over a frame only when the screen changed, already scaled on
    the GPU; the newest one is JPEG-encoded (Core Image, GPU) only when the phone is ready for it. This is how Sill
    and other remote apps capture; a screenshot per frame (SCKCapture) is several times slower."""
    cursor_in_image = False

    def grab_region(self, display_id, x, y, side, out_px, quality):
        return grab_region(display_id, x, y, side, out_px, quality)

    def __init__(self):
        import CoreMedia
        import libdispatch
        import ScreenCaptureKit as SCK

        self.SCK, self.CM = SCK, CoreMedia
        self.lock = threading.Lock()
        self.new_frame = threading.Condition(self.lock)
        self.key = None                                 # (display id, width, fps) of the running stream
        self.stream = None
        self.latest = None                              # CIImage of the newest complete frame
        self.version = 0
        self.encoded = (-1, None)                       # (version, (jpeg, w, h)) last encoded
        self.size = (0, 0)
        self.ci = Q.CIContext.contextWithOptions_(None)
        self.cs = Q.CGColorSpaceCreateDeviceRGB()
        self.queue = libdispatch.dispatch_queue_create(b"mac-remote.frames", None)
        self.output = _output_class().alloc().init()
        self.output.owner = self

    def _on_stopped(self, stream, error):
        """macOS ended the stream (display gone, "stop sharing"): the next grab starts a new one, else the last
        picture would stay on the phone forever."""
        if stream == self.stream:
            log.warning("stream layar dihentiin macOS: %s", error)
            self.key = None

    def _on_sample(self, sbuf, kind):
        if kind != self.SCK.SCStreamOutputTypeScreen:
            return
        try:
            atts = self.CM.CMSampleBufferGetSampleAttachmentsArray(sbuf, False)
            status = atts[0].get(self.SCK.SCStreamFrameInfoStatus) if atts else None
            if status is not None and int(status) != int(self.SCK.SCFrameStatusComplete):
                return                                  # idle / blank: the screen did not change
            pix = self.CM.CMSampleBufferGetImageBuffer(sbuf)
            if pix is None:
                return
            img = Q.CIImage.imageWithCVPixelBuffer_(pix)
        except Exception:                               # noqa: BLE001 - a bad frame is skipped, never fatal
            return
        with self.lock:
            self.latest = img
            self.version += 1
            self.new_frame.notify_all()

    def _start(self, display_id: int, width: int, fps: int):
        self._stop()
        _, disp = _find_display(self.SCK, display_id)
        dw, dh = int(disp.width()), int(disp.height())
        w = max(64, min(int(width), dw * 2))
        h = max(40, int(round(w * dh / dw)))
        cfg = self.SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setShowsCursor_(False)
        cfg.setQueueDepth_(5)
        cfg.setMinimumFrameInterval_(self.CM.CMTimeMake(1, int(fps)))
        filt = self.SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(disp, [])
        stream = self.SCK.SCStream.alloc().initWithFilter_configuration_delegate_(filt, cfg, self.output)
        res = stream.addStreamOutput_type_sampleHandlerQueue_error_(self.output, self.SCK.SCStreamOutputTypeScreen, self.queue, None)
        ok = res[0] if isinstance(res, tuple) else res
        if not ok:
            raise RuntimeError(f"stream output refused ({res})")
        (err,) = _wait(lambda h: stream.startCaptureWithCompletionHandler_(h))
        if err is not None:
            raise RuntimeError(f"stream did not start ({err})")
        with self.lock:
            self.stream, self.key, self.size = stream, (display_id, w, fps, dw, dh), (w, h)
            self.latest, self.encoded = None, (-1, None)

    def _stop(self):
        st, self.stream, self.key = self.stream, None, None
        if st is not None:
            try:
                _wait(lambda h: st.stopCaptureWithCompletionHandler_(h), timeout=3)
            except Exception:                           # noqa: BLE001
                pass

    def reset(self):
        """Display resolution changed: drop stream and cached display content so next grab starts fresh."""
        _sck_content[0] = None
        self._stop()

    def idle(self):
        """No phone is watching: stop capturing (no CPU / GPU spent)."""
        _sck_view[0] = None                             # ask CoreGraphics again next time
        self._stop()

    def grab(self, display_id: int, width: int, quality: float, fps: int = 60) -> tuple[bytes, int, int]:
        d = next((x for x in displays() if x["id"] == int(display_id)), None)
        dw, dh = (int(d["w"]), int(d["h"])) if d else (int(width), 0)
        w = max(64, min(int(width), int((d["w"] if d else width) * 2)))
        key = self.key                                  # _on_stopped can clear it from another thread
        if (key is None or key[0] != int(display_id) or abs(key[1] - w) > 8
                or (dh and key[3:] != (dw, dh)) or _asleep(display_id)):
            self._start(int(display_id), w, max(fps, 30))
        with self.lock:
            if self.latest is None:
                self.new_frame.wait(2.0)                # first frame after (re)starting
            dead = self.latest is None
        if dead:
            self._stop()                                # a dead stream never recovers: the next grab starts a new one
            raise RuntimeError("the screen stream sent no frame")
        with self.lock:
            ver, img = self.version, self.latest
            qkey = (ver, round(float(quality), 2))
            if self.encoded[0] == qkey:
                return self.encoded[1]                  # nothing new: same bytes, the server skips it
        data = self.ci.JPEGRepresentationOfImage_colorSpace_options_(
            img, self.cs, {Q.kCGImageDestinationLossyCompressionQuality: float(quality)})
        if data is None:
            raise RuntimeError("JPEG encode failed")
        out = (bytes(data), self.size[0], self.size[1])
        with self.lock:
            self.encoded = (qkey, out)
        return out


class CGCapture:
    """CoreGraphics fallback (older macOS). No cursor in the picture: the phone draws it."""
    cursor_in_image = False

    def grab_region(self, display_id, x, y, side, out_px, quality):
        return grab_region(display_id, x, y, side, out_px, quality)

    def grab(self, display_id: int, width: int, quality: float) -> tuple[bytes, int, int]:
        img = Q.CGDisplayCreateImage(display_id)
        if img is None:
            raise PermissionError("Screen Recording not allowed")
        b = Q.CGDisplayBounds(display_id)
        dw, dh = b.size.width, b.size.height
        w = max(64, min(int(width), Q.CGImageGetWidth(img)))
        h = max(40, int(round(w * dh / dw)))
        return _jpeg(_scaled(img, w, h), quality), w, h


def make_capture():
    errors = []
    for cls in (SCKStreamCapture, SCKCapture):          # stream first (fast), screenshots if the stream won't run
        cap = None
        try:
            cap = cls()
            cap.grab(_display_ids()[0], 640, 0.5)
            if hasattr(cap, "idle"):
                cap.idle()                              # started again when a phone connects
            return cap
        except LookupError:                             # no display: another way to capture does not help
            raise
        except Exception as exc:                        # noqa: BLE001 - any failure falls back
            errors.append(f"{cls.__name__}: {exc}")
            if cap is not None and hasattr(cap, "idle"):
                cap.idle()
    first = " · ".join(errors)
    try:
        cap = CGCapture()
        cap.grab(_display_ids()[0], 320, 0.5)
        return cap
    except Exception as exc:                            # noqa: BLE001
        raise RuntimeError(f"no way to capture the screen: {first} · CoreGraphics: {exc}") from exc


class LateCapture:
    """The Mac had no usable display when the app started: the app runs anyway, and every picture asked for tries
    again to set the capture up."""
    cursor_in_image = False

    def __init__(self):
        self.cap = None
        self.lock = threading.Lock()

    def _get(self):
        with self.lock:
            if self.cap is None:
                self.cap = make_capture()
            return self.cap

    def grab(self, display_id, width, quality):
        cap = self._get()
        ids = [d["id"] for d in displays()]             # setting up may have found another display
        return cap.grab(display_id if display_id in ids else ids[0], width, quality)

    def grab_region(self, display_id, x, y, side, out_px, quality):
        return grab_region(display_id, x, y, side, out_px, quality)

    def reset(self):
        getattr(self.cap, "reset", lambda: None)()

    def idle(self):
        getattr(self.cap, "idle", lambda: None)()


def open_capture():
    try:
        return make_capture()
    except Exception as exc:                            # noqa: BLE001 - reachable without a picture beats not running
        log.warning("belum bisa ambil layar pas start: %s", exc)
        return LateCapture()


# ---------------------------------------------------------------- magnifier: a small piece of the screen, sharp
_sck_content = [None]


def _sck_display(SCK, display_id: int):
    if _sck_content[0] is not None:
        for d in _sck_content[0].displays():
            if int(d.displayID()) == int(display_id):
                return d
    _sck_content[0], d = _find_display(SCK, display_id)
    return d


def grab_region(display_id: int, x: float, y: float, side: float, out_px: int, quality: float) -> bytes:
    """JPEG of the square (x, y, side) in display points, at out_px pixels: the screen's own sharpness (Retina = 2 px
    per point), not the stream picture blown up. ScreenCaptureKit (macOS 14+), else CoreGraphics."""
    try:
        import ScreenCaptureKit as SCK
        d = _sck_display(SCK, display_id)
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setSourceRect_(Q.CGRectMake(x, y, side, side))
        cfg.setWidth_(int(out_px))
        cfg.setHeight_(int(out_px))
        cfg.setShowsCursor_(False)
        filt = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(d, [])
        img, err = _wait(lambda h: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(filt, cfg, h))
        if err is None and img is not None:
            return _jpeg(img, quality)
    except (ImportError, AttributeError, TimeoutError, LookupError):
        pass
    img = Q.CGDisplayCreateImageForRect(display_id, Q.CGRectMake(x, y, side, side))
    if img is None:
        raise PermissionError("Screen Recording not allowed")
    return _jpeg(_scaled(img, int(out_px), int(out_px)), quality)


# ---------------------------------------------------------------- permissions
def diagnose() -> dict:
    """What macOS says about the displays right now. Only looks: wakes nothing, asks for nothing."""
    out: dict = {"coregraphics": [], "screencapturekit": [], "permission": None}
    for i in _display_ids():
        r = Q.CGDisplayBounds(i)
        out["coregraphics"].append({"id": int(i), "w": int(r.size.width), "h": int(r.size.height), "asleep": _asleep(i)})
    try:
        out["permission"] = bool(Q.CGPreflightScreenCaptureAccess())
    except AttributeError:
        pass
    if out["permission"] is False:
        return out                                      # asking ScreenCaptureKit would open the permission dialog
    try:
        import ScreenCaptureKit as SCK
        content, err = _wait(lambda h: SCK.SCShareableContent.getShareableContentWithCompletionHandler_(h))
        if content is None:
            out["error"] = str(err)[:200]
        else:
            out["screencapturekit"] = [{"id": int(d.displayID()), "w": int(d.width()), "h": int(d.height())}
                                       for d in content.displays()]
    except Exception as exc:                            # noqa: BLE001
        out["error"] = str(exc)[:200]
    return out


def doctor() -> list[tuple[str, bool, str]]:
    rows = []
    try:
        ok = bool(Q.CGPreflightScreenCaptureAccess())
        if not ok:
            Q.CGRequestScreenCaptureAccess()
        rows.append(("Screen Recording", ok, "" if ok else "System Settings > Privacy & Security > Screen Recording: nyalain Terminal, lalu restart Terminal"))
    except AttributeError:
        rows.append(("Screen Recording", True, "nggak bisa dicek di macOS ini"))
    try:
        import ApplicationServices as AS
        ok = bool(AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}))
        rows.append(("Accessibility (keyboard + mouse)", ok, "" if ok else "System Settings > Privacy & Security > Accessibility: nyalain Terminal, lalu restart Terminal"))
    except ImportError:
        rows.append(("Accessibility (keyboard + mouse)", False, "pip3 install pyobjc-framework-ApplicationServices"))
    try:
        cap = make_capture()
        rows.append(("Ambil layar", True, type(cap).__name__))
    except LookupError as exc:                          # not a permission problem: the app starts and keeps trying
        rows.append(("Ambil layar", True, f"nanti dicoba lagi: {exc}"))
    except Exception as exc:                            # noqa: BLE001
        rows.append(("Ambil layar", False, str(exc)[:200]))
    return rows
