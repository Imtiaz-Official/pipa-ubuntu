@echo off
setlocal
title Pipa Dual-Boot Installer (Xiaomi Pad 6)
cd /d "%~dp0"

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 "%~dp0pipa-dualboot.py" %*
    goto :done
)

where python >nul 2>&1
if %errorlevel%==0 (
    python "%~dp0pipa-dualboot.py" %*
    goto :done
)

echo.
echo [ERROR] Python 3 was not found on this PC.
echo Please install Python 3 from https://www.python.org/downloads/ (check "Add Python to PATH")
echo and double-click install-dualboot.bat again.
echo.
pause
exit /b 1

:done
if %errorlevel% neq 0 (
    echo.
    echo Installer exited with error code %errorlevel%.
    pause
)
endlocal
