"""Persistent profiles + macros.

One JSON file (~/.config/pxmouse/profiles.json), written atomically, with rotating
backups. The GUI is the only editor; the daemon only reads (and hot-reloads on
mtime change). The daemon's own mutable state (which profile is active right now)
lives in state.json so the two never write the same file.

Schema (version 1)
------------------
{
  "version": 1,
  "default_profile": "default",     # fallback when no app rule matches
  "auto_switch": true,              # follow the focused application
  "software_enabled": true,         # master switch: false = never grab the mouse, hardware only
  "profiles": [{
      "id": "default", "name": "Default",
      "match": {"class": "", "title": ""},      # regexes; both empty = never auto-selected
      "dpi": null, "rate": null,                # applied when the profile activates
      "assignments": {"BTN_SIDE": {"type": "key", "keys": "ctrl+c"}, ...},
      "script": {"enabled": false, "source": ""}
  }],
  "macros": [{
      "id": "m1", "name": "Spam click", "mode": "hold",     # once|count|hold|toggle
      "count": 1,
      "steps": [{"t": "button", "btn": "BTN_LEFT", "act": "tap"}, {"t": "delay", "ms": 20}]
  }]
}

Assignment types: default | key | button | macro | command | dpi | profile | disabled | script
Step types:       key | button | delay | move | wheel | text | cmd
"""
import copy
import json
import os
import re
import time
from pathlib import Path

from . import keys

VERSION = 1
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "pxmouse"
STORE_PATH = CONFIG_DIR / "profiles.json"
STATE_PATH = CONFIG_DIR / "state.json"
BACKUP_DIR = CONFIG_DIR / "backups"
KEEP_BACKUPS = 12

ASSIGN_TYPES = ("default", "key", "button", "macro", "command", "dpi", "profile", "disabled", "script")
STEP_TYPES = ("key", "button", "delay", "move", "wheel", "text", "cmd")
MACRO_MODES = ("once", "count", "hold", "toggle")
DPI_OPS = ("next", "prev", "set", "shift")
PROFILE_OPS = ("next", "prev", "set")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


def new_profile(pid="default", name="Default"):
    return {"id": pid, "name": name, "match": {"class": "", "title": ""}, "dpi": None, "rate": None,
            "assignments": {}, "script": {"enabled": False, "source": ""}}


def default_store():
    return {"version": VERSION, "default_profile": "default", "auto_switch": True, "software_enabled": True,
            "profiles": [new_profile()], "macros": []}


def slugify(name: str, taken=()) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "item"
    base = base[:40]
    cand, i = base, 2
    while cand in taken:
        cand, i = f"{base}-{i}", i + 1
    return cand


def validate(data) -> list:
    """Return a list of human-readable problems (empty = valid)."""
    errs = []
    if not isinstance(data, dict):
        return ["root must be an object"]
    profiles = data.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        return ["profiles must be a non-empty list"]
    pids, macro_ids = set(), set()
    for m in data.get("macros", []):
        if not isinstance(m, dict) or not _ID_RE.match(str(m.get("id", ""))):
            errs.append(f"macro has bad id: {m.get('id') if isinstance(m, dict) else m!r}")
            continue
        if m["id"] in macro_ids:
            errs.append(f"duplicate macro id {m['id']}")
        macro_ids.add(m["id"])
        if m.get("mode", "once") not in MACRO_MODES:
            errs.append(f"macro {m['id']}: bad mode {m.get('mode')!r}")
        for i, st in enumerate(m.get("steps", [])):
            errs += [f"macro {m['id']} step {i + 1}: {x}" for x in _check_step(st)]
    for p in profiles:
        if not isinstance(p, dict) or not _ID_RE.match(str(p.get("id", ""))):
            errs.append(f"profile has bad id: {p.get('id') if isinstance(p, dict) else p!r}")
            continue
        pid = p["id"]
        if pid in pids:
            errs.append(f"duplicate profile id {pid}")
        pids.add(pid)
        for field in ("class", "title"):
            rx = (p.get("match") or {}).get(field, "")
            try:
                re.compile(rx or "")
            except re.error as ex:
                errs.append(f"profile {pid}: bad {field} regex: {ex}")
        for btn, act in (p.get("assignments") or {}).items():
            if btn not in keys.BTN_CODE:
                errs.append(f"profile {pid}: unknown button {btn}")
            errs += [f"profile {pid} {btn}: {x}" for x in _check_assignment(act, macro_ids)]
    if data.get("default_profile") not in pids:
        errs.append("default_profile does not exist")
    for p in profiles:
        for btn, act in (p.get("assignments") or {}).items():
            if isinstance(act, dict) and act.get("type") == "profile" and act.get("op") == "set" \
                    and act.get("id") not in pids:
                errs.append(f"profile {p['id']} {btn}: switches to missing profile {act.get('id')!r}")
    return errs


def _check_assignment(a, macro_ids):
    if not isinstance(a, dict) or a.get("type") not in ASSIGN_TYPES:
        return [f"bad assignment type {a.get('type') if isinstance(a, dict) else a!r}"]
    t, out = a["type"], []
    try:
        if t == "key":
            keys.parse_combo(a.get("keys", ""))
        elif t == "button":
            if a.get("btn") not in keys.BTN_CODE:
                out.append(f"bad target button {a.get('btn')!r}")
        elif t == "macro":
            if a.get("id") not in macro_ids:
                out.append(f"unknown macro {a.get('id')!r}")
        elif t == "command":
            if not str(a.get("cmd", "")).strip():
                out.append("empty command")
        elif t == "dpi":
            if a.get("op") not in DPI_OPS:
                out.append(f"bad dpi op {a.get('op')!r}")
            elif a["op"] in ("set", "shift") and not (isinstance(a.get("value"), int) and 100 <= a["value"] <= 25600):
                out.append("dpi value must be 100..25600")
        elif t == "profile":
            if a.get("op") not in PROFILE_OPS:
                out.append(f"bad profile op {a.get('op')!r}")
    except keys.KeyError_ as ex:
        out.append(str(ex))
    return out


def _check_step(st):
    if not isinstance(st, dict) or st.get("t") not in STEP_TYPES:
        return [f"bad step type {st.get('t') if isinstance(st, dict) else st!r}"]
    t, out = st["t"], []
    try:
        if t == "key":
            keys.parse_combo(st.get("key", ""))
            if st.get("act", "tap") not in ("tap", "down", "up"):
                out.append("act must be tap/down/up")
        elif t == "button":
            if st.get("btn") not in keys.BTN_CODE:
                out.append(f"bad button {st.get('btn')!r}")
            if st.get("act", "tap") not in ("tap", "down", "up"):
                out.append("act must be tap/down/up")
        elif t == "delay":
            if not isinstance(st.get("ms"), (int, float)) or not 0 <= st["ms"] <= 600000:
                out.append("delay ms must be 0..600000")
        elif t == "move":
            if not all(isinstance(st.get(k), int) for k in ("dx", "dy")):
                out.append("move needs integer dx, dy")
        elif t == "wheel":
            if not isinstance(st.get("v"), int):
                out.append("wheel needs integer v")
        elif t in ("text", "cmd"):
            if not isinstance(st.get("s"), str) or not st["s"]:
                out.append(f"{t} needs non-empty s")
    except keys.KeyError_ as ex:
        out.append(str(ex))
    return out


def normalize(data):
    """Fill defaults so consumers can index freely. Mutates and returns data."""
    data.setdefault("version", VERSION)
    data.setdefault("auto_switch", True)
    data.setdefault("software_enabled", True)
    data.setdefault("macros", [])
    for p in data.get("profiles", []):
        p.setdefault("name", p.get("id", ""))
        p.setdefault("match", {"class": "", "title": ""})
        p["match"].setdefault("class", "")
        p["match"].setdefault("title", "")
        p.setdefault("dpi", None)
        p.setdefault("rate", None)
        p.setdefault("assignments", {})
        p.setdefault("script", {"enabled": False, "source": ""})
        p["script"].setdefault("enabled", False)
        p["script"].setdefault("source", "")
    for m in data["macros"]:
        m.setdefault("name", m.get("id", ""))
        m.setdefault("mode", "once")
        m.setdefault("count", 1)
        m.setdefault("steps", [])
    return data


def migrate(data):
    """Upgrade old files in place. Only version 1 exists so far."""
    v = data.get("version", 0)
    if v > VERSION:
        raise ValueError(f"profiles.json is version {v}, this build understands up to {VERSION}")
    data["version"] = VERSION
    return data


class Store:
    def __init__(self, path=STORE_PATH, backup_dir=BACKUP_DIR):
        self.path = Path(path)
        self.backup_dir = Path(backup_dir)
        self.last_error = None

    # -- reading
    def load(self):
        """Always returns a valid store. A missing file yields defaults; a damaged one is
        quarantined next to the original (*.corrupt-<time>) and defaults are used."""
        self.last_error = None
        try:
            raw = self.path.read_text()
        except FileNotFoundError:
            return default_store()
        except OSError as ex:
            self.last_error = f"cannot read {self.path}: {ex}"
            return default_store()
        try:
            data = normalize(migrate(json.loads(raw)))
            errs = validate(data)
            if errs:
                raise ValueError("; ".join(errs[:3]))
            return data
        except (ValueError, TypeError) as ex:
            self.last_error = f"profiles.json is invalid ({ex}); using defaults"
            try:
                self.path.rename(self.path.with_name(f"{self.path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"))
            except OSError:
                pass
            return default_store()

    def mtime(self):
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return 0

    # -- writing
    def save(self, data):
        """Validate, back up the previous file, then replace atomically."""
        data = normalize(copy.deepcopy(data))
        errs = validate(data)
        if errs:
            raise ValueError("; ".join(errs))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self._backup()
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2, sort_keys=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        return data

    def _backup(self):
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        dst = self.backup_dir / f"profiles-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1000000:06d}.json"
        try:
            dst.write_bytes(self.path.read_bytes())
        except OSError:
            return
        for old in sorted(self.backup_dir.glob("profiles-*.json"))[:-KEEP_BACKUPS]:
            old.unlink(missing_ok=True)

    def backups(self):
        return sorted(self.backup_dir.glob("profiles-*.json"), reverse=True)

    def restore(self, backup_path):
        data = normalize(migrate(json.loads(Path(backup_path).read_text())))
        return self.save(data)

    # -- portability
    def export_to(self, dest):
        Path(dest).write_text(json.dumps(self.load(), indent=2) + "\n")

    def import_from(self, src, merge=False):
        incoming = normalize(migrate(json.loads(Path(src).read_text())))
        errs = validate(incoming)
        if errs:
            raise ValueError("import rejected: " + "; ".join(errs[:5]))
        if not merge:
            return self.save(incoming)
        cur = self.load()
        pids = {p["id"] for p in cur["profiles"]}
        mids = {m["id"] for m in cur["macros"]}
        idmap = {}
        for m in incoming["macros"]:
            if m["id"] in mids:
                nid = slugify(m["name"], mids)
                idmap[m["id"]] = nid
                m["id"] = nid
            mids.add(m["id"])
            cur["macros"].append(m)
        for p in incoming["profiles"]:
            if p["id"] in pids:
                p["id"] = slugify(p["name"], pids)
            pids.add(p["id"])
            for a in p["assignments"].values():
                if a.get("type") == "macro" and a.get("id") in idmap:
                    a["id"] = idmap[a["id"]]
            cur["profiles"].append(p)
        return self.save(cur)


# ---- tiny mutable runtime state (daemon-owned) ------------------------------------
def load_state(path=STATE_PATH):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def save_state(state, path=STATE_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, path)
