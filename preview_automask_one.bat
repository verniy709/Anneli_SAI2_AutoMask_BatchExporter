@echo off
cd /d "%~dp0"
py -3 auto_mask.py preview config.json --direction south --pose ArmStraightA --out _preview_auto_mask
pause
