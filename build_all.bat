@echo off
cd /d "%~dp0"
title Larp Studio build

echo ==============================
echo   Larp Studio - full build
echo ==============================
echo.

if not exist main.py goto no_main
if not exist icon.ico goto no_icon
if not exist installer.iss goto no_iss

set FONTS=
if exist fonts set FONTS=--add-data "fonts;fonts"

set "ISCC="
if exist "C:\Inno Setup\ISCC.exe" set "ISCC=C:\Inno Setup\ISCC.exe"
where iscc >nul 2>nul
if not errorlevel 1 set "ISCC=iscc"
set "PF86=%ProgramFiles(x86)%"
for %%V in (7 6) do call :find_inno %%V
if not defined ISCC goto no_inno

echo [1/4] Installing libraries...
python -m pip install --upgrade pyinstaller PySide6 numpy scipy miniaudio sounddevice lameenc imageio-ffmpeg
if errorlevel 1 goto fail

echo.
echo [2/4] Cleaning old build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo.
echo [3/4] Building the program with PyInstaller...
python -m PyInstaller --noconfirm --clean --windowed --name "Larp Studio" --icon icon.ico --add-data "icon.ico;." %FONTS% --collect-all sounddevice --collect-all miniaudio --collect-all lameenc --collect-all imageio_ffmpeg main.py
if errorlevel 1 goto fail

echo.
echo [4/4] Building the installer...
"%ISCC%" installer.iss
if errorlevel 1 goto fail

echo.
echo ==============================
echo   Done! The installer is in the "installer" folder
echo ==============================
explorer installer
pause
exit /b 0

:find_inno
if defined ISCC exit /b 0
if exist "%PF86%\Inno Setup %1\ISCC.exe" set "ISCC=%PF86%\Inno Setup %1\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup %1\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup %1\ISCC.exe"
if exist "%LOCALAPPDATA%\Programs\Inno Setup %1\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup %1\ISCC.exe"
exit /b 0

:no_main
echo main.py not found
goto fail

:no_icon
echo icon.ico not found - put it next to main.py
goto fail

:no_iss
echo installer.iss not found
goto fail

:no_inno
echo Inno Setup not found. Install it from jrsoftware.org/isdl.php and run this script again.
goto fail

:fail
echo.
echo Build stopped because of an error, see the messages above.
pause
exit /b 1
