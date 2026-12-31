@echo off
chcp 65001 >nul
title 单据识别录入 · 网页版
set "PY=D:\anaconda3\envs\ai-app-dev\python.exe"
if not exist "%PY%" set "PY=python"
cd /d "%~dp0"

echo ============================================
echo   单据识别录入 · 网页版
echo   地址： http://127.0.0.1:8000
echo   关闭本窗口即停止服务
echo ============================================
echo.

"%PY%" app.py

echo.
echo 服务已停止。
pause
