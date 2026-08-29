@echo off
cd /d "%~dp0"
py -3 auto_mask.py batch config.json --direction south --pose ArmStraightA --export --keep-temp
pause
