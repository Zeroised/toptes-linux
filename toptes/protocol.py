"""
toptes.protocol - Linux replacement for the Windows
"TOPTES 4 in 1 gas detector Data Export Tool V1.0" (Guard-863Pro).

Protocol reconstructed from the .NET assembly (classes cdc_helper /
cdc_instance / main_form). The meter enumerates as a USB CDC-ACM serial
device (VID 2E88, PID 4603) -> /dev/ttyACM*, 8N1.

Frame (host->device and device->host):
    'C' 'M' 'D' | CRC_hi CRC_lo | CMD | LEN_hi LEN_lo | PAYLOAD[LEN]
    CRC = CRC-16/MODBUS over CMD..PAYLOAD, transmitted byte-swapped
    (i.e. the "Modbus low byte" goes first, same as Modbus on the wire).

Depends only on pyserial (Debian: apt install python3-serial).
"""
import glob, os, sys, time
import serial

VID, PID = 0x2E88, 0x4603

CMD_GET_INFO, CMD_SET_DEV_ID, CMD_SET_DATE_TIME = 0x20, 0x30, 0x31
CMD_GET_ITEM_CNT = 0x60
CMD_GET = {"alarm": 0x61, "error": 0x62, "cal": 0x63, "run": 0x64}
CMD_CLR = {"alarm": 0x70, "error": 0x71, "cal": 0x72, "run": 0x73}

GAS = ["GAS", "CO", "H2S", "SO2", "NO2", "CL2", "CLO2", "HCN", "PH3", "H2", "CO2",
       "HF", "NO", "NH3", "HCL", "CH4O", "C7H8", "BR2", "COCL2", "O3", "O2", "CH4",
       "EX", "ETO", "CH2CHCL", "N2H4", "CH2CHCN", "CHOOH", "HBR", "CH2O", "CH4S",
       "CH3OH", "C2H5OH", "C4H8", "C2H3CL", "C2H4", "C3H6", "C4H6O2", "C3H8O",
       "C2H4O", "C2H2", "CS2", "C4H6", "COS", "C2H6S", "C4H8S", "C2H5OCL", "SIH4",
       "F2", "CHCL3", "ASH3", "C3F3N3", "CCL4", "WF6", "SNCL4", "SO2F2", "CH3SH",
       "CH3NH2", "C4H9SH", "ASF3", "ASCL3", "GEH4", "H2O2", "TICL4", "VOC", "SF6",
       "USER1", "USER2", "USER3", "USER4", "USER5"]
UNIT = ["PPM", "%VOL", "%LEL", "MG/M3", "UMOL/MOL", "KPPM"]
ALARM_TYPE = {1: "Low", 2: "High", 3: "Offline", 4: "TWA", 5: "STEL", 6: "Fall"}
ERR_TYPE = {1: "Device", 2: "Sensor", 3: "Over", 4: "Hardware", 5: "Sensor Error"}
HW_FAULT = {1: "EEPROM", 2: "FLASH", 3: "Fonts", 4: "CLK", 5: "PMU", 6: "RTC",
            7: "ACC", 8: "TEMP", 9: "ADC", 10: "Pump", 11: "Sensor"}
RUN_TYPE = {1: "Power on", 2: "Power off", 3: "Charge start", 4: "Charge stop"}

gas_name = lambda i: GAS[i] if 0 <= i < len(GAS) else "GAS"
unit_name = lambda i: UNIT[i] if 0 <= i < len(UNIT) else "PPM"


def crc16(data: bytes) -> int:
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return ((c & 0xFF) << 8) | (c >> 8)          # swapped, as the tool does


def build(cmd: int, payload: bytes = b"") -> bytes:
    body = bytes([cmd, len(payload) >> 8, len(payload) & 0xFF]) + payload
    c = crc16(body)
    return b"CMD" + bytes([c >> 8, c & 0xFF]) + body


class ProtocolError(Exception):
    pass


class Meter:
    def __init__(self, port, baud=115200, timeout=1.5, retries=2, debug=False):
        self.s = serial.Serial(port, baud, bytesize=8, parity="N", stopbits=1, timeout=0.05)
        self.timeout, self.retries, self.debug = timeout, retries, debug

    def close(self):
        self.s.close()

    def _read_frame(self):
        buf, end = bytearray(), time.monotonic() + self.timeout
        while time.monotonic() < end:
            buf += self.s.read(256)
            i = buf.find(b"CMD")
            if i > 0:
                del buf[:i]
            if len(buf) >= 8 and buf[:3] == b"CMD":
                n = (buf[6] << 8) | buf[7]
                if len(buf) >= 8 + n:
                    return bytes(buf[:8 + n])
        raise ProtocolError(f"timeout (got {bytes(buf).hex()})")

    def xfer(self, cmd, payload=b""):
        pkt, last = build(cmd, payload), None
        for _ in range(self.retries + 1):
            self.s.reset_input_buffer()
            if self.debug: print(">>", pkt.hex(" "), file=sys.stderr)
            self.s.write(pkt)
            try:
                f = self._read_frame()
            except ProtocolError as e:
                last = e; continue
            if self.debug: print("<<", f.hex(" "), file=sys.stderr)
            if crc16(f[5:]) != (f[3] << 8 | f[4]):
                last = ProtocolError("bad frame CRC"); continue
            if f[5] != cmd:
                last = ProtocolError(f"reply cmd {f[5]:#x} != {cmd:#x}"); continue
            return f[8:]
        raise last

    # ---- commands -------------------------------------------------------
    def info(self):
        d = self.xfer(CMD_GET_INFO)
        if len(d) < 64: raise ProtocolError(f"info payload too short ({len(d)})")
        ver = lambda v: f"{v >> 8}.{(v & 0xFF) >> 4}.{v & 0xF}"
        ascii_ = lambda b: b.replace(b"\0", b"").decode("ascii", "replace").strip()
        return {
            "hw_ver": ver(d[11] << 8 | d[10]),
            "sw_ver": ver(d[13] << 8 | d[12]),
            "device_id": ascii_(d[14:46]),
            "uid": "".join(f"{d[47 + 2*i]:02X}{d[46 + 2*i]:02X}" for i in range(6)),
            "device_time": "20%02d/%02d/%02d %02d:%02d:%02d" % tuple(d[58:64]),
            "build": ascii_(d[64:]),
        }

    def counts(self):
        d = self.xfer(CMD_GET_ITEM_CNT)
        if len(d) != 8: raise ProtocolError("count payload != 8 bytes")
        return dict(zip(["alarm", "error", "cal", "run"],
                        [(d[i] << 8) | d[i + 1] for i in range(0, 8, 2)]))

    def item(self, kind, idx):          # idx is 1-based
        return self.xfer(CMD_GET[kind], bytes([idx >> 8, idx & 0xFF]))

    def set_time(self, t=None):
        t = t or time.localtime()
        self.xfer(CMD_SET_DATE_TIME, bytes([t.tm_year % 100, t.tm_mon, t.tm_mday,
                                            t.tm_hour, t.tm_min, t.tm_sec]))

    def set_device_id(self, s):
        if len(s) != 12 or not s.isdigit():
            raise ValueError("device number must be exactly 12 digits")
        self.xfer(CMD_SET_DEV_ID, s.encode("ascii"))

    def clear(self, kind):
        self.xfer(CMD_CLR[kind])


# ---- record decoders (offsets from main_form.main_refresh_handler) ------
DIV = [1.0, 10.0, 100.0, 1000.0]
u16 = lambda r, o: r[o] | (r[o + 1] << 8)                       # little-endian
u32 = lambda r, o: r[o] | r[o+1] << 8 | r[o+2] << 16 | r[o+3] << 24
ts = lambda r: "20%02d/%02d/%02d %02d:%02d:%02d" % tuple(r[0:6])


def _scaled(raw, dec):
    return f"{raw / DIV[dec]:.{dec}f}" if dec <= 3 else str(raw)


def _check(r, n):
    if len(r) < n + 2 or u16(r, n) != crc16(r[:n]):
        raise ProtocolError("record CRC mismatch")


HEADERS = {
    "alarm": ["No.", "UID", "Time", "Type", "Ch", "Gas", "Trigger", "Max", "Unit", "Last(S)"],
    "error": ["No.", "UID", "Time", "Type", "Fault information"],
    "cal":   ["No.", "UID", "Date", "Gas", "Type", "Point", "Value", "Unit", "ADC"],
    "run":   ["No.", "UID", "Date", "Type", "Voltage", "Percent", "Run Time"],
}


def decode(kind, r, no):
    if kind == "alarm":
        _check(r, 29); dec = r[13]
        return [no, u32(r, 6), ts(r), ALARM_TYPE.get(r[11], "Unknown"), r[10],
                gas_name(r[12]), _scaled(u16(r, 21), dec), _scaled(u16(r, 23), dec),
                unit_name(r[14]), u32(r, 25)]
    if kind == "error":
        _check(r, 12); t, i = r[10], r[11]
        info = gas_name(i) if t in (2, 3, 5) else HW_FAULT.get(i, "Unknown") if t == 4 else "-"
        return [no, u32(r, 6), ts(r), ERR_TYPE.get(t, "Unknown"), info]
    if kind == "cal":
        _check(r, 20); dec = r[18]
        return [no, u32(r, 6), ts(r), gas_name(r[17]), "Zero" if r[10] == 1 else "Point",
                "-" if r[10] == 1 else r[12], _scaled(u16(r, 13), dec),
                unit_name(r[19]), u16(r, 15)]
    if kind == "run":
        _check(r, 18); t = r[10]
        return [no, u32(r, 6), ts(r), RUN_TYPE.get(t, "Unknown"), f"{u16(r, 12)/1000:.3f}",
                f"{r[11]}%", "-" if t in (1, 3) else u32(r, 14)]


def find_ports():
    out = []
    for dev in sorted(glob.glob("/sys/class/tty/ttyACM*")):
        p = os.path.realpath(os.path.join(dev, "device"))
        for _ in range(4):
            p = os.path.dirname(p)
            try:
                v = open(os.path.join(p, "idVendor")).read().strip()
                d = open(os.path.join(p, "idProduct")).read().strip()
                if int(v, 16) == VID and int(d, 16) == PID:
                    out.append("/dev/" + os.path.basename(dev))
                break
            except OSError:
                continue
    return out


def all_acm_ports():
    return sorted(glob.glob("/dev/ttyACM*"))

