@echo off
title 趨勢股挑選工具（TW-4D-Tracker）
chcp 65001 >nul
cd /d "%~dp0"
echo 正在啟動「趨勢股挑選工具」...
python run_ui.py
if errorlevel 1 pause
