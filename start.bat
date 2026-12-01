@echo off
setlocal
cd /d "%~dp0"
title Shorekeeper
echo ============================================
echo   Shorekeeper Desktop - starting
echo   Folder: %CD%
echo ============================================
echo.

rem ---- 1. Node.js ----
where node >nul 2>nul
if errorlevel 1 goto no_node
for /f "delims=" %%v in ('node -v') do set NODEV=%%v
echo [ok] Node.js %NODEV%

rem ---- 2. Python ----
set PY=
where python >nul 2>nul && set PY=python
if not defined PY where py >nul 2>nul && set PY=py
if not defined PY goto no_python
for /f "delims=" %%v in ('%PY% --version 2^>^&1') do set PYV=%%v
echo [ok] %PYV%  (command: %PY%)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 goto old_python

rem ---- 3. Python packages ----
%PY% -c "import websockets, mss, requests, numpy, PIL, pyperclip" >nul 2>nul
if errorlevel 1 goto pip_install
echo [ok] Python packages
goto files

:pip_install
echo [..] Installing Python packages (one time)...
%PY% -m pip install -r backend\requirements.txt
if errorlevel 1 goto pip_failed
echo [ok] Python packages installed

:files
rem ---- 4. Model and persona files ----
if not exist "avatar\My_Shorekeeper_2.vrm" goto no_vrm
echo [ok] avatar\My_Shorekeeper_2.vrm
if not exist "Shorekeeper_Persona.txt" echo [!!] Shorekeeper_Persona.txt missing - she will have no persona
if not exist "My_blueprint.txt" echo [!!] My_blueprint.txt missing - copy it next to start.bat (optional)

rem ---- 5. Tell Electron which Python to start ----
if "%PY%"=="py" if not exist config.json (
  echo {"python_cmd": "py"}> config.json
  echo [ok] created config.json with python_cmd = py
)

rem ---- 6. JavaScript packages ----
if exist "node_modules\electron" if exist "node_modules\three" if exist "node_modules\@pixiv\three-vrm" goto check_electron
echo [..] Installing the app's JavaScript packages (one time, 1-3 minutes)...
call npm install
if errorlevel 1 goto npm_failed

:check_electron
rem Electron's graphics process dies with "GPU process isn't usable" when one of these DLLs is missing
rem (interrupted download, or antivirus quarantined it). Reinstall Electron once if so.
set MISSING=
for %%f in (electron.exe ffmpeg.dll libEGL.dll libGLESv2.dll d3dcompiler_47.dll vk_swiftshader.dll) do (
  if not exist "node_modules\electron\dist\%%f" set MISSING=%%f
)
if not defined MISSING goto electron_ok
if defined REPAIRED goto electron_broken
echo [!!] Electron is incomplete ^(missing %MISSING%^). Reinstalling Electron...
rmdir /s /q "node_modules\electron"
call npm install electron --no-save --force
call npm install
set REPAIRED=1
goto check_electron
:electron_ok
echo [ok] Electron files complete

rem ---- 7. Windows N editions lack the Media Feature Pack, which Electron's graphics process needs ----
if not exist "%SystemRoot%\System32\mfplat.dll" goto no_media
echo [ok] Windows media components

:run
echo.
echo [..] Starting Shorekeeper. Keep this window open while she runs; it shows her log.
echo      Look at the right edge of your screen. Logs: start.log and backend.log
echo.
set SHOREKEEPER_GPU_MODE=
if exist gpu_mode.txt set /p SHOREKEEPER_GPU_MODE=<gpu_mode.txt
:launch
if defined SHOREKEEPER_GPU_MODE echo [..] graphics workaround: %SHOREKEEPER_GPU_MODE%
rem show output live AND keep a copy in start.log
call npm start 2>&1 | powershell -NoProfile -Command "$input | Tee-Object -FilePath start.log"
set RC=0
findstr /c:"could not load the page" /c:"process gone" start.log >nul && set RC=1
findstr /c:"GPU process isn't usable" start.log >nul
if errorlevel 1 goto launched
set RC=1
rem graphics process crashed: try the next workaround and remember the one that works
if "%SHOREKEEPER_GPU_MODE%"=="" (set SHOREKEEPER_GPU_MODE=nosandbox& goto retry)
if "%SHOREKEEPER_GPU_MODE%"=="nosandbox" (set SHOREKEEPER_GPU_MODE=inprocess& goto retry)
del gpu_mode.txt >nul 2>nul
goto gpu_failed
:retry
echo.
echo [!!] Graphics process crashed. Retrying with workaround: %SHOREKEEPER_GPU_MODE%
> gpu_mode.txt echo %SHOREKEEPER_GPU_MODE%
goto launch
:launched
echo.
if not "%RC%"=="0" (
  echo [!!] Shorekeeper stopped with an error. The messages above and start.log show why.
) else (
  echo Shorekeeper closed.
)
goto end

:no_node
echo [!!] Node.js is not installed, or not on PATH.
echo      Install the LTS version from https://nodejs.org , then close this window and run start.bat again.
goto end
:no_python
echo [!!] Python was not found ^(tried "python" and "py"^).
echo      Install Python 3.10+ from https://python.org and tick "Add python.exe to PATH".
goto end
:old_python
echo [!!] "%PY%" did not run correctly. Either Python is older than 3.9, or "python" is only the Microsoft Store
echo      placeholder. Install Python 3.10+ from https://python.org (tick "Add python.exe to PATH"), or turn off
echo      Settings ^> Apps ^> Advanced app settings ^> App execution aliases ^> python.exe / python3.exe.
goto end
:pip_failed
echo [!!] pip install failed - see the messages above.
goto end
:no_vrm
echo [!!] Model not found. Put your model here:
echo      %CD%\avatar\My_Shorekeeper_2.vrm
goto end
:electron_broken
echo [!!] Electron is still missing %MISSING% after reinstalling.
echo      Your antivirus is probably removing it. Check its quarantine / protection history, restore the file,
echo      and add an exception for this folder:  %CD%
goto end
:no_media
echo [!!] Windows media components are missing (no mfplat.dll). You are probably on a Windows "N" edition.
echo      Electron cannot start its graphics without them. Fix (free, from Microsoft):
echo      Settings ^> Apps ^> Optional features ^> View features ^> search "Media Feature Pack" ^> install, then restart.
goto end
:gpu_failed
echo [!!] The graphics process still crashes with every workaround (Windows error: a DLL could not be found).
echo      1. Update your graphics driver from the NVIDIA / AMD / Intel website and restart.
echo      2. If you use antivirus with "exploit protection" / "application control", allow this folder:  %CD%
echo      3. Send the contents of start.log to Claude.
goto end
:npm_failed
echo [!!] npm install failed - see the messages above. Check your internet connection and try again.
goto end

:end
echo.
pause
