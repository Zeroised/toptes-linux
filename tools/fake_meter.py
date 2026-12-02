#!/usr/bin/env python3
"""Simulated Guard-863Pro on a pseudo-terminal, for testing without hardware.
Prints the pty path; point the app at it:  ./toptes-gui  (type the path in Port)."""
import os, pty, sys, struct, tty
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); from toptes.protocol import crc16, build
def rec(body): c = crc16(body); return body + bytes([c & 0xFF, c >> 8])  # stored LE
T = bytes([25, 11, 30, 14, 5, 9])
alarm = rec(T + struct.pack("<I", 1001) + bytes([2, 2, 1, 0, 0]) + bytes(6) + struct.pack("<HHI", 35, 120, 42)) + b"\0"
alarm2 = rec(T + struct.pack("<I", 1002) + bytes([3, 1, 21, 1, 2]) + bytes(6) + struct.pack("<HHI", 105, 230, 7)) + b"\0"
err = rec(T + struct.pack("<I", 5) + bytes([4, 10]))
cal = rec(T + struct.pack("<I", 7) + bytes([2, 0, 1]) + struct.pack("<HH", 2005, 3120) + bytes([2, 1, 2]))
run = rec(T + struct.pack("<I", 9) + bytes([2, 87]) + struct.pack("<HI", 3987, 36000))
DB = {0x61: [alarm, alarm2], 0x62: [err], 0x63: [cal], 0x64: [run]}
info = bytearray(80); info[10:12] = b"\x23\x01"; info[12:14] = b"\x45\x02"
info[14:26] = b"123456789012"; info[46:58] = bytes(range(0xA0, 0xAC)); info[58:64] = T; info[64:76] = b"Nov 30 2025"
m, s = pty.openpty(); tty.setraw(s); print(os.ttyname(s), flush=True)
buf = b""
while True:
    buf += os.read(m, 256)
    while len(buf) >= 8 and buf[:3] == b"CMD" and len(buf) >= 8 + (buf[6] << 8 | buf[7]):
        n = buf[6] << 8 | buf[7]; f, buf = buf[:8 + n], buf[8 + n:]
        assert crc16(f[5:]) == f[3] << 8 | f[4], "host CRC wrong"
        cmd, pl = f[5], f[8:]
        if cmd == 0x20: out = bytes(info)
        elif cmd == 0x60: out = struct.pack(">4H", *(len(DB[k]) for k in (0x61, 0x62, 0x63, 0x64)))
        elif cmd in DB: out = DB[cmd][(pl[0] << 8 | pl[1]) - 1]
        else: out = b"\x00"; print("write cmd", hex(cmd), pl, file=sys.stderr, flush=True)
        os.write(m, build(cmd, out))
