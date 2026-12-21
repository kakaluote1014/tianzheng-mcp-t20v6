r"""Live test helper for the in-process .NET bridge (TzBridgeAutoCAD2020.dll).

Usage (from normal PowerShell after `_NETLOAD`ing dist/TzBridgeAutoCAD2020.dll in AutoCAD 2020):
    .\launch.cmd doctor
    python -X utf8 tools\probe_native.py inspect
    python -X utf8 tools\probe_native.py wall-smoke
"""
import argparse
import json
import os
from pathlib import Path
import site
import sys
import time

PROJECT = Path(__file__).resolve().parent.parent
LOCAL_SITE = PROJECT / '.venv' / 'Lib' / 'site-packages'
if LOCAL_SITE.is_dir():
    site.addsitedir(str(LOCAL_SITE))
sys.path.insert(0, str(PROJECT))

OUT_DIR = PROJECT / '_tmp'
OUT_DIR.mkdir(parents=True, exist_ok=True)


def cmd_inspect():
    from tz_mcp.native_cad import NativeBridgeClient
    client = NativeBridgeClient()
    out = {
        'hello': client.call('hello'),
        'state': client.call('state'),
        'entities': client.call('entities', {'includeDxf': True}),
    }
    path = OUT_DIR / 'native_inspect.json'
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    summary = {
        'bridge': out['hello'].get('bridge'),
        'pid': out['hello'].get('pid'),
        'hwnd': out['hello'].get('hwnd'),
        'tianzhengLoaded': out['hello'].get('tianzhengLoaded'),
        'activePath': out['state'].get('fullPath'),
        'entityCount': len(out['entities'].get('entities', [])),
        'saved': str(path),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_wall_smoke():
    from tz_mcp.store import Store
    from tz_mcp.worker import run as worker_run

    state_dir = OUT_DIR / 'native_state'
    state_dir.mkdir(parents=True, exist_ok=True)
    os.environ['TZ_STATE'] = str(state_dir)
    os.environ['TZ_BACKEND'] = 'native_bridge'

    stamp = time.strftime('%Y%m%d-%H%M%S')
    dwg = PROJECT / 'outputs' / f'native-wall-{stamp}.dwg'
    recipe = {
        'operation_id': f'native-wall-{stamp}',
        'steps': [
            {'id': 'doc', 'op': 'document.new', 'args': {'path': dwg.as_posix()}, 'timeout_s': 60, 'bind': 'doc'},
            {'id': 'w1', 'op': 'wall.create', 'args': {'start': [0, 0], 'end': [4000, 0], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w1'},
            {'id': 'get_w1', 'op': 'entity.get', 'args': {'handle': {'$ref': 'w1.handles.0'}, 'document_id': {'$ref': 'w1.document_id'}}, 'bind': 'w1_info'},
            {'id': 'save', 'op': 'document.save', 'args': {}, 'timeout_s': 30},
            {'id': 'reopen', 'op': 'document.reopen', 'args': {}, 'timeout_s': 60},
            {'id': 'verify', 'op': 'entity.verify', 'args': {'handles': {'$ref': 'w1.handles'}, 'object_name': 'TDbWall', 'document_id': {'$ref': 'w1.document_id'}}},
            {'id': 'close', 'op': 'document.close', 'args': {}, 'timeout_s': 30},
            {'id': 'list', 'op': 'document.list', 'args': {'path': dwg.as_posix(), 'limit': 20}},
            {'id': 'readback', 'op': 'document.readback', 'args': {'path': dwg.as_posix(), 'handles': {'$ref': 'w1.handles'}}},
        ],
    }

    s = Store(state_dir / 'queue.sqlite3')
    job_id = s.submit(recipe)
    worker_run(s, once=True)
    status = s.get(job_id)

    path = OUT_DIR / 'native_wall_smoke.json'
    path.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({
        'job_id': job_id,
        'state': status['state'],
        'error': status['error'],
        'steps': [(r['id'], r['state']) for r in status.get('results', [])],
        'saved': str(path),
    }, ensure_ascii=False, indent=2))


def cmd_multi_smoke():
    import shutil
    from tz_mcp.native_cad import NativeBridgeClient
    from tz_mcp.store import Store
    from tz_mcp.worker import run as worker_run

    hello = NativeBridgeClient().call('hello')
    print('BRIDGE:', hello.get('bridge'), hello.get('version'), 'pid=', hello.get('pid'), 'tz=', hello.get('tianzhengLoaded'))

    state_dir = OUT_DIR / 'native_state_v02'
    if state_dir.exists():
        shutil.rmtree(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    os.environ['TZ_STATE'] = str(state_dir)
    os.environ['TZ_BACKEND'] = 'native_bridge'

    stamp = time.strftime('%Y%m%d-%H%M%S')
    dwg = PROJECT / 'outputs' / f'native-v02-{stamp}.dwg'
    recipe = {
        'operation_id': f'native-v02-{stamp}',
        'steps': [
            {'id': 'doc', 'op': 'document.new', 'args': {'path': dwg.as_posix()}, 'timeout_s': 60, 'bind': 'doc'},
            {'id': 'w1', 'op': 'wall.create', 'args': {'start': [0, 0], 'end': [6000, 0], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w1'},
            {'id': 'w2', 'op': 'wall.create', 'args': {'start': [6000, 0], 'end': [6000, 4500], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w2'},
            {'id': 'w3', 'op': 'wall.create', 'args': {'start': [6000, 4500], 'end': [0, 4500], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w3'},
            {'id': 'w4', 'op': 'wall.create', 'args': {'start': [0, 4500], 'end': [0, 0], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w4'},
            {'id': 'find_w1', 'op': 'wall.find', 'args': {'point': [3000, 0]}, 'bind': 'found_w1'},
            {'id': 'pl1', 'op': 'polyline.create', 'args': {'points': [[500, 500], [1500, 500], [1500, 1500], [500, 1500]], 'closed': True}, 'bind': 'pl1'},
            {'id': 'txt1', 'op': 'annotation.text', 'args': {'text': 'Room-A 6000x4500', 'point': [2500, 2200], 'height': 300}, 'bind': 'txt1'},
            {'id': 'slab1', 'op': 'slab.create', 'args': {'boundary': [[0, 0], [6000, 0], [6000, 4500], [0, 4500]], 'holes': [[[4000, 2500], [5200, 2500], [5200, 3700], [4000, 3700]]], 'thickness': 120}, 'timeout_s': 45, 'bind': 'slab1'},
            {'id': 'stair1', 'op': 'stair.rect_create', 'args': {'point': [8000, 0], 'height': 3000, 'steps': 18, 'step_width': 260, 'width': 1100}, 'timeout_s': 45, 'bind': 'stair1'},
            {'id': 'save', 'op': 'document.save', 'args': {}, 'timeout_s': 30},
            {'id': 'reopen', 'op': 'document.reopen', 'args': {}, 'timeout_s': 60},
            {'id': 'verify', 'op': 'entity.verify', 'args': {'handles': {'$ref': 'w1.handles'}, 'object_name': 'TDbWall', 'document_id': {'$ref': 'w1.document_id'}}},
            {'id': 'close', 'op': 'document.close', 'args': {}, 'timeout_s': 30},
            {'id': 'list', 'op': 'document.list', 'args': {'path': dwg.as_posix(), 'limit': 20}},
            {'id': 'readback', 'op': 'document.readback', 'args': {'path': dwg.as_posix(), 'handles': {'$ref': 'w1.handles'}}},
        ],
    }
    s = Store(state_dir / 'queue.sqlite3')
    jid = s.submit(recipe)
    worker_run(s, once=True)
    st = s.get(jid)
    path = OUT_DIR / 'native_v02_smoke.json'
    path.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding='utf-8')
    print('JOB_STATE:', st['state'], 'ERROR:', st['error'])
    for r in st['results']:
        res = r.get('result') or {}
        info = res.get('handles') or res.get('matched_count') or res.get('closed') or r.get('error')
        print(f"  {r['id']:10s} {r['op']:18s} {r['state']:15s} {info}")
    print('SAVED:', path)


def cmd_panel_smoke():
    """Run from a normal desktop PowerShell (non-isolated UI) to verify panel-driven T20 V6 ops."""
    import shutil
    from tz_mcp.store import Store
    from tz_mcp.worker import run as worker_run

    state_dir = OUT_DIR / 'native_state_panel'
    if state_dir.exists():
        shutil.rmtree(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    os.environ['TZ_STATE'] = str(state_dir)
    os.environ['TZ_BACKEND'] = 'native_bridge'

    stamp = time.strftime('%Y%m%d-%H%M%S')
    dwg = PROJECT / 'outputs' / f'native-panel-{stamp}.dwg'
    recipe = {
        'operation_id': f'native-panel-{stamp}',
        'steps': [
            {'id': 'doc', 'op': 'document.new', 'args': {'path': dwg.as_posix()}, 'timeout_s': 60, 'bind': 'doc'},
            {'id': 'w1', 'op': 'wall.create', 'args': {'start': [0, 0], 'end': [6000, 0], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w1'},
            {'id': 'w3', 'op': 'wall.create', 'args': {'start': [6000, 4500], 'end': [0, 4500], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w3'},
            {'id': 'col1', 'op': 'column.create', 'args': {'point': [3000, 2200], 'width': 700, 'depth': 500, 'height': 3200}, 'timeout_s': 60, 'bind': 'col1'},
            {'id': 'col_mv', 'op': 'column.move', 'args': {'document_id': {'$ref': 'col1.document_id'}, 'handle': {'$ref': 'col1.handles.0'}, 'delta': [500, 0]}, 'timeout_s': 45},
            {'id': 'door1', 'op': 'opening.create', 'args': {'host': {'handle': {'$ref': 'w1.handles.0'}, 'document_id': {'$ref': 'w1.document_id'}}, 'point': [1800, 0], 'kind': '普通门', 'subkind': '普通门', 'width': 900, 'height': 2100}, 'timeout_s': 60, 'bind': 'door1'},
            {'id': 'door_mv', 'op': 'opening.move', 'args': {'document_id': {'$ref': 'door1.document_id'}, 'handle': {'$ref': 'door1.handles.0'}, 'delta': [600, 0]}, 'timeout_s': 45},
            {'id': 'win1', 'op': 'opening.create', 'args': {'host': {'handle': {'$ref': 'w3.handles.0'}, 'document_id': {'$ref': 'w3.document_id'}}, 'point': [3000, 4500], 'kind': '普通窗', 'subkind': '普通窗', 'width': 1200, 'height': 1500, 'sill': 900}, 'timeout_s': 60, 'bind': 'win1'},
            {'id': 'split1', 'op': 'wall.split', 'args': {'path': dwg.as_posix(), 'document_id': {'$ref': 'w1.document_id'}, 'handle': {'$ref': 'w1.handles.0'}, 'point': [4500, 0]}, 'timeout_s': 60, 'bind': 'split1'},
            {'id': 'save', 'op': 'document.save', 'args': {}, 'timeout_s': 30},
            {'id': 'reopen', 'op': 'document.reopen', 'args': {}, 'timeout_s': 60},
            {'id': 'close', 'op': 'document.close', 'args': {}, 'timeout_s': 30},
            {'id': 'list', 'op': 'document.list', 'args': {'path': dwg.as_posix(), 'limit': 20}},
        ],
    }
    s = Store(state_dir / 'queue.sqlite3')
    jid = s.submit(recipe)
    worker_run(s, once=True)
    st = s.get(jid)
    path = OUT_DIR / 'native_panel_smoke.json'
    path.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding='utf-8')
    print('JOB_STATE:', st['state'], 'ERROR:', st['error'])
    for r in st['results']:
        res = r.get('result') or {}
        info = res.get('handles') or res.get('matched_count') or res.get('closed') or r.get('error')
        print(f"  {r['id']:10s} {r['op']:18s} {r['state']:15s} {info}")
    print('SAVED:', path)


def cmd_panel_dump():
    """Open TGColumn / TGDOOR / TGWINDOW one by one from desktop PowerShell, dump #32770 controls, then ESC."""
    from tz_mcp.input_bridge import NativeInput
    from tz_mcp.native_cad import NativeBridgeClient
    from tz_mcp import panel as pm

    c = NativeBridgeClient()
    hello = c.call('hello')
    pid, hwnd = int(hello['pid']), int(hello['hwnd'])
    backend = NativeInput()
    u = backend.u
    vrect = pm.viewport(u, hwnd, pid)
    dumped = {}
    for cmd in ('TGColumn', 'TGDOOR', 'TGWINDOW'):
        for _ in range(3):
            if not pm.panels(u, pid):
                break
            backend.esc(2)
            pm._wait(lambda: not pm.panels(u, pid), 2.0)
        pm._type_command(backend, pid, hwnd, vrect, cmd)
        p = pm._wait(lambda: next(iter(pm.panels(u, pid)), None), 8.0)
        entry = {'panel_hwnd': p, 'controls': []}
        if p:
            entry['title'] = pm.title(u, p)
            entry['rect'] = list(pm.rect(u, p))
            for ch in pm.children(u, p):
                if not pm.visible(u, ch):
                    continue
                cls = pm.class_name(u, ch)
                if cls in ('#32770', 'Edit', 'Static', 'ComboBox', 'Button'):
                    r = pm.rect(u, ch)
                    entry['controls'].append({
                        'hwnd': ch, 'class': cls, 'title': pm.title(u, ch),
                        'text': pm.text_of(u, ch), 'rect': list(r),
                        'w': r[2] - r[0], 'h': r[3] - r[1],
                    })
        dumped[cmd] = entry
        for _ in range(3):
            if not pm.panels(u, pid):
                break
            backend.esc(2)
            pm._wait(lambda: not pm.panels(u, pid), 2.0)
    path = OUT_DIR / 'native_panel_dump.json'
    path.write_text(json.dumps(dumped, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: {'panel': v['panel_hwnd'], 'n_controls': len(v['controls'])} for k, v in dumped.items()}, ensure_ascii=False, indent=2))
    print('SAVED:', path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('mode', choices=['inspect', 'wall-smoke', 'multi-smoke', 'panel-smoke', 'panel-dump'])
    args = p.parse_args()
    if args.mode == 'inspect':
        cmd_inspect()
    elif args.mode == 'wall-smoke':
        cmd_wall_smoke()
    elif args.mode == 'multi-smoke':
        cmd_multi_smoke()
    elif args.mode == 'panel-dump':
        cmd_panel_dump()
    else:
        cmd_panel_smoke()


if __name__ == '__main__':
    main()
