@echo off
echo Building USB_Admin.exe ...
pyinstaller ^
  --onefile ^
  --windowed ^
  --name="USB_Admin" ^
  --hidden-import=win32timezone ^
  admin_app.py
echo.
echo Done. Find USB_Admin.exe in the dist\ folder.
pause
