@echo off
title Game Lock
cd /d "%~dp0"
python app\main.py launch %*
if errorlevel 1 pause
