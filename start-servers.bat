@echo off
REM Start both backend and frontend servers in parallel (Windows)

setlocal enabledelayedexpansion

REM Activate venv
if not exist ".venv" (
    echo Creating virtual environment...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

REM Check if backend .env is configured
if not exist "backend\.env" (
    echo Error: backend\.env not found. Please run setup.bat first.
    exit /b 1
)

echo === Starting Blue Pencil Servers ===
echo.
echo Backend will run on: http://127.0.0.1:8000
echo Frontend will run on: http://127.0.0.1:5173
echo.
echo Press Ctrl+C to stop both servers
echo.

REM Start backend server in a new window
cd backend
echo Starting backend server...
start "Blue Pencil Backend" cmd /k "python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --log-level debug"
cd ..

REM Start frontend server in a new window
cd frontend
echo Starting frontend server...
start "Blue Pencil Frontend" cmd /k "npm run dev"
cd ..

echo.
echo === Servers started in new windows ===
echo.
echo Open your browser to: http://127.0.0.1:5173
echo Backend API: http://127.0.0.1:8000
echo.
echo Close the command windows to stop the servers
echo.

pause
