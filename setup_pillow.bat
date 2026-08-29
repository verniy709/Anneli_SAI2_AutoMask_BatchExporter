@echo off
cd /d "%~dp0"
echo Installing/updating Pillow for Python 3...
py -3 -m pip install --upgrade pillow
pause
