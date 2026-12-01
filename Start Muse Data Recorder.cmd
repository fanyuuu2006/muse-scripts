@echo off
setlocal DisableDelayedExpansion
set "ROOT=%~dp0"
set "VENV=%LOCALAPPDATA%\muse-data-recorder\py312-bf523"
if defined MUSE_RECORDER_VENV set "VENV=%MUSE_RECORDER_VENV%"

where py >nul 2>nul
if errorlevel 1 goto :python_missing
py -3.12 -c "import sys, tkinter; sys.exit(0 if sys.maxsize > 2**32 else 1)" >nul 2>nul
if errorlevel 1 goto :python_missing

set "MUSE_RECORDER_INSTALL_PATH=%VENV%"
py -3.12 -c "from pathlib import Path; import os,sys; sys.exit(0 if str(Path(os.environ['MUSE_RECORDER_INSTALL_PATH']).resolve()).isascii() else 1)"
if errorlevel 1 goto :non_ascii
set "PY=%VENV%\Scripts\python.exe"
if not exist "%PY%" (
    echo Preparing the Muse Data Recorder environment...
    py -3.12 -m venv "%VENV%"
    if errorlevel 1 goto :setup_error
)
"%PY%" -c "from importlib.metadata import version; import sys; sys.exit(0 if (version('brainflow'), version('numpy'), version('matplotlib')) == ('5.23.0', '2.5.3', '3.11.2') else 1)" >nul 2>nul
if errorlevel 1 (
    echo Installing recorder dependencies. Internet access is required for the first launch.
    "%PY%" -m pip install -r "%ROOT%requirements-recorder.txt"
    if errorlevel 1 goto :setup_error
)
"%PY%" -B "%ROOT%main.py"
if errorlevel 1 goto :setup_error
exit /b 0

:python_missing
echo Install 64-bit Python 3.12 from python.org with Tcl/Tk and the Python Launcher.
echo Then double-click this file again.
goto :setup_error

:non_ascii
echo The BrainFlow environment needs an ASCII-only path.
echo Set the MUSE_RECORDER_VENV user variable to a writable ASCII-only folder, then launch again.
goto :setup_error

:setup_error
echo See the "Muse Data Recorder" section of README.md for setup and recovery instructions.
pause
exit /b 1
