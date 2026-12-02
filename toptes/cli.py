"""Command-line interface (toptes-export)."""
import argparse, csv, os, sys, time
from .protocol import *
from .protocol import CMD_GET, CMD_CLR


def main():
    ap = argparse.ArgumentParser(description="TopTes Guard-863Pro data export (Linux)")
    ap.add_argument("-p", "--port", help="serial device (default: auto-detect 2E88:4603)")
    ap.add_argument("-b", "--baud", type=int, default=115200)
    ap.add_argument("-o", "--outdir", default=".", help="directory for CSV files")
    ap.add_argument("--debug", action="store_true", help="hex-dump traffic to stderr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list detected meters")
    sub.add_parser("info", help="device information")
    sub.add_parser("counts", help="number of stored records")
    e = sub.add_parser("export", help="read records and write CSV")
    e.add_argument("kinds", nargs="*", metavar="{alarm,error,cal,run}")
    sub.add_parser("sync-time", help="set meter clock to this PC's local time")
    s = sub.add_parser("set-id", help="set 12-digit device number"); s.add_argument("id")
    c = sub.add_parser("clear", help="ERASE a record log on the meter")
    c.add_argument("kind", choices=list(CMD_CLR)); c.add_argument("--yes", action="store_true")
    a = ap.parse_args()

    if a.cmd == "list":
        print("\n".join(find_ports()) or "no 2E88:4603 device found"); return
    port = a.port or (find_ports() or [None])[0]
    if not port: sys.exit("no meter found; pass --port /dev/ttyACMx")
    m = Meter(port, a.baud, debug=a.debug)
    try:
        if a.cmd == "info":
            for k, v in m.info().items(): print(f"{k:12} {v}")
        elif a.cmd == "counts":
            for k, v in m.counts().items(): print(f"{k:6} {v}")
        elif a.cmd == "export":
            bad_k = [k for k in a.kinds if k not in CMD_GET]
            if bad_k: sys.exit(f"unknown record type(s): {bad_k}")
            n = m.counts()
            for kind in a.kinds or list(CMD_GET):
                path = os.path.join(a.outdir, f"{kind}_{time.strftime('%Y%m%d_%H%M%S')}.csv")
                with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                    w = csv.writer(fh); w.writerow(HEADERS[kind]); bad = 0
                    for i in range(1, n[kind] + 1):
                        try:
                            w.writerow(decode(kind, m.item(kind, i), i))
                        except ProtocolError as ex:
                            bad += 1; print(f"{kind} #{i}: {ex}", file=sys.stderr)
                        print(f"\r{kind}: {i}/{n[kind]}", end="", file=sys.stderr)
                print(f"\r{kind}: {n[kind]} records ({bad} skipped) -> {path}", file=sys.stderr)
        elif a.cmd == "sync-time":
            m.set_time(); print("time set")
        elif a.cmd == "set-id":
            m.set_device_id(a.id); print("device id set")
        elif a.cmd == "clear":
            if not a.yes: sys.exit(f"refusing to erase {a.kind} log without --yes")
            m.clear(a.kind); print(f"{a.kind} log cleared")
    finally:
        m.close()


if __name__ == "__main__":
    main()
