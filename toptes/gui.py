"""GTK 3 front end (toptes-gui), laid out like the vendor's Windows tool."""
import csv, errno, threading, time
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib, Gio

from . import __version__
from .protocol import (Meter, ProtocolError, decode, find_ports, all_acm_ports,
                       HEADERS, CMD_GET)

APP_ID = "io.github.zeroised.ToptesExport"
TABS = [("alarm", "Alarm"), ("error", "Error"), ("cal", "Calibration"), ("run", "Run")]
PERM_HELP = ("Permission denied opening {port}.\n\nAdd yourself to the 'dialout' group, "
             "then log out and back in:\n\n    sudo usermod -aG dialout $USER")


class Cancelled(Exception):
    pass


def ui(fn, *args):
    """Run fn(*args) once on the GTK main loop (safe from worker threads)."""
    GLib.idle_add(lambda: fn(*args) and False)


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="TopTes Gas Detector Data Export")
        self.set_default_size(980, 680)
        self.set_icon_name(APP_ID)
        self.meter = None
        self.busy = False
        self.cancel = threading.Event()
        self.counts = {}

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        self.add(root)
        root.pack_start(self._port_bar(), False, False, 0)

        top = Gtk.Box(spacing=8)
        top.pack_start(self._info_frame(), True, True, 0)
        top.pack_start(self._counts_frame(), False, False, 0)
        root.pack_start(top, False, False, 0)

        self.nb = Gtk.Notebook()
        self.views = {}
        for kind, label in TABS:
            self.nb.append_page(self._history_page(kind), Gtk.Label(label=label))
        root.pack_start(self.nb, True, True, 0)

        status = Gtk.Box(spacing=8)
        self.status = Gtk.Label(label="Not connected", xalign=0)
        self.progress = Gtk.ProgressBar(show_text=True, valign=Gtk.Align.CENTER)
        self.progress.set_size_request(260, -1)
        self.btn_cancel = Gtk.Button(label="Cancel", sensitive=False)
        self.btn_cancel.connect("clicked", lambda *_: self.cancel.set())
        status.pack_start(self.status, True, True, 0)
        status.pack_start(self.progress, False, False, 0)
        status.pack_start(self.btn_cancel, False, False, 0)
        root.pack_start(status, False, False, 0)

        self.refresh_ports()
        self._update_sensitivity()
        self.connect("destroy", lambda *_: self.disconnect_meter())

    # ---------------------------------------------------------------- layout
    def _port_bar(self):
        box = Gtk.Box(spacing=6)
        box.pack_start(Gtk.Label(label="Port:"), False, False, 0)
        self.port_combo = Gtk.ComboBoxText.new_with_entry()
        self.port_combo.get_child().set_width_chars(18)
        box.pack_start(self.port_combo, False, False, 0)
        rb = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        rb.set_tooltip_text("Rescan for meters")
        rb.connect("clicked", lambda *_: self.refresh_ports())
        box.pack_start(rb, False, False, 0)
        box.pack_start(Gtk.Label(label="Baud:"), False, False, 6)
        self.baud_combo = Gtk.ComboBoxText()
        for b in ("9600", "115200"):
            self.baud_combo.append_text(b)
        self.baud_combo.set_active(1)
        box.pack_start(self.baud_combo, False, False, 0)
        self.btn_connect = Gtk.Button(label="Open")
        self.btn_connect.get_style_context().add_class("suggested-action")
        self.btn_connect.connect("clicked", self.on_connect)
        box.pack_start(self.btn_connect, False, False, 6)
        about = Gtk.Button.new_from_icon_name("help-about-symbolic", Gtk.IconSize.BUTTON)
        about.connect("clicked", self.on_about)
        box.pack_end(about, False, False, 0)
        return box

    def _info_frame(self):
        frame = Gtk.Frame(label=" Device information ")
        g = Gtk.Grid(column_spacing=8, row_spacing=6, margin=8)
        frame.add(g)
        self.info = {}

        def field(row, col, key, label, editable=False):
            g.attach(Gtk.Label(label=label, xalign=1), col, row, 1, 1)
            e = Gtk.Entry(editable=editable, hexpand=True, width_chars=14)
            if not editable:
                e.set_can_focus(True)
            g.attach(e, col + 1, row, 1, 1)
            self.info[key] = e
            return e

        field(0, 0, "hw_ver", "Hardware ver:")
        field(0, 2, "sw_ver", "Software ver:")
        field(1, 0, "uid", "UID:")
        field(1, 2, "build", "Build:")
        field(2, 0, "device_time", "Device time:")
        idf = field(2, 2, "device_id", "Device No.:", editable=True)
        idf.set_max_length(12)
        idf.set_tooltip_text("12-digit device number")

        bb = Gtk.Box(spacing=6)
        self.btn_info = Gtk.Button(label="Read info")
        self.btn_info.connect("clicked", lambda *_: self.run_job(self.job_info))
        self.btn_sync = Gtk.Button(label="Sync time to PC")
        self.btn_sync.connect("clicked", self.on_sync_time)
        self.btn_setid = Gtk.Button(label="Set device No.")
        self.btn_setid.connect("clicked", self.on_set_id)
        self.btn_copy = Gtk.Button(label="Copy")
        self.btn_copy.set_tooltip_text("Copy device information to clipboard")
        self.btn_copy.connect("clicked", self.on_copy_info)
        for b in (self.btn_info, self.btn_sync, self.btn_setid, self.btn_copy):
            bb.pack_start(b, False, False, 0)
        g.attach(bb, 0, 3, 4, 1)
        return frame

    def _counts_frame(self):
        frame = Gtk.Frame(label=" Stored records ")
        g = Gtk.Grid(column_spacing=8, row_spacing=6, margin=8)
        frame.add(g)
        self.count_lbl = {}
        for i, (kind, label) in enumerate(TABS):
            g.attach(Gtk.Label(label=label + ":", xalign=1), 0, i, 1, 1)
            e = Gtk.Entry(editable=False, width_chars=7, xalign=1)
            g.attach(e, 1, i, 1, 1)
            self.count_lbl[kind] = e
        self.btn_counts = Gtk.Button(label="Read counts")
        self.btn_counts.connect("clicked", lambda *_: self.run_job(self.job_counts))
        g.attach(self.btn_counts, 0, 4, 2, 1)
        return frame

    def _history_page(self, kind):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=6)
        cols = HEADERS[kind]
        store = Gtk.ListStore(*([str] * len(cols)))
        tv = Gtk.TreeView(model=store, enable_search=False)
        tv.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        tv.set_grid_lines(Gtk.TreeViewGridLines.BOTH)
        for i, name in enumerate(cols):
            col = Gtk.TreeViewColumn(name, Gtk.CellRendererText(), text=i)
            col.set_resizable(True)
            col.set_sort_column_id(i)
            tv.append_column(col)
        sw = Gtk.ScrolledWindow(vexpand=True)
        sw.add(tv)
        box.pack_start(sw, True, True, 0)

        bb = Gtk.Box(spacing=6)
        b_get = Gtk.Button(label="Read from meter")
        b_get.connect("clicked", lambda *_: self.run_job(self.job_records, kind))
        b_exp = Gtk.Button(label="Export CSV…")
        b_exp.connect("clicked", lambda *_: self.on_export(kind))
        b_clr = Gtk.Button(label="Clear on meter…")
        b_clr.get_style_context().add_class("destructive-action")
        b_clr.connect("clicked", lambda *_: self.on_clear(kind))
        for b in (b_get, b_exp):
            bb.pack_start(b, False, False, 0)
        bb.pack_end(b_clr, False, False, 0)
        box.pack_start(bb, False, False, 0)
        self.views[kind] = dict(store=store, get=b_get, exp=b_exp, clr=b_clr)
        return box

    # ---------------------------------------------------------------- helpers
    def refresh_ports(self):
        cur = self.port_combo.get_active_text()
        self.port_combo.remove_all()
        found = find_ports()
        ports = found + [p for p in all_acm_ports() if p not in found]
        for p in ports:
            self.port_combo.append_text(p)
        if cur and cur in ports:
            self.port_combo.set_active(ports.index(cur))
        elif ports:
            self.port_combo.set_active(0)
        if not self.meter:
            self.set_status("Meter detected on " + found[0] if found else
                            "No meter detected - plug it in and press refresh")

    def set_status(self, text):
        self.status.set_text(text)

    def _update_sensitivity(self):
        conn, idle = self.meter is not None, not self.busy
        self.btn_connect.set_label("Close" if conn else "Open")
        self.btn_connect.set_sensitive(idle)
        self.port_combo.set_sensitive(not conn)
        self.baud_combo.set_sensitive(not conn)
        for b in (self.btn_info, self.btn_sync, self.btn_setid, self.btn_counts):
            b.set_sensitive(conn and idle)
        for v in self.views.values():
            v["get"].set_sensitive(conn and idle)
            v["clr"].set_sensitive(conn and idle)
            v["exp"].set_sensitive(idle and len(v["store"]) > 0)
        self.btn_cancel.set_sensitive(self.busy)

    def message(self, text, kind=Gtk.MessageType.INFO, secondary=None):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=kind,
                              buttons=Gtk.ButtonsType.OK, text=text)
        if secondary:
            d.format_secondary_text(secondary)
        d.run()
        d.destroy()

    def confirm(self, text, secondary, ok_label):
        d = Gtk.MessageDialog(transient_for=self, modal=True,
                              message_type=Gtk.MessageType.WARNING,
                              buttons=Gtk.ButtonsType.NONE, text=text)
        d.format_secondary_text(secondary)
        d.add_button("Cancel", Gtk.ResponseType.CANCEL)
        b = d.add_button(ok_label, Gtk.ResponseType.OK)
        b.get_style_context().add_class("destructive-action")
        r = d.run()
        d.destroy()
        return r == Gtk.ResponseType.OK

    # ---------------------------------------------------------------- connect
    def on_connect(self, *_):
        if self.meter:
            self.disconnect_meter()
            self.set_status("Disconnected")
            self._update_sensitivity()
            return
        port = (self.port_combo.get_active_text() or "").strip()
        if not port:
            self.message("No serial port selected.", Gtk.MessageType.ERROR,
                         "Plug in the meter, switch it on and press the refresh button.")
            return
        try:
            self.meter = Meter(port, int(self.baud_combo.get_active_text()))
        except Exception as e:
            if getattr(e, "errno", None) == errno.EACCES or "Permission denied" in str(e):
                self.message("Cannot open the meter", Gtk.MessageType.ERROR, PERM_HELP.format(port=port))
            else:
                self.message("Cannot open " + port, Gtk.MessageType.ERROR, str(e))
            return
        self.set_status("Connected to " + port)
        self._update_sensitivity()
        # Like the Windows tool's workflow: fetch info and counts straight away.
        self.run_job(self.job_info, then=lambda: self.run_job(self.job_counts))

    def disconnect_meter(self):
        if self.meter:
            try:
                self.meter.close()
            except Exception:
                pass
            self.meter = None

    # ---------------------------------------------------------------- worker
    def run_job(self, fn, *args, then=None):
        if self.busy or not self.meter:
            return
        self.busy = True
        self.cancel.clear()
        self.progress.set_fraction(0)
        self.progress.set_text("")
        self._update_sensitivity()

        def worker():
            try:
                result = fn(*args)
                ui(self._job_done, None, then)
            except Cancelled:
                ui(self._job_done, "Cancelled", None)
            except (ProtocolError, OSError, ValueError) as e:
                ui(self._job_done, str(e) or e.__class__.__name__, None)
            except Exception as e:  # serial.SerialException etc.
                ui(self._job_done, f"{e.__class__.__name__}: {e}", None)

        threading.Thread(target=worker, daemon=True).start()

    def _job_done(self, error, then):
        self.busy = False
        self._update_sensitivity()
        if error == "Cancelled":
            self.set_status("Cancelled")
        elif error:
            self.set_status("Error: " + error)
            self.message("Communication error", Gtk.MessageType.ERROR,
                         error + "\n\nCheck the meter is switched on and connected.")
        elif then:
            then()

    def _progress(self, i, n, label):
        ui(self.progress.set_fraction, i / n if n else 1.0)
        ui(self.progress.set_text, f"{i} / {n}")
        ui(self.set_status, label)

    # jobs (run on worker thread; touch GTK only via GLib.idle_add)
    def job_info(self):
        ui(self.set_status, "Reading device information…")
        info = self.meter.info()

        def show():
            for k, e in self.info.items():
                e.set_text(info.get(k, ""))
            self.set_status("Device information read")
        ui(show)

    def job_counts(self):
        ui(self.set_status, "Reading record counts…")
        c = self.meter.counts()
        self.counts = c

        def show():
            for k, e in self.count_lbl.items():
                e.set_text(str(c[k]))
            self.set_status("Records: " + ", ".join(f"{k} {v}" for k, v in c.items()))
        ui(show)

    def job_records(self, kind):
        ui(self.set_status, "Reading record counts…")
        c = self.meter.counts()
        self.counts = c
        ui(lambda: [e.set_text(str(c[k])) for k, e in self.count_lbl.items()])
        n = c[kind]
        store = self.views[kind]["store"]
        ui(store.clear)
        bad = 0
        for i in range(1, n + 1):
            if self.cancel.is_set():
                raise Cancelled()
            try:
                row = [str(x) for x in decode(kind, self.meter.item(kind, i), i)]
                ui(store.append, row)
            except ProtocolError:
                bad += 1
            self._progress(i, n, f"Reading {kind} records…")
        msg = f"Read {n - bad} {kind} records" + (f" ({bad} unreadable, skipped)" if bad else "")
        if n == 0:
            msg = f"No {kind} records stored on the meter"
        ui(self.set_status, msg)

    # ---------------------------------------------------------------- actions
    def on_sync_time(self, *_):
        def job():
            self.meter.set_time()
            self.job_info()
        self.run_job(job)

    def on_set_id(self, *_):
        new = self.info["device_id"].get_text().strip()
        if len(new) != 12 or not new.isdigit():
            self.message("Invalid device number", Gtk.MessageType.ERROR,
                         "The device number must be exactly 12 digits.")
            return
        if not self.confirm("Change device number?", f"The meter's device number will be set to {new}.", "Set"):
            return

        def job():
            self.meter.set_device_id(new)
            self.job_info()
        self.run_job(job)

    def on_copy_info(self, *_):
        labels = {"hw_ver": "Hardware ver", "sw_ver": "Software ver", "device_id": "Device No.",
                  "uid": "UID", "device_time": "Device time", "build": "Build"}
        text = "\n".join(f"{labels[k]}: {self.info[k].get_text()}" for k in labels)
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
        self.set_status("Device information copied to clipboard")

    def on_clear(self, kind):
        name = dict(TABS)[kind]
        if not self.confirm(f"Erase all {name} records on the meter?",
                            "This permanently deletes the records from the device. "
                            "Export them first if you need them.", "Erase"):
            return

        def job():
            self.meter.clear(kind)
            ui(self.views[kind]["store"].clear)
            self.job_counts()
        self.run_job(job)

    def on_export(self, kind):
        store = self.views[kind]["store"]
        dev = self.info["device_id"].get_text().strip() or "meter"
        fc = Gtk.FileChooserNative.new(f"Export {dict(TABS)[kind]} records", self,
                                       Gtk.FileChooserAction.SAVE, "_Save", "_Cancel")
        fc.set_do_overwrite_confirmation(True)
        fc.set_current_name(f"{dev}_{kind}_{time.strftime('%Y%m%d_%H%M%S')}.csv")
        flt = Gtk.FileFilter()
        flt.set_name("CSV files")
        flt.add_pattern("*.csv")
        fc.add_filter(flt)
        if fc.run() != Gtk.ResponseType.ACCEPT:
            return
        path = fc.get_filename()
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(HEADERS[kind])
                for row in store:
                    w.writerow(list(row))
        except OSError as e:
            self.message("Export failed", Gtk.MessageType.ERROR, str(e))
            return
        self.set_status(f"Exported {len(store)} records to {path}")

    def on_about(self, *_):
        d = Gtk.AboutDialog(transient_for=self, modal=True,
                            program_name="TopTes Gas Detector Data Export",
                            version=__version__, logo_icon_name=APP_ID,
                            comments="Unofficial Linux tool for reading and exporting the "
                                     "history logs of TopTes Guard-863Pro gas detectors.\n"
                                     "Not affiliated with TopTes.",
                            license_type=Gtk.License.MIT_X11)
        d.run()
        d.destroy()


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        win = self.get_active_window() or MainWindow(self)
        win.show_all()
        win.present()


def main():
    import sys
    GLib.set_prgname(APP_ID)
    sys.exit(App().run(sys.argv))
