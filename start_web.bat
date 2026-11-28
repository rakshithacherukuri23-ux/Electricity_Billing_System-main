@echo off
setlocal enabledelayedexpansion
title Voltaic Utilities - Fullstack Server (Backend + Frontend)
cd /d "%~dp0"

where python >nul 2>&1
if %errorlevel% equ 0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>&1
    if %errorlevel% equ 0 (
        set "PY_CMD=py"
    ) else (
        echo.
        echo [ERROR] Python is not found in your system PATH.
        echo Please ensure Python 3 is installed.
        echo.
        pause
        exit /b 1
    )
)

cls
echo ========================================================================
echo   ELECTRICITY BILL CALCULATION SYSTEM (FULLSTACK WEB PLATFORM)
echo   Specification: Read unit consumption tiers from a file or user input,
echo                  apply commercial vs. domestic rates, and generate invoices.
echo ========================================================================
echo.
echo Launching Backend REST API Server and opening Web Frontend...
echo Server URL: http://127.0.0.1:5000
echo Localhost : http://localhost:5000
echo.
echo >> Keep this terminal window open while using the web app.
echo >> Press Ctrl+C in this terminal to stop the server.
echo ========================================================================
echo.

%PY_CMD% billing_system.py --web
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Web server stopped or encountered an issue.
    pause
)
