@echo off
setlocal
title G321 Sound Studio - Setup
cd /d "%~dp0"

echo ============================================
echo   G321 Sound Studio - Setup
echo ============================================
echo.

if not exist "%~dp0g321_studio.pyw" goto :not_extracted

rem Pick a Python. Versions 3.11 to 3.14 have a ready build of every component.
set "PY="
for %%v in (3.14 3.13 3.12 3.11) do (
    if not defined PY (
        py -%%v -c "import sys" >nul 2>nul && set "PY=py -%%v"
    )
)
if not defined PY (
    py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
)
if not defined PY (
    python -c "import sys" >nul 2>nul && set "PY=python"
)
if not defined PY goto :need_python

rem The battery component has ready-made builds for Python 3.11 to 3.14 only.
set "PY_OK=1"
%PY% -c "import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) else 3)"
if not "%errorlevel%"=="0" set "PY_OK=0"

echo [1/4] Installing required components...
%PY% -m pip install --quiet customtkinter==6.0.0 pycaw==20260927 comtypes==1.5.0 pystray==0.19.5 pillow==13.0.0
if not "%errorlevel%"=="0" goto :no_components

echo [2/4] Adding battery support...
%PY% -m pip install --quiet hidapi==0.15.0
if not "%errorlevel%"=="0" goto :no_battery
goto :shortcut

:no_battery
echo       Battery reading could not be added. Everything else still works.
if "%PY_OK%"=="0" echo       Your Python version is too new or too old for it. Install Python 3.14 as well, then run Install.bat again.

:shortcut

echo [3/4] Creating desktop shortcut...
%PY% "%~dp0make_shortcut.py"
if errorlevel 1 echo       No shortcut was made. You can still start the app by double-clicking g321_studio.pyw in this folder.

echo [4/4] Checking for Equalizer APO...
if exist "%ProgramFiles%\EqualizerAPO\config" (
    echo       Found.
) else (
    echo       NOT found. Sound modes need it. Opening the download page...
    start "" "https://sourceforge.net/projects/equalizerapo/"
    echo       During its setup, tick your G321 headset in the device list, then restart the PC.
)

echo.
echo Done. Start the app from the "G321 Sound Studio" shortcut on your desktop.
echo In the app, click "Turn on" once to switch the sound modes on.
pause
exit /b 0

:not_extracted
echo The app's files are not next to this installer.
echo.
echo This usually means Install.bat was started from inside the zip file.
echo Please extract the whole zip first: right-click it and choose "Extract All".
echo Then open the extracted folder and run Install.bat from there.
echo.
pause
exit /b 1

:need_python
echo Python was not found. Trying to install Python 3.14 with winget...
where winget >nul 2>nul
if errorlevel 1 goto :python_by_hand
winget install -e --id Python.Python.3.14 --accept-source-agreements --accept-package-agreements
rem winget reports failures as large negative numbers, so test for "not exactly 0".
if not "%errorlevel%"=="0" goto :python_by_hand
echo.
echo Python is installed. Please CLOSE this window and run Install.bat again.
pause
exit /b 1

:python_by_hand
echo.
echo Python could not be installed automatically.
echo Please install Python 3.14 - the newest 3.14 release, not 3.15 - from
echo https://www.python.org/downloads/windows/ and tick
echo "Add python.exe to PATH" on the first screen of its installer.
echo Then run Install.bat again.
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:no_components
echo.
echo Could not install the components. Check your internet connection and run Install.bat again.
pause
exit /b 1
