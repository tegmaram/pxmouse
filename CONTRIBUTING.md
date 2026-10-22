# Contributing to pxmouse

Thanks for helping! This project drives real hardware and injects real input, so a few extra rules apply
on top of the usual ones. They are short.

## Getting set up

```sh
git clone https://github.com/Gianlz/pxmouse.git && cd pxmouse
# GUI deps from your distro (see README), then the Python packages:
python3 -m pip install -r requirements.txt        # evdev + lupa (lupa can also live in ./vendor via install.sh)
python3 -m unittest discover -s tests -t .
```

Hardware and `/dev/uinput` tests skip themselves when the device isn't available, so the suite runs anywhere.
`python3 tests/gui_smoke.py` needs a graphical session and `/dev/uinput`.

## Ground rules for input code

These exist because a bug here can leave a key stuck or a mouse unresponsive.

1. **Don't sit between the user and the mouse unless needed.** Grabbing only happens when a profile replaces a
   native button (`Engine._want_grab`). Don't add code paths that grab "just in case".
2. **Never grab or ungrab while a button is physically down.**
3. **Whatever you press, you release**: on abort, profile switch, error and shutdown. Go through `TrackedSink`.
4. **The evdev thread must never block**: no Lua loading, HID++ calls, `Popen().wait()` or sleeps in it.
   Use the `ctl` queue or a worker.
5. **Tests must not leak events into a real session.** Grab any virtual device *before* emitting on it
   (see `tests/test_uinput.py`), and point daemon tests at a made-up USB id (`PXD_IDS=1d6b:7e57`).
6. **Hardware writes are opt-in and reversible.** Read first; back up before writing; prove the undo in a test.

## Making a change

* Open an issue first for anything bigger than a bug fix, so we agree on the shape.
* Keep changes focused. Match the surrounding style (4-space indent, short docstrings that explain *why*).
* Add or update tests. If you fixed a bug, the test should fail without your fix; check that.
* Update `docs/` and `CHANGELOG.md` (under *Unreleased*) when behaviour changes.
* Commit messages: a short imperative summary, then a body explaining the *why* when it isn't obvious.

### Adding to the Lua API
1. Implement it in `LuaScript._install` (`pxd/luaenv.py`), going through `host.sink` / `ScriptHost` so it can be tested.
2. Add the matching `ScriptHost` method (and the engine implementation) if it needs new capabilities.
3. Cover it in `tests/test_lua.py`, document it in `docs/lua-api.md` and the in-app reference (`gui_scripts.py`).

### Adding a compositor backend (per-app profiles)
`pxd/hypr.py` is the model: a watcher that calls `Engine.on_window(class, title)` plus a cursor-position helper.
Add a sibling module and select it in `pxd/daemon.py`; no engine changes should be needed.

### Adding a device
See [docs/device-support.md](docs/device-support.md).

## Reporting bugs

Use the issue templates. For input problems include `journalctl --user -u pxmouse -n 100`, your compositor,
and whether "Software assignments" was on. If the mouse became unresponsive: stop the service
(`systemctl --user stop pxmouse`) and say so in the report; that's the most useful detail we can get.

## Code of conduct

Participation is governed by the [Code of Conduct](CODE_OF_CONDUCT.md).
