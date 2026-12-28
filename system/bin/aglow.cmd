@echo off
rem Aglow: the dashboard and all commands (aglow help)
uv run --quiet --project "%~dp0..\.." python -X utf8 "%~dp0..\cli.py" aglow %*
