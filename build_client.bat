@echo off
echo.
echo ============================================================
echo  IMPORTANT: Edit client_app.py FIRST and set ADMIN_IP
echo  to the IP address shown in the admin app header bar.
echo ============================================================
echo.
pause

echo Building USB_Client.exe ...
pyinstaller ^
  --onefile ^
  --windowed ^
  --name="USB_Client" ^
  --hidden-import=win32timezone ^
  --hidden-import=wmi ^
  client_app.py

echo.
echo Done. Find USB_Client.exe in the dist\ folder.
echo Deploy USB_Client.exe to all endpoint machines.
pause
