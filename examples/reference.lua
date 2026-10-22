-- pxmouse reference script  (G HUB-compatible Lua 5.3)
--
-- By default this script only OBSERVES and REPORTS: it never presses a key or clicks anything.
-- Every event is written to the log (Scripts page → Log, or `journalctl --user -u pxmouse -f`).
-- Set DEMO = true to also try three small actions (see the bottom of OnEvent).
--
-- Try it:  activate the "Lua reference" profile, then press Back / Forward / Middle, hold one for a second,
-- double-click one, and hold Shift or Ctrl while you do.

local DEMO = false

local NAMES = { [1] = "left", [2] = "middle", [3] = "right", [4] = "back", [5] = "forward" }
local DOUBLE_MS = 300     -- two presses closer than this = a double click
local LONG_MS = 600       -- held longer than this = a long press

local pressed_at = {}     -- button -> GetRunningTime() when it went down
local last_press = {}     -- button -> time of the previous press (for double clicks)
local counts = {}         -- button -> how many presses this profile activation

-- Left and right are not delivered unless you ask (they stay fully native either way).
EnablePrimaryMouseButtonEvents(true)

local function name_of(arg)
  return NAMES[arg] or ("button " .. tostring(arg))
end

local function held_modifiers()
  local m = {}
  for _, k in ipairs({ "ctrl", "shift", "alt", "gui" }) do
    if IsModifierPressed(k) then m[#m + 1] = k end
  end
  return #m > 0 and table.concat(m, "+") or "none"
end

local function pointer()
  local x, y = GetMousePosition()                  -- 0..65535 across all monitors
  return string.format("%.1f%%,%.1f%%", x / 655.35, y / 655.35)
end

local function summary()
  local parts = {}
  for n = 1, 5 do
    if (counts[n] or 0) > 0 then parts[#parts + 1] = string.format("%s=%d", NAMES[n], counts[n]) end
  end
  return #parts > 0 and table.concat(parts, " ") or "no presses"
end

function OnEvent(event, arg, family)
  if event == "PROFILE_ACTIVATED" then
    pressed_at, last_press, counts = {}, {}, {}
    OutputLogMessage("[ref] activated at %s, dpi=%d, capslock=%s\n",
      GetDate("%H:%M:%S"), GetDPI(), tostring(IsKeyLockOn("capslock")))

  elseif event == "PROFILE_DEACTIVATED" then
    OutputLogMessage("[ref] deactivated after %.1fs: %s\n", GetRunningTime() / 1000, summary())

  elseif event == "MOUSE_BUTTON_PRESSED" then
    local now = GetRunningTime()
    counts[arg] = (counts[arg] or 0) + 1
    pressed_at[arg] = now
    local double = last_press[arg] ~= nil and (now - last_press[arg]) <= DOUBLE_MS
    last_press[arg] = now
    OutputLogMessage("[ref] %-8s down  mods=%-10s pointer=%s dpi=%d%s\n",
      name_of(arg), held_modifiers(), pointer(), GetDPI(), double and "  (double)" or "")

  elseif event == "MOUSE_BUTTON_RELEASED" then
    local held = GetRunningTime() - (pressed_at[arg] or GetRunningTime())
    OutputLogMessage("[ref] %-8s up    held=%dms%s\n", name_of(arg), held, held >= LONG_MS and "  (long press)" or "")
  end

  -- ---- optional actions, only when DEMO = true ----------------------------------------------
  if DEMO and event == "MOUSE_BUTTON_PRESSED" then
    if arg == 5 then                         -- forward: next DPI stage
      NextDPI()
      OutputLogMessage("[ref] demo: DPI is now %d\n", GetDPI())
    elseif arg == 4 and IsModifierPressed("shift") then   -- shift+back: put DPI to 800
      SetDPI(800)
    elseif arg == 2 and IsModifierPressed("ctrl") then    -- ctrl+middle: type a short greeting
      PressAndReleaseKey("h") Sleep(20)
      PressAndReleaseKey("i")
    end
  end
end
