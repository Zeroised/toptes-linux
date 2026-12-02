import os, subprocess, sys, unittest
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from toptes.protocol import Meter, crc16, build, decode


class Protocol(unittest.TestCase):
    def test_crc_modbus(self):
        # CRC-16/MODBUS check value for "123456789" is 0x4B37; the tool transmits it swapped.
        self.assertEqual(crc16(b"123456789"), 0x374B)

    def test_frame(self):
        self.assertEqual(build(0x60)[:3], b"CMD")
        self.assertEqual(build(0x61, b"\x00\x01")[5:], b"\x61\x00\x02\x00\x01")

    def test_against_fake_meter(self):
        p = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "fake_meter.py")],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            m = Meter(p.stdout.readline().strip())
            self.assertEqual(m.info()["device_id"], "123456789012")
            self.assertEqual(m.counts(), {"alarm": 2, "error": 1, "cal": 1, "run": 1})
            self.assertEqual(decode("alarm", m.item("alarm", 2), 2)[5:9], ["CH4", "10.5", "23.0", "%LEL"])
            self.assertEqual(decode("error", m.item("error", 1), 1)[3:], ["Hardware", "Pump"])
            self.assertEqual(decode("run", m.item("run", 1), 1)[4], "3.987")
            m.close()
        finally:
            p.kill()


if __name__ == "__main__":
    unittest.main()
