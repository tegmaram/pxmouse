"""Window-tracking backends: i3-ipc codec + fake server, tree parsing, KWin/niri parsing,
backend detection, and a live X11 smoke test when a display is available."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from pxd import wm


def sway_tree(cls, title, x11=True):
    leaf = {"type": "con", "focused": True, "name": title, "nodes": [], "floating_nodes": []}
    if x11:
        leaf["window"] = 123
        leaf["window_properties"] = {"class": cls, "instance": cls.lower(), "title": title}
    else:
        leaf["app_id"] = cls
    parent = {"type": "con", "focused": True, "name": "parent", "nodes": [leaf], "floating_nodes": []}
    return {"type": "root", "focused": False,
            "nodes": [{"type": "workspace", "focused": False, "nodes": [parent], "floating_nodes": []}],
            "floating_nodes": []}


class I3CodecTests(unittest.TestCase):
    def test_pack_unpack_round_trip_and_partial_reads(self):
        frame = wm.i3_pack(4, {"a": 1})
        self.assertEqual(frame[:6], b"i3-ipc")
        # feed byte by byte
        buf, got = b"", None
        for b in frame:
            buf += bytes([b])
            msg, buf = wm.i3_unpack(buf)
            if msg:
                got = msg
        self.assertEqual(got, (4, {"a": 1}))
        self.assertEqual(buf, b"")

    def test_unpack_two_messages_in_one_buffer(self):
        data = wm.i3_pack(0, {"success": True}) + wm.i3_pack(0x80000003, {"change": "focus"})
        m1, rest = wm.i3_unpack(data)
        m2, rest = wm.i3_unpack(rest)
        self.assertEqual(m1[0], 0)
        self.assertEqual(m2, (0x80000003, {"change": "focus"}))

    def test_garbage_is_rejected(self):
        with self.assertRaises(ValueError):
            wm.i3_unpack(b"not-i3-ipc-at-all-0123456789")

    def test_focused_from_tree_x11_leaf_beats_focused_parent(self):
        self.assertEqual(wm.focused_from_tree(sway_tree("firefox", "GitHub")), ("firefox", "GitHub"))

    def test_focused_from_tree_wayland_app_id(self):
        self.assertEqual(wm.focused_from_tree(sway_tree("org.gnome.Nautilus", "Home", x11=False)),
                         ("org.gnome.Nautilus", "Home"))

    def test_no_focused_window(self):
        self.assertEqual(wm.focused_from_tree({"nodes": [], "floating_nodes": []}), ("", ""))


class FakeI3Server(threading.Thread):
    """Minimal i3-ipc peer: answers SUBSCRIBE, then GET_TREE from a script of trees and pushes
    a window::focus event between them."""

    def __init__(self, path, trees, ready):
        super().__init__(daemon=True)
        self.path, self.trees, self.ready = path, trees, ready
        self.error = None

    def run(self):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.path))
        srv.listen(1)
        self.ready.set()
        try:
            conn, _ = srv.accept()
            conn.settimeout(3.0)
            buf = b""

            def read_msg():
                nonlocal buf
                while True:
                    msg, buf = wm.i3_unpack(buf)
                    if msg:
                        return msg
                    chunk = conn.recv(65536)
                    if not chunk:
                        raise ConnectionError("client closed")
                    buf += chunk

            mtype, payload = read_msg()
            assert mtype == 2 and payload == ["window"], (mtype, payload)   # SUBSCRIBE
            conn.sendall(wm.i3_pack(0, {"success": True}))
            mtype, _ = read_msg()                                           # GET_TREE
            assert mtype == 4
            conn.sendall(wm.i3_pack(1, self.trees[0]))
            conn.sendall(wm.i3_pack(wm.I3_EVENT | 3, {"change": "focus", "container": {}}))
            mtype, _ = read_msg()
            conn.sendall(wm.i3_pack(1, self.trees[1]))
            time.sleep(1.0)
            conn.close()
        except Exception as ex:  # noqa: BLE001
            self.error = ex
        finally:
            srv.close()


class I3WatcherTests(unittest.TestCase):
    def test_watcher_follows_focus_events(self):
        tmp = Path(tempfile.mkdtemp(prefix="pxwm-"))
        sock = tmp / "sway.sock"
        ready = threading.Event()
        srv = FakeI3Server(sock, [sway_tree("firefox", "GitHub"), sway_tree("vesktop", "Discord")], ready)
        srv.start()
        self.assertTrue(ready.wait(3))

        seen = []
        w = wm.I3(lambda cls, title: seen.append((cls, title)), path=str(sock))
        w.start()
        try:
            end = time.time() + 5
            while len(seen) < 2 and time.time() < end:
                time.sleep(0.02)
        finally:
            w.stop()
            w.join(3)
        self.assertIsNone(srv.error)
        self.assertEqual(seen, [("firefox", "GitHub"), ("vesktop", "Discord")])

    def test_watcher_retries_when_socket_is_missing(self):
        logs = []
        w = wm.I3(lambda *a: None, log=logs.append, path="/nonexistent/pxwm.sock")
        w.start()
        time.sleep(0.3)
        w.stop()
        w.join(3)
        self.assertFalse(w.is_alive())


class HelperParsingTests(unittest.TestCase):
    def test_kwin_active_parses_two_lines(self):
        with mock.patch.object(wm, "_kdotool", return_value="GitHub — Firefox\nfirefox") as kd:
            self.assertEqual(wm.kwin_active(), ("firefox", "GitHub — Firefox"))
        self.assertEqual(kd.call_args[0], ("getactivewindow", "getwindowname", "getwindowclassname"))

    def test_kwin_active_falls_back_to_separate_class_query(self):
        calls = []

        def fake(*args):
            calls.append(args)
            return "Some Title" if "getwindowname" in args else "someclass"

        with mock.patch.object(wm, "_kdotool", side_effect=fake):
            self.assertEqual(wm.kwin_active(), ("someclass", "Some Title"))

    def test_niri_active_parses_json(self):
        r = mock.Mock(returncode=0, stdout=json.dumps({"app_id": "foot", "title": "bash"}))
        with mock.patch.object(wm.subprocess, "run", return_value=r):
            self.assertEqual(wm.niri_active(), ("foot", "bash"))

    def test_niri_active_handles_no_window_or_bad_output(self):
        r = mock.Mock(returncode=1, stdout="", stderr="No focused window")
        with mock.patch.object(wm.subprocess, "run", return_value=r):
            self.assertEqual(wm.niri_active(), ("", ""))
        r = mock.Mock(returncode=0, stdout="not json")
        with mock.patch.object(wm.subprocess, "run", return_value=r):
            self.assertEqual(wm.niri_active(), ("", ""))

    def test_cursor_falls_back_to_centre_for_unsupported_backends(self):
        with mock.patch.object(wm, "choose_backend", return_value="i3"):
            self.assertEqual(wm.cursor_pos_scaled(), wm.CENTER)


class DetectionTests(unittest.TestCase):
    def test_auto_picks_first_available_in_order(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PXMOUSE_WM", None)
            with mock.patch.object(wm, "available", side_effect=lambda k: k in ("kwin", "x11")):
                self.assertEqual(wm.choose_backend(), "kwin")
                logs = []
                w = wm.create_watcher(lambda *a: None, log=logs.append)
                self.assertIsInstance(w, wm.KWin)
                self.assertIn("wm: window tracking via kwin", logs)

    def test_auto_with_nothing_available_is_quiet_none(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PXMOUSE_WM", None)
            with mock.patch.object(wm, "available", return_value=False):
                self.assertEqual(wm.choose_backend(), "none")
                logs = []
                w = wm.create_watcher(lambda *a: None, log=logs.append)
                self.assertIsInstance(w, wm.NoneWatcher)
                w.start()
                w.join(2)
                self.assertTrue(any("no supported window tracker" in l for l in logs))

    def test_forced_backend(self):
        with mock.patch.object(wm, "available", return_value=True):
            with mock.patch.dict(os.environ, {"PXMOUSE_WM": "sway"}):
                self.assertEqual(wm.choose_backend(), "i3")
                self.assertIsInstance(wm.create_watcher(lambda *a: None), wm.I3)
            with mock.patch.dict(os.environ, {"PXMOUSE_WM": "none"}):
                self.assertEqual(wm.choose_backend(), "none")
                self.assertIsInstance(wm.create_watcher(lambda *a: None), wm.NoneWatcher)
            with mock.patch.dict(os.environ, {"PXMOUSE_WM": "bogus"}):
                logs = []
                w = wm.create_watcher(lambda *a: None, log=logs.append)
                self.assertIsInstance(w, wm.NoneWatcher)
                self.assertTrue(any("unknown PXMOUSE_WM" in l for l in logs))

    def test_forced_backend_that_is_unavailable(self):
        with mock.patch.object(wm, "available", return_value=False):
            with mock.patch.dict(os.environ, {"PXMOUSE_WM": "hypr"}):
                self.assertEqual(wm.choose_backend(), "hypr")
                logs = []
                w = wm.create_watcher(lambda *a: None, log=logs.append)
                self.assertIsInstance(w, wm.NoneWatcher)
                self.assertTrue(any("not available" in l for l in logs))

    def test_child_env_exports_sway_socket(self):
        env = {}
        with mock.patch.object(wm.hypr, "find_instance", return_value=None), \
                mock.patch.object(wm, "i3_socket", return_value="/run/user/1000/sway-ipc.1000.1.sock"):
            wm.child_env(env)
        self.assertEqual(env.get("SWAYSOCK"), "/run/user/1000/sway-ipc.1000.1.sock")


@unittest.skipUnless(wm.available("x11"), "no X display / libX11 here")
class X11LiveTests(unittest.TestCase):
    def test_watcher_runs_and_emits_tuple(self):
        seen = []
        w = wm.X11(lambda cls, title: seen.append((cls, title)))
        w.start()
        time.sleep(0.6)
        w.stop()
        w.join(3)
        self.assertTrue(seen)
        self.assertTrue(all(isinstance(c, str) and isinstance(t, str) for c, t in seen))

    def test_cursor_is_in_range(self):
        x, y = wm.x11_cursor_scaled()
        self.assertTrue(0 <= x <= 65535 and 0 <= y <= 65535)


if __name__ == "__main__":
    unittest.main()
