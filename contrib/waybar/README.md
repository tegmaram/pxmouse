# Waybar module

`pxmouse waybar` prints one JSON object and exits; Waybar runs it every few seconds:

```json
{"text": "85% · Browser", "tooltip": "Profile: Browser (browser)\nWindow: firefox — GitHub\n…",
 "class": ["pxmouse", "connected", "grabbed", "auto"], "alt": "pxmouse", "percentage": 85}
```

* `text` — battery percentage and active profile when the mouse reports a battery, the profile alone
  otherwise, or `mouse offline` when the engine cannot see the mouse.
* `class` — `pxmouse`, plus one of `connected`/`offline`, `grabbed`/`idle`, `auto`/`manual`, and optionally
  `recording` or `error`.
* `tooltip` — device, focused window, grab state, DPI, polling rate, battery, auto-switch + window-tracking
  backend, script and macro state.
* `percentage` — battery percentage when available (usable with `"format": "{percentage}%"` instead of the text).

## Setup (Waybar)

1. Merge [`config.jsonc`](config.jsonc) into `~/.config/waybar/config.jsonc` and make sure `"custom/pxmouse"`
   is listed in `modules-right` (or `modules-left`).
2. Append [`style.css`](style.css) to `~/.config/waybar/style.css`.
3. `waybar` (or `killall -SIGUSR2 waybar`) to reload.

Clicks in the example config cycle profiles, toggle per-app auto-switching, abort macros, and scroll through
profiles. Swap in whatever you like — every `pxmouse` command works:

| click | command |
|---|---|
| left | `pxmouse profile next` |
| right | `pxmouse auto toggle` |
| middle | `pxmouse macro abort` |
| scroll | `pxmouse profile next` / `prev` |
| any keybind | `pxmouse panic` — hands the mouse straight back |

## Other bars

* **swaybar / i3blocks / polybar** — call `pxmouse waybar` from a custom script and read the fields you want
  (`text`, `class`, `tooltip`) with `jq`, or use `pxmouse status --json`.
* **No bar?** A simple shell loop works too: `pxmouse watch`.

The module needs nothing beyond the installed `pxmouse` command and a running `pxmoused`; when the engine is
down Waybar simply shows the command's error state until it is started again.
