================================================================
  USB DEVICE MONITOR — SETUP & DEPLOYMENT GUIDE
================================================================

SYSTEM REQUIREMENTS
-------------------
  - Windows 10 / 11 (both admin and client machines)
  - Python 3.9+ (only needed for building the .exe files)
  - Both machines on the same network (LAN or VPN)
  - Run USB_Client.exe as Administrator for full USB control
  - Run USB_Admin.exe as Administrator (recommended)


STEP 1 — Install Python dependencies (build machine only)
----------------------------------------------------------
  pip install -r requirements.txt


STEP 2 — Build and run the ADMIN application first
--------------------------------------------------
  a) Double-click  build_admin.bat   (or run from terminal)
  b) Find  dist\USB_Admin.exe
  c) Run USB_Admin.exe on your admin machine
  d) Look at the header bar — it shows your Admin IP address
     Example:  "Admin IP: 192.168.1.50  |  Port: 9999"
  e) Note down that IP address — you'll need it in Step 3


STEP 3 — Configure and build the CLIENT application
----------------------------------------------------
  a) Open  client_app.py  in Notepad or any text editor
  b) Find line:   ADMIN_IP = "127.0.0.1"
  c) Replace 127.0.0.1 with the IP from Step 2d
     Example:     ADMIN_IP = "192.168.1.50"
  d) Save the file
  e) Double-click  build_client.bat
  f) Find  dist\USB_Client.exe


STEP 4 — Deploy the client
--------------------------
  - Copy USB_Client.exe to each endpoint/client machine
  - Run it (as Administrator for full features)
  - A small dark window will appear showing monitor status
  - The client checks in with the admin server every 15 seconds


STEP 5 — Test the system
-------------------------
  1. Plug an unknown USB device into a client machine
  2. The client detects it → sends alert to admin
  3. Admin app rings a bell and shows an alert card with:
       - Device name, vendor, serial, drive letter, etc.
       - ALLOW and BLOCK buttons
  4. Admin clicks ALLOW or BLOCK within 120 seconds
  5. Decision is sent back to client:
       - ALLOW  →  device is added to local whitelist (future insertions
                   of the same serial are auto-allowed without admin)
       - BLOCK  →  Windows eject is triggered, event is logged


HOW THE WHITELIST WORKS
------------------------
  - Each client machine has its own  whitelist.json  file
    (same folder as USB_Client.exe)
  - When admin allows a device, its serial number is saved
    to the client's whitelist
  - Next time the same serial is inserted → auto-authorized,
    no admin request is sent
  - To manually add serials, edit whitelist.json:
    {
      "serials": [
        "4C530001260524115055",
        "KNG00193750024"
      ]
    }


TIMEOUT BEHAVIOR
-----------------
  If the admin doesn't respond within 120 seconds, the client
  auto-applies the DEFAULT_ON_TIMEOUT setting in client_app.py:
    DEFAULT_ON_TIMEOUT = "block"   ← safe default (recommended)
    DEFAULT_ON_TIMEOUT = "allow"   ← more permissive


LOG FILES
----------
  Admin:  admin_events.log   (same folder as USB_Admin.exe)
  Client: usb_client.log     (same folder as USB_Client.exe)


NETWORK / FIREWALL
-------------------
  - Admin machine must allow INBOUND TCP on port 9999
  - Windows Firewall → Advanced Settings → New Inbound Rule
    → Port → TCP → 9999 → Allow
  - Or run this in elevated PowerShell on admin machine:
    netsh advfirewall firewall add rule name="USB Monitor Admin" ^
          dir=in action=allow protocol=TCP localport=9999


AUTO-START ON BOOT (optional)
------------------------------
  Press Win+R → shell:startup → place a shortcut to USB_Client.exe
  (or USB_Admin.exe) in the Startup folder.


CHANGING THE PORT
------------------
  Edit ADMIN_PORT / LISTEN_PORT in both files before building.


MULTIPLE CLIENTS
-----------------
  The admin server handles multiple simultaneous client connections.
  Each connection is in its own thread.
  The admin will see one alert card per pending device, from any client.


FILE SUMMARY
------------
  admin_app.py     — Admin GUI + socket server source
  client_app.py    — Client USB monitor source
  build_admin.bat  — Builds USB_Admin.exe
  build_client.bat — Builds USB_Client.exe
  requirements.txt — Python packages needed
  README.txt       — This file

================================================================
