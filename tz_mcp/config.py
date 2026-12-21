"""Local environment configuration for AutoCAD / Tianzheng adaptation.

Precedence: environment variables > local.config.json > defaults.
"""
import json
import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
CONFIG_FILE = Path(os.environ.get('TZ_CONFIG') or (PROJECT / 'local.config.json'))


def _load_file():
    if CONFIG_FILE.is_file():
        return json.loads(CONFIG_FILE.read_text(encoding='utf-8-sig'))
    return {}


_CFG = _load_file()


def _str(env_key, cfg_key, default):
    val = os.environ.get(env_key)
    if val is not None and val.strip():
        return val.strip()
    raw = _CFG.get(cfg_key)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return default


def _path(env_key, cfg_key, default):
    return Path(_str(env_key, cfg_key, str(default)))


def _int(env_key, cfg_key, default):
    val = os.environ.get(env_key)
    if val is not None and val.strip():
        return int(val.strip())
    raw = _CFG.get(cfg_key)
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return default


BACKEND = _str('TZ_BACKEND', 'backend', 'native_bridge').lower()
BRIDGE_HOST = _str('TZ_BRIDGE_HOST', 'bridge_host', '127.0.0.1')
BRIDGE_PORT = _int('TZ_BRIDGE_PORT', 'bridge_port', 8210)
PROGID = _str('TZ_PROGID', 'progid', 'AutoCAD.Application.23.1')
ACAD_EXE = _path('TZ_ACAD_EXE', 'acad_executable', 'D:/cad2020/AutoCAD 2020/acad.exe')
TIANZHENG_ROOT = _path('TZ_TIANZHENG_ROOT', 'tianzheng_root', 'D:/603')
TIANZHENG_SYS = _path('TZ_TIANZHENG_SYS', 'tianzheng_sys', TIANZHENG_ROOT / 'SYS')
TEMPLATE = _path('TZ_TEMPLATE', 'template_dwt', TIANZHENG_ROOT / 'sys23x64' / 'ACAD.DWT')
ROOT = _path('TZ_ROOT', 'workspace_root', PROJECT)
OUTPUTS = _path('TZ_OUTPUTS', 'outputs_dir', ROOT / 'outputs')


def summary():
    return {
        'config_file': str(CONFIG_FILE),
        'config_file_exists': CONFIG_FILE.is_file(),
        'backend': BACKEND,
        'bridge_host': BRIDGE_HOST,
        'bridge_port': BRIDGE_PORT,
        'progid': PROGID,
        'acad_executable': str(ACAD_EXE),
        'tianzheng_root': str(TIANZHENG_ROOT),
        'tianzheng_sys': str(TIANZHENG_SYS),
        'template_dwt': str(TEMPLATE),
        'workspace_root': str(ROOT),
        'outputs_dir': str(OUTPUTS),
    }
