@echo off
rem Builds SimpleBackup-<version>.exe locally (needs Python 3.10+ from python.org)
cd /d "%~dp0"
py -m pip install --upgrade pyinstaller -r requirements.txt || goto :err
for /f %%v in ('py simple_backup.py --version') do set "VER=%%v"
py -c "import art; art.save_ico('icon.ico')" || goto :err
py -m PyInstaller --onefile --noconsole --name SimpleBackup-%VER% --icon icon.ico --collect-data customtkinter --hidden-import pystray._win32 simple_backup.py || goto :err
copy /Y "dist\SimpleBackup-%VER%.exe" . >nul
echo.
echo OK: SimpleBackup-%VER%.exe is ready in this folder.
pause
exit /b 0
:err
echo BUILD FAILED. See messages above.
pause
exit /b 1
