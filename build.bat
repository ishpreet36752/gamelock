@echo off
rem Builds dist\GameLock\GameLock.exe. Python is not needed to run the result.
title Build Game Lock
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller || goto :fail
python -m PyInstaller --noconfirm --clean GameLock.spec || goto :fail
echo.
echo Built: %~dp0dist\GameLock\GameLock.exe
pause
exit /b 0
:fail
echo Build failed.
pause
exit /b 1
