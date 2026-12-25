"""Harness for a real Mac (also run by GitHub on macOS): do the macOS calls the app relies on exist and work?

    .venv/bin/python tests/mac_check.py

Without the Screen Recording permission the parts that need a picture are reported as skipped.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import macbackend as m  # noqa: E402

failed = []


def check(name, fn):
    try:
        print(f"ok   {name}: {fn()}", flush=True)
    except Exception as exc:                            # noqa: BLE001 - report every check
        failed.append(name)
        print(f"FAIL {name}: {type(exc).__name__}: {exc}", flush=True)


def awake():
    m.keep_display_awake(True)
    p = m._awake_proc[0]
    time.sleep(0.5)
    assert p.poll() is None, "caffeinate -d did not stay"
    m.keep_display_awake(False)
    assert p.poll() is not None, "caffeinate -d still runs"
    return "on and off"


def exit_code():
    r = subprocess.run(["/usr/bin/caffeinate", "-is", sys.executable, "-c", "raise SystemExit(7)"], check=False)
    assert r.returncode == 7, f"caffeinate gave {r.returncode}: the restart after a crash would not work"
    return "a crash is seen through caffeinate"


def find():
    import ScreenCaptureKit as SCK
    i = m._display_ids()[0]
    _, d = m._find_display(SCK, i)
    r = d.frame()
    return f"display {i}: {r.size.width:.0f}x{r.size.height:.0f}"


def new_id():
    """A display id that does not exist: must end on the displays ScreenCaptureKit has."""
    import ScreenCaptureKit as SCK
    m.FIND_TIMEOUT = 1.0
    try:
        m._find_display(SCK, 987654)
    except LookupError:
        pass
    ds = m.displays()
    assert ds and all(d["w"] > 0 for d in ds), ds
    m._sck_view[0] = None
    return ds


def stream():
    cap = m.SCKStreamCapture()
    i = m._display_ids()[0]
    data, w, h = cap.grab(i, 640, 0.5)
    assert data[:2] == b"\xff\xd8"
    cap._on_stopped(cap.stream, "test")                 # macOS ended it: the next grab must start a new one
    data, w, h = cap.grab(i, 640, 0.5)
    cap.idle()
    return f"{w}x{h}, {len(data)} bytes, also after a stop"


check("displays", m.displays)
check("asleep", lambda: m._asleep(m._display_ids()[0]))
check("keep awake", awake)
check("caffeinate exit code", exit_code)
seen = m.diagnose()
print(json.dumps(seen, indent=1))
check("stream class", lambda: type(m.SCKStreamCapture()).__name__)
if seen["permission"]:
    check("find display", find)
    check("display with a new id", new_id)
    check("stream", stream)
else:
    print("skip find display, new id, stream: no Screen Recording permission here")
sys.exit(1 if failed else 0)
