"""Batch 2 schema and native command streams from c175cd8."""
import math
import re

from .batch1_schema import (point, canonical_handle, _plan_points, _prepare_axis_points,
                            _prepare_plan_point, _finite_number, _prepare_com_edit)

HATCH_PATTERNS = frozenset({'SOLID', 'ANSI31', 'ANSI37', 'NET', 'AR-CONC'})

BATCH2_SCHEMAS = {
    'opening.group_create': ({'document_id', 'handles', 'label'}, set()),
    'hatch.create': ({'document_id', 'boundary_handle'}, {'pattern_name', 'pattern_scale', 'pattern_angle_deg'}),
    'hatch.edit': ({'document_id', 'handle'}, {'pattern_name', 'pattern_scale', 'pattern_angle_deg'}),
    'roof.edit': ({'document_id', 'handle'}, {'elevation', 'slope_angle'}),
    'axis.rect_create': ({'origin', 'bays', 'depths'}, {'axis_angle'}),
    'axis.from_walls': ({'document_id', 'wall_handles'}, set()),
    'axis.single_create': ({'start', 'end'}, {'overhang'}),
    'axis.annotate': ({'start_point', 'end_point'}, {'side', 'start_label'}),
    'space.create': ({'point'}, set()),
    'dim.wall': ({'start', 'end'}, set()),
    'dim.t20_arc': ({'pick_point', 'placement_point'}, set()),
    'symbol.north_thumb': ({'point'}, {'angle_deg'}),
    'column.poly_create': ({'document_id', 'boundary_handle'}, {'material'}),
    'space.outline': ({'point'}, set()),
    'section.path_sign': ({'cut_start', 'cut_end', 'section_number', 'origin'}, set()),
    'dim.t20_angular': ({'first_pick', 'second_pick', 'arc_point'}, set()),
    'wall.fix_corner': ({'corner1', 'corner2'}, set()),
    'balcony.create': ({'points'}, set()),
    'roof.slope_elevation_create': ({'document_id', 'boundary_handle', 'angle', 'elevation'}, set()),
    'wall.set_thickness': ({'document_id', 'handle', 'thickness'}, set()),
    'wall.set_height': ({'document_id', 'handle', 'height'}, {'elevation', 'keep_window_sill'}),
    'column.align_wall': ({'document_id', 'column_handle', 'wall_edge_point', 'column_edge_point'}, set()),
    'dim.t20_radius': ({'pick_point', 'placement_point'}, set()),
    'dim.t20_diameter': ({'pick_point', 'placement_point'}, set()),
    'opening.change_label': ({'document_id', 'handle', 'label'}, set()),
    'dim.t20_three_line': ({'start', 'end'}, set()),
    'symbol.elevation': ({'point', 'direction_point'}, set()),
    'symbol.leader': ({'start', 'elbow', 'text_point'}, set()),
    'symbol.index': ({'point'}, set()),
    'apron.create': ({'document_id', 'wall_handles'}, set()),
    'wall.add_insulation': ({'document_id', 'handle'}, {'thickness', 'side'}),
    'roof.cusp_create': ({'center', 'radius_point'}, set()),
    'fire_zone.create': ({'points'}, set()),
    'symbol.arrow': ({'points'}, set()),
    'symbol.index_pointer': ({'point', 'range_point', 'bend_point', 'label_point'}, set()),
    'symbol.section': ({'start', 'end', 'direction_point'}, set()),
    'symbol.cut': ({'start', 'end'}, set()),
    'symbol.leader_add_point': ({'document_id', 'handle', 'point'}, set()),
    'dim.t20_multipoint': ({'points', 'dim_line_point'}, set()),
    'girder.create': ({'document_id', 'wall_handle'}, set()),
    'slab.align_roof': ({'document_id', 'roof_handle', 'slab_handle'}, set()),
    'dim.t20_merge': ({'document_id', 'primary_handle', 'merge_handle'}, set()),
    'symbol.section_index': ({'point', 'bend_point', 'label_point', 'direction_point'}, set()),
    'symbol.point_index': ({'point', 'range_point', 'bend_point', 'label_point'}, set()),
}


def _prepare_rect_axis(out):
    try:
        out['origin'] = point(out['origin'])
        for key in ('bays', 'depths'):
            values = out[key]
            if not isinstance(values, list) or not 1 <= len(values) <= 30:
                raise ValueError(f'{key} must be a list of 1..30 spacings')
            if any(type(v) not in (int, float) or v <= 0 or not math.isfinite(v)
                   for v in values):
                raise ValueError(f'{key} spacings must be positive finite numbers')
            out[key] = [float(v) for v in values]
    except OverflowError as exc:
        raise ValueError('Axis coordinates and spacings must be finite numbers') from exc
    if out['origin'][2] != 0:
        raise ValueError('Axis origin must lie in the plan (Z=0)')
    angle = out.get('axis_angle', 90.0)
    if type(angle) not in (int, float) or not 0 < angle < 180:
        raise ValueError('axis_angle must be a finite number between 0 and 180')
    out['axis_angle'] = float(angle)
    return out


def _prepare_wall_axis(out):
    if not isinstance(out['document_id'], str) or not out['document_id'].strip():
        raise ValueError('Axis source document_id must be a non-empty string')
    handles = out['wall_handles']
    if not isinstance(handles, list) or not 1 <= len(handles) <= 100:
        raise ValueError('wall_handles must be a list of 1..100 handles')
    if any(not isinstance(h, str) or not re.fullmatch(r'[0-9A-Fa-f]+', h) for h in handles):
        raise ValueError('wall_handles must be hexadecimal strings without 0x prefix')
    out['wall_handles'] = [h.upper() for h in handles]
    if len({canonical_handle(h) for h in out['wall_handles']}) != len(handles):
        raise ValueError('wall_handles must be unique')
    return out


def _prepare_group_opening(out):
    document_id = out['document_id']
    if not isinstance(document_id, str) or not document_id.strip():
        raise ValueError('opening.group_create document_id must be a non-empty string')
    handles = out['handles']
    if not isinstance(handles, list) or not 2 <= len(handles) <= 10:
        raise ValueError('opening.group_create handles must be a list of 2..10 handles')
    if any(not isinstance(handle, str) or not re.fullmatch(r'[0-9A-Fa-f]+', handle)
           for handle in handles):
        raise ValueError('opening.group_create handles must be hexadecimal strings without 0x prefix')
    handles = [handle.upper() for handle in handles]
    if len({canonical_handle(handle) for handle in handles}) != len(handles):
        raise ValueError('opening.group_create handles must be unique')
    label = out['label']
    if (not isinstance(label, str) or not 1 <= len(label.strip()) <= 64
            or any(ord(ch) < 32 or ord(ch) == 127 or ch == '"' for ch in label)
            or any(ch.isspace() for ch in label.strip())):
        raise ValueError('opening.group_create label must contain 1..64 characters without whitespace, '
                         'quotes, or control characters after trimming')
    return {**out, 'document_id': document_id.strip(), 'handles': handles, 'label': label.strip()}


def _prepare_hatch(out):
    document_id = out['document_id']
    if not isinstance(document_id, str) or not document_id.strip():
        raise ValueError('hatch.create document_id must be a non-empty string')
    handle = out['boundary_handle']
    if not isinstance(handle, str) or not re.fullmatch(r'[0-9A-Fa-f]+', handle):
        raise ValueError('hatch.create boundary_handle must be a hexadecimal handle without 0x prefix')
    pattern = out.get('pattern_name', 'SOLID')
    pattern = pattern.strip().upper() if isinstance(pattern, str) else None
    if pattern not in HATCH_PATTERNS:
        raise ValueError(f'hatch.create pattern_name must be one of {", ".join(sorted(HATCH_PATTERNS))}')
    out.update(document_id=document_id.strip(), boundary_handle=handle.upper(), pattern_name=pattern)

    for key in ('pattern_scale', 'pattern_angle_deg'):
        if key not in out:
            continue
        if pattern == 'SOLID':
            raise ValueError(f'SOLID hatch does not accept {key}')
        out[key] = _finite_number(out[key], f'hatch.create {key} must be a finite number')
        if key == 'pattern_scale' and out[key] <= 0:
            raise ValueError('hatch.create pattern_scale must be positive')
    return out


def _wire_number(value):
    token = f'{value:.4f}'.rstrip('0').rstrip('.')
    return '0' if token == '-0' else token


def _wire_xy(point):
    return ','.join(_wire_number(value) for value in point[:2])


def _prepare_native_point_pair(op, out, first, second):
    _prepare_plan_point(op, out, first)
    _prepare_plan_point(op, out, second)
    if math.dist(out[first][:2], out[second][:2]) <= 1e-6:
        raise ValueError(f'{op} requires distinct {first} and {second} points')
    if _wire_xy(out[first]) == _wire_xy(out[second]):
        raise ValueError(f'{op} requires distinct {first} and {second} wire coordinates')


def prepare(op, args):
    if op not in BATCH2_SCHEMAS:
        raise ValueError('Unsupported operation')
    required, optional = BATCH2_SCHEMAS[op]
    if not required <= args.keys() or args.keys() - required - optional:
        raise ValueError(f'{op}: requires {sorted(required)}, optional {sorted(optional)}')
    out = dict(args)
    if op in ('opening.group_create', 'opening.change_label') and isinstance(out['label'], str):
        if any(ch in out['label'] for ch in '();\\\x03'):
            raise ValueError('Unsafe opening label')
    if op == 'hatch.edit':
        if not optional.intersection(out):
            raise ValueError('hatch.edit requires a pattern, scale or angle')
        # A missing pattern keeps the existing pattern. The bridge checks SOLID on the actual hatch.
        handle = canonical_handle(out.pop('handle'))
        changes = _prepare_hatch(dict(out, boundary_handle=handle, pattern_name=out.get('pattern_name', 'ANSI31')))
        if 'pattern_name' not in out:
            del changes['pattern_name']
        changes['handle'] = changes.pop('boundary_handle')
        return changes
    if op in ('dim.t20_arc', 'dim.t20_radius', 'dim.t20_diameter'):
        _prepare_native_point_pair(op, out, 'pick_point', 'placement_point')
        return out
    if op in ('balcony.create', 'fire_zone.create'):
        pts = out['points']
        min_pts = 3
        if not isinstance(pts, list) or not min_pts <= len(pts) <= 20:
            raise ValueError(f'{op} points must be a list of {min_pts}..20 planar points')
        cleaned = []
        for raw_pt in pts:
            p = point(raw_pt)
            if abs(p[2]) > 1e-6:
                raise ValueError(f'{op} requires planar points with z=0')
            p[2] = 0.0
            if cleaned and math.dist(cleaned[-1][:2], p[:2]) <= 1e-6:
                raise ValueError(f'{op} consecutive points must be distinct')
            cleaned.append(p)
        out['points'] = cleaned
        return out
    if op == 'opening.change_label':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['handle'])
        except ValueError as exc:
            raise ValueError(f'{op} handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} handle must be nonzero')
        raw_label = out['label']
        if not isinstance(raw_label, str):
            raise ValueError(f'{op} label must be a string')
        label = raw_label.strip()
        if not 1 <= len(label) <= 64 or any(ch.isspace() or ch in '"\'\n\r' or ord(ch) < 32 for ch in label):
            raise ValueError(f'{op} label must be 1..64 non-whitespace printable characters')
        out.update(document_id=document_id.strip(), handle=handle, label=label)
        return out
    if op == 'dim.t20_three_line':
        _prepare_native_point_pair(op, out, 'start', 'end')
        return out
    if op == 'symbol.elevation':
        _prepare_native_point_pair(op, out, 'point', 'direction_point')
        return out
    if op == 'symbol.leader':
        for key in ('start', 'elbow', 'text_point'):
            _prepare_plan_point(op, out, key)
        if math.dist(out['start'][:2], out['elbow'][:2]) <= 1e-6:
            raise ValueError(f'{op} requires distinct start and elbow points')
        if math.dist(out['elbow'][:2], out['text_point'][:2]) <= 1e-6:
            raise ValueError(f'{op} requires distinct elbow and text_point points')
        return out
    if op == 'symbol.index':
        _prepare_plan_point(op, out, 'point')
        return out
    if op == 'apron.create':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        raw_handles = out['wall_handles']
        if not isinstance(raw_handles, list) or not 3 <= len(raw_handles) <= 30:
            raise ValueError(f'{op} wall_handles must be a list of 3..30 handles')
        cleaned = []
        seen = set()
        for raw_h in raw_handles:
            try:
                h = canonical_handle(raw_h)
            except ValueError as exc:
                raise ValueError(f'{op} wall_handles must be hexadecimal without 0x prefix') from exc
            if h == '0' or h in seen:
                raise ValueError(f'{op} wall_handles must be distinct nonzero handles')
            seen.add(h)
            cleaned.append(h)
        out.update(document_id=document_id.strip(), wall_handles=cleaned)
        return out
    if op == 'wall.add_insulation':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['handle'])
        except ValueError as exc:
            raise ValueError(f'{op} handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} handle must be nonzero')
        thickness = _finite_number(out.get('thickness', 50.0), f'{op} thickness must be a finite number')
        if not 10.0 <= thickness <= 500.0:
            raise ValueError(f'{op} thickness must be within [10, 500]')
        side = out.get('side', 'interior')
        if side not in ('interior', 'exterior'):
            raise ValueError(f'{op} side must be "interior" or "exterior"')
        out.update(document_id=document_id.strip(), handle=handle, thickness=thickness, side=side)
        return out
    if op == 'roof.cusp_create':
        _prepare_native_point_pair(op, out, 'center', 'radius_point')
        if math.dist(out['center'][:2], out['radius_point'][:2]) < 100.0:
            raise ValueError(f'{op} radius must be at least 100 mm')
        return out
    if op == 'symbol.arrow':
        raw_pts = out['points']
        if not isinstance(raw_pts, list) or not 2 <= len(raw_pts) <= 20:
            raise ValueError(f'{op} requires 2..20 plan points')
        cleaned = [point(p) for p in raw_pts]
        if any(abs(p[2]) > 1e-9 for p in cleaned):
            raise ValueError(f'{op} points must lie in the plan (Z=0)')
        for a, b in zip(cleaned, cleaned[1:]):
            if math.dist(a[:2], b[:2]) < 1.0:
                raise ValueError(f'{op} consecutive points must be at least 1 mm apart')
        out['points'] = cleaned
        return out
    if op == 'symbol.index_pointer':
        for key in ('point', 'range_point', 'bend_point', 'label_point'):
            _prepare_plan_point(op, out, key)
        if math.dist(out['point'][:2], out['range_point'][:2]) < 1.0:
            raise ValueError(f'{op} point and range_point must be at least 1 mm apart')
        if math.dist(out['point'][:2], out['bend_point'][:2]) < 1.0:
            raise ValueError(f'{op} point and bend_point must be at least 1 mm apart')
        if math.dist(out['bend_point'][:2], out['label_point'][:2]) < 1.0:
            raise ValueError(f'{op} bend_point and label_point must be at least 1 mm apart')
        return out
    if op == 'symbol.section':
        for key in ('start', 'end', 'direction_point'):
            _prepare_plan_point(op, out, key)
        if math.dist(out['start'][:2], out['end'][:2]) < 10.0:
            raise ValueError(f'{op} start and end must be at least 10 mm apart')
        if (math.dist(out['direction_point'][:2], out['start'][:2]) < 1.0
                or math.dist(out['direction_point'][:2], out['end'][:2]) < 1.0):
            raise ValueError(f'{op} direction_point must be distinct from start and end')
        return out
    if op == 'symbol.cut':
        _prepare_native_point_pair(op, out, 'start', 'end')
        if math.dist(out['start'][:2], out['end'][:2]) < 10.0:
            raise ValueError(f'{op} start and end must be at least 10 mm apart')
        return out
    if op == 'symbol.leader_add_point':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['handle'])
        except ValueError as exc:
            raise ValueError(f'{op} handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} handle must be nonzero')
        _prepare_plan_point(op, out, 'point')
        out.update(document_id=document_id.strip(), handle=handle)
        return out
    if op == 'dim.t20_multipoint':
        raw_pts = out['points']
        if not isinstance(raw_pts, list) or not 2 <= len(raw_pts) <= 20:
            raise ValueError(f'{op} requires 2..20 plan points')
        cleaned = [point(p) for p in raw_pts]
        if any(abs(p[2]) > 1e-9 for p in cleaned):
            raise ValueError(f'{op} points must lie in the plan (Z=0)')
        for a, b in zip(cleaned, cleaned[1:]):
            if math.dist(a[:2], b[:2]) < 1.0:
                raise ValueError(f'{op} consecutive points must be at least 1 mm apart')
        _prepare_plan_point(op, out, 'dim_line_point')
        out['points'] = cleaned
        return out
    if op == 'girder.create':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            wh = canonical_handle(out['wall_handle'])
        except ValueError as exc:
            raise ValueError(f'{op} wall_handle must be hexadecimal without 0x prefix') from exc
        if wh == '0':
            raise ValueError(f'{op} wall_handle must be nonzero')
        out.update(document_id=document_id.strip(), wall_handle=wh)
        return out
    if op == 'slab.align_roof':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        for key in ('roof_handle', 'slab_handle'):
            try:
                h = canonical_handle(out[key])
            except ValueError as exc:
                raise ValueError(f'{op} {key} must be hexadecimal without 0x prefix') from exc
            if h == '0':
                raise ValueError(f'{op} {key} must be nonzero')
            out[key] = h
        if out['roof_handle'] == out['slab_handle']:
            raise ValueError(f'{op} roof_handle and slab_handle must differ')
        out['document_id'] = document_id.strip()
        return out
    if op == 'dim.t20_merge':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        for key in ('primary_handle', 'merge_handle'):
            try:
                h = canonical_handle(out[key])
            except ValueError as exc:
                raise ValueError(f'{op} {key} must be hexadecimal without 0x prefix') from exc
            if h == '0':
                raise ValueError(f'{op} {key} must be nonzero')
            out[key] = h
        if out['primary_handle'] == out['merge_handle']:
            raise ValueError(f'{op} primary_handle and merge_handle must differ')
        out['document_id'] = document_id.strip()
        return out
    if op == 'symbol.section_index':
        for key in ('point', 'bend_point', 'label_point', 'direction_point'):
            _prepare_plan_point(op, out, key)
        if math.dist(out['point'][:2], out['bend_point'][:2]) < 1.0:
            raise ValueError(f'{op} point and bend_point must be at least 1 mm apart')
        if math.dist(out['bend_point'][:2], out['label_point'][:2]) < 1.0:
            raise ValueError(f'{op} bend_point and label_point must be at least 1 mm apart')
        if math.dist(out['label_point'][:2], out['direction_point'][:2]) < 1.0:
            raise ValueError(f'{op} label_point and direction_point must be at least 1 mm apart')
        return out
    if op == 'symbol.point_index':
        for key in ('point', 'range_point', 'bend_point', 'label_point'):
            _prepare_plan_point(op, out, key)
        if math.dist(out['point'][:2], out['range_point'][:2]) < 1.0:
            raise ValueError(f'{op} point and range_point must be at least 1 mm apart')
        if math.dist(out['point'][:2], out['bend_point'][:2]) < 1.0:
            raise ValueError(f'{op} point and bend_point must be at least 1 mm apart')
        if math.dist(out['bend_point'][:2], out['label_point'][:2]) < 1.0:
            raise ValueError(f'{op} bend_point and label_point must be at least 1 mm apart')
        return out
    if op == 'roof.slope_elevation_create':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['boundary_handle'])
        except ValueError as exc:
            raise ValueError(f'{op} boundary_handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} boundary_handle must be nonzero')
        angle = _finite_number(out['angle'], f'{op} angle must be a finite number')
        if not 0.0 < angle < 90.0:
            raise ValueError(f'{op} angle must be strictly between 0 and 90 degrees')
        elevation = _finite_number(out['elevation'], f'{op} elevation must be a finite number')
        if not -100000.0 <= elevation <= 100000.0:
            raise ValueError(f'{op} elevation must be within [-100000, 100000]')
        out.update(document_id=document_id.strip(), boundary_handle=handle,
                   angle=angle, elevation=elevation)
        return out
    if op == 'wall.set_thickness':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['handle'])
        except ValueError as exc:
            raise ValueError(f'{op} handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} handle must be nonzero')
        thickness = _finite_number(out['thickness'], f'{op} thickness must be a finite number')
        if not 10.0 <= thickness <= 5000.0:
            raise ValueError(f'{op} thickness must be within [10, 5000]')
        out.update(document_id=document_id.strip(), handle=handle, thickness=thickness)
        return out
    if op == 'wall.set_height':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['handle'])
        except ValueError as exc:
            raise ValueError(f'{op} handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} handle must be nonzero')
        height = _finite_number(out['height'], f'{op} height must be a finite number')
        if not 100.0 <= height <= 50000.0:
            raise ValueError(f'{op} height must be within [100, 50000]')
        elevation = _finite_number(out.get('elevation', 0.0), f'{op} elevation must be a finite number')
        keep = out.get('keep_window_sill', True)
        if not isinstance(keep, bool):
            raise ValueError(f'{op} keep_window_sill must be a boolean')
        out.update(document_id=document_id.strip(), handle=handle,
                   height=height, elevation=elevation, keep_window_sill=keep)
        return out
    if op == 'column.align_wall':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['column_handle'])
        except ValueError as exc:
            raise ValueError(f'{op} column_handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} column_handle must be nonzero')
        _prepare_plan_point(op, out, 'wall_edge_point')
        _prepare_plan_point(op, out, 'column_edge_point')
        out.update(document_id=document_id.strip(), column_handle=handle)
        return out
    if op in ('symbol.north_thumb', 'space.outline'):
        _prepare_plan_point(op, out, 'point')
        if op == 'symbol.north_thumb':
            out['angle_deg'] = _finite_number(
                out.get('angle_deg', 90.0), f'{op} angle_deg must be a finite number')
        return out
    if op == 'column.poly_create':
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        try:
            handle = canonical_handle(out['boundary_handle'])
        except ValueError as exc:
            raise ValueError(f'{op} boundary_handle must be hexadecimal without 0x prefix') from exc
        if handle == '0':
            raise ValueError(f'{op} boundary_handle must be nonzero')
        material = out.get('material', 0)
        if type(material) is not int or not 0 <= material <= 6:
            raise ValueError(f'{op} material must be an integer 0..6')
        out.update(document_id=document_id.strip(), boundary_handle=handle, material=material)
        return out
    if op == 'section.path_sign':
        _prepare_native_point_pair(op, out, 'cut_start', 'cut_end')
        _prepare_plan_point(op, out, 'origin')
        if type(out['section_number']) is not int or not 1 <= out['section_number'] <= 99:
            raise ValueError(f'{op} section_number must be an integer 1..99')
        return out
    if op == 'dim.t20_angular':
        for key in ('first_pick', 'second_pick', 'arc_point'):
            _prepare_plan_point(op, out, key)
        if math.dist(out['first_pick'][:2], out['second_pick'][:2]) <= 1e-6:
            raise ValueError('dim.t20_angular requires distinct first_pick and second_pick points')
        return out
    if op == 'dim.wall':
        _prepare_axis_points(out, 'start', 'end', op)
        return out
    if op == 'hatch.create':
        return _prepare_hatch(out)
    if op == 'wall.fix_corner':
        first, second = _plan_points(out, 'corner1', 'corner2', op)
        if any(abs(b - a) <= 1e-6 for a, b in zip(first[:2], second[:2])):
            raise ValueError('wall.fix_corner requires a non-degenerate box')
        out['corner1'], out['corner2'] = first, second
        return out
    if op == 'axis.single_create':
        _prepare_axis_points(out, 'start', 'end')
        overhang = out.get('overhang', 1000.0)
        if type(overhang) not in (int, float) or not 0 <= overhang <= 100000:
            raise ValueError('overhang must be a finite number between 0 and 100000')
        out['overhang'] = float(overhang)
        return out
    if op == 'axis.annotate':
        _prepare_axis_points(out, 'start_point', 'end_point')
        side = out.setdefault('side', 'double')
        if side not in ('double', 'single', 'opposite'):
            raise ValueError('side must be double, single, or opposite')
        label = out.setdefault('start_label', '1')
        if not isinstance(label, str) or not re.fullmatch(r'[A-Za-z0-9]{1,8}', label):
            raise ValueError('start_label must contain 1..8 ASCII letters or digits')
        return out
    if op == 'space.create':
        try:
            out['point'] = point(out['point'])
        except OverflowError as exc:
            raise ValueError('space.create point coordinates must be finite numbers') from exc
        if out['point'][2] != 0:
            raise ValueError('space.create point must lie in the plan (Z=0)')
        return out
    if op == 'axis.rect_create':
        return _prepare_rect_axis(out)
    if op == 'axis.from_walls':
        return _prepare_wall_axis(out)
    if op == 'opening.group_create':
        return _prepare_group_opening(out)
    if op == 'roof.edit':
        if not isinstance(out['document_id'], str) or not out['document_id'].strip():
            raise ValueError('roof.edit document_id required')
        out['document_id'] = out['document_id'].strip()
        out['handle'] = canonical_handle(out['handle'])
        _prepare_com_edit(op, out, optional)
        if 'slope_angle' in out and not 0 < out['slope_angle'] < 90:
            raise ValueError('roof.edit slope_angle must be between 0 and 90 degrees')
        return out
    raise ValueError(op)


def command_payload(op, args):
    def coord(p):
        return ','.join(str(x) for x in p)
    if op == 'space.create':
        x, y = args['point'][:2]
        return f'TSpArea\n{x:.4f},{y:.4f}\n\n'
    elif op == 'dim.wall':
        # The native command hangs when invoked through AutoLISP (command).
        sx, sy = args['start'][:2]
        ex, ey = args['end'][:2]
        return f'TDimWall\n{sx:.4f},{sy:.4f}\n{ex:.4f},{ey:.4f}\n\n'
    elif op == 'dim.t20_arc':
        return f"TDimArc\n{_wire_xy(args['pick_point'])}\n{_wire_xy(args['placement_point'])}\n\n\n"
    elif op == 'dim.t20_radius':
        return f"TDimRad\n{_wire_xy(args['pick_point'])}\n{_wire_xy(args['placement_point'])}\n\n"
    elif op == 'dim.t20_diameter':
        return f"TDimDia\n{_wire_xy(args['pick_point'])}\n{_wire_xy(args['placement_point'])}\n\n"
    elif op == 'balcony.create':
        pts = '\n'.join(_wire_xy(p) for p in args['points'])
        return f"TBalcony\n{pts}\n\n\n"
    elif op == 'roof.slope_elevation_create':
        return (f'TSlopeRoof2\n(handent "{args["boundary_handle"]}")\n'
                f'{_wire_number(args["angle"])}\n{_wire_number(args["elevation"])}\n')
    elif op == 'wall.set_thickness':
        return f'TWallThick\n(handent "{args["handle"]}")\n\n{_wire_number(args["thickness"])}\n'
    elif op == 'wall.set_height':
        flag = 'Y' if args['keep_window_sill'] else 'N'
        return (f'TChHeight\n(handent "{args["handle"]}")\n\n'
                f'{_wire_number(args["height"])}\n{_wire_number(args["elevation"])}\n{flag}\n')
    elif op == 'column.align_wall':
        return (f'TAlignColu\n{_wire_xy(args["wall_edge_point"])}\n'
                f'(handent "{args["column_handle"]}")\n\n'
                f'{_wire_xy(args["column_edge_point"])}\n\n')
    elif op == 'opening.change_label':
        return f'TChWinLab\n(handent "{args["handle"]}")\n\n{args["label"]}\n'
    elif op == 'dim.t20_three_line':
        return f"TDim3\n{_wire_xy(args['start'])}\n{_wire_xy(args['end'])}\n\n"
    elif op == 'symbol.elevation':
        return f"TMElev\n{_wire_xy(args['point'])}\n{_wire_xy(args['direction_point'])}\n\n"
    elif op == 'symbol.leader':
        return (f"TLeader\n{_wire_xy(args['start'])}\n{_wire_xy(args['elbow'])}\n"
                f"{_wire_xy(args['text_point'])}\n\n\n")
    elif op == 'symbol.index':
        return f"TIndexDim\n{_wire_xy(args['point'])}\n\n"
    elif op == 'apron.create':
        lines = ['TOutlna', *(f'(handent "{h}")' for h in args['wall_handles']), '', '', '']
        return '\n'.join(lines)
    elif op == 'wall.add_insulation':
        side_key = 'I' if args['side'] == 'interior' else 'E'
        return (f'TAddInsulate\nT\n{_wire_number(args["thickness"])}\n{side_key}\n'
                f'(handent "{args["handle"]}")\n\n\n')
    elif op == 'roof.cusp_create':
        return f"TCuspRoof\n{_wire_xy(args['center'])}\n{_wire_xy(args['radius_point'])}\n"
    elif op == 'fire_zone.create':
        pts = '\n'.join(_wire_xy(p) for p in args['points'])
        return f"TFireZoneCreate\n{pts}\n\n\n\n"
    elif op == 'symbol.arrow':
        pts = '\n'.join(_wire_xy(p) for p in args['points'])
        return f"TArrow\n{pts}\n\n\n"
    elif op == 'symbol.index_pointer':
        return (f"TIndexPtr\n{_wire_xy(args['point'])}\n{_wire_xy(args['range_point'])}\n"
                f"{_wire_xy(args['bend_point'])}\n{_wire_xy(args['label_point'])}\n\n")
    elif op == 'symbol.section':
        return (f"TSection\n{_wire_xy(args['start'])}\n{_wire_xy(args['end'])}\n"
                f"{_wire_xy(args['direction_point'])}\n\n")
    elif op == 'symbol.cut':
        return f"TSymbCut\n{_wire_xy(args['start'])}\n{_wire_xy(args['end'])}\n\n"
    elif op == 'symbol.leader_add_point':
        return f'TAddLeaderPt\n(handent "{args["handle"]}")\n{_wire_xy(args["point"])}\n\n'
    elif op == 'dim.t20_multipoint':
        head = [_wire_xy(args['points'][0]), _wire_xy(args['points'][1]), _wire_xy(args['dim_line_point'])]
        tail = [_wire_xy(p) for p in args['points'][2:]]
        return '\n'.join(['TDimMP', *head, *tail, '', ''])
    elif op == 'girder.create':
        return f'TGirder\n(handent "{args["wall_handle"]}")\n\n\n'
    elif op == 'slab.align_roof':
        return f'TSlabAlignRoof\n(handent "{args["roof_handle"]}")\n\n(handent "{args["slab_handle"]}")\n\n\n'
    elif op == 'dim.t20_merge':
        return f'TMergeDim\n(handent "{args["primary_handle"]}")\n(handent "{args["merge_handle"]}")\n\n\n'
    elif op == 'symbol.section_index':
        return (f"TSectIndex\n{_wire_xy(args['point'])}\n{_wire_xy(args['bend_point'])}\n"
                f"{_wire_xy(args['label_point'])}\n{_wire_xy(args['direction_point'])}\n\n")
    elif op == 'symbol.point_index':
        return (f"TPointIndex\n{_wire_xy(args['point'])}\n{_wire_xy(args['range_point'])}\n"
                f"{_wire_xy(args['bend_point'])}\n{_wire_xy(args['label_point'])}\n\n")
    elif op == 'symbol.north_thumb':
        return f"TNorthThumb\n{_wire_xy(args['point'])}\n{_wire_number(args['angle_deg'])}\n"
    elif op == 'column.poly_create':
        return f'TPolyColu\n(handent "{args["boundary_handle"]}")\n\n{args["material"]}\n'
    elif op == 'space.outline':
        return f"TSpOutline\n{_wire_xy(args['point'])}\n\n\n"
    elif op == 'section.path_sign':
        return (f"TSectionAll\n{_wire_xy(args['cut_start'])}\n{_wire_xy(args['cut_end'])}\n"
                f"{args['section_number']}\n{_wire_xy(args['origin'])}\n\n")
    elif op == 'dim.t20_angular':
        return '\n'.join(['TDimAng', coord(args['first_pick'][:2]), coord(args['second_pick'][:2]),
                          coord(args['arc_point'][:2]), '', ''])
    elif op == 'wall.fix_corner':
        x1, y1 = args['corner1'][:2]
        x2, y2 = args['corner2'][:2]
        return (f'(progn (command "TFixWallEx" (list {x1:.4f} {y1:.4f} 0.0) '
                f'(list {x2:.4f} {y2:.4f} 0.0) "") (princ))\n')
    elif op == 'opening.group_create':
        lines = ['TGroupOpening', *(f'(handent "{handle}")' for handle in args['handles']), '', args['label']]
        return '\n'.join(lines) + '\n'
    raise ValueError(f'{op} does not use a generic command payload')
