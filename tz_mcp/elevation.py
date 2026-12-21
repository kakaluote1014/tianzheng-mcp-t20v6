"""Fixed architectural plan elevation through the T20 V6 TMElev palette."""
import ctypes
from ctypes import wintypes as W
import math
import time

from . import panel
from .cad import CommandNotSent, OutcomeUnknown, require_drawing_window, require_model_space
from .circulation import _active_panel, _command_line_focus, _controls, _type_number
from .input_bridge import NativeInput


CAPTION = '标高标注'


def format_level(mm):
    magnitude = abs(mm)
    sign = '-' if mm < 0 else ''
    return f'{sign}{magnitude // 1000}.{magnitude % 1000:03d}'


def verify_elevation(raw, args):
    pairs = raw.get('pairs') or []
    anchor = raw.get('insertion_10')
    labels = [value for code, value in pairs if code == 1]
    flags = [value for code, value in pairs if code == 70]
    label = format_level(args['level_mm'])
    if (raw.get('type') != 'TCH_ELEVATION' or not anchor or len(anchor) != 3
            or math.dist(anchor, args['point']) > .02 or labels != [label]
            or flags not in ([0], [1]) or [100, 'TDbSymbElevation'] not in pairs):
        raise OutcomeUnknown(f'Native elevation differs from {args["point"]} / {label}: '
                             f'{raw.get("type")} at {anchor}, label {labels}, flags {flags}')
    return {'point_mm': anchor, 'level_mm': args['level_mm'], 'label': label,
            'display_label': label if args['level_mm'] else '±0.000', 'native_flags': flags[0]}


def _input_line(backend, cad, text):
    # Keep a whole command line in one SendInput batch. The WPF autocomplete
    # temporarily takes focus while CAD processes characters in the batch.
    if not (backend.focused(cad.pid, cad.hwnd) or _command_line_focus(backend, cad)):
        backend.activate_view(cad.pid, cad.hwnd)
    if not (backend.focused(cad.pid, cad.hwnd) or _command_line_focus(backend, cad)):
        raise OutcomeUnknown('T20 elevation lost the owned CAD command input')
    events = (backend.INPUT * (2 * len(text) + 2))()
    for i, char in enumerate(text):
        for j, flags in enumerate((4, 6)):
            events[2*i+j].type = 1
            events[2*i+j].data.key = backend.KEY(0, ord(char), flags, 0, 0)
    for i, flags in ((-2, 0), (-1, 2)):
        events[i].type = 1
        events[i].data.key = backend.KEY(13, 0, flags, 0, 0)
    if backend.u.SendInput(len(events), events, ctypes.sizeof(backend.INPUT)) != len(events):
        raise OutcomeUnknown('T20 elevation did not receive a complete command line')
    time.sleep(.28)


def _click_control(backend, window, *, tab=None, x_fraction=.5):
    u = backend.u
    left, top, right, bottom = panel.rect(u, window)
    x = left + round((right-left)*x_fraction)
    y = (top+bottom)//2
    hit = int(u.WindowFromPoint(W.POINT(x, y)) or 0)
    if hit != window and (tab is None or hit != tab):
        raise OutcomeUnknown('The T20 elevation palette is obscured')
    backend.click(x, y)


def _configure(backend, cad, dialog, value):
    u = backend.u
    controls = _controls(backend, dialog)
    tab = controls.get(1110)
    if (not tab or panel.class_name(u, tab) != 'SysTabControl32'
            or u.SendMessageW(W.HWND(tab), 0x130B, 0, 0) != 0):
        raise OutcomeUnknown('Select the Architecture tab of the T20 elevation palette')
    manual = controls.get(1086)
    baseline = controls.get(1085)
    if (not manual or not baseline or panel.title(u, manual) != '手工输入'
            or not u.IsWindowEnabled(W.HWND(manual))):
        raise OutcomeUnknown('The T20 V6 fixed elevation controls are unavailable')
    if u.SendMessageW(W.HWND(manual), 0x00F0, 0, 0) != 1:
        _click_control(backend, manual, tab=tab, x_fraction=.12)
    if u.SendMessageW(W.HWND(manual), 0x00F0, 0, 0) != 1:
        raise OutcomeUnknown('T20 did not keep fixed elevation mode')
    if u.SendMessageW(W.HWND(baseline), 0x00F0, 0, 0) != 1:
        _click_control(backend, baseline)

    grid = controls.get(1059)
    if not grid or not panel.class_name(u, grid).startswith('Afx:'):
        raise OutcomeUnknown('The T20 V6 elevation grid is unavailable')
    headers = _controls(backend, grid)
    if not headers.get(103) or not headers.get(104):
        raise OutcomeUnknown('The first T20 elevation grid cell cannot be identified')
    _, top, _, bottom = panel.rect(u, headers[103])
    _, _, left, _ = panel.rect(u, headers[104])
    x, y = left + 2 * (bottom-top), bottom + (bottom-top)//2
    if int(u.WindowFromPoint(W.POINT(x, y)) or 0) != grid:
        raise OutcomeUnknown('The T20 elevation grid is obscured')
    backend.click(x, y)
    backend.click(x, y)

    def focused_edit():
        handle = backend.focus_handle(dialog)
        return (handle if handle and backend.pid(handle) == cad.pid
                and panel.class_name(u, handle) == 'Edit' and u.GetDlgCtrlID(W.HWND(handle)) == 101
                and int(u.GetParent(W.HWND(handle)) or 0) == grid else None)

    edit = panel._wait(focused_edit, 2)
    if not edit:
        raise OutcomeUnknown('The first level value did not enter edit mode')
    panel.set_field(backend, edit, value)
    if focused_edit() != edit:
        raise OutcomeUnknown('The level grid lost focus before committing the value')
    backend.enter()


def create_elevation(cad, args):
    cad.guard()
    require_drawing_window(cad.hwnd)
    require_model_space(cad.doc)
    backend = NativeInput()
    if _active_panel(backend.u, cad.pid, CAPTION):
        raise CommandNotSent('Close the existing T20 elevation palette before starting')
    before = cad.entities()
    osmode = int(cad.doc.GetVariable('OSMODE'))
    issued = False
    try:
        if osmode:
            cad.doc.SetVariable('OSMODE', 0)
        backend.activate_view(cad.pid, cad.hwnd)
        issued = True
        _input_line(backend, cad, 'TMElev')
        dialog = panel._wait(lambda: _active_panel(backend.u, cad.pid, CAPTION), 5)
        if not dialog:
            raise OutcomeUnknown('The T20 elevation palette did not open')
        cad.guard(expected_command_state=1)
        _configure(backend, cad, dialog, format_level(args['level_mm']))
        cad.guard(expected_command_state=1)
        backend.activate_view(cad.pid, cad.hwnd)
        x, y, _ = args['point']
        _input_line(backend, cad, ','.join(map(_type_number, (x, y))))
        cad.guard(expected_command_state=1)
        # A same-Y direction leaves the upper/lower side to the current pick
        # state. Put the direction point explicitly in the upper-right quadrant.
        _input_line(backend, cad, ','.join(map(_type_number, (x+800, y+800))))
        if int(cad.doc.GetVariable('CMDACTIVE')):
            cad.client.call('cancel_command', {}, timeout=3)
        if not panel._wait(lambda: int(cad.doc.GetVariable('CMDACTIVE')) == 0, 5):
            raise OutcomeUnknown('TMElev did not finish')
        cad.guard()
        after = cad.entities()
        added = set(after) - set(before)
        if len(added) != 1 or set(before) - set(after):
            raise OutcomeUnknown(f'TMElev changed an unexpected set of entities: {sorted(added)}')
        handle = added.pop()
        evidence = verify_elevation(cad.read_entity_dxf(handle), args)
        return {'success': True, 'document_id': cad.document_id, 'handles': [handle],
                'entities': [cad.describe(after[handle])], 'evidence': evidence,
                'validation': {'type': True, 'properties': True, 'geometry': 'verified_dxf', 'reopen': 'pending'}}
    except (CommandNotSent, OutcomeUnknown):
        raise
    except Exception as exc:
        if issued:
            raise OutcomeUnknown(f'TMElev input or readback did not finish: {exc}') from exc
        raise
    finally:
        if osmode:
            cad.doc.SetVariable('OSMODE', osmode)
