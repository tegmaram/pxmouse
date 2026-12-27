# Device support

pxmouse is developed against one mouse: the **Logitech PRO X Superlight** (`046d:4093`) behind a Lightspeed
receiver (`046d:c547`). Everything hardware-specific is discovered, not assumed:

* The Device page is built from the mouse's **HID++ 2.0 feature table**. A card or page appears only if the
  mouse reports the feature behind it (`0x2201` adjustable DPI, `0x8060` report rate, `0x1004` battery,
  `0x8100` onboard profiles, ...). A mouse without one of them simply doesn't get that control.
* DPI stages and button bindings are *decoded from the active onboard profile* (format 4), not hard-coded.

So other HID++ 2.0 mice may partly work, but nobody has tried. If you have one, you can help.

## Check what your mouse reports

```sh
pxmouse nodes                  # which hidraw nodes speak HID++ (same as: python3 pxmouse.py nodes)
pxmouse info                   # name, firmware, battery, DPI, polling rate
pxmouse features               # the full feature table
pxmouse profiles               # read-only dump of the onboard profile memory (saved to captures/)
```

(Wake the mouse first; wireless mice sleep and won't answer.) Nothing here writes to the device; the `dpi set`
and `rate set` commands need an explicit `--write`.

## What a device-support report needs

Open a **Device support** issue with:

1. `lsusb` lines for the mouse and receiver (vendor:product ids).
2. The output of `python3 pxmouse.py features`.
3. What worked and didn't in the GUI (the Device page, then Buttons).
4. Whether `evtest` shows the mouse as one input node with `BTN_LEFT` and relative motion.

## Adding a device

1. Add its USB ids to `packaging/70-pxmouse.rules` (hidraw access) and to `DEFAULT_IDS` in `pxd/engine.py`
   (or run the daemon with `--ids vendor:product` / `PXD_IDS=...`).
2. Check `hidpp.py`'s `FEATURES` table for any feature id you see in `features` that has no name yet.
3. If its onboard profile format differs from format 4 (see `Device.onboard_profile`), add a decoder.
4. Keep the rule: **read-only first.** Nothing should write to a device's memory without a backup and a test
   that proves the write can be undone.

## Protocol notes

* USB side: plain HID plus HID++. Reports `0x10` (7 bytes), `0x11` (20 bytes) and `0x20`/`0x21` (DJ receiver
  management). The radio link is encrypted inside the receiver, so there is nothing to decrypt on the host.
* Requests carry software id `7` (so replies can be told apart from events). The first paired device behind a
  Lightspeed receiver is device index `1`; a directly attached device normally answers on `0xFF`.
* `hidpp_decode.py` prints any captured frame in readable form: `python3 pxmouse.py decode 11 01 04 1f ...`.
