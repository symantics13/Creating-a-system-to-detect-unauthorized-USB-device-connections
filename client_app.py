# =============================================================================
#  USB Device Monitor — CLIENT APPLICATION
#  Run this on EACH client/endpoint machine.
#
#  BEFORE BUILDING:
#    1. Set ADMIN_IP to your admin machine's IP address
#    2. Confirm ADMIN_PORT matches the admin app
#
#  Build: pyinstaller --onefile --windowed --name="USB_Client" ^
#           --hidden-import=win32timezone client_app.py
# =============================================================================

import os
import sys
import socket
import threading
import json
import queue
import time
import logging
import re
import datetime
import subprocess
import tkinter as tk
from tkinter import messagebox

# ── CONFIGURATION — EDIT BEFORE BUILDING ──────────────────────────────────────
ADMIN_IP            = "127.0.0.1"   # <-- Change to admin machine IP address
ADMIN_PORT          = 9999
DECISION_TIMEOUT    = 120           # Seconds to wait for admin decision
DEFAULT_ON_TIMEOUT  = "block"       # "block" or "allow" if admin doesn't respond in time
# ──────────────────────────────────────────────────────────────────────────────

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR       = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
WHITELIST_FILE = os.path.join(BASE_DIR, "whitelist.json")
LOG_FILE       = os.path.join(BASE_DIR, "usb_client.log")

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

try:
    import wmi
    WMI_AVAILABLE = True
except ImportError:
    WMI_AVAILABLE = False


# =============================================================================
#  WHITELIST MANAGER
# =============================================================================

class WhitelistManager:
    """Persists authorized serial numbers in whitelist.json."""

    def __init__(self):
        self._serials: set = set()
        self._load()

    def _load(self):
        if os.path.exists(WHITELIST_FILE):
            try:
                with open(WHITELIST_FILE, "r") as fh:
                    data = json.load(fh)
                self._serials = set(data.get("serials", []))
                logging.info(f"Whitelist loaded: {len(self._serials)} entries")
            except Exception as e:
                logging.warning(f"Could not load whitelist: {e}")
                self._serials = set()
        else:
            self._save()

    def _save(self):
        try:
            with open(WHITELIST_FILE, "w") as fh:
                json.dump({"serials": sorted(self._serials)}, fh, indent=2)
        except Exception as e:
            logging.error(f"Could not save whitelist: {e}")

    def is_authorized(self, serial: str) -> bool:
        return bool(serial) and serial != "Unknown" and serial in self._serials

    def add(self, serial: str):
        if serial and serial != "Unknown":
            self._serials.add(serial)
            self._save()
            logging.info(f"Whitelist: added {serial}")

    def remove(self, serial: str):
        self._serials.discard(serial)
        self._save()

    def list_all(self):
        return sorted(self._serials)


# =============================================================================
#  WINDOWS TOAST NOTIFICATION
# =============================================================================

def show_toast(title: str, message: str):
    try:
        from win10toast import ToastNotifier
        ToastNotifier().show_toast(title, message, duration=7, threaded=True)
    except Exception:
        pass  # Non-critical — skip silently


# =============================================================================
#  USB DEVICE INFO EXTRACTION
# =============================================================================

def extract_usb_info(logical_disk, wmi_con) -> dict:
    """Extract vendor/product/serial from WMI after a USB insertion event."""
    vendor_id  = "Unknown"
    product_id = "Unknown"
    serial     = "Unknown"
    vendor     = "Unknown"
    dev_name   = "Unknown USB Device"

    try:
        for dev in wmi_con.Win32_PnPEntity():
            pnp = dev.PNPDeviceID or ""
            if "USB" not in pnp.upper():
                continue
            m = re.search(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})", pnp, re.I)
            if not m:
                continue
            vendor_id  = m.group(1).upper()
            product_id = m.group(2).upper()
            parts      = pnp.split("\\")
            serial     = parts[-1] if len(parts) >= 3 else "Unknown"
            dev_name   = (dev.Name or "Unknown USB Device").strip()
            mfr        = (dev.Manufacturer or "").strip()
            if mfr and not mfr.startswith("("):
                vendor = mfr
            break
    except Exception as e:
        logging.warning(f"PnP scan failed: {e}")

    return {
        "device_id":    f"VID{vendor_id}_PID{product_id}_SN{serial}",
        "hostname":     socket.gethostname(),
        "username":     os.environ.get("USERNAME", "unknown"),
        "timestamp":    datetime.datetime.now().isoformat(),
        "device_name":  dev_name,
        "vendor":       vendor,
        "vendor_id":    vendor_id,
        "product_id":   product_id,
        "serial":       serial,
        "file_system":  str(getattr(logical_disk, "FileSystem",  None) or "Unknown"),
        "drive_letter": str(getattr(logical_disk, "DeviceID",    None) or "?"),
        "volume_name":  str(getattr(logical_disk, "VolumeName",  None) or ""),
        "drive_size":   str(getattr(logical_disk, "Size",        None) or "?"),
    }


# =============================================================================
#  ADMIN COMMUNICATION
# =============================================================================

def send_alert_to_admin(info: dict) -> str:
    """
    Connect to admin server, send device info, wait for decision.
    Returns "allow" or "block".
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect((ADMIN_IP, ADMIN_PORT))

        payload = json.dumps(info) + "\n"
        s.sendall(payload.encode("utf-8"))
        logging.info(f"Alert sent to admin for {info['device_id']}")

        # Wait for decision — admin has DECISION_TIMEOUT seconds to respond
        s.settimeout(DECISION_TIMEOUT + 15)
        raw = b""
        while True:
            chunk = s.recv(1024)
            if not chunk:
                break
            raw += chunk
            if b"\n" in raw:
                break

        s.close()
        resp     = json.loads(raw.decode("utf-8").strip())
        decision = resp.get("decision", DEFAULT_ON_TIMEOUT)
        logging.info(f"Admin decision for {info['device_id']}: {decision}")
        return decision

    except ConnectionRefusedError:
        logging.error(f"Admin unreachable at {ADMIN_IP}:{ADMIN_PORT}")
        return DEFAULT_ON_TIMEOUT
    except socket.timeout:
        logging.warning(f"Admin decision timeout for {info['device_id']}")
        return DEFAULT_ON_TIMEOUT
    except Exception as e:
        logging.error(f"Admin comm error: {e}")
        return DEFAULT_ON_TIMEOUT


def ping_admin() -> bool:
    """Quick check — is the admin server reachable?"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(3)
        s.connect((ADMIN_IP, ADMIN_PORT))
        s.close()
        return True
    except Exception:
        return False


# =============================================================================
#  DRIVE EJECTION
# =============================================================================

def eject_drive(drive_letter: str):
    """Attempt to eject a drive using PowerShell."""
    try:
        drive = drive_letter.strip(":\\/ ")
        if not drive:
            return
        ps = (
            f"$shell = New-Object -ComObject Shell.Application;"
            f"$folder = $shell.Namespace(17);"
            f"$item = $folder.ParseName('{drive}:');"
            f"if ($item) {{ $item.InvokeVerb('Eject') }}"
        )
        subprocess.Popen(
            ["powershell", "-WindowStyle", "Hidden", "-Command", ps],
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        logging.info(f"Eject attempted: {drive}:")
    except Exception as e:
        logging.error(f"Eject failed for {drive_letter}: {e}")


# =============================================================================
#  GUI
# =============================================================================

DARK_BG   = "#111827"
DARK_CARD = "#1f2937"
DARK_BAR  = "#0d1b2e"
COLOR_OK   = "#22c55e"
COLOR_WARN = "#f59e0b"
COLOR_DENY = "#ef4444"
COLOR_INFO = "#60a5fa"
FG_MAIN    = "#f1f5f9"
FG_MUTED   = "#94a3b8"


class ClientGUI:
    def __init__(self, root: tk.Tk):
        self.root      = root
        self.gq        = queue.Queue()
        self.whitelist = WhitelistManager()
        self._stop_ev  = threading.Event()

        root.title("USB Security Monitor — Client")
        root.geometry("560x500")
        root.resizable(True, True)
        root.configure(bg=DARK_BG)

        self._build_ui()
        self._start_usb_monitor()
        self._start_admin_ping()
        root.after(200, self._drain_queue)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── Build UI ──────────────────────────────────────────────────────────────
    def _build_ui(self):
        # Header
        hdr = tk.Frame(self.root, bg=DARK_BAR, height=60)
        hdr.pack(fill=tk.X)
        hdr.pack_propagate(False)
        tk.Label(hdr, text="  USB Security Monitor",
                 font=("Segoe UI", 13, "bold"), bg=DARK_BAR, fg=FG_MAIN).pack(side=tk.LEFT, pady=16)

        self._admin_dot = tk.Label(hdr, text="  Admin: checking…  ",
                                   font=("Segoe UI", 9), bg=DARK_BAR, fg=COLOR_WARN)
        self._admin_dot.pack(side=tk.RIGHT, padx=12)

        # Info bar
        info_bar = tk.Frame(self.root, bg="#162032", height=32)
        info_bar.pack(fill=tk.X)
        info_bar.pack_propagate(False)
        host = socket.gethostname()
        user = os.environ.get("USERNAME", "?")
        tk.Label(info_bar, text=f"  Host: {host}   User: {user}   Admin: {ADMIN_IP}:{ADMIN_PORT}",
                 font=("Segoe UI", 9), bg="#162032", fg=FG_MUTED).pack(side=tk.LEFT, pady=6)

        # Monitor status card
        self._mon_card = self._card(self.root, pady_top=10)
        tk.Label(self._mon_card, text="Monitor Status",
                 font=("Segoe UI", 9, "bold"), bg=DARK_CARD, fg=FG_MUTED).pack(anchor=tk.W)
        self._mon_label = tk.Label(self._mon_card, text="Initializing…",
                                   font=("Segoe UI", 11), bg=DARK_CARD, fg=COLOR_WARN)
        self._mon_label.pack(anchor=tk.W, pady=(2, 0))

        # Last event card
        last_card = self._card(self.root)
        tk.Label(last_card, text="Last USB Event",
                 font=("Segoe UI", 9, "bold"), bg=DARK_CARD, fg=FG_MUTED).pack(anchor=tk.W)
        self._last_label = tk.Label(last_card, text="No events yet.",
                                    font=("Segoe UI", 10), bg=DARK_CARD, fg=FG_MUTED,
                                    wraplength=500, justify=tk.LEFT)
        self._last_label.pack(anchor=tk.W, pady=(2, 0))

        # Log card
        log_card = self._card(self.root, expand=True)
        tk.Label(log_card, text="Activity Log",
                 font=("Segoe UI", 9, "bold"), bg=DARK_CARD, fg=FG_MUTED).pack(anchor=tk.W)

        log_inner = tk.Frame(log_card, bg=DARK_CARD)
        log_inner.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        self._log = tk.Text(
            log_inner, height=10,
            bg="#0d1117", fg=FG_MAIN,
            font=("Consolas", 9),
            relief=tk.FLAT, state=tk.DISABLED,
            wrap=tk.WORD, padx=8, pady=6,
            insertbackground=FG_MAIN,
        )
        vsb = tk.Scrollbar(log_inner, command=self._log.yview, bg=DARK_CARD)
        self._log.configure(yscrollcommand=vsb.set)
        self._log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self._log.tag_configure("ok",   foreground=COLOR_OK)
        self._log.tag_configure("warn", foreground=COLOR_WARN)
        self._log.tag_configure("deny", foreground=COLOR_DENY)
        self._log.tag_configure("info", foreground=COLOR_INFO)

        # Bottom bar
        btm = tk.Frame(self.root, bg="#162032", height=30)
        btm.pack(fill=tk.X, side=tk.BOTTOM)
        btm.pack_propagate(False)
        self._btm_var = tk.StringVar(value="Ready.")
        tk.Label(btm, textvariable=self._btm_var,
                 font=("Segoe UI", 8), bg="#162032", fg=FG_MUTED).pack(side=tk.LEFT, padx=10, pady=6)

    # ── Card helper ───────────────────────────────────────────────────────────
    def _card(self, parent, pady_top=6, expand=False):
        outer = tk.Frame(parent, bg=DARK_BG)
        outer.pack(fill=tk.BOTH, expand=expand, padx=12, pady=(pady_top, 0))
        inner = tk.Frame(outer, bg=DARK_CARD, padx=12, pady=10)
        inner.pack(fill=tk.BOTH, expand=expand)
        return inner

    # ── Log append ────────────────────────────────────────────────────────────
    def _log_write(self, msg: str, tag: str = "info"):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self._log.configure(state=tk.NORMAL)
        self._log.insert(tk.END, f"[{ts}]  {msg}\n", tag)
        self._log.see(tk.END)
        self._log.configure(state=tk.DISABLED)

    # ── USB monitor thread ────────────────────────────────────────────────────
    def _start_usb_monitor(self):
        threading.Thread(target=self._monitor_loop, daemon=True).start()

    def _monitor_loop(self):
        if not WMI_AVAILABLE:
            self.gq.put(("mon", "ERROR: wmi module not installed.", "deny"))
            self.gq.put(("log", "Install pywin32 and wmi: pip install wmi pywin32", "deny"))
            return

        self.gq.put(("log", "Starting WMI USB listener…", "info"))

        try:
            import wmi as _wmi
            c       = _wmi.WMI()
            watcher = c.Win32_LogicalDisk.watch_for("creation")
        except Exception as e:
            self.gq.put(("mon",  f"WMI error: {e}", "deny"))
            self.gq.put(("log",  f"WMI init failed: {e}", "deny"))
            return

        self.gq.put(("mon",  "Active — watching for USB insertions…", "ok"))
        self.gq.put(("log",  "WMI listener ready.", "ok"))

        while not self._stop_ev.is_set():
            try:
                disk = watcher(timeout_ms=1000)
            except Exception as ex:
                name = type(ex).__name__
                if "timed_out" in name.lower() or "x_wmi" in name.lower():
                    continue        # Normal poll timeout — no device
                logging.error(f"Watcher error: {ex}")
                time.sleep(2)
                continue

            # --- Device inserted ---
            info   = extract_usb_info(disk, c)
            serial = info["serial"]
            name   = info["device_name"]
            drive  = info["drive_letter"]

            self.gq.put(("log",  f"USB inserted: {name}  Drive={drive}  SN={serial}", "warn"))
            self.gq.put(("last", f"{name}  |  Drive: {drive}  |  Serial: {serial}", "warn"))
            logging.info(f"USB event: {name} | SN={serial} | Drive={drive}")

            if self.whitelist.is_authorized(serial):
                # Authorized — no admin needed
                self.gq.put(("log",  f"Device is in local whitelist — AUTHORIZED.", "ok"))
                self.gq.put(("last", f"AUTHORIZED: {name}  |  Drive: {drive}", "ok"))
                show_toast("USB Authorized", f"{name}\nThis device is authorized.")
                logging.info(f"Whitelist authorized: {serial}")

            else:
                # Unknown device — ask admin
                self.gq.put(("log",  "Device not in whitelist. Contacting admin for decision…", "warn"))
                show_toast(
                    "USB Alert — Awaiting Admin",
                    f"Unknown device: {name}\n"
                    f"Serial: {serial}\n"
                    f"Waiting for admin approval…"
                )

                decision = send_alert_to_admin(info)

                if decision == "allow":
                    self.whitelist.add(serial)
                    self.gq.put(("log",  f"Admin ALLOWED {name}. Added to local whitelist.", "ok"))
                    self.gq.put(("last", f"ALLOWED (admin): {name}  |  Drive: {drive}", "ok"))
                    show_toast("Device Allowed", f"Admin approved:\n{name}")
                    logging.info(f"Admin allowed: {serial}")
                else:
                    self.gq.put(("log",  f"Admin BLOCKED {name}. Ejecting drive…", "deny"))
                    self.gq.put(("last", f"BLOCKED (admin): {name}  |  Drive: {drive}", "deny"))
                    show_toast("Device Blocked", f"Admin blocked:\n{name}\nEjecting drive…")
                    eject_drive(drive)
                    logging.info(f"Admin blocked: {serial}")

    # ── Admin ping thread ─────────────────────────────────────────────────────
    def _start_admin_ping(self):
        def _ping():
            while not self._stop_ev.is_set():
                reachable = ping_admin()
                self.gq.put(("admin_status", reachable, None))
                time.sleep(15)
        threading.Thread(target=_ping, daemon=True).start()

    # ── Queue drain ───────────────────────────────────────────────────────────
    def _drain_queue(self):
        try:
            while True:
                item = self.gq.get_nowait()
                kind, text, tag = item

                if kind == "log":
                    self._log_write(str(text), tag or "info")
                    self._btm_var.set(str(text)[:80])

                elif kind == "mon":
                    color = {"ok": COLOR_OK, "warn": COLOR_WARN, "deny": COLOR_DENY}.get(tag, FG_MUTED)
                    self._mon_label.configure(text=str(text), fg=color)

                elif kind == "last":
                    color = {"ok": COLOR_OK, "warn": COLOR_WARN, "deny": COLOR_DENY}.get(tag, FG_MUTED)
                    self._last_label.configure(text=str(text), fg=color)

                elif kind == "admin_status":
                    if text:
                        self._admin_dot.configure(
                            text=f"  Admin: connected ({ADMIN_IP})  ", fg=COLOR_OK)
                    else:
                        self._admin_dot.configure(
                            text=f"  Admin: unreachable ({ADMIN_IP})  ", fg=COLOR_DENY)

        except queue.Empty:
            pass

        self.root.after(200, self._drain_queue)

    # ── Close ─────────────────────────────────────────────────────────────────
    def _on_close(self):
        if messagebox.askokcancel("Exit", "Stop USB monitoring and exit?\n\nUSB devices will no longer be checked."):
            self._stop_ev.set()
            self.root.destroy()


# =============================================================================
#  ENTRY POINT
# =============================================================================

def main():
    root = tk.Tk()
    ClientGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
