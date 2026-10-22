#!/usr/bin/env python3
"""Regenerate docs/screenshots/*.png.

Starts an isolated daemon (made-up USB id, temp config with generic demo profiles, private socket) and
renders each page with the neutral artwork, so nothing of yours or of any manufacturer ends up in the images.
The Device page shows whatever mouse is plugged in (or "Waiting for mouse").

    python3 tools/screenshots.py            # needs a graphical session (Wayland or X11)
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
PAGES = [("Device", "device"), ("Profiles", "profiles"), ("Buttons", "buttons"),
         ("Macros", "macros"), ("Scripts", "scripts")]

sys.path.insert(0, str(ROOT))
import pxd  # noqa: E402,F401
from pxd import store  # noqa: E402

DEMO_SCRIPT = '''-- Show every event in the log
function OnEvent(event, arg, family)
  OutputLogMessage("event=%s arg=%s\\n", event, tostring(arg))
end
'''


def demo_store(path):
    d = store.default_store()
    d["auto_switch"] = False
    d["macros"] = [
        {"id": "rapid-click", "name": "Rapid click", "mode": "hold", "count": 1,
         "steps": [{"t": "button", "btn": "BTN_LEFT", "act": "tap"}, {"t": "delay", "ms": 25}]},
        {"id": "signature", "name": "Email signature", "mode": "once", "count": 1,
         "steps": [{"t": "text", "s": "Best regards,"}, {"t": "key", "key": "enter", "act": "tap"},
                   {"t": "text", "s": "Alex"}, {"t": "delay", "ms": 120}, {"t": "key", "key": "ctrl+s", "act": "tap"}]},
    ]
    p = d["profiles"][0]
    p["assignments"] = {"BTN_SIDE": {"type": "key", "keys": "ctrl+c"},
                        "BTN_EXTRA": {"type": "macro", "id": "rapid-click"},
                        "BTN_MIDDLE": {"type": "dpi", "op": "shift", "value": 400}}
    p["script"] = {"enabled": True, "source": DEMO_SCRIPT}
    g = store.new_profile("shooter", "Shooter")
    g["match"]["class"] = "^steam_app_\\d+$"
    g["dpi"], g["rate"] = 800, 1000
    d["profiles"].append(g)
    store.Store(path, path.parent / "backups").save(d)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="pxshots-"))
    cfg = tmp / ".config"
    demo_store(cfg / "pxmouse" / "profiles.json")
    env = dict(os.environ, XDG_CONFIG_HOME=str(cfg), PXMOUSE_SOCK=str(tmp / "d.sock"), PXD_IDS="1d6b:7e57",
               PXMOUSE_NO_LOCAL_ASSETS="1", PXMOUSE_APP_ID="io.github.gianlz.pxmouse.Screenshots")
    daemon = subprocess.Popen([sys.executable, str(ROOT / "pxmoused")], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if (tmp / "d.sock").exists():
                break
            time.sleep(0.1)
        time.sleep(0.6)
        for page, name in PAGES:
            dest = OUT / f"{name}.png"
            e = dict(env, PXMOUSE_PAGE=page, PXMOUSE_SNAPSHOT=str(dest), PXMOUSE_SNAPSHOT_DELAY="4000")
            r = subprocess.run([sys.executable, str(ROOT / "pxmouse_gui.py")], env=e, timeout=60,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print(f"{'ok  ' if dest.exists() and r.returncode == 0 else 'FAIL'} {dest.relative_to(ROOT)}")
    finally:
        daemon.send_signal(signal.SIGTERM)
        try:
            daemon.wait(6)
        except subprocess.TimeoutExpired:
            daemon.kill()


if __name__ == "__main__":
    main()
