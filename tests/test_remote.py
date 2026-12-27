import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
os.environ["MAC_REMOTE_HOME"] = tempfile.mkdtemp()

import control  # noqa: E402
import keys  # noqa: E402
import server  # noqa: E402
from demo import DemoCapture, DemoInput  # noqa: E402


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


class KeysTest(unittest.TestCase):
    def test_resolve(self):
        self.assertEqual(keys.resolve("c"), (8, []))
        self.assertEqual(keys.resolve("C"), (8, ["shift"]))
        self.assertEqual(keys.resolve("!"), (18, ["shift"]))
        self.assertEqual(keys.resolve("return"), (36, []))
        with self.assertRaises(KeyError):
            keys.resolve("nope")

    def test_flags(self):
        self.assertEqual(keys.flags_for(["command", "shift"]), 0x100000 | 0x20000)
        with self.assertRaises(ValueError):
            keys.flags_for(["hyper"])


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.inp = DemoInput()
        self.clock = Clock()
        self.c = control.Controller(self.inp, clock=self.clock)

    def buttons(self):
        return [r for r in self.inp.log if r[0] == "button"]

    def test_move_is_clamped_to_the_screen(self):
        self.c.handle({"t": "move", "dx": 99999, "dy": -99999})
        self.assertEqual((self.inp.x, self.inp.y), (1511, 0))


    def test_moves_do_not_get_lost_when_macos_is_slow_to_report(self):
        # macOS can still report the old position right after a posted move: every move must count anyway
        class Lagging(DemoInput):
            def pos(self):
                return (100.0, 100.0)                                   # never updated
        inp = Lagging()
        c = control.Controller(inp, clock=self.clock)
        for _ in range(5):
            c.handle({"t": "move", "dx": 10, "dy": 0})
        self.assertEqual(inp.x, 150)
        self.clock.t += 1.0                                             # quiet: ask macOS again (mouse at the Mac)
        c.handle({"t": "move", "dx": 1, "dy": 0})
        self.assertEqual(inp.x, 101)

    def test_move_to_is_relative_to_the_display(self):
        self.c.handle({"t": "moveTo", "x": 0.5, "y": 0.25, "d": 0})
        self.assertEqual((self.inp.x, self.inp.y), (756, 245.5))

    def test_two_quick_taps_make_a_double_click(self):
        self.c.handle({"t": "click"})
        self.clock.t += 0.2
        self.c.handle({"t": "click"})
        self.assertEqual([r[3] for r in self.buttons()], [1, 1, 2, 2])     # click counts of down/up pairs
        self.clock.t += 1.0
        self.c.handle({"t": "click"})
        self.assertEqual(self.buttons()[-1][3], 1)

    def test_drag_holds_the_button(self):
        self.c.handle({"t": "down", "b": "left"})
        self.c.handle({"t": "move", "dx": 10, "dy": 0})
        self.c.handle({"t": "up", "b": "left"})
        moves = [r for r in self.inp.log if r[0] == "move"]
        self.assertEqual(moves[-1][3], "left")
        self.assertIsNone(self.c.held_button)

    def test_desktop_down_up_click_count_and_middle_button(self):
        self.c.handle({"t": "down", "b": "left", "n": 2})
        self.c.handle({"t": "up", "b": "left"})
        self.c.handle({"t": "down", "b": "middle", "n": 1})
        self.c.handle({"t": "up", "b": "middle"})
        btns = self.buttons()
        self.assertEqual(btns[0], ("button", "left", True, 2, 0))
        self.assertEqual(btns[1], ("button", "left", False, 2, 0))
        self.assertEqual(btns[2], ("button", "middle", True, 1, 0))
        self.assertEqual(btns[3], ("button", "middle", False, 1, 0))

    def test_key_with_modifiers(self):
        self.c.handle({"t": "key", "k": "c", "mods": ["command"]})
        keys_ = [r for r in self.inp.log if r[0] == "key"]
        self.assertEqual(keys_, [("key", 8, True, 0x100000), ("key", 8, False, 0x100000)])

    def test_locked_modifier_is_held_on_the_mac(self):
        self.c.handle({"t": "mod", "k": "command", "down": True})
        self.c.handle({"t": "key", "k": "tab"})
        self.assertEqual(self.inp.log[0], ("key", 55, True, 0x100000))
        self.assertEqual(self.inp.log[1], ("key", 48, True, 0x100000))
        self.c.release_all()
        self.assertEqual(self.inp.log[-1], ("key", 55, False, 0))

    def test_actions(self):
        self.c.handle({"t": "action", "a": "mission"})
        self.assertEqual(self.inp.log[0], ("key", 126, True, 0x40000))
        self.c.handle({"t": "action", "a": "volup"})
        self.assertEqual(self.inp.log[-1], ("action", "volup"))
        with self.assertRaises(ValueError):
            self.c.handle({"t": "action", "a": "selfdestruct"})

    def test_text(self):
        self.c.handle({"t": "text", "s": "halo 👋"})
        self.assertTrue(self.inp.text_buf.endswith("halo 👋"))

    def test_unknown_event(self):
        with self.assertRaises(ValueError):
            self.c.handle({"t": "explode"})


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = server.load_config()
        cls.token = cfg["token"]
        cls.inp = DemoInput()
        server.Handler.token = cls.token
        server.Handler.name = "Test Mac"
        server.Handler.controller = control.Controller(cls.inp)
        server.Handler.frames = server.FrameSource(DemoCapture(cls.inp, clock=False), cls.inp.displays, share_s=0)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def get(self, path, token=True):
        sep = "&" if "?" in path else "?"
        url = self.base + path + (f"{sep}token={self.token}" if token else "")
        try:
            with urllib.request.urlopen(url) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_needs_the_token(self):
        self.assertEqual(self.get("/api/info", token=False)[0], 401)

    def test_page_is_served(self):
        st, h, body = self.get("/", token=False)
        self.assertEqual(st, 200)
        self.assertIn(b"Mac Remote", body)

    def test_monitor_console_is_served(self):
        for path, needle in (
            ("/monitor", b"Mac Monitor"),
            ("/monitor/", b"Mac Monitor"),
            ("/monitor.js", b"watchOnly"),
            ("/monitor.css", b"--bg-stage"),
            ("/monitor.webmanifest", b"./monitor"),
        ):
            st, _, body = self.get(path, token=False)
            self.assertEqual(st, 200, path)
            self.assertIn(needle, body, path)

    def test_info(self):
        st, h, body = self.get("/api/info")
        j = json.loads(body)
        self.assertEqual((st, j["name"]), (200, "Test Mac"))
        self.assertEqual(h["Access-Control-Allow-Origin"], "*")

    def test_frame_then_unchanged(self):
        st, h, body = self.get("/api/frame?w=400&q=0.5")
        self.assertEqual(st, 200)
        self.assertEqual(body[:2], b"\xff\xd8")                       # a JPEG
        self.assertIn("X-Cursor", h)
        st2, _, _ = self.get(f"/api/frame?w=400&q=0.5&since={h['X-Frame']}")
        self.assertIn(st2, (200, 204))                                # 204 when the picture did not change

    def test_input(self):
        req = urllib.request.Request(f"{self.base}/api/input?token={self.token}", method="POST",
                                     data=json.dumps([{"t": "text", "s": "dari test"}, {"t": "key", "k": "return"}]).encode(),
                                     headers={"Content-Type": "text/plain"})
        with urllib.request.urlopen(req) as r:
            self.assertEqual(json.loads(r.read()), {"ok": True, "n": 2})
        self.assertTrue(self.inp.text_buf.endswith("dari test\n"))

    def test_bad_input_is_400(self):
        req = urllib.request.Request(f"{self.base}/api/input?token={self.token}", method="POST",
                                     data=b'[{"t": "key", "k": "nope"}]')
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 400)


class LiveServer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.inp = DemoInput()
        server.Handler.token = "tok"
        server.Handler.name = "WS Mac"
        server.Handler.controller = control.Controller(cls.inp)
        server.Handler.frames = server.FrameSource(DemoCapture(cls.inp, clock=False), cls.inp.displays, share_s=0)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def connect(self, token="tok"):
        import base64
        import socket
        s = socket.create_connection(self.srv.server_address)
        s.settimeout(5)
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall(f"GET /api/ws?token={token} HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        f = s.makefile("rb")
        status = f.readline()
        headers = {}
        while True:
            line = f.readline()
            if line in (b"\r\n", b""):
                break
            k, _, v = line.decode().partition(":")
            headers[k.strip().lower()] = v.strip()
        self.addCleanup(s.close)
        return s, f, status, headers, key

    def tx(self, s, obj):
        import ws as W
        s.sendall(W.encode(json.dumps(obj).encode(), 0x1, os.urandom(4)))   # a browser always masks

    def rx(self, f):
        import ws as W
        return W.WebSocket(f, None).recv()

    def frame(self, f):
        m = self.rx(f)
        while isinstance(m, str):
            m = self.rx(f)
        n = int.from_bytes(m[:4], "big")
        return json.loads(m[4:4 + n]), m[4 + n:]


class WebSocketTest(LiveServer):
    """The live connection: pictures pushed by the Mac, input on the same socket."""

    def test_handshake_and_wrong_token(self):
        import ws as W
        _, _, status, headers, key = self.connect()
        self.assertIn(b"101", status)
        self.assertEqual(headers["sec-websocket-accept"], W.accept_key(key))
        _, _, status, _, _ = self.connect(token="wrong")
        self.assertIn(b"401", status)

    def test_frames_are_pushed_and_input_arrives(self):
        s, f, *_ = self.connect()
        info = json.loads(self.rx(f))
        self.assertEqual((info["t"], info["name"]), ("info", "WS Mac"))
        self.tx(s, {"t": "cfg", "w": 480, "q": 0.5, "fps": 60})
        head, jpeg = self.frame(f)
        self.assertEqual(jpeg[:2], b"\xff\xd8")
        self.assertEqual(head["w"], 480)
        self.assertEqual(len(head["c"]), 3)                              # x, y, last input batch handled
        self.tx(s, {"t": "ack"})
        self.tx(s, {"t": "input", "ev": [{"t": "text", "s": "lewat socket"}]})
        head2, _ = self.frame(f)                                         # the screen changed: a new picture
        self.assertNotEqual(head2["id"], head["id"])
        self.assertTrue(self.inp.text_buf.endswith("lewat socket"))

    def test_no_new_picture_while_the_screen_is_still(self):
        s, f, *_ = self.connect()
        self.rx(f)
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 60})
        self.frame(f)
        self.tx(s, {"t": "ack"})
        s.settimeout(0.6)
        import socket
        with self.assertRaises(socket.timeout):
            m = self.rx(f)
            while isinstance(m, str):                                     # cursor notes are fine, pictures are not
                m = self.rx(f)

    def test_bad_event_is_reported_not_fatal(self):
        s, f, *_ = self.connect()
        self.rx(f)
        self.tx(s, {"t": "input", "ev": [{"t": "key", "k": "nope"}]})
        m = self.rx(f)
        while not (isinstance(m, str) and json.loads(m)["t"] == "error"):
            m = self.rx(f)
        self.tx(s, {"t": "input", "ev": [{"t": "text", "s": "masih hidup"}]})
        import time
        time.sleep(0.2)
        self.assertTrue(self.inp.text_buf.endswith("masih hidup"))

    def test_magnifier_sends_a_sharp_piece_around_the_pointer(self):
        s, f, *_ = self.connect()
        info = json.loads(self.rx(f))
        self.assertTrue(info["zoom"])
        self.inp.x, self.inp.y = 300.0, 200.0
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 30})
        self.tx(s, {"t": "zoom", "on": True, "side": 100, "px": 200})
        for _ in range(10):
            head, jpeg = self.frame(f)
            if head["t"] == "zoom":
                break
            self.tx(s, {"t": "ack"})
        self.assertEqual(head["t"], "zoom")
        self.assertEqual(jpeg[:2], b"\xff\xd8")
        x, y, w, h = head["r"]
        self.assertAlmostEqual(x, (300 - 50) / 1512, places=4)      # centred on the pointer
        self.assertAlmostEqual(y, (200 - 50) / 982, places=4)
        from PIL import Image
        import io
        self.assertEqual(Image.open(io.BytesIO(jpeg)).size, (200, 200))

    def test_magnifier_stays_inside_the_screen(self):
        s, f, *_ = self.connect()
        self.rx(f)
        self.inp.x, self.inp.y = 2.0, 2.0                               # top-left corner
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 30})
        self.tx(s, {"t": "zoom", "on": True, "side": 100, "px": 128})
        for _ in range(10):
            head, _ = self.frame(f)
            if head["t"] == "zoom":
                break
            self.tx(s, {"t": "ack"})
        self.assertEqual(head["r"][:2], [0.0, 0.0])

    def test_clipboard_both_ways_and_front_app(self):
        s, f, *_ = self.connect()
        self.rx(f)
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 30})
        got = {}
        import time as _t
        deadline = _t.time() + 4
        _t.sleep(0.8)                                                   # the server reads what was there first
        self.inp.set_clipboard("baru di-copy di Mac")                  # a copy on the Mac reaches the phone
        while _t.time() < deadline and not ("clip" in got and "app" in got):
            m = self.rx(f)
            if isinstance(m, str):
                j = json.loads(m)
                got[j["t"]] = j
            else:
                self.tx(s, {"t": "ack"})
        self.assertEqual(got["app"]["name"], "Notes")
        self.assertEqual(got["clip"]["s"], "baru di-copy di Mac")
        before = len(self.inp.log)
        self.tx(s, {"t": "clipset", "s": "dari HP", "paste": True})    # and back: onto the Mac, then ⌘V
        _t.sleep(0.3)
        self.assertEqual(self.inp.clip[1], "dari HP")
        self.assertIn(("key", 9, True, 0x100000), self.inp.log[before:])

    def test_upload_lands_in_downloads(self):
        import tempfile as _tf
        d = _tf.mkdtemp()
        os.environ["MAC_REMOTE_DOWNLOADS"] = d
        self.addCleanup(os.environ.pop, "MAC_REMOTE_DOWNLOADS", None)
        base = f"http://127.0.0.1:{self.srv.server_address[1]}/api/upload?token=tok&name="
        for _ in range(2):
            req = urllib.request.Request(base + "../foto%20liburan.jpg", data=b"\xff\xd8hello", method="POST",
                                         headers={"Content-Type": "application/octet-stream"})
            with urllib.request.urlopen(req) as r:
                j = json.loads(r.read())
            self.assertTrue(j["ok"])
        self.assertEqual(sorted(os.listdir(d)), ["foto liburan (2).jpg", "foto liburan.jpg"])   # never outside, never over
        with open(os.path.join(d, "foto liburan.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"\xff\xd8hello")

    def test_pointer_position_is_marked_with_the_input_it_includes(self):
        s, f, *_ = self.connect()
        self.rx(f)
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 60})
        self.frame(f)
        self.tx(s, {"t": "ack"})
        self.tx(s, {"t": "input", "seq": 7, "ev": [{"t": "moveTo", "x": 0.25, "y": 0.5, "d": 0},
                                                  {"t": "text", "s": "!"}]})
        for _ in range(10):
            head, _ = self.frame(f)
            self.tx(s, {"t": "ack"})
            if head["c"][2] == 7:
                break
        self.assertEqual(head["c"][2], 7)
        self.assertAlmostEqual(head["c"][0], 0.25, places=3)


    def test_watch_only_blocks_input_and_releases_held_state(self):
        # Deterministic check that entering watchOnly releases held inputs immediately
        sess = server.Session(None, server.Handler)
        sess.on_message(json.dumps({"t": "input", "seq": 1, "ev": [{"t": "mod", "k": "command", "down": True}]}))
        self.assertIn("command", server.Handler.controller.held_mods)
        sess.on_message(json.dumps({"t": "cfg", "watchOnly": True}))
        self.assertEqual(server.Handler.controller.held_mods, set())

        # End-to-end WebSocket check: watchOnly blocks input, disabling resumes input
        s, f, *_ = self.connect()
        self.rx(f)
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 30, "watchOnly": True})
        self.frame(f)
        self.tx(s, {"t": "ack"})
        before_text = self.inp.text_buf
        self.tx(s, {"t": "input", "seq": 2, "ev": [{"t": "text", "s": "tidak boleh masuk"}]})
        import time as _t
        _t.sleep(0.2)
        self.assertEqual(self.inp.text_buf, before_text)
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 30, "watchOnly": False})
        self.tx(s, {"t": "input", "seq": 3, "ev": [{"t": "text", "s": "control aktif"}]})
        _t.sleep(0.2)
        self.assertTrue(self.inp.text_buf.endswith("control aktif"))

    def test_retina_preset_and_custom_quality(self):
        sess = server.Session(None, server.Handler)
        sess.on_message(json.dumps({"t": "cfg", "quality": "retina", "fps": 30}))
        self.assertEqual(sess.cfg["w"], 2880)
        self.assertAlmostEqual(sess.cfg["q"], 0.82)
        self.assertFalse(sess.auto)
        sess.on_message(json.dumps({"t": "cfg", "quality": "auto", "w": 2400, "q": 0.78}))
        self.assertTrue(sess.auto)
        self.assertEqual(sess.cfg["w"], 2400)
        self.assertAlmostEqual(sess.cfg["q"], 0.78)

    def test_ws_read_converts_oserror_to_closed(self):
        import ws as W

        class BrokenReader:
            def read(self, n):
                raise ConnectionResetError(104, "Connection reset by peer")

        sock = W.WebSocket(BrokenReader(), None)
        with self.assertRaises(W.Closed):
            sock.recv()
        self.assertTrue(sock.closed)


class AdaptiveTest(unittest.TestCase):
    def test_slow_phone_gets_smaller_pictures_then_bigger_again(self):
        sess = server.Session(None, server.Handler)
        for _ in range(6):
            sess._adapt(900)                                            # 0.9 s to show each picture: bad signal
        self.assertLess(sess.scale, 0.5)
        low = sess.scale
        import time as _t
        for _ in range(40):
            sess.good_since -= 3                                        # pretend time passes
            sess._adapt(60)
        self.assertGreater(sess.scale, low)
        self.assertLessEqual(sess.scale, 1.0)

    def test_lock_when_the_last_phone_leaves(self):
        inp = DemoInput()
        server.Handler.controller = control.Controller(inp)
        server.Handler.sessions[0] = 1
        server.Handler.frames = server.FrameSource(DemoCapture(inp, clock=False), inp.displays)
        server.Handler.session_ended(lock=True)
        self.assertEqual(inp.log[0], ("key", 12, True, 0x40000 | 0x100000))   # ⌃⌘Q


class DisplayModeTest(unittest.TestCase):
    def test_dedupe_prefers_hidpi_and_filters_unusable(self):
        import display as D
        raw = [
            {"w": 1920, "h": 1080, "hidpi": False, "hz": 60.0, "usable": True},
            {"w": 1920, "h": 1080, "hidpi": True, "hz": 60.0, "usable": True},
            {"w": 1920, "h": 1080, "hidpi": True, "hz": 30.0, "usable": True},
            {"w": 3840, "h": 2160, "hidpi": False, "hz": 60.0, "usable": True},
            {"w": 640, "h": 480, "hidpi": False, "hz": 60.0, "usable": True},
            {"w": 1280, "h": 720, "hidpi": True, "hz": 60.0, "usable": False},
        ]
        modes = D.dedupe_modes(raw, cur_hz=60.0)
        self.assertEqual([(m["w"], m["h"], m["hidpi"], m["hz"]) for m in modes], [
            (3840, 2160, False, 60.0),
            (1920, 1080, True, 60.0),
        ])

    def test_pick_mode_matches_aspect_ratio_for_presets(self):
        import display as D
        modes = [
            {"w": 3840, "h": 2160, "hidpi": False, "hz": 60.0},
            {"w": 2560, "h": 1440, "hidpi": True, "hz": 60.0},
            {"w": 1920, "h": 1080, "hidpi": True, "hz": 60.0},
            {"w": 1512, "h": 982, "hidpi": True, "hz": 120.0},
            {"w": 1280, "h": 720, "hidpi": True, "hz": 60.0},
            {"w": 1147, "h": 745, "hidpi": True, "hz": 120.0},
        ]
        # 4K 16:9 -> 1080p picks 1920x1080, 720p picks 1280x720
        m1080 = D.pick_mode(modes, preset="1080p", cur_w=3840, cur_h=2160)
        self.assertEqual((m1080["w"], m1080["h"]), (1920, 1080))
        m720 = D.pick_mode(modes, preset="720p", cur_w=3840, cur_h=2160)
        self.assertEqual((m720["w"], m720["h"]), (1280, 720))
        # 16:10 MacBook Pro -> 720p keeps 16:10 aspect (1147x745) instead of letterboxing to 16:9
        m_mbp = D.pick_mode(modes, preset="720p", cur_w=1512, cur_h=982)
        self.assertEqual((m_mbp["w"], m_mbp["h"]), (1147, 745))


class ResolutionFlowTest(unittest.TestCase):
    def test_4k_auto_switches_to_1080p_and_restores_when_last_client_leaves(self):
        inp = DemoInput(width=3840, height=2160)
        server.Handler.controller = control.Controller(inp)
        server.Handler.frames = server.FrameSource(DemoCapture(inp, clock=False), inp.displays, share_s=0)
        server.Handler.sessions[0] = 1
        server.Handler.active_sessions.clear()

        sess = server.Session(None, server.Handler)
        sess.on_message(json.dumps({"t": "cfg", "w": 1280, "fps": 24, "autoRes": "1080p", "restoreOnLeave": True}))
        self.assertEqual((inp.w, inp.h), (1920.0, 1080.0))
        self.assertEqual(inp.original_resolution(1)["w"], 3840)

        # Manual switch to 720p preserves 3840x2160 as original
        sess.on_message(json.dumps({"t": "res", "preset": "720p"}))
        self.assertEqual((inp.w, inp.h), (1280.0, 720.0))
        self.assertEqual(inp.original_resolution(1)["w"], 3840)

        # Last client disconnects -> automatically restored to 4K!
        server.Handler.session_ended(lock=False, sess=sess, restore_res=True)
        self.assertEqual((inp.w, inp.h), (3840.0, 2160.0))
        self.assertIsNone(inp.original_resolution(1))

    def test_auto_res_does_not_shrink_display_already_at_or_below_target(self):
        inp = DemoInput(width=1512, height=982)
        server.Handler.controller = control.Controller(inp)
        server.Handler.frames = server.FrameSource(DemoCapture(inp, clock=False), inp.displays, share_s=0)
        sess = server.Session(None, server.Handler)
        sess.on_message(json.dumps({"t": "cfg", "w": 1280, "fps": 24, "autoRes": "1080p"}))
        self.assertEqual((inp.w, inp.h), (1512.0, 982.0))
        self.assertIsNone(inp.original_resolution(1))


class RecoveryTest(LiveServer):
    """The screen is gone for a moment (display asleep): the same connection continues by itself."""

    def test_same_socket_gets_pictures_again_after_a_failure(self):
        cap = server.Handler.frames.capture
        real, fails = cap.grab, [2]

        def grab(*a):
            if fails[0]:
                fails[0] -= 1
                raise LookupError("display 2 not found")
            return real(*a)

        cap.grab = grab
        self.addCleanup(setattr, cap, "grab", real)
        old = server.Session.RETRY_S
        server.Session.RETRY_S = 0.05
        self.addCleanup(setattr, server.Session, "RETRY_S", old)
        s, f, *_ = self.connect()
        self.rx(f)
        self.tx(s, {"t": "cfg", "w": 320, "q": 0.5, "fps": 60})
        kinds = []
        while True:
            m = self.rx(f)
            if not isinstance(m, str):
                break
            kinds.append(json.loads(m)["t"])
        self.assertEqual(kinds.count("error"), 2)

    def test_display_is_kept_awake_only_while_a_phone_is_connected(self):
        calls = []
        b = server.Handler.controller.b
        b.keep_display_awake = calls.append
        self.addCleanup(delattr, b, "keep_display_awake")
        before = server.Handler.sessions[0]
        self.addCleanup(server.Handler.sessions.__setitem__, 0, before)
        server.Handler.sessions[0] = 1
        with server.Handler.sessions_lock:
            server.Handler.keep_awake()
        server.Handler.session_ended()
        self.assertEqual(calls, [True, False])


class MacDisplayTest(unittest.TestCase):
    """macbackend's search for a display, with Quartz and ScreenCaptureKit faked (runs on any OS)."""

    def setUp(self):
        from unittest import mock
        sys.modules.pop("macbackend", None)
        with mock.patch.dict(sys.modules, {"Quartz": mock.MagicMock()}):
            import macbackend
        sys.modules.pop("macbackend", None)
        self.m, self.mock = macbackend, mock
        self.m.Q.CGGetActiveDisplayList.return_value = (0, (2,), 1)
        self.m.Q.CGMainDisplayID.return_value = 2
        self.asleep = False
        self.m.Q.CGDisplayIsAsleep.side_effect = lambda i: self.asleep
        self.m.time = mock.MagicMock()
        self.now = 0.0
        self.m.time.monotonic.side_effect = lambda: self.now
        self.m.time.sleep.side_effect = self.tick
        self.m.wake_display = mock.MagicMock()
        self.ids = []
        self.SCK = mock.MagicMock()
        self.SCK.SCShareableContent.getShareableContentWithCompletionHandler_.side_effect = \
            lambda h: h(self.content(), None)

    def tick(self, s):
        self.now += s

    def content(self):
        out = []
        for i in self.ids:
            d = self.mock.MagicMock()
            d.displayID.return_value = i
            r = d.frame.return_value
            r.origin.x, r.origin.y, r.size.width, r.size.height = 0, 0, 1920, 1080
            out.append(d)
        c = self.mock.MagicMock()
        c.displays.return_value = out
        return c

    def test_sleeping_display_is_woken_and_found(self):
        self.asleep = True

        def tick(s):
            self.now += s
            if self.now >= 2:                             # the monitor needs two seconds
                self.ids, self.asleep = [2], False
        self.m.time.sleep.side_effect = tick
        _, d = self.m._find_display(self.SCK, 2)
        self.assertEqual(d.displayID(), 2)
        self.m.wake_display.assert_called_once()

    def test_awake_display_is_found_at_once(self):
        self.ids = [2]
        self.m._find_display(self.SCK, 2)
        self.m.wake_display.assert_not_called()
        self.assertEqual(self.now, 0)

    def test_monitor_back_with_a_new_id_is_used(self):
        self.ids = [5]
        with self.assertRaises(LookupError):
            self.m._find_display(self.SCK, 2)
        self.assertEqual([d["id"] for d in self.m.displays()], [5])
        self.m.Q.CGGetActiveDisplayList.return_value = (0, (7,), 1)      # CoreGraphics caught up
        self.assertEqual([d["id"] for d in self.m.displays()], [7])

    def test_monitor_with_a_new_id_does_not_count_as_asleep(self):
        self.asleep = True                                # what CoreGraphics says about an id it does not know
        self.ids = [5]
        self.assertFalse(self.m.displays_stale())
        with self.assertRaises(LookupError):
            self.m._find_display(self.SCK, 2)
        self.assertTrue(self.m.displays_stale())
        before = self.now
        _, d = self.m._find_display(self.SCK, 5)
        self.assertEqual((d.displayID(), self.now), (5, before))         # at once, no wait per picture
        self.m.Q.CGGetActiveDisplayList.return_value = (0, (5,), 1)
        self.assertFalse(self.m.displays_stale())

    def test_no_display_at_all_gives_a_clear_error(self):
        self.m.Q.CGGetActiveDisplayList.return_value = (0, (), 0)
        self.assertEqual(self.m._display_ids(), [2])
        with self.assertRaisesRegex(LookupError, "layar Mac mati"):
            self.m._find_display(self.SCK, 2)

    def test_app_starts_without_a_display_and_gets_the_picture_later(self):
        m = self.m
        good = self.mock.MagicMock()
        good.grab.return_value = (b"jpeg", 1, 1)
        m.make_capture = self.mock.MagicMock(side_effect=[LookupError("no display"), LookupError("no display"), good])
        cap = m.open_capture()
        with self.assertRaises(LookupError):
            cap.grab(2, 640, 0.5)
        self.assertEqual(cap.grab(2, 640, 0.5)[0], b"jpeg")


class HealReasonTest(unittest.TestCase):
    def test_restart_for_a_stale_display_list_once_and_only_when_watched(self):
        from types import SimpleNamespace
        from unittest import mock
        import health
        import server
        H = server.Handler
        stale = [True]
        backend = SimpleNamespace(displays_stale=lambda: stale[0])
        with mock.patch.multiple(H, sessions=[1], uploads=[0], controller=SimpleNamespace(b=backend),
                                 frames=SimpleNamespace(health=health.Health())), \
                mock.patch.dict(os.environ, {"MAC_REMOTE_HEALED_AT": "0"}):
            self.assertIn("basi", server.heal_reason())
            H.uploads[0] = 1
            self.assertEqual(server.heal_reason(), "")
            H.uploads[0], H.sessions[0] = 0, 0
            self.assertEqual(server.heal_reason(), "")
            H.sessions[0] = 1
            os.environ["MAC_REMOTE_HEALED_AT"] = str(time.time())        # just did: no restart loop
            self.assertEqual(server.heal_reason(), "")
            os.environ["MAC_REMOTE_HEALED_AT"] = "0"
            stale[0] = False
            self.assertEqual(server.heal_reason(), "")


class HealthTest(unittest.TestCase):
    def setUp(self):
        import health
        self.now = 0.0
        self.h = health.Health(45, clock=lambda: self.now)

    def test_restart_only_after_failing_for_long_without_a_good_picture(self):
        self.h.failed(LookupError("x"))
        self.now = 44
        self.assertFalse(self.h.needs_restart())
        self.now = 45
        self.assertTrue(self.h.needs_restart())
        self.h.ok()
        self.assertFalse(self.h.needs_restart())

    def test_no_restart_for_a_missing_permission_or_when_nobody_watches(self):
        self.h.failed(PermissionError("x"))
        self.now = 100
        self.assertFalse(self.h.needs_restart())
        self.h.failed(LookupError("x"))
        self.assertTrue(self.h.needs_restart())
        self.h.nobody_watching()
        self.assertFalse(self.h.needs_restart())


if __name__ == "__main__":
    unittest.main()
