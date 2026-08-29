@echo off
cd /d "%~dp0"
py -3 sai2_batch_export.py preview config.json --direction south --pose ArmStraightA --out _preview
pause
