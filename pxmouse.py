#!/usr/bin/env python3
"""pxmouse -- inspect and configure a Logitech PRO X mouse over HID++ 2.0.

Read-only by default. Anything that writes needs --write.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from hidpp import FEATURES, Device, HidppError, find_nodes
from hidpp_decode import decode

HERE = Path(__file__).parent


def cmd_nodes(a, d=None):
    for p, vid, pid, h in find_nodes():
        print(f"{p}  {vid:04x}:{pid:04x}  hid++={'yes' if h else 'no'}")


def cmd_info(a, d):
    mj, mn = d.protocol()
    print(f"node      {d.path}  (device index {d.index})")
    print(f"protocol  HID++ {mj}.{mn}")
    print(f"name      {d.name()}")
    for kind, nm, ver, build in d.fw_versions():
        print(f"fw        kind={kind} {nm} {ver} {build}")
    try:
        print("battery  ", d.battery())
    except HidppError as e:
        print("battery   n/a:", e)
    print(f"dpi       {d.dpi_get()} (current, default)")
    print(f"rate      {1000 // d.rate_get()} Hz  (supported: {[1000 // m for m in d.rate_list()]})")


def cmd_features(a, d):
    print(" idx  id      flags  name")
    for i, fid, fl, nm in d.feature_table():
        print(f" {i:02x}   {fid:04x}    {fl:02x}     {nm}")


def cmd_battery(a, d):
    print(d.battery())


def cmd_dpi(a, d):
    if a.action == "get":
        cur, dflt = d.dpi_get()
        print(f"current {cur}  default {dflt}")
        l = d.dpi_list()
        print(f"range   {l[0]}..{l[-1]}  ({len(l)} steps)")
    else:
        need_write(a)
        d.dpi_set(int(a.value))
        print("set; now", d.dpi_get()[0])


def cmd_rate(a, d):
    if a.action == "get":
        print(f"{1000 // d.rate_get()} Hz")
    else:
        need_write(a)
        d.rate_set(1000 // int(a.value))
        print("set; now", 1000 // d.rate_get(), "Hz")


def cmd_profiles(a, d):
    info = d.profiles_info()
    print(json.dumps(info, indent=2))
    print("mode:", {1: "onboard", 2: "host"}.get(d.profiles_mode()))
    out = HERE / "captures" / f"profiles-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(exist_ok=True)
    sectors = {}
    for s in range(info["sector_count"]):
        try:
            sectors[s] = d.dump_sector(s, info["sector_size"]).hex()
        except HidppError as e:
            sectors[s] = f"error: {e}"
    out.write_text(json.dumps({"info": info, "sectors": sectors}, indent=1))
    print("dumped ->", out)


def cmd_monitor(a, d):
    print("listening (ctrl-c to stop)...")
    fmap = {}
    try:
        for i, fid, fl, nm in d.feature_table():
            fmap[i] = nm
    except HidppError:
        pass
    t0 = time.time()
    while True:
        r = d.read(1.0)
        if r:
            print(f"{time.time() - t0:8.3f}  {r.hex()}  {decode(r, fmap)}")


def cmd_decode(a, d=None):
    print(decode(bytes.fromhex("".join(a.hex))))


def need_write(a):
    if not a.write:
        sys.exit("refusing to write without --write")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--node", help="hidraw path (default: auto)")
    p.add_argument("--write", action="store_true", help="allow commands that change the device")
    sp = p.add_subparsers(dest="cmd", required=True)
    for n, f in [("nodes", cmd_nodes), ("info", cmd_info), ("features", cmd_features),
                 ("battery", cmd_battery), ("profiles", cmd_profiles), ("monitor", cmd_monitor)]:
        sp.add_parser(n).set_defaults(fn=f)
    for n, f in [("dpi", cmd_dpi), ("rate", cmd_rate)]:
        s = sp.add_parser(n)
        s.add_argument("action", choices=["get", "set"])
        s.add_argument("value", nargs="?")
        s.set_defaults(fn=f)
    s = sp.add_parser("decode")
    s.add_argument("hex", nargs="+")
    s.set_defaults(fn=cmd_decode)
    a = p.parse_args()
    if a.cmd in ("nodes", "decode"):
        return a.fn(a)
    try:
        with Device(a.node) as d:
            a.fn(a, d)
    except PermissionError:
        sys.exit("permission denied on hidraw: install the udev rule (see NOTES.md) or run with sudo")
    except HidppError as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
