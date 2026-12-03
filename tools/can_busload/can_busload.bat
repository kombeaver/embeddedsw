@echo off
REM Drag and drop Excel/CSV/DBC files onto this file to create a bus load report.
python "%~dp0can_busload.py" analyze %*
pause
