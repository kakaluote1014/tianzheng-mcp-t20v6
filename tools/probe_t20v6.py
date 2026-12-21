"""Read-only + smoke probe for AutoCAD 2020 + Tianzheng T20 V6.0.

Run this from a normal interactive Windows PowerShell terminal (outside any
UI-isolated sandbox) while AutoCAD 2020 + Tianzheng T20 V6 is open.
"""
import argparse
import ctypes
from ctypes import wintypes as W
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


def _u():
    return ctypes.WinDLL('user32', use_last_error=True)


def _class_name(u, h):
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(W.HWND(h), buf, 256)
    return buf.value


def _title(u, h):
    buf = ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(W.HWND(h), buf, 256)
    return buf.value


def _text_of(u, h):
    buf = ctypes.create_unicode_buffer(128)
    u.SendMessageW(W.HWND(h), 0x000D, 128, buf)
    return buf.value


def _rect(u, h):
    r = W.RECT()
    u.GetWindowRect(W.HWND(h), ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def _pid_of(u, h):
    pid = W.DWORD()
    u.GetWindowThreadProcessId(W.HWND(h), ctypes.byref(pid))
    return int(pid.value)


def _enum_top_windows(u, target_pid=None):
    out = []
    cb = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def visit(h, _):
        pid = _pid_of(u, h)
        if target_pid is not None and pid != target_pid:
            return True
        out.append(int(h))
        return True

    u.EnumWindows(cb(visit), 0)
    return out


def _enum_children(u, parent):
    out = []
    cb = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def visit(h, _):
        out.append(int(h))
        return True

    u.EnumChildWindows(W.HWND(parent), cb(visit), 0)
    return out


def probe_doctor():
    from tz_mcp import cad, config
    import pythoncom
    import win32com.client

    u = _u()
    pids = cad.autocad_window_pids()
    result = {
        'config': config.summary(),
        'autocad_window_pids': pids,
        'com': {},
        'top_windows': [],
        'view_children': [],
        'control_bars': [],
        'menu_buttons_sample': [],
    }

    # Always inspect window hierarchy first (even if COM is blocked by a modal/dialog)
    if pids:
        pid0 = pids[0]
        main_hwnd = None
        for h in _enum_top_windows(u, pid0):
            if u.IsWindowVisible(W.HWND(h)):
                cls = _class_name(u, h)
                tit = _title(u, h)
                enabled = bool(u.IsWindowEnabled(W.HWND(h)))
                iconic = bool(u.IsIconic(W.HWND(h)))
                info = {
                    'hwnd': h, 'class': cls, 'title': tit,
                    'enabled': enabled, 'iconic': iconic, 'rect': _rect(u, h),
                }
                result['top_windows'].append(info)
                if cls.startswith('AfxMDIFrame') and main_hwnd is None:
                    main_hwnd = h
        if main_hwnd:
            mdi_hwnd = None
            for ch in _enum_children(u, main_hwnd):
                if not u.IsWindowVisible(W.HWND(ch)):
                    continue
                cls = _class_name(u, ch)
                tit = _title(u, ch)
                if cls == 'MDIClient' and mdi_hwnd is None:
                    mdi_hwnd = ch
                if any(k in cls for k in ('FLIP_MODE_VIEW', 'ACADDM_CHILD', 'MDIClient', 'AfxFrameOrView')):
                    result['view_children'].append({
                        'hwnd': ch, 'class': cls, 'title': tit, 'rect': _rect(u, ch)
                    })
                if cls.startswith('AfxControlBar'):
                    result['control_bars'].append({
                        'hwnd': ch, 'class': cls, 'title': tit, 'rect': _rect(u, ch)
                    })
                if 'Button' in cls:
                    txt = _text_of(u, ch).strip()
                    if txt and len(result['menu_buttons_sample']) < 60:
                        result['menu_buttons_sample'].append({'hwnd': ch, 'class': cls, 'text': txt})
            if mdi_hwnd:
                mdi_kids = []
                for ch in _enum_children(u, mdi_hwnd):
                    if u.IsWindowVisible(W.HWND(ch)):
                        mdi_kids.append({
                            'hwnd': ch, 'class': _class_name(u, ch),
                            'title': _title(u, ch), 'rect': _rect(u, ch),
                        })
                result['mdi_visible_children'] = mdi_kids

    pythoncom.CoInitialize()
    for progid in (config.PROGID, 'AutoCAD.Application.23', 'AutoCAD.Application'):
        entry = {'progid': progid}
        try:
            raw = win32com.client.GetActiveObject(progid)
            entry['get_active_object'] = 'OK'
            entry['raw_type'] = repr(type(raw))
            ole = raw._oleobj_

            # 1) Test late-bound GetIDsOfNames & Invoke with LCID=0, 1024 (USER_DEFAULT), 2052 (zh-CN)
            lcid_probe = {}
            for lcid in (0, 1024, 2052):
                lp = {}
                for member in ('HWND', 'Version', 'Name', 'Documents', 'ActiveDocument', 'ListArx'):
                    try:
                        dispid = ole.GetIDsOfNames(lcid, member)
                        lp[member] = {'dispid': dispid}
                        if member in ('HWND', 'Version', 'Name'):
                            val = ole.Invoke(dispid, lcid, pythoncom.DISPATCH_PROPERTYGET, 1)
                            lp[member]['value'] = val
                        elif member == 'ListArx':
                            arx = [str(x) for x in list(ole.Invoke(dispid, lcid, pythoncom.DISPATCH_METHOD, 1))]
                            lp[member]['arx_total'] = len(arx)
                            lp[member]['tianzheng_loaded_by_tch'] = any('tch' in x.lower() for x in arx)
                            lp[member]['arx_tch_matches'] = [
                                x for x in arx if any(k in x.lower() for k in ('tch', 'tarch', 'tg', 't20'))
                            ]
                    except Exception as exc:
                        lp[member] = {'error': repr(exc), 'hresult': getattr(exc, 'hresult', None)}
                lcid_probe[str(lcid)] = lp
            entry['lcid_probe'] = lcid_probe

            # 2) Test early-bound wrapper from registered zh-CN TypeLib (lcid=2052)
            early_out = {}
            try:
                mod = win32com.client.gencache.EnsureModule(
                    '{E2077CF2-3573-4E66-B1DC-01118675056D}', 2052, 1, 0)
                typed_app = mod.IAcadApplication(ole)
                early_out['HWND'] = int(typed_app.HWND)
                early_out['Version'] = str(typed_app.Version)
                early_out['Name'] = str(typed_app.Name)
                arx = [str(x) for x in list(typed_app.ListArx())]
                early_out['arx_total'] = len(arx)
                early_out['tianzheng_loaded_by_tch'] = any('tch' in x.lower() for x in arx)
                early_out['arx_tch_matches'] = [
                    x for x in arx if any(k in x.lower() for k in ('tch', 'tarch', 'tg', 't20'))
                ]
                early_out['document_count'] = int(typed_app.Documents.Count)
                if early_out['document_count']:
                    early_out['active_document'] = str(typed_app.ActiveDocument.Name)
            except Exception as exc:
                early_out['error'] = repr(exc)
                early_out['hresult'] = getattr(exc, 'hresult', None)
            entry['early_bound_2052'] = early_out

            result['com'] = entry
            break
        except Exception as exc:
            result['com'].setdefault('errors', {})[progid] = {
                'error': repr(exc),
                'hresult': getattr(exc, 'hresult', None),
            }

    out_path = OUT_DIR / 'probe_doctor.json'
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f'\n[Saved to] {out_path}')


def probe_panels():
    """Dump visible #32770 panels and their child controls for the running CAD PID."""
    from tz_mcp import cad

    u = _u()
    pids = cad.autocad_window_pids()
    if not pids:
        raise RuntimeError('No visible AutoCAD window found')
    pid = pids[0]

    panels = []
    for h in _enum_top_windows(u, pid):
        if _class_name(u, h) == '#32770' and u.IsWindowVisible(W.HWND(h)):
            kids = []
            for ch in _enum_children(u, h):
                if not u.IsWindowVisible(W.HWND(ch)):
                    continue
                cls = _class_name(u, ch)
                if cls in ('#32770', 'Edit', 'Static', 'ComboBox', 'Button'):
                    r = _rect(u, ch)
                    kids.append({
                        'hwnd': ch,
                        'class': cls,
                        'title': _title(u, ch),
                        'text': _text_of(u, ch),
                        'rect': r,
                        'w': r[2] - r[0],
                        'h': r[3] - r[1],
                    })
            panels.append({
                'hwnd': h,
                'title': _title(u, h),
                'rect': _rect(u, h),
                'visible_controls': kids,
            })

    out_path = OUT_DIR / f'probe_panels_{int(time.time())}.json'
    out_path.write_text(json.dumps({'pid': pid, 'panels': panels}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'pid': pid, 'panel_count': len(panels), 'saved': str(out_path)}, ensure_ascii=False, indent=2))


def probe_wall_smoke():
    """Run an isolated wall creation + reopen + verify job under _tmp/probe_state."""
    from tz_mcp.store import Store
    from tz_mcp.worker import run as worker_run

    state_dir = OUT_DIR / 'probe_state'
    state_dir.mkdir(parents=True, exist_ok=True)
    os.environ['TZ_STATE'] = str(state_dir)

    stamp = time.strftime('%Y%m%d-%H%M%S')
    dwg = PROJECT / 'outputs' / f'probe-wall-{stamp}.dwg'
    recipe = {
        'operation_id': f'probe-wall-{stamp}',
        'steps': [
            {'id': 'doc', 'op': 'document.new', 'args': {'path': dwg.as_posix()}, 'timeout_s': 60, 'bind': 'doc'},
            {'id': 'w1', 'op': 'wall.create', 'args': {'start': [0, 0], 'end': [4000, 0], 'left_width': 120, 'right_width': 120}, 'timeout_s': 45, 'bind': 'w1'},
            {'id': 'get_w1', 'op': 'entity.get', 'args': {'handle': {'$ref': 'w1.handles.0'}, 'document_id': {'$ref': 'w1.document_id'}}, 'bind': 'w1_info'},
            {'id': 'save', 'op': 'document.save', 'args': {}, 'timeout_s': 30},
            {'id': 'reopen', 'op': 'document.reopen', 'args': {}, 'timeout_s': 60},
            {'id': 'verify', 'op': 'entity.verify', 'args': {'handles': {'$ref': 'w1.handles'}, 'object_name': 'TDbWall', 'document_id': {'$ref': 'w1.document_id'}}},
            {'id': 'close', 'op': 'document.close', 'args': {}, 'timeout_s': 30},
        ],
    }

    s = Store(state_dir / 'queue.sqlite3')
    job_id = s.submit(recipe)
    worker_run(s, once=True)
    status = s.get(job_id)

    out_path = OUT_DIR / 'probe_wall_smoke.json'
    out_path.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'job_id': job_id, 'state': status['state'], 'error': status['error'], 'saved': str(out_path)}, ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('mode', choices=['doctor', 'panels', 'wall-smoke'])
    args = p.parse_args()
    if args.mode == 'doctor':
        probe_doctor()
    elif args.mode == 'panels':
        probe_panels()
    elif args.mode == 'wall-smoke':
        probe_wall_smoke()


if __name__ == '__main__':
    main()
