# Security policy

## What pxmouse can do (so you can judge the risk)

* It runs as **your user**, creates virtual input devices through `/dev/uinput`, and can read your mouse's
  input node. That means it can type and click as you.
* Profiles can contain **shell commands** (Run a command, macro `cmd` steps, Lua `RunCommand`). They run with
  your privileges. Treat an imported `profiles.json` like a shell script from the same person.
* The daemon listens on a **unix socket in `$XDG_RUNTIME_DIR`** (mode `0600`), so only your user can talk to it.
  It exposes profile switching, macro execution, the input recorder and the log.
* Lua scripts are sandboxed (no `io`, `require`, `debug`, `os.execute`), time- and memory-limited, but
  `RunCommand` and synthetic input are deliberately available.
* The input recorder reads your keyboards while a recording is active. It only keeps events in memory until
  you stop it.

## Reporting a vulnerability

Please **don't open a public issue** for security problems. Use GitHub's private reporting:
**Security → Report a vulnerability** on this repository. Include what you found, how to reproduce it and the
impact you see. You'll get an acknowledgement within a few days; this is a small volunteer project, so fixes
are best-effort, but anything that lets another user or a remote party run code or capture input will be
prioritised.

## Supported versions

Only the latest release (and `main`) receives fixes while the project is pre-1.0.
