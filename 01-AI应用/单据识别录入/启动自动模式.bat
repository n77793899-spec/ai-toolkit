@echo off
chcp 65001 >nul
title 单据识别录入 · 自动模式
set "PY=D:\anaconda3\envs\ai-app-dev\python.exe"
if not exist "%PY%" set "PY=python"
cd /d "%~dp0"

if not exist "收件箱" mkdir "收件箱"
if not exist "已处理" mkdir "已处理"
if not exist "输出" mkdir "输出"

echo ============================================
echo   单据识别录入 · 自动模式
echo.
echo   1. 把发票图片 / PDF 丢进「收件箱」
echo   2. 自动识别，结果出在「输出\汇总.xlsx」
echo   3. 原件自动移到「已处理」
echo   4. 关闭本窗口即停止
echo ============================================
echo   现在就打开收件箱：
start "" "收件箱"
echo.

"%PY%" watch.py

echo.
echo 已停止。
pause
