@echo off
rem the local AI from any terminal (qwen help)
uv run --quiet --project "%~dp0..\.." python -X utf8 "%~dp0..\cli.py" qwen %*
