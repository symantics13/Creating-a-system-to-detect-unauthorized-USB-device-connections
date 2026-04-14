# =============================================================================
#  USB Device Monitor — ADMIN APPLICATION
#  Run this on the ADMIN machine. Edit LISTEN_PORT if needed.
#  Build: pyinstaller --onefile --windowed --name="USB_Admin" admin_app.py
# =============================================================================

import socket
import threading
import json
import queue
import tkinter as tk
from tkinter import ttk, messagebox
import datetime
import os
import sys
import logging

# ── Configuration ─────────────────────────────────────────────────────────────
LISTEN_HOST         = "0.0.0.0"    # Listen on all network interfaces
LISTEN_PORT         = 9999          # Must match CLIENT config
DECISION_TIMEOUT    = 120           # Seconds before auto-decision on no response
DEFAULT_ON_TIMEOUT  = "block"       # "block" or "allow" when admin doesn't respond

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
LOG_FILE = os.path.join(BASE_DIR, "admin_events.log")

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# =============================================================================
#  SOCKET SERVER
# =============================================================================

class AdminServer:
    """Runs in background threads. Receives USB alerts from client machines,
    holds connections open, and sends back admin decisions."""

    def __init__(self, gui_queue: queue.Queue):
        self.gui_queue   = gui_queue
        self.pending     = {}          # device_id -> {info, conn, event, decision, addr}
        self._lock       = threading.Lock()
        self.server_sock = None
        self.running     = False

    def start(self):
        self.running = True
        threading.Thread(target=self._listen, daemon=True).start()

    # ------------------------------------------------------------------
    def _listen(self):
        self.server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.server_sock.bind((LISTEN_HOST, LISTEN_PORT))
            self.server_sock.listen(50)
            self.gui_queue.put({"type": "server_status", "ok": True})
            logging.info(f"Admin server online on port {LISTEN_PORT}")
        except Exception as e:
            self.gui_queue.put({"type": "server_status", "ok": False, "msg": str(e)})
            logging.error(f"Cannot start server: {e}")
            return

        while self.running:
            try:
                conn, addr = self.server_sock.accept()
                threading.Thread(
                    target=self._handle_client,
                    args=(conn, addr),
                    daemon=True
                ).start()
            except Exception:
                break

    # ------------------------------------------------------------------
    def _handle_client(self, conn: socket.socket, addr):
        try:
            # --- Read device info from client ---
            raw = b""
            conn.settimeout(15)
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                raw += chunk
                if b"\n" in raw:
                    break

            if not raw:
                conn.close()
                return

            info = json.loads(raw.decode("utf-8").strip())
            device_id = info.get("device_id", f"dev_{datetime.datetime.now().timestamp():.0f}")

            logging.info(f"ALERT from {addr[0]}: {info.get('device_name','?')} | SN={info.get('serial','?')}")

            # --- Register in pending table ---
            ev = threading.Event()
            with self._lock:
                self.pending[device_id] = {
                    "info":     info,
                    "conn":     conn,
                    "event":    ev,
                    "decision": None,
                    "addr":     addr[0],
                }

            # --- Notify GUI ---
            self.gui_queue.put({"type": "new_alert", "device_id": device_id,
                                "info": info, "addr": addr[0]})

            # --- Wait for admin to decide (or timeout) ---
            conn.settimeout(DECISION_TIMEOUT + 30)
            ev.wait(timeout=DECISION_TIMEOUT)

            with self._lock:
                entry    = self.pending.pop(device_id, {})
                decision = entry.get("decision") or DEFAULT_ON_TIMEOUT

            # --- Send decision back to client ---
            try:
                conn.sendall((json.dumps({"decision": decision}) + "\n").encode())
            except Exception as e:
                logging.warning(f"Could not send decision to {addr[0]}: {e}")

            # --- Update GUI history ---
            self.gui_queue.put({"type": "decision_sent", "device_id": device_id,
                                "decision": decision, "info": info})

        except Exception as e:
            logging.error(f"Client handler error ({addr[0]}): {e}")
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    def set_decision(self, device_id: str, decision: str):
        with self._lock:
            if device_id in self.pending:
                self.pending[device_id]["decision"] = decision
                self.pending[device_id]["event"].set()

    def stop(self):
        self.running = False
        try:
            self.server_sock.close()
        except Exception:
            pass


# =============================================================================
#  GUI
# =============================================================================

class AdminGUI:
    def __init__(self, root: tk.Tk):
        self.root            = root
        self.gui_queue       = queue.Queue()
        self.server          = AdminServer(self.gui_queue)
        self.pending_cards   = {}   # device_id -> tk.Frame
        self.total_alerts    = 0
        self.total_blocked   = 0
        self.total_allowed   = 0

        root.title("USB Device Monitor — Admin Console")
        root.geometry("1060x720")
        root.minsize(860, 580)
        root.configure(bg="#f4f4f0")

        self._setup_styles()
        self._build_ui()
        self.server.start()
        self.root.after(120, self._drain_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── Styles ────────────────────────────────────────────────────────────────
    def _setup_styles(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", font=("Segoe UI", 10), background="#f4f4f0")
        s.configure("TFrame", background="#f4f4f0")
        s.configure("Card.TFrame", background="#ffffff", relief="solid")
        s.configure("TLabel", background="#f4f4f0")
        s.configure("TButton", font=("Segoe UI", 10))
        s.configure("Treeview",        font=("Segoe UI", 10), rowheight=26)
        s.configure("Treeview.Heading",font=("Segoe UI", 10, "bold"))

    # ── UI ────────────────────────────────────────────────────────────────────
    def _build_ui(self):
        # ── Top header ──
        hdr = tk.Frame(self.root, bg="#1b2a4a", height=58)
        hdr.pack(fill=tk.X)
        hdr.pack_propagate(False)

        tk.Label(hdr, text="  USB Device Monitor  —  Admin Console",
                 font=("Segoe UI", 13, "bold"), bg="#1b2a4a", fg="white").pack(side=tk.LEFT, pady=14)

        self._ip_var = tk.StringVar(value="Detecting IP…")
        tk.Label(hdr, textvariable=self._ip_var,
                 font=("Segoe UI", 9), bg="#1b2a4a", fg="#8899bb").pack(side=tk.RIGHT, padx=18)

        self._srv_var = tk.StringVar(value="Server: starting…")
        self._srv_lbl = tk.Label(hdr, textvariable=self._srv_var,
                                 font=("Segoe UI", 9, "bold"), bg="#1b2a4a", fg="#f0a500")
        self._srv_lbl.pack(side=tk.RIGHT, padx=8)

        threading.Thread(target=self._detect_ip, daemon=True).start()

        # ── Metric bar ──
        mbar = tk.Frame(self.root, bg="#e8e8e4", height=46)
        mbar.pack(fill=tk.X)
        mbar.pack_propagate(False)

        self._m_total   = self._metric_widget(mbar, "Total Alerts",  "0", "#1b2a4a")
        self._m_allowed = self._metric_widget(mbar, "Allowed",        "0", "#1e7e34")
        self._m_blocked = self._metric_widget(mbar, "Blocked",        "0", "#b02020")

        # ── Main body ──
        body = ttk.Frame(self.root)
        body.pack(fill=tk.BOTH, expand=True, padx=14, pady=10)

        # Pending section
        tk.Label(body, text="  Pending Approvals",
                 font=("Segoe UI", 11, "bold"), bg="#f4f4f0", fg="#b02020").pack(anchor=tk.W)

        self._pending_outer = ttk.Frame(body)
        self._pending_outer.pack(fill=tk.X, pady=(4, 10))

        self._no_pending = tk.Label(self._pending_outer,
                                    text="No pending approvals — all clear.",
                                    font=("Segoe UI", 10, "italic"), bg="#f4f4f0", fg="#999")
        self._no_pending.pack(pady=6)

        ttk.Separator(body, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=4)

        # History section
        hist_hdr = ttk.Frame(body)
        hist_hdr.pack(fill=tk.X)
        tk.Label(hist_hdr, text="  Event History",
                 font=("Segoe UI", 11, "bold"), bg="#f4f4f0").pack(side=tk.LEFT)
        ttk.Button(hist_hdr, text="Clear", command=self._clear_hist).pack(side=tk.RIGHT)

        cols   = ("time", "hostname", "ip", "user", "device", "vid_pid", "serial", "decision")
        heads  = ("Time", "Hostname", "Client IP", "User", "Device", "VID:PID", "Serial", "Decision")
        widths = (130, 130, 110, 90, 160, 90, 150, 85)

        tree_wrap = ttk.Frame(body)
        tree_wrap.pack(fill=tk.BOTH, expand=True, pady=(6, 0))

        self._tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=9)
        for c, h, w in zip(cols, heads, widths):
            self._tree.heading(c, text=h)
            self._tree.column(c, width=w, anchor=tk.W)

        self._tree.tag_configure("allowed", foreground="#1e7e34")
        self._tree.tag_configure("blocked", foreground="#b02020")

        vsb = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        # Status bar
        self._status_var = tk.StringVar(value="Ready.")
        tk.Label(self.root, textvariable=self._status_var, font=("Segoe UI", 9),
                 bg="#ddddd8", fg="#555", anchor=tk.W, padx=8).pack(fill=tk.X, side=tk.BOTTOM)

    # ── Metric widget helper ───────────────────────────────────────────────────
    def _metric_widget(self, parent, label, value, color):
        frm = tk.Frame(parent, bg="#e8e8e4")
        frm.pack(side=tk.LEFT, padx=20, pady=6)
        tk.Label(frm, text=label, font=("Segoe UI", 8), bg="#e8e8e4", fg="#666").pack()
        var = tk.StringVar(value=value)
        tk.Label(frm, textvariable=var, font=("Segoe UI", 14, "bold"), bg="#e8e8e4", fg=color).pack()
        return var

    # ── Pending card ──────────────────────────────────────────────────────────
    def _add_pending_card(self, device_id: str, info: dict, client_ip: str):
        self._no_pending.pack_forget()

        card = tk.Frame(self._pending_outer, bg="white", bd=1, relief=tk.SOLID)
        card.pack(fill=tk.X, padx=2, pady=3)

        # Left red strip
        tk.Frame(card, bg="#b02020", width=7).pack(side=tk.LEFT, fill=tk.Y)

        # Info section
        info_frame = tk.Frame(card, bg="white")
        info_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=12, pady=8)

        ts       = info.get("timestamp", "")[:19].replace("T", " ")
        hostname = info.get("hostname", "?")
        user     = info.get("username", "?")
        devname  = info.get("device_name", "Unknown Device")
        vendor   = info.get("vendor", "?")
        vid      = info.get("vendor_id", "????")
        pid      = info.get("product_id", "????")
        serial   = info.get("serial", "N/A")
        fs       = info.get("file_system", "?")
        drive    = info.get("drive_letter", "?")
        vol      = info.get("volume_name", "")

        tk.Label(info_frame, text=f"UNAUTHORIZED DEVICE DETECTED:  {devname}",
                 font=("Segoe UI", 11, "bold"), bg="white", fg="#b02020").grid(
                 row=0, column=0, columnspan=6, sticky=tk.W, pady=(0, 6))

        fields = [
            ("Machine",      hostname),
            ("Client IP",    client_ip),
            ("User",         user),
            ("Vendor",       vendor),
            ("Vendor ID / Product ID", f"{vid} : {pid}"),
            ("Serial",       serial),
            ("File System",  fs),
            ("Drive",        f"{drive}  {vol}"),
            ("Detected at",  ts),
        ]
        for idx, (k, v) in enumerate(fields):
            row = (idx // 3) + 1
            col = (idx % 3) * 2
            tk.Label(info_frame, text=k + ":", font=("Segoe UI", 9, "bold"),
                     bg="white", fg="#555").grid(row=row, column=col, sticky=tk.W, padx=(0, 4))
            tk.Label(info_frame, text=v, font=("Segoe UI", 9),
                     bg="white", fg="#111").grid(row=row, column=col+1, sticky=tk.W, padx=(0, 24))

        # Button section
        btn_frame = tk.Frame(card, bg="white")
        btn_frame.pack(side=tk.RIGHT, padx=14, pady=10)

        tk.Button(
            btn_frame, text="  Allow  ", font=("Segoe UI", 10, "bold"),
            bg="#1e7e34", fg="white", activebackground="#165a25", activeforeground="white",
            relief=tk.FLAT, padx=10, pady=7, cursor="hand2",
            command=lambda: self._decide(device_id, "allow", card)
        ).pack(pady=(0, 7))

        tk.Button(
            btn_frame, text="  Block  ", font=("Segoe UI", 10, "bold"),
            bg="#b02020", fg="white", activebackground="#8c1818", activeforeground="white",
            relief=tk.FLAT, padx=10, pady=7, cursor="hand2",
            command=lambda: self._decide(device_id, "block", card)
        ).pack()

        self.pending_cards[device_id] = card

        # Alert admin
        self.root.bell()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(1500, lambda: self.root.attributes("-topmost", False))

    # ── Decision ──────────────────────────────────────────────────────────────
    def _decide(self, device_id: str, decision: str, card: tk.Frame):
        self.server.set_decision(device_id, decision)
        card.destroy()
        self.pending_cards.pop(device_id, None)
        if not self.pending_cards:
            self._no_pending.pack(pady=6)
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self._status_var.set(f"[{ts}]  Decision sent: {decision.upper()} for {device_id}")

    # ── History row ───────────────────────────────────────────────────────────
    def _add_history_row(self, info: dict, decision: str, client_ip: str = ""):
        ts      = info.get("timestamp","")[:19].replace("T"," ")
        row = (
            ts,
            info.get("hostname","?"),
            client_ip or info.get("client_ip","?"),
            info.get("username","?"),
            info.get("device_name","?"),
            f"{info.get('vendor_id','?')}:{info.get('product_id','?')}",
            info.get("serial","?"),
            decision.upper(),
        )
        tag = "allowed" if decision == "allow" else "blocked"
        self._tree.insert("", 0, values=row, tags=(tag,))

        self.total_alerts += 1
        if decision == "allow":
            self.total_allowed += 1
        else:
            self.total_blocked += 1

        self._m_total.set(str(self.total_alerts))
        self._m_allowed.set(str(self.total_allowed))
        self._m_blocked.set(str(self.total_blocked))

    def _clear_hist(self):
        for item in self._tree.get_children():
            self._tree.delete(item)

    # ── Queue drain ───────────────────────────────────────────────────────────
    def _drain_queue(self):
        try:
            while True:
                msg = self.gui_queue.get_nowait()
                t = msg.get("type")

                if t == "server_status":
                    if msg["ok"]:
                        self._srv_var.set(f"Server: ONLINE  (port {LISTEN_PORT})")
                        self._srv_lbl.configure(fg="#2ecc40")
                    else:
                        self._srv_var.set(f"Server: ERROR — {msg.get('msg','')}")
                        self._srv_lbl.configure(fg="#ff4136")

                elif t == "new_alert":
                    self._add_pending_card(msg["device_id"], msg["info"], msg["addr"])
                    ts = datetime.datetime.now().strftime("%H:%M:%S")
                    self._status_var.set(
                        f"[{ts}]  New alert from {msg['addr']}: "
                        f"{msg['info'].get('device_name','?')}"
                    )

                elif t == "decision_sent":
                    self._add_history_row(msg["info"], msg["decision"], "")

        except queue.Empty:
            pass

        self.root.after(120, self._drain_queue)

    # ── Detect local IP ───────────────────────────────────────────────────────
    def _detect_ip(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
        except Exception:
            try:
                ip = socket.gethostbyname(socket.gethostname())
            except Exception:
                ip = "unknown"
        self.root.after(0, lambda: self._ip_var.set(
            f"Admin IP: {ip}  |  Port: {LISTEN_PORT}  |  Tell clients to use this IP"
        ))

    # ── Close ─────────────────────────────────────────────────────────────────
    def _on_close(self):
        pending_count = len(self.pending_cards)
        if pending_count > 0:
            if not messagebox.askokcancel(
                "Quit", f"There are {pending_count} pending decision(s).\n"
                        f"They will be auto-{DEFAULT_ON_TIMEOUT}ed. Exit anyway?"
            ):
                return
        self.server.stop()
        self.root.destroy()


# =============================================================================
#  ENTRY POINT
# =============================================================================

def main():
    root = tk.Tk()
    AdminGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
