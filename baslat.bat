@echo off
chcp 65001 >nul
cd /d "%~dp0"
title HISSE - 7 ajan
where py >nul 2>nul
if %errorlevel%==0 (
  py bot.py
  goto son
)
where python >nul 2>nul
if %errorlevel%==0 (
  python bot.py
  goto son
)
echo.
echo  Python bulunamadi patron!
echo  python.org adresinden kur, kurarken "Add python.exe to PATH" kutusunu isaretle.
echo.
start "" https://www.python.org/downloads/
:son
pause
