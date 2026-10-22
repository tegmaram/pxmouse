"""Decode raw HID++ frames (hex from hidraw, usbmon/tshark, or live capture).

  python3 hidpp_decode.py 11 01 04 1f ...           # one frame, hex bytes
  python3 hidpp_decode.py -f captures/idle.txt      # one hex frame per line
  tshark -r x.pcapng -T fields -e usb.capdata | python3 hidpp_decode.py -f -
"""
import sys

from hidpp import FEATURES, LONG, SHORT

DJ = {0x20: "DJ-short", 0x21: "DJ-long"}


def decode(frame: bytes, feature_map=None) -> str:
    if not frame:
        return "(empty)"
    rid = frame[0]
    if rid in DJ:
        return f"{DJ[rid]} idx={frame[1]:02x} type={frame[2]:02x} data={frame[3:].hex()}"
    if rid not in (SHORT, LONG):
        return f"HID report id=0x{rid:02x} data={frame[1:].hex()}"
    kind = "short" if rid == SHORT else "long"
    idx, b2, b3 = frame[1], frame[2], frame[3]
    pay = frame[4:]
    if b2 == 0x8F:
        return f"HID++1.0 ERROR dev={idx} sub={b3:02x} code={pay[0]:02x}"
    if b2 == 0xFF:
        return f"HID++2.0 ERROR dev={idx} feat#={b3:02x} func/sw={pay[0]:02x} code={pay[1]:02x}"
    if b2 >= 0x80:
        return f"HID++1.0 {kind} dev={idx} reg/sub={b2:02x} addr={b3:02x} data={pay.hex()}"
    func, sw = b3 >> 4, b3 & 0xF
    role = "event" if sw == 0 else "req/resp"
    name = ""
    if feature_map and b2 in feature_map:
        name = f" [{feature_map[b2]}]"
    return f"HID++2.0 {kind} dev={idx} feat#={b2:02x}{name} func={func} sw={sw} ({role}) data={pay.hex()}"


def main(argv):
    fmap = None
    if argv and argv[0] == "-f":
        src = sys.stdin if argv[1] == "-" else open(argv[1])
        for line in src:
            line = line.strip().replace(":", "")
            if line:
                print(decode(bytes.fromhex(line), fmap))
    else:
        print(decode(bytes.fromhex("".join(argv)), fmap))


if __name__ == "__main__":
    main(sys.argv[1:])
