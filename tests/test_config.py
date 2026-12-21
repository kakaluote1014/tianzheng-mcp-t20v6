import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from tz_mcp import config


class ConfigTests(unittest.TestCase):
    def _snapshot_with(self, env_updates):
        saved = {}
        keys = ('TZ_CONFIG', 'TZ_PROGID', 'TZ_ACAD_EXE', 'TZ_TIANZHENG_ROOT',
                'TZ_TIANZHENG_SYS', 'TZ_TEMPLATE', 'TZ_ROOT', 'TZ_OUTPUTS')
        for k in keys:
            saved[k] = os.environ.get(k)
            os.environ.pop(k, None)
        for k, v in env_updates.items():
            os.environ[k] = v
        try:
            mod = importlib.reload(config)
            return {
                'PROGID': mod.PROGID,
                'TEMPLATE': mod.TEMPLATE,
                'OUTPUTS': mod.OUTPUTS,
                'ROOT': mod.ROOT,
            }
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            importlib.reload(config)

    def test_file_config_and_env_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'local.config.json'
            cfg.write_text(json.dumps({
                'progid': 'AutoCAD.Application.23.1',
                'tianzheng_root': 'D:/603',
                'template_dwt': 'D:/603/sys23x64/ACAD.DWT',
                'workspace_root': tmp,
                'outputs_dir': str(Path(tmp) / 'out'),
            }), encoding='utf-8')
            snap = self._snapshot_with({
                'TZ_CONFIG': str(cfg),
                'TZ_PROGID': 'AutoCAD.Application.24.3',
            })
            self.assertEqual('AutoCAD.Application.24.3', snap['PROGID'])
            self.assertEqual(Path('D:/603/sys23x64/ACAD.DWT'), snap['TEMPLATE'])
            self.assertEqual(Path(tmp) / 'out', snap['OUTPUTS'])


if __name__ == '__main__':
    unittest.main()
