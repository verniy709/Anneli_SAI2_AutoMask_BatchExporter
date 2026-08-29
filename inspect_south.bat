@echo off
cd /d "%~dp0"
py -3 sai2_batch_export.py inspect sources\south.sai2
pause
