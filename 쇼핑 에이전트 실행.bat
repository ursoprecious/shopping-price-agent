@echo off
rem 더블클릭으로 웹 화면 켜기 - http://127.0.0.1:8826 이 열립니다.
rem 오류로 꺼지면(errorlevel 1) 창을 닫지 않고 멈춰서 오류 글을 읽을 수 있게 합니다.
chcp 65001 >nul
cd /d "%~dp0"
python app.py
if errorlevel 1 pause
