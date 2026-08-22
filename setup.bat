@echo off
REM Setup script for Blue Pencil development environment (Windows)

setlocal enabledelayedexpansion

echo === Blue Pencil Development Setup ===
echo.

REM Check for Python
python --version >nul 2>&1
if errorlevel 1 (
    echo Error: Python is not installed or not in PATH
    exit /b 1
)

for /f "tokens=*" %%i in ('python --version') do set PYTHON_VERSION=%%i
echo OK Python found: %PYTHON_VERSION%

REM Create/activate venv
if not exist ".venv" (
    echo Creating virtual environment...
    python -m venv .venv
)

echo Activating virtual environment...
call .venv\Scripts\activate.bat

REM Install backend dependencies
echo.
echo Installing backend dependencies...
cd backend
python -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo Error: Failed to install backend dependencies
    exit /b 1
)
cd ..

echo OK Backend dependencies installed

REM Install frontend dependencies
echo.
echo Installing frontend dependencies...
cd frontend
call npm install
if errorlevel 1 (
    echo Error: Failed to install frontend dependencies
    exit /b 1
)
cd ..

echo OK Frontend dependencies installed

REM Check for .env file
if not exist "backend\.env" (
    echo.
    echo ! No .env file found. Copying from .env.example...
    copy backend\.env.example backend\.env
    echo Please update backend\.env with your configuration
)

echo.
echo === Setup Complete ===
echo.
echo Next steps:
echo   1. Update backend\.env with your OpenRouter API key and MongoDB URI
echo   2. Run: start-servers.bat
echo.

