@echo off
rem Builds SimpleBackup.exe locally (needs Python 3.10+ from python.org)
cd /d "%~dp0"
py -m pip install --upgrade pyinstaller -r requirements.txt || goto :err
py -c "import art; art.save_ico('icon.ico')" || goto :err
py -m PyInstaller --onefile --noconsole --name SimpleBackup --icon icon.ico --collect-data customtkinter simple_backup.py || goto :err
copy /Y "dist\SimpleBackup.exe" "SimpleBackup.exe" >nul
echo.
echo OK: SimpleBackup.exe is ready in this folder.
pause
exit /b 0
:err
echo BUILD FAILED. See messages above.
pause
exit /b 1
