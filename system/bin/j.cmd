@echo off
rem a quick note into the inbox: j buy a servo   (also: j home, j today, j daily)
uv run --quiet --project "%~dp0..\.." python -X utf8 "%~dp0..\cli.py" j %*
