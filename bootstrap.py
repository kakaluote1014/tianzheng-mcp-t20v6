"""Entry point for running tz_mcp with a direct (non-stub) Python interpreter.

Automatically adds the local project `.venv/Lib/site-packages` (so dependencies
stay isolated without going through Windows venvlauncher.exe, which spawns a
second process and changes the child PID). Extra paths can be appended via
TZ_EXTRA_SITE (semicolon-separated).
"""
import os
from pathlib import Path
import runpy
import site

_PROJECT = Path(__file__).resolve().parent
_LOCAL_SITE = _PROJECT / '.venv' / 'Lib' / 'site-packages'
if _LOCAL_SITE.is_dir():
    site.addsitedir(str(_LOCAL_SITE))

extra = os.environ.get('TZ_EXTRA_SITE', '')
for entry in (p.strip() for p in extra.split(';') if p.strip()):
    site.addsitedir(entry)

runpy.run_module('tz_mcp', run_name='__main__')
