"""JSON-lines over a unix socket between the daemon and the GUI / CLI.

Request : {"id": 7, "cmd": "status", "args": {...}}
Reply   : {"id": 7, "ok": true, "result": ...}   or   {"id": 7, "ok": false, "error": "..."}
Push    : {"event": "log", "line": "..."}  /  {"event": "state", "status": {...}}   (after "subscribe")
The socket lives in $XDG_RUNTIME_DIR (private to the user) with mode 0600.
"""
import json
import os
import socket
import threading
from pathlib import Path


def sock_path():
    override = os.environ.get("PXMOUSE_SOCK")          # tests / side-by-side instances
    if override:
        return Path(override)
    rt = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return Path(rt) / "pxmouse.sock"


class Server(threading.Thread):
    def __init__(self, handler, path=None, log=lambda m: None):
        """handler(cmd, args) -> result (raise to report an error)."""
        super().__init__(name="ipc", daemon=True)
        self.handler = handler
        self.path = Path(path) if path else sock_path()
        self.log = log
        self._halt = threading.Event()
        self._subs = set()
        self._subs_lock = threading.Lock()
        self.sock = None

    def bind(self):
        if self.path.exists():
            c = socket.socket(socket.AF_UNIX)
            c.settimeout(0.5)
            try:
                c.connect(str(self.path))
                c.close()
                raise RuntimeError(f"another pxmoused is already running ({self.path})")
            except (ConnectionRefusedError, FileNotFoundError, socket.timeout):
                self.path.unlink(missing_ok=True)       # stale socket from a crash
            finally:
                c.close()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self.sock.listen(8)
        self.sock.settimeout(0.5)

    def stop(self):
        self._halt.set()
        with self._subs_lock:
            for c, _ in list(self._subs):
                try:
                    c.close()
                except OSError:
                    pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.path.unlink(missing_ok=True)

    def run(self):
        while not self._halt.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve, args=(conn,), daemon=True, name="ipc-conn").start()

    def push(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        with self._subs_lock:
            subs = list(self._subs)
        for conn, lock in subs:
            try:
                with lock:
                    conn.sendall(data)
            except OSError:
                with self._subs_lock:
                    self._subs.discard((conn, lock))

    def _serve(self, conn):
        lock = threading.Lock()
        f = conn.makefile("rb")
        try:
            for raw in f:
                try:
                    req = json.loads(raw)
                    cmd, args, rid = req["cmd"], req.get("args") or {}, req.get("id")
                except (ValueError, KeyError, TypeError):
                    continue
                try:
                    if cmd == "subscribe":
                        with self._subs_lock:
                            self._subs.add((conn, lock))
                        res = True
                    else:
                        res = self.handler(cmd, args)
                    reply = {"id": rid, "ok": True, "result": res}
                except Exception as ex:  # noqa: BLE001
                    reply = {"id": rid, "ok": False, "error": f"{type(ex).__name__}: {ex}"}
                with lock:
                    conn.sendall((json.dumps(reply, default=list) + "\n").encode())
        except OSError:
            pass
        finally:
            with self._subs_lock:
                self._subs.discard((conn, lock))
            try:
                conn.close()
            except OSError:
                pass


class Client:
    """Synchronous client. Cheap to create; reconnects on demand."""

    def __init__(self, path=None, timeout=2.0):
        self.path = Path(path) if path else sock_path()
        self.timeout = timeout
        self._sock = None
        self._file = None
        self._id = 0
        self._lock = threading.Lock()

    def _connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(self.timeout)
            s.connect(str(self.path))
        except OSError:
            s.close()                     # don't leak a socket on every failed attempt
            raise
        self._sock, self._file = s, s.makefile("rb")

    def close(self):
        for o in (self._file, self._sock):
            try:
                o and o.close()
            except OSError:
                pass
        self._sock = self._file = None

    def call(self, cmd, timeout=None, **args):
        """-> result. Raises ConnectionError if the daemon is not running, RuntimeError on remote errors."""
        with self._lock:
            for attempt in (0, 1):
                try:
                    if self._sock is None:
                        self._connect()
                    self._sock.settimeout(timeout or self.timeout)
                    self._id += 1
                    self._sock.sendall((json.dumps({"id": self._id, "cmd": cmd, "args": args}) + "\n").encode())
                    while True:
                        line = self._file.readline()
                        if not line:
                            raise ConnectionError("daemon closed the connection")
                        msg = json.loads(line)
                        if msg.get("id") == self._id:
                            break
                    if not msg["ok"]:
                        raise RuntimeError(msg["error"])
                    return msg["result"]
                except (OSError, ValueError) as ex:
                    self.close()
                    if attempt == 1 or isinstance(ex, FileNotFoundError):
                        raise ConnectionError(f"pxmoused is not running ({ex})") from ex
        raise ConnectionError("unreachable")


def subscribe(on_event, path=None, stop: threading.Event = None):
    """Blocking helper: connect, subscribe, call on_event(dict) for each push until stop is set
    or the connection drops. Returns when disconnected."""
    p = Path(path) if path else sock_path()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect(str(p))
    except OSError:
        s.close()
        raise
    s.sendall((json.dumps({"id": 0, "cmd": "subscribe"}) + "\n").encode())
    buf = b""
    try:
        while not (stop and stop.is_set()):
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "event" in msg:
                    on_event(msg)
    finally:
        s.close()
