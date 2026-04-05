@echo off
title System Monitor - Setup & Run
color 0B
echo.
echo   ============================================
echo        System Monitor - Windows Launcher
echo   ============================================
echo.
echo   [*] Checking system...
echo   [*] OS: Windows
echo   [*] PowerShell will handle everything automatically.
echo   [*] LibreHardwareMonitor downloads on first run (~6MB).
echo.
echo   TIP: For full sensor data (CPU temps, voltages, fans),
echo        right-click this file and choose "Run as Administrator".
echo.
echo   Starting monitor...
echo.
powershell.exe -ExecutionPolicy Bypass -NoProfile -File "%~dp0monitor-v2.ps1" %*
if %ERRORLEVEL% neq 0 (
    echo.
    echo   [!] Something went wrong. Make sure monitor-v2.ps1
    echo       is in the same folder as this file.
    echo.
    pause
)
