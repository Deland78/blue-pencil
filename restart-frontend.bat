@echo off
REM Force clean restart of frontend with Tailwind

echo === Restarting Frontend with Fresh Build ===
echo.

cd frontend

echo Stopping any running Vite processes...
taskkill /F /IM node.exe 2>nul

echo.
echo Clearing Vite cache...
if exist node_modules\.vite (
    rmdir /S /Q node_modules\.vite
    echo Cache cleared
) else (
    echo No cache found
)

echo.
echo Starting fresh dev server...
echo.
echo IMPORTANT: After server starts, press Ctrl+Shift+R in your browser!
echo.

npm run dev

cd ..
