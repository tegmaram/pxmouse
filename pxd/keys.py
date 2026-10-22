"""Key and button naming.

Three vocabularies are bridged here:
  * evdev codes / names   KEY_A, BTN_SIDE            (what the kernel speaks)
  * friendly combo names  "ctrl+shift+t", "enter"    (what the GUI stores)
  * G HUB Lua names       "lshift", "pageup", 1..5   (what scripts use)
"""
from evdev import ecodes as e

# Mouse buttons: (evdev name, friendly label, G HUB button number)
# G HUB numbers: 1 left, 2 middle, 3 right, 4 back (X1), 5 forward (X2).
MOUSE_BUTTONS = [
    ("BTN_LEFT", "Left click", 1),
    ("BTN_MIDDLE", "Middle click", 2),
    ("BTN_RIGHT", "Right click", 3),
    ("BTN_SIDE", "Back", 4),
    ("BTN_EXTRA", "Forward", 5),
]
BTN_BY_LGS = {n: name for name, _l, n in MOUSE_BUTTONS}
LGS_BY_BTN = {name: n for name, _l, n in MOUSE_BUTTONS}
BTN_LABEL = {name: lab for name, lab, _n in MOUSE_BUTTONS}
BTN_CODE = {name: getattr(e, name) for name, _l, _n in MOUSE_BUTTONS}
BTN_NAME_BY_CODE = {c: n for n, c in BTN_CODE.items()}

_ALIASES = {
    "ctrl": "KEY_LEFTCTRL", "control": "KEY_LEFTCTRL", "lctrl": "KEY_LEFTCTRL", "rctrl": "KEY_RIGHTCTRL",
    "shift": "KEY_LEFTSHIFT", "lshift": "KEY_LEFTSHIFT", "rshift": "KEY_RIGHTSHIFT",
    "alt": "KEY_LEFTALT", "lalt": "KEY_LEFTALT", "ralt": "KEY_RIGHTALT", "altgr": "KEY_RIGHTALT",
    "super": "KEY_LEFTMETA", "win": "KEY_LEFTMETA", "meta": "KEY_LEFTMETA", "lgui": "KEY_LEFTMETA",
    "rgui": "KEY_RIGHTMETA", "cmd": "KEY_LEFTMETA",
    "enter": "KEY_ENTER", "return": "KEY_ENTER", "esc": "KEY_ESC", "escape": "KEY_ESC",
    "space": "KEY_SPACE", "tab": "KEY_TAB", "backspace": "KEY_BACKSPACE", "delete": "KEY_DELETE",
    "del": "KEY_DELETE", "insert": "KEY_INSERT", "ins": "KEY_INSERT",
    "up": "KEY_UP", "down": "KEY_DOWN", "left": "KEY_LEFT", "right": "KEY_RIGHT",
    "home": "KEY_HOME", "end": "KEY_END", "pageup": "KEY_PAGEUP", "pgup": "KEY_PAGEUP",
    "pagedown": "KEY_PAGEDOWN", "pgdn": "KEY_PAGEDOWN",
    "capslock": "KEY_CAPSLOCK", "numlock": "KEY_NUMLOCK", "scrolllock": "KEY_SCROLLLOCK",
    "printscreen": "KEY_SYSRQ", "print": "KEY_SYSRQ", "pause": "KEY_PAUSE", "menu": "KEY_COMPOSE",
    "minus": "KEY_MINUS", "equal": "KEY_EQUAL", "lbracket": "KEY_LEFTBRACE", "rbracket": "KEY_RIGHTBRACE",
    "backslash": "KEY_BACKSLASH", "semicolon": "KEY_SEMICOLON", "quote": "KEY_APOSTROPHE",
    "tilde": "KEY_GRAVE", "grave": "KEY_GRAVE", "comma": "KEY_COMMA", "period": "KEY_DOT",
    "dot": "KEY_DOT", "slash": "KEY_SLASH",
    "numplus": "KEY_KPPLUS", "numminus": "KEY_KPMINUS", "nummultiply": "KEY_KPASTERISK",
    "numdivide": "KEY_KPSLASH", "numenter": "KEY_KPENTER", "numperiod": "KEY_KPDOT",
    "volumeup": "KEY_VOLUMEUP", "volumedown": "KEY_VOLUMEDOWN", "mute": "KEY_MUTE",
    "playpause": "KEY_PLAYPAUSE", "nexttrack": "KEY_NEXTSONG", "prevtrack": "KEY_PREVIOUSSONG",
}
for _i in range(10):
    _ALIASES[f"numpad{_i}"] = f"KEY_KP{_i}"
    _ALIASES[str(_i)] = f"KEY_{_i}"


class KeyError_(ValueError):
    pass


def key_code(name: str) -> int:
    """'a', 'ctrl', 'KEY_F13', 'f5', 'pageup' -> evdev code."""
    n = name.strip()
    low = n.lower()
    if low in _ALIASES:
        return getattr(e, _ALIASES[low])
    if n.upper().startswith(("KEY_", "BTN_")) and hasattr(e, n.upper()):
        return getattr(e, n.upper())
    if len(low) == 1 and low.isalpha():
        return getattr(e, f"KEY_{low.upper()}")
    if low.startswith("f") and low[1:].isdigit() and hasattr(e, f"KEY_{low.upper()}"):
        return getattr(e, f"KEY_{low.upper()}")
    raise KeyError_(f"unknown key: {name!r}")


def key_name(code: int) -> str:
    """evdev code -> short friendly name."""
    for alias, full in _ALIASES.items():
        if getattr(e, full) == code and alias not in ("control", "return", "escape", "del", "ins", "pgup", "pgdn",
                                                       "cmd", "win", "meta", "print", "grave", "dot", "altgr"):
            return alias
    n = e.KEY.get(code) or e.BTN.get(code)
    if isinstance(n, list):
        n = n[0]
    return str(n or f"code{code}").replace("KEY_", "").lower()


def parse_combo(text: str):
    """'ctrl+shift+t' -> [codes] (modifiers first, key(s) last). Raises KeyError_."""
    parts = [p for p in (x.strip() for x in text.split("+")) if p]
    if not parts:
        raise KeyError_("empty key combo")
    return [key_code(p) for p in parts]


def format_combo(codes) -> str:
    return "+".join(key_name(c) for c in codes)


MODIFIER_CODES = {
    "ctrl": (e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL), "shift": (e.KEY_LEFTSHIFT, e.KEY_RIGHTSHIFT),
    "alt": (e.KEY_LEFTALT, e.KEY_RIGHTALT), "gui": (e.KEY_LEFTMETA, e.KEY_RIGHTMETA),
}

# ---- typing text (US layout; the compositor's layout does the final mapping) ----
_US_LOWER = {c: getattr(e, f"KEY_{c.upper()}") for c in "abcdefghijklmnopqrstuvwxyz"}
_US_LOWER.update({str(i): getattr(e, f"KEY_{i}") for i in range(10)})
_US_LOWER.update({" ": e.KEY_SPACE, "\n": e.KEY_ENTER, "\t": e.KEY_TAB, "-": e.KEY_MINUS, "=": e.KEY_EQUAL,
                  "[": e.KEY_LEFTBRACE, "]": e.KEY_RIGHTBRACE, "\\": e.KEY_BACKSLASH, ";": e.KEY_SEMICOLON,
                  "'": e.KEY_APOSTROPHE, "`": e.KEY_GRAVE, ",": e.KEY_COMMA, ".": e.KEY_DOT, "/": e.KEY_SLASH})
_US_SHIFT = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
             "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", ":": ";", '"': "'", "~": "`", "<": ",", ">": ".", "?": "/"}


def type_text(text: str):
    """text -> [(keycode, needs_shift)]; unmappable characters are skipped."""
    out = []
    for ch in text:
        if ch in _US_LOWER:
            out.append((_US_LOWER[ch], False))
        elif ch.isalpha() and ch.lower() in _US_LOWER and ch.isupper():
            out.append((_US_LOWER[ch.lower()], True))
        elif ch in _US_SHIFT:
            out.append((_US_LOWER[_US_SHIFT[ch]], True))
    return out


def lgs_button(n) -> str:
    """G HUB button number (1..5) -> evdev BTN name."""
    try:
        return BTN_BY_LGS[int(n)]
    except (KeyError, ValueError, TypeError):
        raise KeyError_(f"unknown mouse button {n!r} (G HUB numbering: 1 left, 2 middle, 3 right, 4 back, 5 forward)")
