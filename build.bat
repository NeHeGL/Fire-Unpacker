@echo off
rem build.bat - builds the Release version of Fire Unpacker: dist\Fire Unpacker.exe
rem Uses Python 3.13 or newer from the PATH (offers to install Python with winget when it is missing).
rem The GitHub "Release" workflow runs this same script, then zips the .exe with README.md and app_image.jpg.
setlocal
cd /d "%~dp0"

rem -- Python: use the one on the PATH; if there is none, offer to install it with winget --
set "PYBASE=python"
python -c "import sys" >nul 2>&1
if errorlevel 1 (
    if defined CI goto :fail
    echo Python was not found on the PATH.
    choice /m "Install Python 3.12 now with winget"
    if errorlevel 2 goto :fail
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    set "PYBASE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)

rem -- the build's own virtual environment (.venv); a broken one is rebuilt --
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" (
    "%PY%" -m pip --version >nul 2>&1
    if errorlevel 1 (
        echo The existing .venv is broken; rebuilding it...
        rmdir /s /q .venv
    )
)
if not exist "%PY%" (
    if exist .venv rmdir /s /q .venv
    echo Creating the virtual environment ^(.venv^)...
    "%PYBASE%" -m venv .venv
    if errorlevel 1 goto :fail
)

echo Installing the build requirements...
"%PY%" -m pip install --quiet --upgrade pip
"%PY%" -m pip install --quiet -r requirements.txt pyinstaller
if errorlevel 1 goto :fail

echo Building dist\Fire Unpacker.exe...
"%PY%" -m PyInstaller "Fire Unpacker.spec" --noconfirm --clean
if errorlevel 1 goto :fail

echo.
echo Done: %cd%\dist\Fire Unpacker.exe
if not defined CI pause
exit /b 0

:fail
echo.
echo Build failed - see the messages above.
if not defined CI pause
exit /b 1
