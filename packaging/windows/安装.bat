@echo off
chcp 65001 >nul
title easy-fpga
if exist "%~dp0python\python.exe" goto run
echo.
echo   请先把整个压缩包解压出来，再双击解压后文件夹里的 安装.bat
echo.
pause
exit /b 1
:run
"%~dp0python\python.exe" -X utf8 "%~dp0installer.py" install %*
