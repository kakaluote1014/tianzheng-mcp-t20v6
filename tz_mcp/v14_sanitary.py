"""Ported v1.4.0 GB/T 50104 sanitary fixtures, public restroom layouts, and escalators for native_bridge."""
from __future__ import annotations

import math

from .cad import OutcomeUnknown
from .v14_schema import FIXTURE_DEFAULTS, FIXTURE_TYPES, RESTROOM_MODES


def _oval_pts(cx: float, cy: float, rx: float, ry: float, n: int = 24) -> list[list[float]]:
    return [
        [cx + rx * math.cos(2.0 * math.pi * i / n),
         cy + ry * math.sin(2.0 * math.pi * i / n)]
        for i in range(n)
    ]


def _rounded_rect_pts(x0: float, y0: float, x1: float, y1: float, r: float, segs: int = 4) -> list[list[float]]:
    r = max(0.0, min(r, (x1 - x0) * 0.45, (y1 - y0) * 0.45))
    if r <= 1.0:
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    corners = [
        (x1 - r, y0 + r, -math.pi / 2.0, 0.0),
        (x1 - r, y1 - r, 0.0, math.pi / 2.0),
        (x0 + r, y1 - r, math.pi / 2.0, math.pi),
        (x0 + r, y0 + r, math.pi, 1.5 * math.pi),
    ]
    pts: list[list[float]] = []
    for cx, cy, a0, a1 in corners:
        for i in range(segs + 1):
            a = a0 + (a1 - a0) * (i / segs)
            pts.append([cx + r * math.cos(a), cy + r * math.sin(a)])
    return pts


def _rect_pts(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _fmt_num_token(val: float) -> str:
    return f'{val:.1f}'.rstrip('0').rstrip('.').replace('.', 'P').replace('-', 'M')


def fixture_geometry_spec(fixture_type: str, width: float, depth: float) -> list[dict]:
    """Return block.define-compatible local-coordinate primitives for a sanitary fixture."""
    w, d = float(width), float(depth)
    hw = w * 0.5
    items: list[dict] = []

    if fixture_type == 'toilet':
        tank_d = min(d * 0.28, 200.0)
        items.append({'kind': 'polyline', 'closed': True, 'points': _rounded_rect_pts(-hw, 0.0, hw, tank_d, 25.0)})
        bowl_rx = hw * 0.94
        bowl_ry = (d - tank_d) * 0.52
        bowl_cy = tank_d + (d - tank_d) * 0.48
        items.append({'kind': 'polyline', 'closed': True, 'points': _oval_pts(0.0, bowl_cy, bowl_rx, bowl_ry, 24)})
        items.append({'kind': 'polyline', 'closed': True,
                      'points': _oval_pts(0.0, bowl_cy + bowl_ry * 0.06, bowl_rx * 0.68, bowl_ry * 0.66, 20)})
        items.append({'kind': 'circle', 'center': [0.0, tank_d * 0.5], 'radius': 22.0})

    elif fixture_type == 'squat_toilet':
        items.append({'kind': 'polyline', 'closed': True, 'points': _rounded_rect_pts(-hw, 0.0, hw, d, 55.0)})
        items.append({'kind': 'polyline', 'closed': True,
                      'points': _rounded_rect_pts(-hw * 0.62, d * 0.14, hw * 0.62, d * 0.88, 35.0)})
        items.append({'kind': 'polyline', 'closed': True, 'points': _oval_pts(0.0, d * 0.28, hw * 0.26, d * 0.11, 16)})
        for side in (-1.0, 1.0):
            x_in, x_out = side * hw * 0.66, side * hw * 0.88
            x0, x1 = (x_in, x_out) if x_in < x_out else (x_out, x_in)
            items.append({'kind': 'polyline', 'closed': True,
                          'points': _rounded_rect_pts(x0, d * 0.34, x1, d * 0.80, 15.0)})

    elif fixture_type == 'urinal':
        items.append({'kind': 'polyline', 'closed': True, 'points': [
            [-hw, 0.0], [hw, 0.0], [hw, d * 0.42],
            [hw * 0.72, d * 0.88], [0.0, d], [-hw * 0.72, d * 0.88], [-hw, d * 0.42],
        ]})
        items.append({'kind': 'polyline', 'closed': True, 'points': _oval_pts(0.0, d * 0.52, hw * 0.56, d * 0.30, 16)})
        items.append({'kind': 'circle', 'center': [0.0, d * 0.56], 'radius': 24.0})

    elif fixture_type == 'basin':
        items.append({'kind': 'polyline', 'closed': True, 'points': _rounded_rect_pts(-hw, 0.0, hw, d, 55.0)})
        items.append({'kind': 'polyline', 'closed': True, 'points': _oval_pts(0.0, d * 0.54, hw * 0.76, d * 0.34, 20)})
        items.append({'kind': 'circle', 'center': [0.0, d * 0.54], 'radius': 22.0})
        items.append({'kind': 'line', 'start': [0.0, d * 0.05], 'end': [0.0, d * 0.28]})

    elif fixture_type == 'counter_basin':
        items.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(-hw, 0.0, hw, d)})
        items.append({'kind': 'polyline', 'closed': True,
                      'points': _oval_pts(0.0, d * 0.54, min(hw * 0.68, 250.0), d * 0.33, 20)})
        items.append({'kind': 'circle', 'center': [0.0, d * 0.54], 'radius': 22.0})
        items.append({'kind': 'line', 'start': [0.0, d * 0.06], 'end': [0.0, d * 0.25]})

    elif fixture_type == 'mop_sink':
        items.append({'kind': 'polyline', 'closed': True, 'points': _rounded_rect_pts(-hw, 0.0, hw, d, 30.0)})
        inset = min(w, d) * 0.12
        items.append({'kind': 'polyline', 'closed': True,
                      'points': _rounded_rect_pts(-hw + inset, inset, hw - inset, d - inset, 20.0)})
        items.append({'kind': 'circle', 'center': [0.0, d * 0.5], 'radius': 28.0})
        items.append({'kind': 'line', 'start': [0.0, 0.0], 'end': [0.0, d * 0.24]})

    elif fixture_type == 'accessible_toilet':
        tw, td = 380.0, min(720.0, d * 0.68)
        thw, tank_d = tw * 0.5, 190.0
        items.append({'kind': 'polyline', 'closed': True, 'points': _rounded_rect_pts(-thw, 0.0, thw, tank_d, 25.0)})
        bowl_ry = (td - tank_d) * 0.52
        bowl_cy = tank_d + (td - tank_d) * 0.48
        items.append({'kind': 'polyline', 'closed': True, 'points': _oval_pts(0.0, bowl_cy, thw * 0.94, bowl_ry, 24)})
        items.append({'kind': 'polyline', 'closed': True,
                      'points': _oval_pts(0.0, bowl_cy + 15.0, thw * 0.64, bowl_ry * 0.64, 20)})
        bar_len = min(750.0, d * 0.78)
        for side in (-1.0, 1.0):
            bx = side * min(hw - 40.0, 340.0)
            items.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(bx - 18.0, 20.0, bx + 18.0, bar_len)})
        items.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(-hw * 0.85, 10.0, hw * 0.85, 42.0)})

    elif fixture_type == 'shower':
        items.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(-hw, 0.0, hw, d)})
        curb = 45.0
        items.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(-hw + curb, curb, hw - curb, d - curb)})
        items.append({'kind': 'circle', 'center': [0.0, d * 0.5], 'radius': 35.0})
        items.append({'kind': 'line', 'start': [-hw + curb, curb], 'end': [hw - curb, d - curb]})
        items.append({'kind': 'line', 'start': [hw - curb, curb], 'end': [-hw + curb, d - curb]})
    else:
        raise ValueError(f'Unsupported sanitary fixture_type: {fixture_type}')

    return items


def escalator_geometry_spec(config: str, step_width: float, rise_height: float,
                            incline_deg: float = 30.0) -> tuple[list[dict], dict]:
    sw = float(step_width)
    balustrade = 250.0
    unit_w = sw + 2.0 * balustrade
    incline_rad = math.radians(float(incline_deg))
    horiz_run = float(rise_height) / math.tan(incline_rad)
    lower_plate, upper_plate = 2100.0, 2400.0
    total_len = lower_plate + horiz_run + upper_plate

    def _one_unit(y0: float, reverse_arrow: bool = False) -> list[dict]:
        prims: list[dict] = []
        y1 = y0 + unit_w
        prims.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(0.0, y0, total_len, y1)})
        prims.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(0.0, y0, total_len, y0 + balustrade)})
        prims.append({'kind': 'polyline', 'closed': True, 'points': _rect_pts(0.0, y1 - balustrade, total_len, y1)})
        for x_sep in (lower_plate, lower_plate + horiz_run):
            prims.append({'kind': 'line', 'start': [x_sep, y0 + balustrade], 'end': [x_sep, y1 - balustrade]})
        n_steps = max(2, int(horiz_run // 400.0))
        for i in range(1, n_steps):
            xt = lower_plate + i * (horiz_run / n_steps)
            prims.append({'kind': 'line', 'start': [xt, y0 + balustrade], 'end': [xt, y1 - balustrade]})
        ym = y0 + unit_w * 0.5
        ax0, ax1 = (total_len - 700.0, 700.0) if reverse_arrow else (700.0, total_len - 700.0)
        prims.append({'kind': 'line', 'start': [ax0, ym], 'end': [ax1, ym]})
        sgn = -1.0 if reverse_arrow else 1.0
        prims.append({'kind': 'line', 'start': [ax1, ym], 'end': [ax1 - sgn * 320.0, ym + 180.0]})
        prims.append({'kind': 'line', 'start': [ax1, ym], 'end': [ax1 - sgn * 320.0, ym - 180.0]})
        return prims

    gap = 150.0
    if config == 'single':
        items, total_w = _one_unit(0.0, False), unit_w
    elif config == 'parallel':
        items = _one_unit(0.0, False) + _one_unit(unit_w + gap, True)
        total_w = unit_w * 2.0 + gap
    elif config == 'scissor':
        items = _one_unit(0.0, False) + _one_unit(unit_w + gap, True)
        cx0, cx1 = lower_plate + horiz_run * 0.25, lower_plate + horiz_run * 0.75
        total_w = unit_w * 2.0 + gap
        items.append({'kind': 'line', 'start': [cx0, unit_w], 'end': [cx1, unit_w + gap]})
        items.append({'kind': 'line', 'start': [cx0, unit_w + gap], 'end': [cx1, unit_w]})
    else:
        raise ValueError(f'Unsupported escalator config: {config}')

    meta = {
        'config': config, 'step_width': sw, 'unit_width': round(unit_w, 1),
        'total_width': round(total_w, 1), 'rise_height': float(rise_height),
        'incline_deg': float(incline_deg), 'horizontal_run': round(horiz_run, 1),
        'total_length': round(total_len, 1),
    }
    return items, meta


def _xform_pt(origin, rot_rad: float, lx: float, ly: float) -> list[float]:
    c_r, s_r = math.cos(rot_rad), math.sin(rot_rad)
    return [float(origin[0]) + lx * c_r - ly * s_r, float(origin[1]) + lx * s_r + ly * c_r]


def _xform_pts(origin, rot_rad: float, pts: list[list[float]]) -> list[list[float]]:
    return [_xform_pt(origin, rot_rad, p[0], p[1]) for p in pts]


def _pt_to_seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _pt_in_poly_2d(px: float, py: float, pts: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(pts)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _min_circle_to_prims_clearance(tc_x: float, tc_y: float, tc_r: float,
                                   prims: list[dict], dx: float = 0.0, dy: float = 0.0) -> float:
    min_d = float('inf')
    for prim in prims:
        kind = prim['kind']
        if kind == 'polyline':
            pts = [(float(x) + dx, float(y) + dy) for x, y in prim['points']]
            if prim.get('closed') and _pt_in_poly_2d(tc_x, tc_y, pts):
                return -tc_r
            n = len(pts)
            for i in range(n if prim.get('closed') else n - 1):
                a, b = pts[i], pts[(i + 1) % n]
                min_d = min(min_d, _pt_to_seg_dist(tc_x, tc_y, a[0], a[1], b[0], b[1]))
        elif kind == 'line':
            p0, p1 = prim['start'], prim['end']
            min_d = min(min_d, _pt_to_seg_dist(tc_x, tc_y, float(p0[0]) + dx, float(p0[1]) + dy,
                                               float(p1[0]) + dx, float(p1[1]) + dy))
        elif kind == 'circle':
            cx, cy = float(prim['center'][0]) + dx, float(prim['center'][1]) + dy
            min_d = min(min_d, max(0.0, math.hypot(tc_x - cx, tc_y - cy) - float(prim['radius'])))
        elif kind == 'arc':
            cx, cy = float(prim['center'][0]) + dx, float(prim['center'][1]) + dy
            r = float(prim['radius'])
            a0 = math.radians(float(prim['start_angle_deg'])) % math.tau
            a1 = math.radians(float(prim['end_angle_deg'])) % math.tau
            sweep = (a1 - a0) % math.tau or math.tau
            prev_p = (cx + r * math.cos(a0), cy + r * math.sin(a0))
            for k in range(1, 25):
                ang = a0 + sweep * (k / 24.0)
                cur_p = (cx + r * math.cos(ang), cy + r * math.sin(ang))
                min_d = min(min_d, _pt_to_seg_dist(tc_x, tc_y, prev_p[0], prev_p[1], cur_p[0], cur_p[1]))
                prev_p = cur_p
    return min_d - tc_r


def validate_accessible_stall_clearance(sw: float, sd: float, ptk: float, dw: float,
                                        swing: str, show_turn: bool) -> dict | None:
    jamb_l = 150.0
    clear_opening = sw - ptk - jamb_l - 120.0
    if dw < 450.0 or dw > clear_opening + 1e-6:
        raise ValueError(f'accessible_stall door_width={dw:g} must be in [450, {clear_opening:.1f}] mm')
    if show_turn and dw < 800.0:
        raise ValueError(f'accessible_stall with show_turning_circle=True requires door_width >= 800 mm (got {dw:g})')
    if not show_turn:
        return None
    wc_cx = max(540.0, min(600.0, sw * 0.30))
    basin_cx = sw - 380.0
    tc_x, tc_y, tc_r = sw * 0.5, sd - 790.0, 750.0
    wall_clear = min(tc_x - tc_r - ptk * 0.5, (sw - ptk * 0.5) - (tc_x + tc_r),
                     (sd - ptk) - (tc_y + tc_r), tc_y - tc_r)
    if wall_clear < -1e-6:
        raise ValueError(f'Ø1500 turning circle cannot fit inside accessible_stall ({sw:g}x{sd:g} mm, ptk={ptk:g})')
    tw, td = FIXTURE_DEFAULTS['accessible_toilet']
    c_wc = _min_circle_to_prims_clearance(tc_x, tc_y, tc_r, fixture_geometry_spec('accessible_toilet', tw, td), dx=wc_cx)
    c_bs = _min_circle_to_prims_clearance(tc_x, tc_y, tc_r, fixture_geometry_spec('basin', 500.0, 420.0), dx=basin_cx)
    fixture_clear = min(c_wc, c_bs)
    clearances = [wall_clear, fixture_clear]
    if swing == 'inward':
        hx, hy = ptk * 0.5 + jamb_l, sd - ptk * 0.5
        door_prims = [
            {'kind': 'line', 'start': [hx, hy], 'end': [hx, hy - dw]},
            {'kind': 'arc', 'center': [hx, hy], 'radius': dw, 'start_angle_deg': 270.0, 'end_angle_deg': 0.0},
        ]
        clearances.append(_min_circle_to_prims_clearance(tc_x, tc_y, tc_r, door_prims))
    min_cl = round(min(clearances), 2)
    if min_cl < 0.0:
        raise ValueError(
            f'accessible_stall ({sw:g}x{sd:g} mm, door_swing={swing}) Ø1500 turning circle overlaps real fixture/door '
            f'geometry by {-min_cl:.2f} mm; increase stall_depth >= 2290 mm (outward) or set show_turning_circle=False'
        )
    return {'min_clearance_mm': min_cl, 'fixture_clearance_mm': round(fixture_clear, 2), 'wall_clearance_mm': round(wall_clear, 2)}


def _ensure_layer(c, name: str):
    existing = {row['name'].upper() for row in c.layer_action('list', {})['layers']}
    if name.upper() not in existing:
        c.layer_action('create', {'name': name})


def _ensure_block(c, name: str, items: list[dict]) -> tuple[str, bool]:
    existing = {row['name'].upper(): row['name'] for row in c.block_action('list', {'include_system': False})['blocks']}
    if name.upper() in existing:
        return existing[name.upper()], False
    c.block_action('define', {'name': name, 'base_point': [0.0, 0.0, 0.0], 'items': items})
    return name, True


def _set_entity_layer(c, handle: str, layer: str):
    if hasattr(c, 'client'):
        c.client.call('set_props', {'handle': handle, 'props': {'Layer': layer}})
    else:
        c.entity_action('set_layer', {'handle': handle, 'layer': layer})


def _insert_on_layer(c, block_name: str, pt: list[float], rot_deg: float, layer: str) -> str:
    res = c.block_action('insert', {
        'name': block_name, 'point': [float(pt[0]), float(pt[1]), 0.0],
        'scale_x': 1.0, 'scale_y': 1.0, 'scale_z': 1.0, 'rotation_deg': float(rot_deg),
    })
    h = str(res['handle']).upper()
    _set_entity_layer(c, h, layer)
    return h


def _add_poly_on_layer(c, pts: list[list[float]], layer: str, closed: bool = True) -> str:
    if hasattr(c, 'client'):
        res = c.client.call('add_polyline', {'points': [[float(p[0]), float(p[1])] for p in pts], 'closed': bool(closed)})
        h = str(res['handle']).upper()
    else:
        ent = c.add_polyline(pts, closed=closed)
        h = str(ent.Handle).upper()
    _set_entity_layer(c, h, layer)
    return h


def _add_geom_on_layer(c, kind: str, payload: dict, layer: str) -> str:
    res = c.add_geometry(kind, payload)
    h = str(res['handle']).upper()
    _set_entity_layer(c, h, layer)
    return h


def _add_stall_door(c, origin, rot_rad: float, hinge_lx: float, hinge_ly: float,
                    door_w: float, swing: str, layer: str) -> list[str]:
    hx, hy = _xform_pt(origin, rot_rad, hinge_lx, hinge_ly)
    rot_deg = math.degrees(rot_rad)
    if swing == 'inward':
        tx, ty = _xform_pt(origin, rot_rad, hinge_lx, hinge_ly - door_w)
        a0, a1 = (-90.0 + rot_deg) % 360.0, (0.0 + rot_deg) % 360.0
    else:
        tx, ty = _xform_pt(origin, rot_rad, hinge_lx, hinge_ly + door_w)
        a0, a1 = (0.0 + rot_deg) % 360.0, (90.0 + rot_deg) % 360.0
    h_leaf = _add_geom_on_layer(c, 'line', {'start': [hx, hy, 0.0], 'end': [tx, ty, 0.0]}, layer)
    h_arc = _add_geom_on_layer(c, 'arc', {'center': [hx, hy, 0.0], 'radius': door_w,
                                          'start_angle_deg': a0, 'end_angle_deg': a1}, layer)
    return [h_leaf, h_arc]


def create_sanitary_fixture(c, args: dict) -> dict:
    ft = args['fixture_type']
    w, d = float(args['width']), float(args['depth'])
    pt = args['point']
    rot_deg = float(args.get('rotation_deg', 0.0))
    layer = str(args.get('layer', 'SANITARY'))
    prims = fixture_geometry_spec(ft, w, d)
    default_name = f'TZ_SAN_{ft.upper()}_{_fmt_num_token(w)}x{_fmt_num_token(d)}'
    blk_req = str(args.get('block_name') or default_name)

    created_def = False
    created_handles: list[str] = []
    try:
        _ensure_layer(c, layer)
        blk_name, created_def = _ensure_block(c, blk_req, prims)
        h = _insert_on_layer(c, blk_name, pt, rot_deg, layer)
        created_handles.append(h)
        after = c.entities()
        if h not in after:
            raise OutcomeUnknown(f'sanitary.fixture_create handle {h} missing after insert')
        info = c.describe(after[h])
    except OutcomeUnknown:
        raise
    except Exception as exc:
        if created_def or created_handles:
            raise OutcomeUnknown(f'sanitary.fixture_create failed after partial write: {exc}') from exc
        raise

    return {
        'success': True,
        'document_id': c.document_id,
        'handles': [h],
        'entities': [info],
        'evidence': {
            'implementation': 'standard_block_fallback',
            'fixture_type': ft, 'width': w, 'depth': d, 'layer': layer,
            'block_name': blk_name, 'block_defined_now': created_def,
            'block_primitive_count': len(prims),
            'point': [float(pt[0]), float(pt[1]), 0.0], 'rotation_deg': rot_deg,
        },
        'validation': {'type': True, 'properties': True, 'reopen': 'pending'},
    }


def create_restroom_layout(c, args: dict) -> dict:
    mode = args['mode']
    origin = args['origin']
    rot_deg = float(args.get('rotation_deg', 0.0))
    rot_rad = math.radians(rot_deg)
    layer = str(args.get('layer', 'SANITARY'))
    part_layer = str(args.get('partition_layer', 'A-PART'))

    if mode == 'accessible_stall':
        sw = float(args.get('stall_width', 2000.0))
        sd = float(args.get('stall_depth', 2300.0))
        ptk = float(args.get('partition_thickness', 40.0))
        dw = float(args.get('door_width', 900.0))
        swing = str(args.get('door_swing', 'outward'))
        show_turn = bool(args.get('show_turning_circle', True))
        clearance_info = validate_accessible_stall_clearance(sw, sd, ptk, dw, swing, show_turn)
    else:
        clearance_info = None

    fixture_handles: list[str] = []
    partition_handles: list[str] = []
    door_handles: list[str] = []
    extra_handles: list[str] = []
    all_handles: list[str] = []
    summary: dict = {'mode': mode, 'origin': [float(origin[0]), float(origin[1]), 0.0], 'rotation_deg': rot_deg}

    try:
        _ensure_layer(c, layer)
        _ensure_layer(c, part_layer)

        if mode == 'stalls':
            count = int(args.get('count', 3))
            sw = float(args.get('stall_width', 950.0))
            sd = float(args.get('stall_depth', 1450.0))
            ptk = float(args.get('partition_thickness', 30.0))
            dw = float(args.get('door_width', min(650.0, sw - 220.0)))
            swing = str(args.get('door_swing', 'inward'))
            ftype = str(args.get('fixture_type', 'toilet'))
            start_div = bool(args.get('start_divider', True))
            end_div = bool(args.get('end_divider', True))
            def_w, def_d = FIXTURE_DEFAULTS[ftype]
            blk_name, _ = _ensure_block(c, f'TZ_SAN_{ftype.upper()}_{_fmt_num_token(def_w)}x{_fmt_num_token(def_d)}',
                                        fixture_geometry_spec(ftype, def_w, def_d))
            for idx in range(count + 1):
                if (idx == 0 and not start_div) or (idx == count and not end_div):
                    continue
                cx = idx * sw
                h = _add_poly_on_layer(c, _xform_pts(origin, rot_rad, _rect_pts(cx - ptk * 0.5, 0.0, cx + ptk * 0.5, sd)), part_layer)
                partition_handles.append(h)
                all_handles.append(h)
            for i in range(count):
                x0, x1 = i * sw + ptk * 0.5, (i + 1) * sw - ptk * 0.5
                jamb = max(60.0, (x1 - x0 - dw) * 0.5)
                for lx0, lx1 in ((x0, x0 + jamb), (x1 - jamb, x1)):
                    h = _add_poly_on_layer(c, _xform_pts(origin, rot_rad, _rect_pts(lx0, sd - ptk, lx1, sd)), part_layer)
                    partition_handles.append(h)
                    all_handles.append(h)
                d_hs = _add_stall_door(c, origin, rot_rad, x0 + jamb, sd - ptk * 0.5, dw, swing, part_layer)
                door_handles.extend(d_hs)
                all_handles.extend(d_hs)
                fx, fy = _xform_pt(origin, rot_rad, (i + 0.5) * sw, 0.0)
                fh = _insert_on_layer(c, blk_name, [fx, fy], rot_deg, layer)
                fixture_handles.append(fh)
                all_handles.append(fh)
            summary.update(count=count, stall_width=sw, stall_depth=sd, total_length=count * sw,
                           door_width=dw, door_swing=swing, fixture_type=ftype)

        elif mode == 'urinal_row':
            count = int(args.get('count', 3))
            spacing = float(args.get('spacing', 700.0))
            has_dividers = bool(args.get('has_dividers', True))
            div_depth = float(args.get('divider_depth', 420.0))
            ptk = float(args.get('partition_thickness', 25.0))
            def_w, def_d = FIXTURE_DEFAULTS['urinal']
            blk_name, _ = _ensure_block(c, f'TZ_SAN_URINAL_{_fmt_num_token(def_w)}x{_fmt_num_token(def_d)}',
                                        fixture_geometry_spec('urinal', def_w, def_d))
            for i in range(count):
                fx, fy = _xform_pt(origin, rot_rad, (i + 0.5) * spacing, 0.0)
                fh = _insert_on_layer(c, blk_name, [fx, fy], rot_deg, layer)
                fixture_handles.append(fh)
                all_handles.append(fh)
            if has_dividers and count >= 2:
                for idx in range(1, count):
                    cx = idx * spacing
                    h = _add_poly_on_layer(c, _xform_pts(origin, rot_rad, _rect_pts(cx - ptk * 0.5, 0.0, cx + ptk * 0.5, div_depth)), part_layer)
                    partition_handles.append(h)
                    all_handles.append(h)
            summary.update(count=count, spacing=spacing, total_length=count * spacing, has_dividers=has_dividers)

        elif mode == 'basin_counter':
            count = int(args.get('count', 3))
            bay_w = float(args.get('bay_width', 700.0))
            cd = float(args.get('counter_depth', 550.0))
            total_w = count * bay_w
            ch = _add_poly_on_layer(c, _xform_pts(origin, rot_rad, _rect_pts(0.0, 0.0, total_w, cd)), layer)
            extra_handles.append(ch)
            all_handles.append(ch)
            bw, bd = min(520.0, bay_w * 0.72), min(420.0, cd * 0.78)
            blk_name, _ = _ensure_block(c, f'TZ_SAN_BASIN_{_fmt_num_token(bw)}x{_fmt_num_token(bd)}',
                                        fixture_geometry_spec('basin', bw, bd))
            for i in range(count):
                fx, fy = _xform_pt(origin, rot_rad, (i + 0.5) * bay_w, (cd - bd) * 0.5)
                fh = _insert_on_layer(c, blk_name, [fx, fy], rot_deg, layer)
                fixture_handles.append(fh)
                all_handles.append(fh)
            summary.update(count=count, bay_width=bay_w, counter_depth=cd, total_length=total_w)

        elif mode == 'accessible_stall':
            aux_layer = str(args.get('auxiliary_layer', 'A-AUX'))
            _ensure_layer(c, aux_layer)
            wc_cx = max(540.0, min(600.0, sw * 0.30))
            basin_cx = sw - 380.0
            for cx in (0.0, sw):
                h = _add_poly_on_layer(c, _xform_pts(origin, rot_rad, _rect_pts(cx - ptk * 0.5, 0.0, cx + ptk * 0.5, sd)), part_layer)
                partition_handles.append(h)
                all_handles.append(h)
            jamb_l = 150.0
            jamb_r = max(120.0, sw - ptk - jamb_l - dw)
            for lx0, lx1 in ((ptk * 0.5, ptk * 0.5 + jamb_l), (sw - ptk * 0.5 - jamb_r, sw - ptk * 0.5)):
                h = _add_poly_on_layer(c, _xform_pts(origin, rot_rad, _rect_pts(lx0, sd - ptk, lx1, sd)), part_layer)
                partition_handles.append(h)
                all_handles.append(h)
            d_hs = _add_stall_door(c, origin, rot_rad, ptk * 0.5 + jamb_l, sd - ptk * 0.5, dw, swing, part_layer)
            door_handles.extend(d_hs)
            all_handles.extend(d_hs)
            tw, td = FIXTURE_DEFAULTS['accessible_toilet']
            blk_wc, _ = _ensure_block(c, f'TZ_SAN_ACCESSIBLE_TOILET_{_fmt_num_token(tw)}x{_fmt_num_token(td)}',
                                      fixture_geometry_spec('accessible_toilet', tw, td))
            fh = _insert_on_layer(c, blk_wc, _xform_pt(origin, rot_rad, wc_cx, 0.0), rot_deg, layer)
            fixture_handles.append(fh)
            all_handles.append(fh)
            blk_b, _ = _ensure_block(c, 'TZ_SAN_BASIN_500x420', fixture_geometry_spec('basin', 500.0, 420.0))
            bh = _insert_on_layer(c, blk_b, _xform_pt(origin, rot_rad, basin_cx, 0.0), rot_deg, layer)
            fixture_handles.append(bh)
            all_handles.append(bh)
            if show_turn:
                tcx, tcy = _xform_pt(origin, rot_rad, sw * 0.5, sd - 790.0)
                th = _add_geom_on_layer(c, 'circle', {'center': [tcx, tcy, 0.0], 'radius': 750.0}, aux_layer)
                extra_handles.append(th)
                all_handles.append(th)
            summary.update(
                stall_width=sw, stall_depth=sd, door_width=dw, door_swing=swing,
                show_turning_circle=show_turn, turning_circle_drawn=show_turn,
                turning_circle_min_clearance_mm=clearance_info['min_clearance_mm'] if clearance_info else None,
                turning_circle_fixture_clearance_mm=clearance_info['fixture_clearance_mm'] if clearance_info else None,
                auxiliary_layer=aux_layer,
            )

        after = c.entities()
        entities = [c.describe(after[h]) for h in all_handles if h in after]
    except OutcomeUnknown:
        raise
    except Exception as exc:
        if all_handles:
            raise OutcomeUnknown(f'sanitary.restroom_layout ({mode}) failed after creating {len(all_handles)} entities: {exc}') from exc
        raise

    return {
        'success': True,
        'document_id': c.document_id,
        'handles': all_handles,
        'entities': entities,
        'evidence': {
            'implementation': 'standard_block_fallback',
            **summary,
            'fixture_handles': fixture_handles,
            'partition_handles': partition_handles,
            'door_handles': door_handles,
            'extra_handles': extra_handles,
            'total_entities': len(all_handles),
        },
        'validation': {'type': True, 'properties': True, 'reopen': 'pending'},
    }


def create_escalator(c, args: dict) -> dict:
    config = str(args.get('config', 'parallel'))
    sw = float(args.get('step_width', 1000.0))
    rise = float(args.get('rise_height', 4500.0))
    deg = float(args.get('incline_deg', 30.0))
    pt = args['point']
    rot_deg = float(args.get('rotation_deg', 0.0))
    layer = str(args.get('layer', 'STAIR'))

    prims, meta = escalator_geometry_spec(config, sw, rise, deg)
    default_name = f'TZ_ESC_{config.upper()}_W{_fmt_num_token(sw)}_H{_fmt_num_token(rise)}_A{_fmt_num_token(deg)}_V2'
    blk_req = str(args.get('block_name') or default_name)
    created_def = False
    created_handles: list[str] = []
    try:
        _ensure_layer(c, layer)
        blk_name, created_def = _ensure_block(c, blk_req, prims)
        h = _insert_on_layer(c, blk_name, pt, rot_deg, layer)
        created_handles.append(h)
        after = c.entities()
        if h not in after:
            raise OutcomeUnknown(f'escalator.create handle {h} missing after insert')
        info = c.describe(after[h])
    except OutcomeUnknown:
        raise
    except Exception as exc:
        if created_def or created_handles:
            raise OutcomeUnknown(f'escalator.create failed after partial write: {exc}') from exc
        raise

    return {
        'success': True,
        'document_id': c.document_id,
        'handles': [h],
        'entities': [info],
        'evidence': {
            'implementation': 'standard_block_fallback',
            'plan_representation': 'schematic_plan_overlay_only' if config == 'scissor' else 'plan_projection',
            'block_name': blk_name, 'block_defined_now': created_def,
            'block_primitive_count': len(prims),
            'point': [float(pt[0]), float(pt[1]), 0.0], 'rotation_deg': rot_deg, 'layer': layer,
            **meta,
        },
        'validation': {'type': True, 'properties': True, 'reopen': 'pending'},
    }


def execute_v14_sanitary(c, op: str, args: dict) -> dict:
    if op == 'sanitary.fixture_create':
        return create_sanitary_fixture(c, args)
    if op == 'sanitary.restroom_layout':
        return create_restroom_layout(c, args)
    if op == 'escalator.create':
        return create_escalator(c, args)
    raise ValueError(f'Unknown sanitary/escalator op: {op}')
