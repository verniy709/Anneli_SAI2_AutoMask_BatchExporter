@echo off
cd /d "%~dp0"
py -3 sai2_batch_export.py batch config.json --direction south --pose ArmStraightA --export --keep-temp
pause
