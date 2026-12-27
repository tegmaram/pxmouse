# Lua API

Scripts are **Lua 5.3**, the same dialect as G HUB, run in a sandbox: no `io`, `require`, `package`, `debug`,
`os.execute`/`os.remove`, and `load` only accepts text. Each profile has at most one script, edited on the
**Scripts** page and active while its profile is. Output goes to the log on that page (and to
`journalctl --user -u pxmouse`).

A script defines one entry point, exactly like G HUB:

```lua
function OnEvent(event, arg, family)
  -- ...
end
```

Events are queued and handled one at a time, in order, on a dedicated thread. `Sleep()` blocks only that thread.

## Events

| `event` | `arg` | when |
|---|---|---|
| `PROFILE_ACTIVATED` | `0` | the profile (and so the script) became active |
| `PROFILE_DEACTIVATED` | `0` | just before it is replaced; the script is stopped right after |
| `MOUSE_BUTTON_PRESSED` | button number | a mouse button went down |
| `MOUSE_BUTTON_RELEASED` | button number | a mouse button went up |

`family` is `"mouse"`. **Button numbers follow G HUB:** `1` left, `2` middle, `3` right, `4` back, `5` forward.

* Left and right (1, 3) are only delivered after `EnablePrimaryMouseButtonEvents(true)`. They are never swallowed.
* A button reaches `OnEvent` when its assignment is **Default** (it also acts natively) or **Lua script**
  (it is swallowed and only your script sees it). Other assignments (shortcut, macro, ...) don't call the script.

## Functions

### Logging and time
| | |
|---|---|
| `OutputLogMessage(fmt, ...)` | `string.format`-style message to the log |
| `OutputDebugMessage(fmt, ...)` | alias |
| `ClearLog()` | empty the log |
| `Sleep(ms)` | wait; stops immediately when the script is stopped |
| `GetRunningTime()` | milliseconds since the script loaded |
| `GetDate([fmt])` | like `os.date` |

### Mouse
| | |
|---|---|
| `PressMouseButton(n)`, `ReleaseMouseButton(n)`, `PressAndReleaseMouseButton(n)` | synthetic clicks |
| `IsMouseButtonPressed(n)` | physical state of a button |
| `MoveMouseWheel(clicks)` | negative scrolls down |
| `MoveMouseRelative(dx, dy)` | relative motion |
| `MoveMouseTo(x, y)` | absolute, `0..65535` across all monitors |
| `GetMousePosition()` | returns `x, y` in the same `0..65535` range (Hyprland and X11 sessions; other desktops return the centre) |
| `EnablePrimaryMouseButtonEvents(on)` | also deliver left/right to `OnEvent` |

### Keyboard
| | |
|---|---|
| `PressKey(k, ...)`, `ReleaseKey(k, ...)`, `PressAndReleaseKey(k, ...)` | one or more keys; released in reverse order |
| `IsModifierPressed(name)` | `"shift"`, `"ctrl"`, `"alt"`, `"gui"` (either side) or `"lshift"`, `"rctrl"`, ... |
| `IsKeyLockOn(name)` | `"capslock"`, `"numlock"`, `"scrolllock"` |

Key names: `a`-`z`, `0`-`9`, `f1`-`f24`, `lctrl rctrl lshift rshift lalt ralt lgui rgui`, `enter escape tab space
backspace delete insert home end pageup pagedown up down left right capslock numlock printscreen pause menu`,
punctuation (`minus equal lbracket rbracket backslash semicolon quote tilde comma period slash`), keypad
(`numpad0`-`numpad9 numplus numminus ...`), media (`volumeup volumedown mute playpause nexttrack prevtrack`),
and raw evdev names such as `KEY_F13`.

### Macros
| | |
|---|---|
| `PlayMacro(name)` | run a macro from the Macros page (by name or id) and wait for it to finish |
| `AbortMacro()` | stop every running macro |

### G HUB compatibility stubs
`GetMKeyState()` always returns `1` and `SetMKeyState()` does nothing (a mouse has no M-keys).

### pxmouse extras (not in G HUB)
`SetDPI(n)`, `NextDPI()`, `PrevDPI()`, `GetDPI()`, `SetProfile("profile-id")`, `RunCommand("sh command")`.

## Safety

* Everything a script presses is released when it stops (profile change, edit, disable, shutdown).
* Runaway loops (`while true do end`) are stopped by an instruction-count hook, and `pcall` cannot swallow
  that. Memory is capped at 64 MB. A script that never returns from its top level is killed after 10 s.
* Errors in `OnEvent` are logged; the script keeps running.
* `RunCommand` runs a shell command as you. Treat scripts you didn't write like any other program.

## Examples

See [`examples/reference.lua`](../examples/reference.lua) (observe-only) and the **Insert example** menu on the
Scripts page.
