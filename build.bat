@echo off
cd /d "%~dp0"
title Larp Studio build

set FONTS=
if exist fonts set FONTS=--add-data "fonts;fonts"

python -m pip install --upgrade pyinstaller imageio-ffmpeg
if errorlevel 1 goto fail

python -m PyInstaller --noconfirm --clean --windowed --name "Larp Studio" --icon icon.ico --add-data "icon.ico;." %FONTS% --collect-all sounddevice --collect-all miniaudio --collect-all lameenc --collect-all imageio_ffmpeg main.py
if errorlevel 1 goto fail

echo.
echo Done! The program is in dist\Larp Studio\
echo Now open installer.iss in Inno Setup and press Compile (Ctrl+F9).
pause
exit /b 0

:fail
echo.
echo Something went wrong, see the errors above.
pause
exit /b 1
