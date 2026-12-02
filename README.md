# TopTes Data Export for Linux

An unofficial Linux replacement for the Windows **"TOPTES 4 in 1 gas detector Data Export Tool V1.0"**
used with the **TopTes Guard-863Pro** multi-gas detector. It has a GTK desktop app and a command-line tool.

![Screenshot](docs/screenshot.png)

It can do everything the Windows tool does:

- Read device information: hardware/software version, device number, UID, clock and build date
- Read the **alarm**, **fault**, **calibration** and **run** (power/charge) logs
- Export any log to CSV, which opens in LibreOffice Calc or Excel
- Set the meter's clock from the PC and set its 12-digit device number
- Clear a log on the meter (you are asked to confirm first)

Not affiliated with or endorsed by TopTes. The serial protocol was worked out from the vendor
tool for interoperability. No vendor code is included.

## Tested on real hardware

Tested with a TopTes Guard-863Pro on Linux Mint 22.3 (Cinnamon), using the v0.1.0 Flatpak:

| Feature | Status |
|---|---|
| Auto-detecting and connecting to the meter | ✅ Works |
| Device information (versions, device No., UID, clock, build) | ✅ Works |
| Setting the meter's clock from the PC | ✅ Works |
| Alarm log: read and export to CSV | ✅ Works |
| Run log: read and export to CSV | ✅ Works. Battery percent matches the value the meter records; not yet confirmed on a partly discharged battery |
| Fault log | ⏳ Not tested yet: the meter has no fault records so far |
| Calibration log | ⏳ Not tested yet: the meter has no calibration records so far |
| Setting the device number | ⏳ Not tested |
| Clearing a log on the meter | ⏳ Not tested |

The fault and calibration logs are decoded the same way as the alarm and run logs, but they
can't be checked until the meter records a fault or a calibration. If a value looks wrong, please
open an issue and include the output of `toptes-export --debug export error` (or `cal`).

## Install on Linux Mint / Ubuntu / Debian

### 1. Give your user access to the meter (one time)

```bash
sudo usermod -aG dialout $USER
```

Log out and back in for the change to apply. Optionally, install the udev rule. It stops
ModemManager from probing the meter and adds a `/dev/toptes` symlink:

```bash
sudo cp 99-toptes-guard863.rules /etc/udev/rules.d/ && sudo udevadm control --reload
```

### 2a. Flatpak (recommended: installs from a menu and updates automatically)

```bash
flatpak install --user https://zeroised.github.io/toptes-linux/io.github.zeroised.ToptesExport.flatpakref
```

On Linux Mint, Update Manager then updates the app along with your other Flatpaks. To use the
command-line tool from the Flatpak:

```bash
flatpak run --command=toptes-export io.github.zeroised.ToptesExport info
```

You can also download the `.flatpak` file from the
[Releases](https://github.com/Zeroised/toptes-linux/releases) page and open it with Software Manager.

### 2b. Run from source

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 python3-serial
```

```bash
git clone https://github.com/Zeroised/toptes-linux && cd toptes-linux
```

```bash
./toptes-gui
```

## Command-line use

```
./toptes-export list                  # detected meters (USB 2e88:4603 -> /dev/ttyACM*)
./toptes-export info                  # versions, device No., UID, clock
./toptes-export counts                # records stored in each log
./toptes-export -o ~/exports export   # all logs -> CSV
./toptes-export export alarm run      # only the chosen logs
./toptes-export sync-time             # set the meter clock to the PC's time
./toptes-export set-id 123456789012
./toptes-export clear alarm --yes     # ERASES that log on the meter
```

Add `--debug` to print the raw traffic in hex.

## Privacy and network access

The app **never uses the network**. Only the meter's USB serial port is accessed.

- The Flatpak is built **without** network permission (`--share=network` is not granted). The
  sandbox blocks internet access, so this is enforced, not just promised.
- The code imports only the Python standard library, `pyserial` and GTK. Nothing in it can make a
  network connection.

The original Windows tool (SHA-256 `c393f963…b40cffa072001f5f686beab4af9f782db`) was also checked
for network activity before it was reimplemented:

| Check | Result |
|---|---|
| Networking libraries (`System.Net`, sockets, HTTP, web clients) | Not referenced |
| URLs, hostnames or IP addresses in strings | None |
| Native DLL imports or P/Invoke | None (pure .NET, only `mscoree.dll`) |
| Code loaded at run time / extra data appended to the file | None |
| Other process launches or registry access | None |
| COM usage | Only Microsoft Excel (CLSID `00024500-…`) for the "Export to Excel" feature |
| WMI usage | Only a local query of `Win32_PnPEntity` to find the USB port |
| Firmware update or update check | **None.** The tool was adapted from a vendor firmware-upgrade tool. It still has that tool's name, an unused LZO compressor and an unused "file type: app/data" enum, but has no code to download, check for or flash firmware. |

Because the original had no update check, there is nothing to carry over. App updates come
through Flatpak.

## Protocol

The meter is a USB CDC-ACM device (VID `2E88`, PID `4603`) set to 8N1. Each message has this frame:

```
"CMD" | CRC16 (2) | CMD (1) | LEN (2, big-endian) | PAYLOAD
```

CRC16 is CRC-16/MODBUS over CMD..PAYLOAD, sent high byte first after a byte swap.

| CMD | Meaning | Payload sent | Reply |
|---|---|---|---|
| `0x20` | device info | – | ≥64 bytes: version @10/12, ID @14 (32 ASCII), UID @46 (12), time @58 (6), build @64 |
| `0x30` | set device No. | 12 ASCII digits | 1-byte ack |
| `0x31` | set clock | YY MM DD hh mm ss | 1-byte ack |
| `0x60` | record counts | – | 4 × u16 BE: alarm, error, cal, run |
| `0x61`–`0x64` | get alarm/error/cal/run record N | u16 BE, 1-based | record |
| `0x70`–`0x73` | clear alarm/error/cal/run log | – | 1-byte ack |

Every record starts with a 6-byte timestamp and a u32 LE UID, followed by type-specific fields
and a CRC16. See `decode()` in `toptes/protocol.py` for the exact offsets.

## Development

```bash
python3 -m unittest discover -s tests -v
```

```bash
tools/fake_meter.py
```

`tools/fake_meter.py` simulates a meter on a pseudo-terminal and prints its path, so the app can
be tested without hardware.

### Releasing

The workflow in `.github/workflows/flatpak.yml` builds the Flatpak on every push. When you push a
tag `vX.Y.Z`, it also publishes a GitHub release with the `.flatpak` bundle and a signed Flatpak
repository on GitHub Pages, which is where installed copies get their updates.

One-time setup:

1. Create the signing key secret by running `scripts/make-signing-key.sh` from a checkout
   (needs `gpg` and `gh`).
2. In GitHub, go to **Settings → Pages** and set **Source** to **GitHub Actions**.

For each release:

1. Bump `__version__` in `toptes/__init__.py`.
2. Add a `<release>` entry to `data/io.github.zeroised.ToptesExport.metainfo.xml`.
3. Tag and push:

```bash
git tag v0.1.0 && git push origin v0.1.0
```

## License

MIT
