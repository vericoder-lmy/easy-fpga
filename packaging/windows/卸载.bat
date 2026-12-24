@echo off
chcp 65001 >nul
title easy-fpga
"%~dp0python\python.exe" -X utf8 "%~dp0installer.py" uninstall %* & exit
