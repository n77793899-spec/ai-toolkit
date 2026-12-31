@echo off
chcp 65001 >nul
title 单据识别录入 · 守护模式
set "PY=D:\anaconda3\envs\ai-app-dev\python.exe"
if not exist "%PY%" set "PY=python"
cd /d "%~dp0"

echo ============================================
echo   单据识别录入 · 守护模式
echo   地址： http://127.0.0.1:8000
echo   服务异常退出会自动重启
echo   关闭本窗口即彻底停止
echo ============================================
echo.

:loop
"%PY%" app.py
echo.
echo [%date% %time%] 服务已退出，3 秒后自动重启...
timeout /t 3 /nobreak >nul
goto loop
