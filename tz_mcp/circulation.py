"""Structured native commands for circulation elements on the local T20 V6."""

import ctypes
import math
import time
from ctypes import wintypes as W

from . import panel
from .cad import CommandNotSent, OutcomeUnknown, require_drawing_window, require_model_space
from .input_bridge import CheckedInput, NativeInput


STEP_EDITS = {
    'steps': 5027, 'step_width': 5028, 'step_height': 5029,
    'base_elevation': 5031, 'platform_depth': 5234, 'total_rise': 5030,
}
STEP_TOOLBAR = 5107
RAMP_EDITS = {'length': 5040, 'rise': 5041, 'width': 5042, 'side_width': 5043, 'reference_elevation': 5039}
RAMP_OPTIONS = {5044: ('左边平齐', False), 5045: ('右边平齐', False), 5035: ('加防滑条', True)}
STAIR_EDITS = {'height': 1001, 'steps': 5030, 'step_width': 5028, 'width': 5027}
STAIR_HEIGHT_COMBO = 5370
STAIR_OPTIONS = {5031: ('需要 3D', True), 5032: ('需要 2D', True),
                 5057: ('左边梁', False), 5058: ('右边梁', False), 5090: ('作为坡道', False)}
STAIR_CUTS = {'none': (5033, '无剖断', 17), 'double': (5035, '双剖断', 19)}
STAIR_DEFAULTS = {'height': 3000, 'steps': 20, 'step_width': 270, 'width': 1200,
                  'rotation_deg': 0, 'cut': 'double'}
GEOMETRY_TOLERANCE_MM = 0.02


def verify_step(dxf, args):
    if dxf.get('type') != 'TCH_STEP':
        raise OutcomeUnknown('Expected native TCH_STEP entity')
    scalars = {code: value for code, value in dxf['pairs'] if code in {40, 41, 70, 90, 148}}
    expected = {40: args['step_height'], 41: args['step_width'], 70: args['steps'],
                90: 13, 148: args['base_elevation']}
    for code, wanted in expected.items():
        if code not in scalars or not math.isclose(scalars[code], wanted, rel_tol=0, abs_tol=0.01):
            raise OutcomeUnknown(f'TCH_STEP group {code}: expected {wanted}, got {scalars.get(code)}')
    a, b = args['start'][:2], args['end'][:2]
    width = math.dist(a, b)
    dx, dy = ((b[i] - a[i]) / width * args['platform_depth'] for i in range(2))
    # The default single-sided rectangular step descends to the right of A→B.
    expected_outline = [a, [a[0] + dy, a[1] - dx], [b[0] + dy, b[1] - dx], b]
    vertices = [p[:2] for p in dxf.get('vertices', [])]
    if len(vertices) != 4 or any(math.dist(p, q) > GEOMETRY_TOLERANCE_MM
                                for p, q in zip(vertices, expected_outline)):
        raise OutcomeUnknown(f'TCH_STEP platform boundary differs from the directed input: {vertices}')
    return {'baseline_mm': [a, b], 'platform_vertices_mm': vertices, 'clear_width_mm': width,
            'platform_depth_mm': args['platform_depth'], 'base_elevation_mm': scalars[148],
            'tread_count': scalars[70], 'tread_depth_mm': scalars[41],
            'riser_height_mm': scalars[40], 'total_rise_mm': scalars[40] * scalars[70]}


def verify_ramp(dxf, args):
    if dxf.get('type') != 'TCH_ASCENT':
        raise OutcomeUnknown('Expected native TCH_ASCENT entity')
    data = {code: value for code, value in dxf['pairs'] if code in {10, 40, 41, 42, 43, 50, 70}}
    for code, field in ((40, 'length'), (41, 'width'), (42, 'rise'), (43, 'side_width')):
        if code not in data or not math.isclose(data[code], args[field], rel_tol=0, abs_tol=0.01):
            raise OutcomeUnknown(f'TCH_ASCENT {field}: expected {args[field]}, got {data.get(code)}')
    if data.get(70) != 1:
        raise OutcomeUnknown(f'TCH_ASCENT side and antislip flags differ: {data.get(70)}')
    angle = math.radians(args['rotation_deg'])
    if 50 not in data or abs(math.remainder(data[50] - angle, math.tau)) > 1e-6:
        raise OutcomeUnknown(f'TCH_ASCENT rotation differs: {data.get(50)}')
    point = [*args['point'][:2], args['reference_elevation']]
    if 10 not in data or math.dist(point, data[10]) > GEOMETRY_TOLERANCE_MM:
        raise OutcomeUnknown(f'TCH_ASCENT anchor differs: {data.get(10)}')
    return {'anchor_mm': data[10], 'length_mm': data[40], 'width_mm': data[41],
            'rise_mm': data[42], 'side_width_mm': data[43], 'rise_over_run': data[42] / data[40],
            'rotation_deg': math.degrees(data[50]) % 360, 'display_flags': data[70]}


def verify_stair(dxf, args):
    if dxf.get('type') != 'TCH_LINESTAIR':
        raise OutcomeUnknown('Expected native TCH_LINESTAIR entity')
    data = {code: value for code, value in dxf['pairs'] if code in {10, 40, 43, 44, 50, 70, 71}}
    expected = {43: args['step_width'], 44: args['width'],
                70: STAIR_CUTS[args['cut']][2], 71: args['steps']}
    for code, value in expected.items():
        if code not in data or not math.isclose(data[code], value, rel_tol=0, abs_tol=0.01):
            raise OutcomeUnknown(f'TCH_LINESTAIR group {code}: expected {value}, got {data.get(code)}')
    # V6 can round the individual riser to 0.01 mm before storing it.
    expected_rise = args['height'] / args['steps']
    if 40 not in data or abs(data[40] - expected_rise) > 0.005 + 1e-8:
        raise OutcomeUnknown(f'TCH_LINESTAIR riser differs: {data.get(40)}; expected {expected_rise}')
    total = data[40] * data[71]
    if 10 not in data or math.dist(args['point'], data[10]) > GEOMETRY_TOLERANCE_MM:
        raise OutcomeUnknown(f'TCH_LINESTAIR anchor differs: {data.get(10)}')
    if 50 not in data or abs(math.remainder(data[50] - math.radians(args['rotation_deg']), math.tau)) > 1e-6:
        raise OutcomeUnknown(f'TCH_LINESTAIR rotation differs: {data.get(50)}')
    return {'anchor_mm': data[10], 'height_mm': total, 'requested_height_mm': args['height'],
            'height_error_mm': total - args['height'], 'width_mm': data[44],
            'tread_count': data[71], 'tread_depth_mm': data[43], 'riser_height_mm': data[40],
            'plan_run_mm': data[43] * (data[71] - 1), 'rotation_deg': math.degrees(data[50]) % 360,
            'cut': args['cut']}


def _controls(backend, hwnd):
    u = backend.u
    u.GetDlgCtrlID.argtypes = [W.HWND]
    return {u.GetDlgCtrlID(W.HWND(h)): h for h in panel.children(u, hwnd) if panel.visible(u, h)}


def _active_panel(u, pid, caption):
    found = [h for h in panel.panels(u, pid) if panel.title(u, h).strip() == caption]
    return found[0] if len(found) == 1 else None


def _type_number(value):
    return ('%.10f' % value).rstrip('0').rstrip('.')


def step_panel_values(args):
    # V6 derives the riser from total rise and count on focus loss. Typing the
    # riser directly can leave the old total and silently reset both fields.
    return {'total_rise': args['step_height'] * args['steps'], 'steps': args['steps'],
            **{key: args[key] for key in ('step_width', 'base_elevation', 'platform_depth')}}


def _is_owned_command_line(backend, cad, hwnd):
    u = backend.u
    if (not hwnd or hwnd == cad.hwnd or backend.pid(hwnd) != cad.pid
            or int(u.GetParent(W.HWND(hwnd)) or 0) != cad.hwnd
            or not panel.class_name(u, hwnd).startswith('HwndWrapper[DefaultDomain;;')):
        return False
    x, y, right, bottom = panel.rect(u, hwnd)
    left, top, app_right, app_bottom = panel.rect(u, cad.hwnd)
    frame_width = app_right-left
    visible_width = min(right, app_right)-x
    # A maximized dock can retain its full width while offset from the left edge.
    fits = right <= app_right
    if not fits and u.IsZoomed(cad.hwnd):
        resize_border = 2 * (u.GetSystemMetrics(32) + u.GetSystemMetrics(92))
        fits = right-x <= frame_width+resize_border
    return (left <= x < app_right and fits and bottom <= app_bottom
            and y >= top + (app_bottom-top)*0.8
            and visible_width >= frame_width*0.4 and 12 <= bottom-y <= 70)


def _command_line_focus(backend, cad):
    """Identify the owned bottom-docked AutoCAD 2020 WPF command input."""
    foreground = int(backend.u.GetForegroundWindow() or 0)
    return (backend.focus_handle(cad.hwnd) == foreground
            and _is_owned_command_line(backend, cad, foreground))


def _select_step_mode(backend, controls):
    u = backend.u
    toolbar = controls.get(STEP_TOOLBAR)
    if not toolbar or panel.class_name(u, toolbar) != 'ToolbarWindow32':
        raise OutcomeUnknown('The T20 V6 step mode toolbar was not recognised')
    left, top, right, bottom = panel.rect(u, toolbar)
    x, y = left + round((bottom-top)*0.42), (top+bottom)//2
    hit = int(u.WindowFromPoint(W.POINT(x, y)) or 0)
    if hit != toolbar or not left < x < right:
        raise OutcomeUnknown('Step mode toolbar is obscured')
    backend.click(x, y)  # First button: rectangular single-sided step.


def _set_options(backend, controls, options):
    u = backend.u
    for control_id, (label, wanted) in options.items():
        button = controls.get(control_id)
        if not button or panel.class_name(u, button) != 'Button' or panel.title(u, button) != label:
            raise OutcomeUnknown(f'The T20 V6 circulation option {label} is unavailable')
        checked = u.SendMessageW(W.HWND(button), 0x00F0, 0, 0)  # BM_GETCHECK
        if checked != wanted:
            x, y, right, bottom = panel.rect(u, button)
            cx, cy = x + min(6, (right-x)//2), (y+bottom)//2
            hit = int(u.WindowFromPoint(W.POINT(cx, cy)) or 0)
            if hit != button:
                raise OutcomeUnknown(f'The T20 V6 circulation option {label} is obscured')
            backend.click(cx, cy)
            if u.SendMessageW(W.HWND(button), 0x00F0, 0, 0) != wanted:
                raise OutcomeUnknown(f'The T20 V6 circulation option {label} did not retain its setting')


def _set_numeric_field(backend, pid, dialog, edit, control_id, text, combo=None):
    u = backend.u
    control = combo or edit
    if (backend.pid(edit) != pid or backend.pid(dialog) != pid
            or backend.pid(control) != pid or int(u.GetParent(W.HWND(control)) or 0) != dialog
            or (combo and int(u.GetParent(W.HWND(edit)) or 0) != combo)):
        raise OutcomeUnknown('The numeric field is no longer owned by the active CAD palette')
    send = u.SendMessageTimeoutW
    send.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT,
                     ctypes.POINTER(ctypes.c_size_t)]
    send.restype = W.LPARAM
    result = ctypes.c_size_t()
    buffer = ctypes.create_unicode_buffer(text)
    if (not send(W.HWND(edit), 0x000C, 0, ctypes.addressof(buffer),
                 2, 1000, ctypes.byref(result)) or not result.value):  # WM_SETTEXT
        raise OutcomeUnknown('The numeric field refused the parameter')
    # Deliver CBN_KILLFOCUS or EN_KILLFOCUS to commit the value without
    # introducing numeric keystrokes into the shared command-line buffer.
    notification = 4 if combo else 0x0200
    if not send(W.HWND(dialog), 0x0111, (notification << 16) | control_id, control,
                2, 1000, ctypes.byref(result)):  # WM_COMMAND
        raise OutcomeUnknown('The palette did not commit the parameter')
    time.sleep(0.25)


def create_circulation(c, op, args):
    is_step = op == 'step.create'
    is_stair = op == 'stair.create'
    command, caption, edit_ids, verify = {
        'step.create': ('TStep', '台阶', STEP_EDITS, verify_step),
        'ramp.create': ('TAscent', '坡道', RAMP_EDITS, verify_ramp),
        'stair.create': ('TLStair', '直线梯段', STAIR_EDITS, verify_stair),
    }[op]
    if is_stair:
        args = STAIR_DEFAULTS | args
    c.guard()
    require_drawing_window(c.hwnd)
    require_model_space(c.doc)
    if int(c.doc.GetVariable('CMDACTIVE')) != 0:
        raise CommandNotSent('Wait for the owned CAD drawing to finish its current command')
    before = c.entities()
    backend = NativeInput()
    u = backend.u
    if _active_panel(u, c.pid, caption):
        raise CommandNotSent(f'Close the existing {caption} panel before starting a new operation')
    checked = CheckedInput(c.pid, c.hwnd, backend)
    old_osmode = int(c.doc.GetVariable('OSMODE'))
    issued = False
    phase = 'before command'
    try:
        if old_osmode:
            c.doc.SetVariable('OSMODE', 0)
        try:
            backend.activate_view(c.pid, c.hwnd)
            checked.check()
        except ValueError as exc:
            raise CommandNotSent(f'{command} command not sent: {exc}') from exc
        view = panel.canvas_rect(c, panel.viewport(u, c.hwnd, c.pid))
        phase = 'open the parameter panel'
        issued = True
        # Like the door/window palettes, command-name typing can temporarily
        # focus AutoCAD autocomplete. Use the established palette dispatcher.
        panel._type_command(backend, c.pid, c.hwnd, view, command)
        hwnd = panel._wait(lambda: _active_panel(u, c.pid, caption), 10.0)
        if hwnd is None:
            raise OutcomeUnknown(f'The T20 V6 {caption} panel was not found')
        phase = 'configure the drawing mode'
        controls = _controls(backend, hwnd)
        if is_step:
            _select_step_mode(backend, controls)
            hwnd = panel._wait(lambda: _active_panel(u, c.pid, caption), 5.0)
            if hwnd is None:
                raise OutcomeUnknown('Step panel disappeared after mode selection')
            controls = _controls(backend, hwnd)
        elif is_stair:
            cut_id, label, _flags = STAIR_CUTS[args['cut']]
            _set_options(backend, controls, STAIR_OPTIONS | {cut_id: (label, True)})
        else:
            _set_options(backend, controls, RAMP_OPTIONS)
        panel_values = step_panel_values(args) if is_step else {key: args[key] for key in edit_ids}
        for key, value in panel_values.items():
            phase = f'set {key}'
            edit = controls.get(edit_ids[key])
            if not edit or panel.class_name(u, edit) != 'Edit' or not u.IsWindowEnabled(W.HWND(edit)):
                raise OutcomeUnknown(f'The T20 V6 {caption} field {key} is unavailable')
            text = _type_number(value)
            if is_step:
                panel.set_field(backend, edit, text)
            elif is_stair and key == 'height':
                combo = controls.get(STAIR_HEIGHT_COMBO)
                if not combo or panel.class_name(u, combo) != 'ComboBox':
                    raise OutcomeUnknown('The T20 V6 stair height combo box is unavailable')
                # Leaving the height text unchanged can leave the internal
                # height stale; always commit the combo before the step count.
                _set_numeric_field(backend, c.pid, hwnd, edit, STAIR_HEIGHT_COMBO, text, combo)
            elif is_stair or panel.text_of(u, edit).strip() != text:
                _set_numeric_field(backend, c.pid, hwnd, edit, edit_ids[key], text)
        c.guard(expected_command_state=1)
        backend.activate_view(c.pid, c.hwnd)
        fields_to_check = panel_values | {'step_height': args['step_height']} if is_step else panel_values
        for key, value in fields_to_check.items():
            edit = controls.get(edit_ids[key])
            if not edit or not math.isclose(float(panel.text_of(u, edit)), value, rel_tol=0, abs_tol=0.01):
                raise OutcomeUnknown(f'The T20 V6 {caption} panel did not keep {key}={value} before placement')
        coordinates = CheckedInput(c.pid, c.hwnd, backend, alternate_focus=lambda: _command_line_focus(backend, c))
        for field in (('start', 'end') if is_step else ('point',)):
            phase = f'enter {field}'
            coordinates.line(','.join(_type_number(value) for value in args[field][:2]))
        phase = 'finish placement'
        if int(c.doc.GetVariable('CMDACTIVE')) == 1:
            coordinates.line('')
        if panel._wait(lambda: int(c.doc.GetVariable('CMDACTIVE')) == 0, 6.0) is None:
            raise OutcomeUnknown(f'{command} did not return to an idle command prompt')
        after = c.entities()
        added = set(after) - set(before)
        if len(added) != 1 or set(before) - set(after):
            raise OutcomeUnknown(f'{command} changed an unexpected set of drawing entities: {sorted(added)}')
        handle = added.pop()
        raw = c.read_entity_dxf(handle)
        if not is_step:
            phase = 'verify and orient the native object'
            actual = raw.get('rotation')
            if actual is None:
                raise OutcomeUnknown(f'{command} native rotation is missing')
            initial_args = args | {'rotation_deg': math.degrees(actual) % 360}
            if is_stair:
                initial_args['point'] = [*args['point'][:2], 0.0]
            initial = verify(raw, initial_args)
            turn = math.remainder(math.radians(args['rotation_deg']) - actual, math.tau)
            lift_stair = is_stair and abs(args['point'][2]) > GEOMETRY_TOLERANCE_MM
            # The palette can drop a typed R-angle. Transform the verified
            # native object using its insertion point.
            if abs(turn) > 1e-6 or lift_stair:
                c.guard()
                anchor = initial['anchor_mm']
                entity = c.entity(handle)
                if abs(turn) > 1e-6:
                    entity.Rotate(anchor, turn)
                if lift_stair:
                    c.guard()
                    entity.Move(anchor, args['point'])
                raw = c.read_entity_dxf(handle)
                after = c.entities()
                if set(after) != set(before) | {handle}:
                    raise OutcomeUnknown(f'{command} transform changed the entity handles')
        evidence = verify(raw, args)
        return {'success': True, 'document_id': c.document_id, 'handles': [handle],
                'entities': [c.describe(after[handle])], 'evidence': evidence,
                'validation': {'type': True, 'properties': True, 'geometry': 'verified_dxf', 'reopen': 'pending'}}
    except (CommandNotSent, OutcomeUnknown):
        raise
    except Exception as exc:
        if issued:
            raise OutcomeUnknown(f'{command} input interrupted while trying to {phase}: {exc}') from exc
        raise
    finally:
        if old_osmode:
            c.doc.SetVariable('OSMODE', old_osmode)
