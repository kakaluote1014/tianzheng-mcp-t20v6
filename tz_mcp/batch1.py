"""Batch 1 from upstream c175cd8, adapted for AutoCAD 2020 native_bridge."""
import math
import time
from contextlib import contextmanager
from .batch1_schema import canonical_handle, _finite_number
from .cad import OutcomeUnknown, invoke_document, property_read, retry_document_read, late


def entity_bounds(entity):
    return entity.bounds


def property_write(entity, name, value):
    setattr(entity, name, value)


def column_dxf(c, handle):
    data = c.read_entity_dxf(handle)
    return dict(data, vertices=[tuple(v[:2]) for v in data['vertices']],
                insertion=tuple(data['insertion_11'][:2]) if data['insertion_11'] else None, height=data['height_149'],
                flags=tuple(data['flags']), bulges=[v for code, v in data['pairs'] if code == 50])


def _scalar_dxf(c, handle, fields, timeout, folder, label, *, repeated=()):
    values = {}
    data = c.read_entity_dxf(handle)
    if data.get('handle', handle).upper() != handle.upper():
        raise OutcomeUnknown('DXF handle mismatch')
    for code, raw in data['pairs']:
        if code not in fields or raw is None:
            continue
        value = ' '.join(map(str, raw)) if isinstance(raw, list) else str(raw)
        if code in repeated:
            values.setdefault(code, []).append(value)
        else:
            values.setdefault(code, value)
    return {key: convert(values[group]) if group in values else None
            for group, (key, convert) in fields.items()}


def _dxf_point(value):
    return tuple(float(coordinate) for coordinate in value.strip().strip('()').split())


_ENTITY_DXF_FIELDS = {0: ('type', str), 5: ('handle', str), 8: ('layer', str)}


_TEXT_DXF_FIELDS = {1: ('text', str), 40: ('height', float), 50: ('rotation', float)}


_LINE_DXF_FIELDS = {10: ('start', _dxf_point), 11: ('end', _dxf_point)}


_CIRCLE_DXF_FIELDS = {10: ('center', _dxf_point), 40: ('radius', float)}


_ARC_DXF_FIELDS = {**_CIRCLE_DXF_FIELDS,
                   50: ('start_angle_rad', float), 51: ('end_angle_rad', float)}


def opening_label_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 302: ('label', str)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'OpeningLabel')


def space_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 1: ('name', str), 2: ('number', str),
              10: ('point', _dxf_point), 41: ('area_m2', float), 42: ('perimeter_mm', float),
              43: ('offset_mm', float), 70: ('flags', int)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Space')


def text_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, **_TEXT_DXF_FIELDS}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Text')


def mtext_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 3: ('chunks', list), 1: ('tail', str),
              10: ('insertion', _dxf_point), 40: ('height', float), 41: ('width', float),
              50: ('rotation', float), 71: ('attachment', int)}
    raw = _scalar_dxf(c, handle, fields, timeout, folder, 'MText', repeated=(3,))
    chunks, tail = raw.pop('chunks'), raw.pop('tail')
    raw['text'] = None if chunks is None and tail is None else ''.join(chunks or []) + (tail or '')
    return raw


def dim_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS,
              10: ('def_point', _dxf_point), 13: ('ext1', _dxf_point),
              14: ('ext2', _dxf_point), 15: ('chord_point', _dxf_point),
              42: ('measurement', float), 50: ('rotation', float), 70: ('dim_type', int)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Dimension')


def line_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, **_LINE_DXF_FIELDS}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Line')


def point_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 10: ('point', _dxf_point)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Point')


def circle_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, **_CIRCLE_DXF_FIELDS}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Circle')


def arc_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, **_ARC_DXF_FIELDS}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Arc')


def ellipse_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 10: ('center', _dxf_point), 11: ('major_axis', _dxf_point),
              40: ('radius_ratio', float), 41: ('start_param', float), 42: ('end_param', float)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Ellipse')


def _transform_point(value):
    coordinates = _dxf_point(value)
    if len(coordinates) not in (2, 3) or not all(map(math.isfinite, coordinates)):
        raise ValueError('Expected a finite DXF point')
    return coordinates[:2]


def _transform_vertices(values):
    if len(values) < 2:
        raise ValueError('Expected at least two DXF vertices')
    return [_transform_point(value) for value in values]


_TRANSFORM_DXF_FIELDS = {
    'AcDbLine': ('LINE', _LINE_DXF_FIELDS),
    'AcDbCircle': ('CIRCLE', _CIRCLE_DXF_FIELDS),
    'AcDbArc': ('ARC', _ARC_DXF_FIELDS),
    'AcDbText': ('TEXT', {**_TEXT_DXF_FIELDS, 10: ('insertion', _dxf_point)}),
    'AcDbPolyline': ('LWPOLYLINE', {10: ('vertices', _transform_vertices),
                                   70: ('closed', lambda value: int(value) & 1)}),
}


def polyline_props_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, **_TRANSFORM_DXF_FIELDS['AcDbPolyline'][1],
              38: ('elevation', float), 43: ('constant_width', float),
              42: ('bulges', lambda values: tuple(map(float, values)))}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Polyline properties', repeated=(10, 42))


def transform_dxf(c, handle, object_name, timeout=10.0, folder=None):
    """Read the plan geometry and attributes used to verify an entity transform."""
    from .cad import OutcomeUnknown

    expected_type, geometry = _TRANSFORM_DXF_FIELDS[object_name]
    fields = {0: ('type', str)}
    fields.update({code: (key, _transform_point if convert is _dxf_point else convert)
                   for code, (key, convert) in geometry.items()})
    repeated = (10,) if object_name == 'AcDbPolyline' else ()
    try:
        snapshot = _scalar_dxf(c, handle, fields, timeout, folder, expected_type, repeated=repeated)
    except (OSError, ValueError) as exc:
        raise OutcomeUnknown(f'Malformed {expected_type} DXF for {handle}: {exc}') from exc
    if snapshot['type'] != expected_type:
        raise OutcomeUnknown(f'DXF type mismatch for {handle}: expected {expected_type}, got {snapshot["type"]}')
    for key, value in snapshot.items():
        if value is None or (isinstance(value, float) and not math.isfinite(value)):
            raise OutcomeUnknown(f'Missing or invalid {expected_type} DXF {key} for {handle}')
    return snapshot


def entity_layer_dxf(c, handle, timeout=10.0, folder=None):
    return _scalar_dxf(c, handle, _ENTITY_DXF_FIELDS, timeout, folder, 'Entity layer')


def entity_color_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 62: ('color', int)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Entity color')


def slab_dxf(c, handle, timeout=10.0, folder=None):
    fields = {0: ('type', str), 5: ('handle', str), 8: ('layer', str),
              148: ('elevation', float), 149: ('thickness', float)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Slab')


def opening_dxf(c, handle, *, include_text_height=False):
    data = c.read_entity_dxf(handle)
    return dict(data, insertion=(data['insertion_10'] or [])[:2] or None,
                swing_point=(data['insertion_11'] or [])[:2] or None, mirror_flag=data['flags'][0],
                text_height=next((v for code, v in data['pairs'] if code == 140), None))


def entity_wall_hosts(c, handle):
    return c.read_entity_dxf(handle)['hosts_330']


def is_rectangular_column(e):
    return e.ObjectName=='TDbColumn' and str(e.SectionShapeText)=='矩形'


def hole_areas(c):
    return {h:float(e.HoleArea) for h,e in c.entities().items() if e.ObjectName=='TDbWall'}


def bounds(c,e):
    result=c.describe(e)
    if 'bounds' not in result:raise OutcomeUnknown('Component geometry could not be read')
    return result['bounds']


def _finite_com_bounds(entity):
    low, high = entity_bounds(entity)
    if (len(low) != 3 or len(high) != 3 or not all(map(math.isfinite, (*low, *high)))
            or any(a > b for a, b in zip(low, high))):
        raise ValueError('Expected finite, ordered COM bounds')
    return low, high


SPLIT_CLEARANCE_MM = 10.0


def _split_number(info, key):
    value = info.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _split_area(info, key):
    """HoleArea arrives from COM as text ("1.89"), occasionally as a number.

    Only a finite, non-negative measurement is accepted: a missing property, a
    sentinel such as "nan" or a negative value must never be read as 0 m2.
    """
    value = info.get(key)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _split_along(lo, hi, vertical):
    return (float(lo[1]), float(hi[1])) if vertical else (float(lo[0]), float(hi[0]))


def _split_across(lo, hi, vertical):
    return (float(lo[0]), float(hi[0])) if vertical else (float(lo[1]), float(hi[1]))


def _split_frame(info):
    """Axis frame from the measured bounding box, cross-checked with widths."""
    if 'bounds' not in info:
        raise OutcomeUnknown('Wall geometry could not be read')
    lo, hi = info['bounds']
    x0, x1 = sorted((float(lo[0]), float(hi[0])))
    y0, y1 = sorted((float(lo[1]), float(hi[1])))
    vertical = (y1 - y0) >= (x1 - x0)
    frame = {'vertical': vertical,
             'line': (x0 + x1) / 2.0 if vertical else (y0 + y1) / 2.0,
             'thick': (x1 - x0) if vertical else (y1 - y0),
             'span': (y0, y1) if vertical else (x0, x1)}
    left, right = _split_number(info, 'LeftWidth'), _split_number(info, 'RightWidth')
    if left is not None and right is not None:
        declared = left + right
    else:
        declared = _split_number(info, 'Width')
    if declared is None:
        raise OutcomeUnknown('Wall thickness properties could not be read')
    if abs(declared - frame['thick']) > 1.0:
        raise OutcomeUnknown('Wall bounding box and declared widths disagree')
    return frame


def _split_openings(c, frame):
    """Openings whose bounding box crosses this wall, with their along-wall span."""
    band = (frame['line'] - frame['thick'] / 2.0, frame['line'] + frame['thick'] / 2.0)
    found = []
    for entity in c.entities().values():
        if entity.ObjectName != 'TDbOpening':
            continue
        try:
            info = c.describe(entity)
        except Exception as exc:
            raise OutcomeUnknown('Opening geometry could not be read') from exc
        if 'bounds' not in info:
            raise OutcomeUnknown('Opening bounding box is missing; split clearance unknown')
        along = _split_along(info['bounds'][0], info['bounds'][1], frame['vertical'])
        across = _split_across(info['bounds'][0], info['bounds'][1], frame['vertical'])
        if min(along[1], frame['span'][1]) - max(along[0], frame['span'][0]) <= 0:
            continue
        if min(across[1], band[1]) - max(across[0], band[0]) <= 0:
            continue
        found.append({'handle': str(info['handle']).upper(), 'interval': along})
    return found


def _unique_wall_host(c, handle, *, invalid_host=OutcomeUnknown, allow_duplicate_same_host=False):
    """Resolve DXF 330 references for an opening and require a unique TCH_WALL host."""
    refs = entity_wall_hosts(c, handle)
    broken = [r for r in refs if not r.get('handle')]
    if broken:
        raise OutcomeUnknown(
            'DXF 330 host references could not be resolved: %r' % refs)
    wall_refs = [r for r in refs if str(r['type']).upper() == 'TCH_WALL']
    if allow_duplicate_same_host:
        unique_walls = {str(r['handle']).upper() for r in wall_refs}
        if len(unique_walls) != 1:
            raise invalid_host('Opening host is not a unique TCH_WALL in DXF 330: %r' % refs)
        return next(iter(unique_walls)), refs
    if len(wall_refs) != 1:
        raise invalid_host('Opening host is not a unique TCH_WALL in DXF 330: %r' % refs)
    return str(wall_refs[0]['handle']).upper(), refs


def _validate_move_target(c, args, before=None):
    if args['document_id'] != c.document_id:
        raise ValueError('Entity document_id mismatch')
    handle = args['handle'].upper()
    if before is not None and handle not in before:
        handle = canonical_handle(handle)
        if handle not in before:
            raise ValueError(f'Unknown handle: {args["handle"]}')
    return handle, c.entity(handle, args['document_id'])


def _require_column_dxf(dxf, stage):
    """Validate required column DXF geometry and attributes (codes 10/11/149/70/71/72).

    Strict `is None` checks ensure valid zero values (such as DXF 72 == 0) pass
    while missing fields never falsely compare equal (`None == None`).
    """
    if (dxf.get('type') != 'TCH_COLUMN' or dxf.get('insertion') is None
            or len(dxf.get('vertices') or ()) != 4):
        raise OutcomeUnknown('Column DXF geometry could not be read %s' % stage)
    missing = []
    if dxf.get('height') is None:
        missing.append('height(149)')
    flags = dxf.get('flags')
    if not isinstance(flags, (tuple, list)) or len(flags) != 3:
        missing.append('flags(70/71/72)')
    else:
        for code, val in zip((70, 71, 72), flags):
            if val is None:
                missing.append('flag(%d)' % code)
    if missing:
        raise OutcomeUnknown('Column required DXF fields missing %s: %s'
                             % (stage, ', '.join(missing)))


COPYABLE_OBJECT_NAMES = ('TDbColumn', 'AcDbText', 'AcDbPolyline')


COPY_COORDINATE_TOLERANCE = 0.01


def _copy_snapshot(c, handle, entity, object_name, stage):
    try:
        if object_name == 'TDbColumn':
            dxf = column_dxf(c, handle)
            _require_column_dxf(dxf, stage)
            insertion = tuple(dxf['insertion'])
            vertices = [tuple(vertex) for vertex in dxf['vertices']]
            flags = tuple(dxf['flags'])
            height = dxf['height']
            if (any(len(pt) != 2 or not all(math.isfinite(v) for v in pt)
                    for pt in [insertion, *vertices])
                    or not math.isfinite(height) or height <= 0
                    or any(type(flag) is not int for flag in flags)):
                raise ValueError('Invalid column geometry or flags')
            return {'insertion': insertion, 'vertices': vertices, 'height': height, 'flags': flags}

        def read_com():
            if object_name == 'AcDbText':
                text = entity.TextString
                height = float(entity.Height)
                insertion = tuple(entity.InsertionPoint)
                if (not isinstance(text, str) or not math.isfinite(height) or height <= 0
                        or len(insertion) not in (2, 3)
                        or not all(math.isfinite(v) for v in insertion)):
                    raise ValueError('Invalid text content, height or insertion point')
                return {'insertion': insertion, 'text': text, 'height': height}

            coordinates = tuple(entity.Coordinates)
            closed = entity.Closed
            length = float(entity.Length)
            if (len(coordinates) < 4 or len(coordinates) % 2
                    or not all(math.isfinite(v) for v in coordinates)
                    or not isinstance(closed, bool) or not math.isfinite(length) or length < 0):
                raise ValueError('Invalid polyline coordinates, Closed or Length')
            return {'vertices': list(zip(coordinates[::2], coordinates[1::2])),
                    'closed': closed, 'length': length}

        return retry_document_read(read_com)
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(f'{object_name} {handle} snapshot {stage}: {exc}') from exc


def _verify_copy_snapshot(original, observed, delta, object_name, stage):
    def verify_point(before, after):
        offsets = (*delta, 0.0)
        if len(before) != len(after) or any(
                abs(actual - (value + offset)) > COPY_COORDINATE_TOLERANCE
                for value, actual, offset in zip(before, after, offsets)):
            raise OutcomeUnknown(f'entity.copy {stage}: coordinate mismatch ({before!r} -> {after!r})')

    if 'insertion' in original:
        verify_point(original['insertion'], observed['insertion'])
    if 'vertices' in original:
        if len(original['vertices']) != len(observed['vertices']):
            raise OutcomeUnknown(f'entity.copy {stage}: vertex count mismatch')
        for before, after in zip(original['vertices'], observed['vertices']):
            verify_point(before, after)

    tolerances = {
        'TDbColumn': {'height': 0, 'flags': None},
        'AcDbText': {'height': 1e-4, 'text': None},
        'AcDbPolyline': {'length': 0.01, 'closed': None},
    }
    for field, tolerance in tolerances[object_name].items():
        expected, actual = original[field], observed[field]
        matches = actual == expected if tolerance is None else abs(actual - expected) <= tolerance
        if not matches:
            raise OutcomeUnknown(f'entity.copy {stage}: {field} mismatch ({expected!r} -> {actual!r})')


def copy_entity(c, args, before):
    """Copy one standalone entity in plan and verify both handles."""
    if args['handle'].upper() not in before:
        raise ValueError('Copy source handle is not in owned ModelSpace')
    handle, target = _validate_move_target(c, args)
    try:
        object_name = retry_document_read(lambda: str(target.ObjectName))
        rectangular = (object_name != 'TDbColumn'
                       or retry_document_read(lambda: is_rectangular_column(target)))
    except Exception as exc:
        raise OutcomeUnknown(f'Copy source {handle} type could not be read: {exc}') from exc
    if object_name not in COPYABLE_OBJECT_NAMES:
        raise ValueError(f'entity.copy does not support {object_name}')
    if not rectangular:
        raise ValueError('entity.copy requires a standalone rectangular native column')

    original = _copy_snapshot(c, handle, target, object_name, 'before copy')
    if object_name == 'TDbColumn' and (original['flags'][0] != 1 or original['flags'][2] != 0):
        raise ValueError('entity.copy requires a standard rectangular native column')
    origin = original['vertices'][0] if object_name == 'AcDbPolyline' else original['insertion'][:2]
    dx, dy = args['delta'][:2]
    target_pt = (origin[0] + dx, origin[1] + dy)
    if not all(math.isfinite(v) for v in target_pt):
        raise OutcomeUnknown('Copy target coordinates are not finite')
    response = c.entity_action('copy', args)

    try:
        after = c.entities()
        removed = set(before) - set(after)
        added = set(after) - set(before)
        if removed or len(added) != 1:
            raise OutcomeUnknown(f'entity.copy expected one addition and no removals; '
                                 f'added {sorted(added)}, removed {sorted(removed)}')
        new_handle = added.pop()
        if response['handle'] != new_handle:
            raise OutcomeUnknown('Copy RPC handle mismatch')
        if any(str(after[h].ObjectName) != object_name for h in (handle, new_handle)):
            raise OutcomeUnknown(f'entity.copy object type mismatch for {handle} or {new_handle}')
        source_after = _copy_snapshot(c, handle, after[handle], object_name, 'source after copy')
        copy_after = _copy_snapshot(c, new_handle, after[new_handle], object_name, 'new entity after copy')
        _verify_copy_snapshot(original, source_after, (0, 0), object_name, f'source {handle}')
        _verify_copy_snapshot(original, copy_after, (dx, dy), object_name, f'new entity {new_handle}')
        return {
            'success': True, 'document_id': c.document_id,
            'handles': [new_handle], 'entities': [c.describe(after[new_handle])],
            'evidence': {'copy': {'source_handle': handle, 'new_handle': new_handle,
                                  'object_name': object_name, 'delta': [dx, dy],
                                  'source_origin': list(origin), 'target_origin': list(target_pt),
                                  'before': original, 'source_after': source_after, 'copy_after': copy_after}},
            'validation': {'type': True, 'properties': True, 'reopen': 'pending',
                           'geometry': ('verified_dxf_10_and_11' if object_name == 'TDbColumn'
                                        else 'verified_com_geometry')},
        }
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(f'entity.copy readback failed for {handle}: {exc}') from exc


TRANSFORMABLE_OBJECT_NAMES = frozenset({
    'AcDbText', 'AcDbPolyline', 'AcDbLine', 'AcDbCircle', 'AcDbArc',
})


MIRRORABLE_OBJECT_NAMES = frozenset({'AcDbLine', 'AcDbCircle', 'AcDbArc', 'AcDbPolyline'})


def _verify_transform(before, after, map_point, angle_rad=0.0, *,
                      scale_factor=1.0, mirror_angle=None):
    for key, value in before.items():
        actual = after[key]
        if key in ('start', 'end', 'center', 'insertion'):
            _verify_primitive_point(f'DXF {key}', actual, map_point(value), 0.05)
        elif key == 'vertices':
            if len(actual) != len(value):
                raise OutcomeUnknown('DXF vertex count changed during transform')
            for index, (original, updated) in enumerate(zip(value, actual)):
                _verify_primitive_point(f'DXF vertex {index}', updated, map_point(original), 0.05)
        elif key in ('start_angle_rad', 'end_angle_rad', 'rotation'):
            expected = value + angle_rad
            if mirror_angle is not None and key in ('start_angle_rad', 'end_angle_rad'):
                opposite = 'end_angle_rad' if key == 'start_angle_rad' else 'start_angle_rad'
                # Reflection reverses the sweep, so the original end becomes the start.
                expected = (2 * mirror_angle - before[opposite]) % math.tau
            _verify_rotation(f'DXF {key}', actual, expected, 1e-3)
        elif key in ('radius', 'height'):
            _verify_edit_number(f'DXF {key}', actual, value * scale_factor, 0.05)
        elif actual != value:
            raise OutcomeUnknown(f'DXF {key} changed during transform')


def transform_entity(c, op, args, before):
    handle, entity = _validate_move_target(c, args, before)
    object_name = str(property_read(entity, 'ObjectName'))
    if object_name not in TRANSFORMABLE_OBJECT_NAMES:
        raise ValueError(f'{op} does not support ObjectName {object_name}')
    before_dxf = transform_dxf(c, handle, object_name)

    if op == 'entity.move':
        dx, dy, _ = args['delta']
        angle_rad = 0.0

        def map_point(pt):
            return pt[0] + dx, pt[1] + dy

        evidence = {'delta': args['delta']}
        c.transform(handle, moveFrom=[0, 0, 0], moveTo=args['delta'])
    else:
        cx, cy, _ = args['base_point']
        angle_rad = math.radians(args['angle_deg'])
        cosine, sine = math.cos(angle_rad), math.sin(angle_rad)

        def map_point(pt):
            x, y = pt[0] - cx, pt[1] - cy
            return cx + x * cosine - y * sine, cy + x * sine + y * cosine

        evidence = {'base_point': args['base_point'], 'angle_deg': args['angle_deg']}
        _run_rotate_command(c, handle, args['base_point'], args['angle_deg'])

    with _verify_mutation():
        updated = _after_edit(c, op, handle, before, object_name)
        after_dxf = transform_dxf(c, handle, object_name)
        _verify_transform(before_dxf, after_dxf, map_point, angle_rad)
        return _part_edit_result(c, handle, updated, op.split('.')[1], {
            'object_name': object_name, **evidence,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
        }, geometry='verified_dxf')


def _scale_pt(pt, base, factor):
    return (base[0] + (pt[0] - base[0]) * factor,
            base[1] + (pt[1] - base[1]) * factor)


def scale_entity(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    object_name = str(property_read(entity, 'ObjectName'))
    if object_name not in TRANSFORMABLE_OBJECT_NAMES:
        raise ValueError(f'entity.scale does not support ObjectName {object_name}')
    before_dxf = transform_dxf(c, handle, object_name)
    base = args['base_point']
    factor = args['scale_factor']
    c.entity_action('scale', args)

    with _verify_mutation():
        updated = _after_edit(c, 'entity.scale', handle, before, object_name)
        after_dxf = transform_dxf(c, handle, object_name)
        _verify_transform(before_dxf, after_dxf, lambda pt: _scale_pt(pt, base, factor),
                          scale_factor=factor)
        return _part_edit_result(c, handle, updated, 'scale', {
            'object_name': object_name, 'base_point': base, 'scale_factor': factor,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
        }, geometry='verified_dxf')


def _mirror_pt(pt, a, u):
    vx, vy = pt[0] - a[0], pt[1] - a[1]
    projection = vx * u[0] + vy * u[1]
    fx, fy = a[0] + projection * u[0], a[1] + projection * u[1]
    return 2 * fx - pt[0], 2 * fy - pt[1]


def mirror_entity(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    object_name = str(property_read(entity, 'ObjectName'))
    if object_name not in MIRRORABLE_OBJECT_NAMES:
        raise ValueError(f'entity.mirror does not support ObjectName {object_name}')
    before_dxf = transform_dxf(c, handle, object_name)
    axis_start, axis_end = args['axis_start'], args['axis_end']
    x1, y1, _ = axis_start
    x2, y2, _ = axis_end
    erase_source = args['erase_source']
    response = c.entity_action('mirror', args)

    with _verify_mutation():
        after = c.entities()
        added, removed = set(after) - set(before), set(before) - set(after)
        if erase_source and not added and not removed:
            target_handle = handle
        elif len(added) == 1 and removed == ({handle} if erase_source else set()):
            target_handle = next(iter(added))
        else:
            raise OutcomeUnknown('Unexpected entity handle changes during entity.mirror')
        if response['handle'] != target_handle:
            raise OutcomeUnknown('Mirror RPC handle mismatch')
        if not erase_source:
            if (str(property_read(after[handle], 'ObjectName')) != object_name
                    or transform_dxf(c, handle, object_name) != before_dxf):
                raise OutcomeUnknown('Source entity changed during entity.mirror')
        target = after[target_handle]
        if str(property_read(target, 'ObjectName')) != object_name:
            raise OutcomeUnknown('COM type changed during entity.mirror')
        after_dxf = transform_dxf(c, target_handle, object_name)
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        unit = (dx / length, dy / length)
        _verify_transform(before_dxf, after_dxf, lambda pt: _mirror_pt(pt, axis_start, unit),
                          mirror_angle=math.atan2(dy, dx))
        return {'success': True, 'document_id': c.document_id, 'handles': [target_handle],
                'entities': [c.describe(target)], 'evidence': {'mirror': {
                    'source_handle': handle, 'result_handle': target_handle, 'erase_source': erase_source,
                    'object_name': object_name, 'axis_start': axis_start, 'axis_end': axis_end,
                    'dxf_before': before_dxf, 'dxf_after': after_dxf,
                }}, 'validation': {'type': True, 'properties': True,
                                   'geometry': 'verified_dxf', 'reopen': 'pending'}}


def _require_opening_clearance(c, handle, frame, station, width, *, host_handle=None):
    half_width = width / 2.0
    low, high = frame['span']
    if station - half_width < low + SPLIT_CLEARANCE_MM or station + half_width > high - SPLIT_CLEARANCE_MM:
        raise ValueError('Opening target position is too close to the wall end')

    target_low = station - half_width - SPLIT_CLEARANCE_MM
    target_high = station + half_width + SPLIT_CLEARANCE_MM
    for other in _split_openings(c, frame):
        if other['handle'] == handle:
            continue
        if min(target_high, other['interval'][1]) <= max(target_low, other['interval'][0]):
            continue
        if host_handle is not None:
            refs = entity_wall_hosts(c, other['handle'])
            if any(str(ref['type']).upper() == 'TCH_WALL'
                   and str(ref['handle']).upper() == host_handle for ref in refs):
                raise ValueError('Opening target position overlaps another opening')
            if any(not ref.get('handle') for ref in refs):
                raise OutcomeUnknown(f'Could not resolve overlapping opening {other["handle"]} host references')
            continue
        raise ValueError('Opening target position overlaps another opening')


DELETABLE_OBJECT_NAMES = {
    'TDbOpening', 'TDbColumn', 'TDbWall', 'TDbSlab', 'TDbSlopeRoof',
    'TDbRectStair', 'TDbLineStair', 'AcDbText', 'AcDbPolyline',
}


def _wait_hole_area_match(c, handle, before, expected_delta, timeout=5.0):
    """Poll wall HoleArea until target wall shifts by expected_delta (positive or negative)."""
    deadline = time.monotonic() + timeout
    seen = None
    while True:
        after = hole_areas(c)
        if set(after) != set(before):
            seen = f'wall handles changed {len(before)} -> {len(after)}'
        else:
            delta = after[handle] - before[handle]
            others_ok = all(abs(after[h] - before[h]) <= 0.02 for h in before if h != handle)
            seen = f'expected delta {expected_delta:.4f}, got {delta:.4f}, others_ok={others_ok}'
            if abs(delta - expected_delta) <= 0.02 and others_ok:
                return after
        if time.monotonic() >= deadline:
            raise OutcomeUnknown(f'Host wall hole-area update mismatch ({seen})')
        time.sleep(0.25)


def _run_rotate_command(c, handle, origin, angle_deg):
    c.transform(handle, origin=[*origin[:2], 0], rotateDeg=angle_deg)
    return tuple(origin[:2])


def rotate_column(c, args, before):
    """Rotate a standalone rectangular native column around its DXF 11 insertion via transform_entity."""
    handle, col = _validate_move_target(c, args)
    if not is_rectangular_column(col):
        raise ValueError('column.rotate requires a rectangular native column')
    before_dxf = column_dxf(c, handle)
    _require_column_dxf(before_dxf, 'before rotate')
    before_bulges = before_dxf.get('bulges')
    if before_bulges is not None and (len(before_bulges) != 4
                                     or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in before_bulges)):
        raise OutcomeUnknown('Column DXF bulges (code 50) invalid before rotate')
    angle_deg = float(args['angle_deg'])
    origin = _run_rotate_command(c, handle, before_dxf['insertion'], angle_deg)
    try:
        after = c.entities()
        if set(after) != set(before):
            raise OutcomeUnknown('Entity handles changed during column.rotate')
        after_dxf = column_dxf(c, handle)
        _require_column_dxf(after_dxf, 'after rotate')
        if (abs(after_dxf['insertion'][0] - origin[0]) > 0.01
                or abs(after_dxf['insertion'][1] - origin[1]) > 0.01):
            raise OutcomeUnknown('Column insertion shifted during rotate: %r -> %r'
                                 % (origin, after_dxf['insertion']))
        rad = math.radians(angle_deg)
        cos_a, sin_a = math.cos(rad), math.sin(rad)
        for b_pt, a_pt in zip(before_dxf['vertices'], after_dxf['vertices']):
            rx = b_pt[0] - origin[0]
            ry = b_pt[1] - origin[1]
            exp_x = origin[0] + rx * cos_a - ry * sin_a
            exp_y = origin[1] + rx * sin_a + ry * cos_a
            if abs(a_pt[0] - exp_x) > 0.05 or abs(a_pt[1] - exp_y) > 0.05:
                raise OutcomeUnknown('Column vertex rotation mismatch after rotate')
        if after_dxf['height'] != before_dxf['height'] or after_dxf['flags'] != before_dxf['flags']:
            raise OutcomeUnknown('Column properties changed unexpectedly during rotate')
        after_bulges = after_dxf.get('bulges')
        if after_bulges is not None:
            if (len(after_bulges) != 4
                    or any(abs(float(v)) > 1e-6 for v in after_bulges)):
                raise OutcomeUnknown('Column DXF bulges (code 50) changed during rotate: %r' % (after_bulges,))
        info = c.describe(after[handle])
        return {
            'success': True,
            'document_id': c.document_id,
            'handles': [handle],
            'entities': [info],
            'evidence': {
                'rotate': {
                    'handle': handle,
                    'angle_deg': angle_deg,
                    'insertion_before': list(origin),
                    'insertion_after': list(after_dxf['insertion']),
                    'vertices_before': [list(p) for p in before_dxf['vertices']],
                    'vertices_after': [list(p) for p in after_dxf['vertices']],
                    'height': after_dxf['height'],
                    'flags': list(after_dxf['flags']),
                    'bulges': list(after_bulges) if after_bulges is not None else None,
                },
            },
            'validation': {'type': True, 'properties': True,
                           'geometry': 'verified_dxf_10_11_and_50',
                           'reopen': 'pending'},
        }
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(str(exc)) from exc


def edit_wall(c, args, before):
    """Edit an existing native TDbWall's thickness/height via pure COM properties."""
    handle, wall = _validate_move_target(c, args)
    if wall.ObjectName != 'TDbWall':
        raise ValueError('wall.edit requires a native wall')
    prop_map = (('left_width', 'LeftWidth'), ('right_width', 'RightWidth'), ('height', 'Height'))
    before_props = {}
    for _, com_name in prop_map:
        try:
            before_props[com_name] = float(property_read(wall, com_name))
        except Exception as exc:
            raise OutcomeUnknown(f'Wall {com_name} could not be read before edit') from exc
    holes_before = hole_areas(c)
    wanted = {com_name: float(args[arg_key]) for arg_key, com_name in prop_map if arg_key in args}
    try:
        for com_name, value in wanted.items():
            property_write(wall, com_name, value)
        invoke_document(lambda: wall, 'Update')
        after = c.entities()
        if set(after) != set(before):
            raise OutcomeUnknown('Entity handles changed during wall.edit')
        updated = after[handle]
        after_props = {}
        for _, com_name in prop_map:
            after_props[com_name] = float(property_read(updated, com_name))
            expected = wanted.get(com_name, before_props[com_name])
            if abs(after_props[com_name] - expected) > 0.01:
                raise OutcomeUnknown(f'Wall {com_name} readback mismatch: expected {expected:g}, got {after_props[com_name]:g}')
        holes_after = hole_areas(c)
        if set(holes_after) != set(holes_before) or any(
                abs(holes_after[h] - holes_before[h]) > 0.02 for h in holes_before):
            raise OutcomeUnknown('Wall hole area changed unexpectedly during wall.edit')
        info = c.describe(updated)
        return {
            'success': True,
            'document_id': c.document_id,
            'handles': [handle],
            'entities': [info],
            'evidence': {
                'edit': {
                    'handle': handle,
                    'properties_before': before_props,
                    'properties_requested': wanted,
                    'properties_after': after_props,
                    'hole_area_before': holes_before[handle],
                    'hole_area_after': holes_after[handle],
                },
            },
            'validation': {'type': True, 'properties': True,
                           'host': 'preserved_hole_area',
                           'reopen': 'pending'},
        }
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(str(exc)) from exc


def relabel_opening(c, args, before):
    """Change the native opening label and verify its dimensions and host."""
    handle, opening = _validate_move_target(c, args, before)
    if str(property_read(opening, 'ObjectName')) != 'TDbOpening':
        raise ValueError('opening.relabel requires a native opening')
    host_handle, _ = _unique_wall_host(c, handle, invalid_host=ValueError)
    before_label = str(property_read(opening, 'Label'))
    names = ('Width', 'Height', 'WinSill')
    before_props = _edit_properties(opening, names)
    before_dxf = opening_label_dxf(c, handle)
    if before_dxf['type'] != 'TCH_OPENING':
        raise OutcomeUnknown('Opening DXF type could not be verified before relabel')
    holes_before = hole_areas(c)
    if host_handle not in holes_before:
        raise ValueError('Opening host is not a native wall in ModelSpace')
    if any(not math.isfinite(area) for area in holes_before.values()):
        raise OutcomeUnknown('Wall HoleArea is not finite before relabel')

    label = args['label']
    with _verify_mutation():
        property_write(opening, 'Label', label)
        invoke_document(lambda: opening, 'Update')
        updated = _after_edit(c, 'opening.relabel', handle, before, 'TDbOpening')
        after_label = str(property_read(updated, 'Label'))
        if after_label != label:
            raise OutcomeUnknown(f'Opening COM Label mismatch: expected {label!r}, got {after_label!r}')
        after_props = _edit_properties(updated, names)
        for name in names:
            _verify_edit_number(f'Opening COM {name}', after_props[name], before_props[name], 0.01)
        after_dxf = opening_label_dxf(c, handle)
        if after_dxf['type'] != 'TCH_OPENING' or after_dxf['label'] != label:
            raise OutcomeUnknown(f'Opening DXF type or 302 label mismatch after relabel: {after_dxf}')
        if _unique_wall_host(c, handle)[0] != host_handle:
            raise OutcomeUnknown('Opening host changed during relabel')
        _wait_hole_area_match(c, host_handle, holes_before, 0.0)
        evidence = {'host_handle': host_handle, 'label_before': before_label,
                    'label_requested': label, 'label_after': after_label, 'dxf_before': before_dxf,
                    'dxf_after': after_dxf, 'properties_after': after_props}
        return _part_edit_result(c, handle, updated, 'relabel', evidence,
                                 dxf='verified_302', host='verified_dxf_330_and_hole_areas')


def edit_opening(c, args, before):
    """Edit native opening dimensions via COM and verify the DXF and host effects."""
    handle, opening = _validate_move_target(c, args, before)
    if str(opening.ObjectName) != 'TDbOpening':
        raise ValueError('opening.edit requires a native opening')
    host_handle, _ = _unique_wall_host(c, handle, invalid_host=ValueError)
    prop_map = (('width', 'Width'), ('height', 'Height'), ('sill', 'WinSill'))
    dxf_options = {}
    if 'text_height' in args:
        prop_map += (('text_height', 'TextHeight'),)
        dxf_options['include_text_height'] = True
    before_props = {}
    for _, com_name in prop_map:
        try:
            value = float(property_read(opening, com_name))
        except Exception as exc:
            raise OutcomeUnknown(f'Opening {com_name} could not be read before edit') from exc
        if not math.isfinite(value):
            raise OutcomeUnknown(f'Opening {com_name} is not finite before edit')
        if com_name == 'TextHeight' and value <= 0:
            raise OutcomeUnknown('Opening TextHeight is not positive before edit')
        before_props[com_name] = value
    before_dxf = opening_dxf(c, handle, **dxf_options)
    insertion = before_dxf['insertion']
    if before_dxf['type'] != 'TCH_OPENING' or insertion is None or not all(map(math.isfinite, insertion)):
        raise OutcomeUnknown('Opening DXF geometry could not be read before edit')
    try:
        holes_before = hole_areas(c)
    except Exception as exc:
        raise OutcomeUnknown('Wall HoleArea could not be read before edit') from exc
    if host_handle not in holes_before:
        raise ValueError('Opening host is not a native wall in ModelSpace')
    if any(not math.isfinite(area) for area in holes_before.values()):
        raise OutcomeUnknown('Wall HoleArea is not finite before edit')
    if 'width' in args:
        host_wall = c.entity(host_handle, args['document_id'])
        frame = _split_frame(c.describe(host_wall))
        station = insertion[1] if frame['vertical'] else insertion[0]
        _require_opening_clearance(c, handle, frame, station, args['width'], host_handle=host_handle)

    wanted = {com_name: float(args[arg_key]) for arg_key, com_name in prop_map if arg_key in args}
    expected = {**before_props, **wanted}
    try:
        for com_name, value in wanted.items():
            property_write(opening, com_name, value)
        invoke_document(lambda: opening, 'Update')
        after = c.entities()
        if set(after) != set(before):
            raise OutcomeUnknown('Entity handles changed during opening.edit')
        updated = after[handle]
        if str(updated.ObjectName) != 'TDbOpening':
            raise OutcomeUnknown('Opening COM type changed during edit')
        after_props = {}
        for com_name, target in expected.items():
            value = float(property_read(updated, com_name))
            if not abs(value - target) <= 0.01:
                raise OutcomeUnknown(f'Opening {com_name} readback mismatch: expected {target:g}, got {value:g}')
            after_props[com_name] = value
        after_dxf = opening_dxf(c, handle, **dxf_options)
        if after_dxf['type'] != 'TCH_OPENING' or after_dxf['insertion'] is None:
            raise OutcomeUnknown('Opening DXF geometry could not be read after edit')
        for key, com_name in prop_map[:2]:
            value = after_dxf[key]
            if value is None or not abs(value - expected[com_name]) <= 0.5:
                raise OutcomeUnknown(f'Opening DXF {key} mismatch after edit: {value!r} vs {expected[com_name]:g}')
        if 'text_height' in args:
            _verify_edit_number('Opening DXF 140', after_dxf.get('text_height'), args['text_height'], 0.05)
        if not math.dist(insertion, after_dxf['insertion']) <= 0.5:
            raise OutcomeUnknown('Opening DXF insertion shifted during edit')
        if _unique_wall_host(c, handle)[0] != host_handle:
            raise OutcomeUnknown('Opening host changed during edit')
        expected_delta = (after_props['Width'] * after_props['Height']
                          - before_props['Width'] * before_props['Height']) / 1_000_000.0
        holes_after = _wait_hole_area_match(c, host_handle, holes_before, expected_delta)
        return {
            'success': True,
            'document_id': c.document_id,
            'handles': [handle],
            'entities': [c.describe(updated)],
            'evidence': {
                'edit': {
                    'handle': handle,
                    'host_handle': host_handle,
                    'properties_before': before_props,
                    'properties_requested': wanted,
                    'properties_after': after_props,
                    'dxf_before': before_dxf,
                    'dxf_after': after_dxf,
                    'host_hole_area_before': holes_before[host_handle],
                    'host_hole_area_after': holes_after[host_handle],
                    'expected_hole_area_delta': expected_delta,
                },
            },
            'validation': {'type': True, 'properties': True,
                           'geometry': 'verified_com_and_dxf_40_41',
                           'host': 'verified_dxf_330_and_hole_area_delta',
                           'reopen': 'pending'},
        }
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(str(exc)) from exc


@contextmanager
def _verify_mutation():
    try:
        yield
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(str(exc)) from exc


def _edit_properties(entity, names):
    props = {}
    for name in names:
        value = property_read(entity, name)
        if name == 'TextString':
            props[name] = str(value)
        else:
            number = float(value)
            if not math.isfinite(number):
                raise OutcomeUnknown(f'COM {name} is not finite')
            props[name] = number
    return props


def _after_edit(c, op, handle, before, object_name):
    after = c.entities()
    if set(after) != set(before):
        raise OutcomeUnknown(f'Entity handles changed during {op}')
    updated = after[handle]
    if str(property_read(updated, 'ObjectName')) != object_name:
        raise OutcomeUnknown(f'COM type changed during {op}')
    return updated


def _apply_com_edit(c, op, handle, entity, before, expected_type, wanted, names):
    for name, value in wanted.items():
        property_write(entity, name, value)
    invoke_document(lambda: entity, 'Update')
    updated = _after_edit(c, op, handle, before, expected_type)
    return updated, _edit_properties(updated, names)


def _verify_edit_number(label, value, expected, tolerance):
    if value is None or not abs(value - expected) <= tolerance:
        raise OutcomeUnknown(f'{label} readback mismatch: expected {expected!r}, got {value!r}')


def _verify_rotation(label, value, expected, tolerance):
    if value is None or not abs((value - expected + math.pi) % math.tau - math.pi) <= tolerance:
        raise OutcomeUnknown(f'{label} rotation mismatch: expected {expected!r}, got {value!r}')


def _part_edit_result(c, handle, updated, operation, evidence, **validation):
    return {'success': True, 'document_id': c.document_id, 'handles': [handle],
            'entities': [c.describe(updated)], 'evidence': {operation: {'handle': handle, **evidence}},
            'validation': {'type': True, 'properties': True, **validation, 'reopen': 'pending'}}


def edit_space(c, args, before):
    handle, space = _validate_move_target(c, args, before)
    if str(property_read(space, 'ObjectName')) != 'TDbSpace':
        raise ValueError('space.edit requires a native TDbSpace')
    before_name = str(property_read(space, 'Name'))
    with _verify_mutation():
        before_dxf = space_dxf(c, handle)
        if before_dxf['type'] != 'TCH_SPACE' or any(
                value is None or not math.isfinite(value)
                for value in (before_dxf['area_m2'], before_dxf['perimeter_mm'])):
            raise OutcomeUnknown('Space DXF type, area, or perimeter could not be verified before edit')

    name = args['name']
    with _verify_mutation():
        property_write(space, 'Name', name)
        invoke_document(lambda: space, 'Update')
        updated = _after_edit(c, 'space.edit', handle, before, 'TDbSpace')
        after_name = str(property_read(updated, 'Name'))
        if after_name != name:
            raise OutcomeUnknown('Space COM Name readback mismatch')
        after_dxf = space_dxf(c, handle)
        if after_dxf['type'] != 'TCH_SPACE' or after_dxf['name'] != name:
            raise OutcomeUnknown('Space DXF type or name readback mismatch')
        if after_dxf['number'] != before_dxf['number']:
            raise OutcomeUnknown('Space DXF number changed during edit')
        _verify_edit_number('Space DXF area', after_dxf['area_m2'], before_dxf['area_m2'], 0.01)
        _verify_edit_number('Space DXF perimeter', after_dxf['perimeter_mm'], before_dxf['perimeter_mm'], 0.5)
        return _part_edit_result(c, handle, updated, 'space_edit', {
            'name_before': before_name, 'name_requested': name, 'name_after': after_name,
            'area_m2': after_dxf['area_m2'], 'perimeter_mm': after_dxf['perimeter_mm'],
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
        }, dxf='verified_1_2_41_42')


def _add_primitive(c, before, kind, args):
    with _verify_mutation():
        created = c.add_geometry(kind.lower(), args)
        return _verify_primitive_creation(c, before, created['handle'], kind)


def _verify_primitive_creation(c, before, handle, kind, *, object_names=()):
    after = c.entities()
    if set(after) - set(before) != {handle} or set(before) - set(after):
        raise OutcomeUnknown(f'Unexpected ModelSpace handle changes during {kind} creation')
    entity = after[handle]
    if str(property_read(entity, 'ObjectName')) not in (object_names or ('AcDb' + kind,)):
        raise OutcomeUnknown(f'COM type mismatch for {kind} {handle}')
    return handle, entity


def _verify_primitive_point(label, actual, expected, tolerance):
    if actual is None or len(actual) < 2 or not math.dist(actual[:2], expected[:2]) <= tolerance:
        raise OutcomeUnknown(f'{label} readback mismatch: expected {expected!r}, got {actual!r}')


def _primitive_result(c, handle, entity, kind, evidence, dxf, groups, *, dxf_type=None):
    if dxf['type'] != (dxf_type or kind.upper()):
        raise OutcomeUnknown(f'DXF type mismatch for {kind} {handle}')
    return {'success': True, 'document_id': c.document_id, 'handles': [handle],
            'entities': [c.describe(entity)], 'evidence': {kind: {**evidence, 'dxf': dxf}},
            'validation': {'type': True, 'properties': True, 'dxf': f'verified_{groups}',
                           'reopen': 'pending'}}


def create_line(c, args, before):
    with _verify_mutation():
        handle, entity = _add_primitive(c, before, 'Line', args)
        start = list(property_read(entity, 'StartPoint'))
        end = list(property_read(entity, 'EndPoint'))
        _verify_primitive_point('COM StartPoint', start, args['start'], 0.01)
        _verify_primitive_point('COM EndPoint', end, args['end'], 0.01)
        dxf = line_dxf(c, handle)
        _verify_primitive_point('DXF 10', dxf['start'], args['start'], 0.5)
        _verify_primitive_point('DXF 11', dxf['end'], args['end'], 0.5)
        evidence = {'start': start, 'end': end, 'length': math.dist(start[:2], end[:2])}
        return _primitive_result(c, handle, entity, 'line', evidence, dxf, '10_11')


def _verify_point_coordinates(label, actual, expected):
    if (not isinstance(actual, (list, tuple)) or len(actual) != 3
            or any(isinstance(value, bool) or not isinstance(value, (int, float))
                   or not math.isfinite(value) for value in actual)
            or not math.dist(actual, expected) <= 0.01):
        raise OutcomeUnknown(f'{label} readback mismatch: expected {expected!r}, got {actual!r}')


def create_point(c, args, before):
    point = args['point']
    handle, entity = _add_primitive(c, before, 'Point', args)
    with _verify_mutation():
        expected_handle = canonical_handle(handle)
        if expected_handle == '0' or canonical_handle(property_read(entity, 'Handle')) != expected_handle:
            raise OutcomeUnknown(f'COM handle mismatch for Point {handle}')
        coordinates = property_read(entity, 'Coordinates')
        _verify_point_coordinates('COM Coordinates', coordinates, point)
        dxf = point_dxf(c, handle)
        if canonical_handle(dxf['handle']) != expected_handle:
            raise OutcomeUnknown(f'DXF handle mismatch for Point {handle}')
        _verify_point_coordinates('DXF 10', dxf['point'], point)
        return _primitive_result(c, handle, entity, 'point', {'coordinates': list(coordinates)}, dxf, '10')


def _verify_com_center_radius(entity, args):
    center = list(property_read(entity, 'Center'))
    radius = float(property_read(entity, 'Radius'))
    _verify_primitive_point('COM Center', center, args['center'], 0.01)
    _verify_edit_number('COM Radius', radius, args['radius'], 0.01)
    return {'center': center, 'radius': radius}


def _verify_dxf_center_radius(dxf, args):
    _verify_primitive_point('DXF 10', dxf['center'], args['center'], 0.5)
    _verify_edit_number('DXF 40', dxf['radius'], args['radius'], 0.5)


def create_circle(c, args, before):
    with _verify_mutation():
        handle, entity = _add_primitive(c, before, 'Circle', args)
        evidence = _verify_com_center_radius(entity, args)
        dxf = circle_dxf(c, handle)
        _verify_dxf_center_radius(dxf, args)
        return _primitive_result(c, handle, entity, 'circle', evidence, dxf, '10_40')


def create_arc(c, args, before):
    start_rad = math.radians(args['start_angle_deg'])
    end_rad = math.radians(args['end_angle_deg'])
    with _verify_mutation():
        handle, entity = _add_primitive(c, before, 'Arc', args)
        evidence = _verify_com_center_radius(entity, args)
        _verify_rotation('COM StartAngle', float(property_read(entity, 'StartAngle')), start_rad, 1e-4)
        _verify_rotation('COM EndAngle', float(property_read(entity, 'EndAngle')), end_rad, 1e-4)
        dxf = arc_dxf(c, handle)
        _verify_dxf_center_radius(dxf, args)
        _verify_rotation('DXF 50', dxf['start_angle_rad'], start_rad, 1e-3)
        _verify_rotation('DXF 51', dxf['end_angle_rad'], end_rad, 1e-3)
        evidence.update(start_angle_deg=args['start_angle_deg'], end_angle_deg=args['end_angle_deg'],
                        start_angle_rad=start_rad, end_angle_rad=end_rad)
        return _primitive_result(c, handle, entity, 'arc', evidence, dxf, '10_40_50_51')


_POLYLINE_NUMBERS = (('elevation', 'Elevation', 38), ('constant_width', 'ConstantWidth', 43))


def create_rectangle(c, args, before):
    first, second = args['corner1'], args['corner2']
    x0, x1 = sorted((first[0], second[0]))
    y0, y1 = sorted((first[1], second[1]))
    vertices = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    width, height = x1 - x0, y1 - y0
    expected_area = width * height

    with _verify_mutation():
        result = c.add_geometry('polyline', dict(points=vertices, closed=True,
            elevation=args.get('elevation', 0), constant_width=args.get('constant_width', 0)))
        handle = result['handle']
        handle, entity = _verify_primitive_creation(c, before, handle, 'Polyline')
        if not bool(property_read(entity, 'Closed')):
            raise OutcomeUnknown('COM Closed readback mismatch for rectangle')
        area = float(property_read(entity, 'Area'))
        if not (math.isfinite(area) and math.isfinite(expected_area)):
            raise OutcomeUnknown('Rectangle area must be finite')
        _verify_edit_number('COM rectangle area', area, expected_area, max(1.0, 0.005 * expected_area))
        dxf = polyline_props_dxf(c, handle)
        if dxf['closed'] != 1 or len(dxf['vertices'] or ()) != 4:
            raise OutcomeUnknown('Rectangle DXF must describe a closed four-vertex polyline')
        for actual, expected in zip(dxf['vertices'], vertices):
            _verify_primitive_point('DXF 10 rectangle vertex', actual, expected, 0.5)
        for key, _, group in _POLYLINE_NUMBERS:
            if key in args:
                _verify_edit_number(f'DXF {group}', dxf[key], args[key], 0.5)
        evidence = {'corners': vertices, 'width': width, 'height': height, 'area': area,
                    'elevation': dxf['elevation'], 'constant_width': dxf['constant_width']}
        return _primitive_result(c, handle, entity, 'rectangle', evidence, dxf, '10_70_38_43',
                                 dxf_type='LWPOLYLINE')


def edit_polyline(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    if str(property_read(entity, 'ObjectName')) != 'AcDbPolyline':
        raise ValueError('polyline.edit requires a native AcDbPolyline')
    before_dxf = polyline_props_dxf(c, handle)
    if before_dxf['type'] != 'LWPOLYLINE' or not before_dxf['vertices']:
        raise ValueError('polyline.edit requires DXF for an LWPOLYLINE with vertices')
    if any(abs(bulge) > 1e-6 for bulge in (before_dxf.get('bulges') or ())):
        raise ValueError('polyline.edit does not support bulged polylines')

    closed = bool(property_read(entity, 'Closed'))
    try:
        constant_width = float(property_read(entity, 'ConstantWidth'))
    except Exception as exc:
        raise ValueError('polyline.edit requires a readable ConstantWidth (mixed widths are unsupported)') from exc
    before_props = {'Closed': closed, 'ConstantWidth': constant_width,
                    'Elevation': float(property_read(entity, 'Elevation'))}
    wanted = {'Closed': args['closed']} if 'closed' in args else {}
    wanted.update({name: args[key] for key, name, _ in _POLYLINE_NUMBERS if key in args})
    expected = {**before_props, **wanted}

    with _verify_mutation():
        for name, value in wanted.items():
            property_write(entity, name, value)
        invoke_document(lambda: entity, 'Update')
        updated = _after_edit(c, 'polyline.edit', handle, before, 'AcDbPolyline')
        after_props = {'Closed': bool(property_read(updated, 'Closed')),
                       **_edit_properties(updated, ('ConstantWidth', 'Elevation'))}
        if after_props['Closed'] != expected['Closed']:
            raise OutcomeUnknown('COM Closed readback mismatch')
        for _, name, _ in _POLYLINE_NUMBERS:
            _verify_edit_number(f'COM {name}', after_props[name], expected[name], 0.01)
        after_dxf = polyline_props_dxf(c, handle)
        if after_dxf['type'] != 'LWPOLYLINE':
            raise OutcomeUnknown('DXF polyline type changed during edit')
        if after_dxf['closed'] != int(expected['Closed']):
            raise OutcomeUnknown('DXF 70 closed flag readback mismatch')
        if len(after_dxf['vertices'] or ()) != len(before_dxf['vertices']):
            raise OutcomeUnknown('DXF polyline vertex count changed during edit')
        for key, _, group in _POLYLINE_NUMBERS:
            if key in args:
                _verify_edit_number(f'DXF {group}', after_dxf[key], args[key], 0.01)
        return _part_edit_result(c, handle, updated, 'edit', {
            'properties_before': before_props, 'properties_requested': wanted, 'properties_after': after_props,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
        }, dxf='verified_70_38_43')


def _plan_readback_matches(actual, expected, tolerance):
    if actual is not None and len(actual) == 2:
        actual = (*actual, 0.0)
    return actual is not None and len(actual) == 3 and math.dist(actual, expected) <= tolerance


def _verify_plan_readback(label, actual, expected, tolerance):
    if not _plan_readback_matches(actual, expected, tolerance):
        raise OutcomeUnknown(f'{label} readback mismatch: expected {expected!r}, got {actual!r}')


def create_mtext(c, args, before):
    point = args['point']
    with _verify_mutation():
        created = c.add_mtext(args)
        handle, entity = _verify_primitive_creation(c, before, created['handle'], 'MText')
        rotation = math.radians(args['rotation_deg']) if 'rotation_deg' in args else None
        attachment = args.get('attachment')
        text = property_read(entity, 'TextString')
        if text != args['text']:
            raise OutcomeUnknown('COM TextString readback mismatch')
        position = list(property_read(entity, 'InsertionPoint'))
        width = float(property_read(entity, 'Width'))
        height = float(property_read(entity, 'Height'))
        _verify_plan_readback('COM InsertionPoint', position, point, 0.01)
        _verify_edit_number('COM Width', width, args['width'], 0.01)
        if 'height' in args:
            _verify_edit_number('COM Height', height, args['height'], 0.01)
        elif not math.isfinite(height) or height <= 0:
            raise OutcomeUnknown('COM Height must be positive and finite')
        if rotation is not None:
            actual_rotation = float(property_read(entity, 'Rotation'))
            _verify_rotation('COM Rotation', actual_rotation, rotation, 1e-4)
        else:
            actual_rotation = None
        if attachment is not None:
            actual_attachment = property_read(entity, 'AttachmentPoint')
            if type(actual_attachment) is not int or actual_attachment != attachment:
                raise OutcomeUnknown('COM AttachmentPoint readback mismatch')

        dxf = mtext_dxf(c, handle)
        if dxf['text'] != text:
            raise OutcomeUnknown('DXF MTEXT text readback mismatch')
        _verify_plan_readback('DXF 10', dxf['insertion'], point, 0.5)
        _verify_edit_number('DXF 41', dxf['width'], args['width'], 0.5)
        if 'height' in args:
            _verify_edit_number('DXF 40', dxf['height'], args['height'], 0.5)
        if rotation is not None:
            _verify_rotation('DXF 50', dxf['rotation'], rotation, 1e-3)
        if attachment is not None and dxf['attachment'] != attachment:
            raise OutcomeUnknown('DXF 71 attachment readback mismatch')

        evidence = {'text': text, 'insertion': position, 'width': width, 'height': height,
                    'rotation': actual_rotation, 'attachment': attachment}
        return _primitive_result(c, handle, entity, 'mtext', evidence, dxf, '1_3_10_40_41_50_71')


def _require_edit_type(c, op, args, before, object_name):
    handle, entity = _validate_move_target(c, args, before)
    if property_read(entity, 'ObjectName') != object_name:
        raise ValueError(f'{op} requires a native {object_name}')
    return handle, entity


def _require_dxf_identity(dxf, dxf_type, handle):
    if dxf['type'] != dxf_type or (dxf['handle'] or '').upper() != handle:
        raise OutcomeUnknown(f'DXF type or handle mismatch for {dxf_type} {handle}')


def edit_north_thumb(c, args, before):
    op = 'symbol.north_thumb_edit'
    object_name = 'TDbSymbNorthThumb'
    handle, entity = _require_edit_type(c, op, args, before, object_name)
    wanted = {name: args[key] for key, name in
              (('radius', 'Radius'), ('height', 'Height'), ('text', 'Text')) if key in args}
    if 'rotation_deg' in args:
        wanted['Rotation'] = args['rotation_deg'] % 360

    with _verify_mutation():
        for name, value in wanted.items():
            property_write(entity, name, value)
        invoke_document(lambda: entity, 'Update')
        updated = _after_edit(c, op, handle, before, object_name)
        com = {name: property_read(updated, name) for name in wanted}
        if 'Text' in wanted and com['Text'] != wanted['Text']:
            raise OutcomeUnknown('COM north thumb Text readback mismatch')
        for name in ('Radius', 'Height'):
            if name in wanted:
                _verify_edit_number(f'COM {name}', float(com[name]), wanted[name], 0.01)

        dxf_type = 'TCH_NORTHTHUMB'
        fields = {**_ENTITY_DXF_FIELDS, 41: ('diameter', float), 50: ('rotation_rad', float)}
        dxf = _scalar_dxf(c, handle, fields, 10.0, None, 'NorthThumb')
        _require_dxf_identity(dxf, dxf_type, handle)
        if 'Radius' in wanted:
            _verify_edit_number('DXF 41', dxf['diameter'], 2 * wanted['Radius'], 0.1)
        if 'Rotation' in wanted:
            expected = math.radians(wanted['Rotation'])
            _verify_rotation('COM Rotation', math.radians(float(com['Rotation']) % 360), expected, 1e-4)
            _verify_rotation('DXF 50', dxf['rotation_rad'], expected, 0.02)

        return _part_edit_result(c, handle, updated, 'north_thumb_edit',
                                 {'requested': wanted, 'com': com, 'dxf': dxf}, dxf='verified')


def edit_mtext(c, args, before):
    op = 'annotation.mtext_edit'
    object_name = 'AcDbMText'
    handle, entity = _require_edit_type(c, op, args, before, object_name)
    wanted = {name: args[key] for key, name in
              (('text', 'TextString'), ('height', 'Height'), ('width', 'Width')) if key in args}
    if 'rotation_deg' in args:
        wanted['Rotation'] = math.radians(args['rotation_deg'] % 360)

    with _verify_mutation():
        updated, com = _apply_com_edit(c, op, handle, entity, before, object_name, wanted, wanted)
        dxf = mtext_dxf(c, handle)
        _require_dxf_identity(dxf, 'MTEXT', handle)
        if 'TextString' in wanted and (com['TextString'] != wanted['TextString']
                                       or dxf['text'] != wanted['TextString']):
            raise OutcomeUnknown('MTEXT COM or DXF text readback mismatch')
        for name, key, group in (('Height', 'height', 40), ('Width', 'width', 41)):
            if name in wanted:
                _verify_edit_number(f'COM {name}', com[name], wanted[name], 0.01)
                _verify_edit_number(f'DXF {group}', dxf[key], wanted[name], 0.01)
        if 'Rotation' in wanted:
            _verify_rotation('COM Rotation', com['Rotation'], wanted['Rotation'], 1e-4)
            _verify_rotation('DXF 50', dxf['rotation'], wanted['Rotation'], 0.01)
        return _part_edit_result(c, handle, updated, 'mtext_edit',
                                 {'requested': wanted, 'com': com, 'dxf': dxf}, dxf='verified')


def create_spline(c, args, before):
    points = args['points']
    with _verify_mutation():
        handle, entity = _add_primitive(c, before, 'Spline', args)
        count = property_read(entity, 'NumberOfFitPoints')
        if count != len(points):
            raise OutcomeUnknown(f'Spline COM fit-point count mismatch for {handle}')
        fields = {**_ENTITY_DXF_FIELDS, 11: ('fit_points', lambda rows: [_dxf_point(row) for row in rows])}
        dxf = _scalar_dxf(c, handle, fields, 10.0, None, 'Spline', repeated=(11,))
        _require_dxf_identity(dxf, 'SPLINE', handle)
        actual = dxf['fit_points']
        if actual is None or len(actual) != count:
            raise OutcomeUnknown(f'Spline DXF fit-point count mismatch for {handle}')
        for index, (measured, requested) in enumerate(zip(actual, points)):
            if len(measured) != 3 or not math.dist(measured, requested) <= 0.05:
                raise OutcomeUnknown(f'Spline DXF fit point {index} mismatch for {handle}')
        return _primitive_result(c, handle, entity, 'spline', {'fit_point_count': count}, dxf, '0_5_11')


def read_bounding_box(c, args, before):
    handle, entity = _validate_move_target(c, {**args, 'document_id': args.get('document_id', c.document_id)}, before)
    low, high = _finite_com_bounds(entity)
    size = [hi - lo for lo, hi in zip(low, high)]
    center = [lo / 2 + hi / 2 for lo, hi in zip(low, high)]
    if not all(map(math.isfinite, size)):
        raise ValueError('Expected a finite COM bounding box size')
    description = c.describe(entity)
    description['layer'] = str(property_read(entity, 'Layer'))
    return {'success': True, 'document_id': c.document_id, 'handles': [handle],
            'entities': [description],
            'evidence': {'min_point': list(low), 'max_point': list(high), 'size': size, 'center': center},
            'validation': {'type': True, 'bounds': True, 'reopen': 'not_applicable'}}


def _add_dimension(c, before, args, kind, *, object_names=()):
    name = {'Rotated': 'linear', 'Diametric': 'diameter'}.get(kind, kind.lower())
    created = c.add_dimension(name, args)
    return _verify_primitive_creation(c, before, created['handle'], kind + 'Dimension', object_names=object_names)


def _dimension_properties(entity, args, expected, tolerance=0.01):
    measurement = float(property_read(entity, 'Measurement'))
    _verify_edit_number('COM Measurement', measurement, expected, tolerance)
    text_height = None
    if 'text_height' in args:
        text_height = float(property_read(entity, 'TextHeight'))
        _verify_edit_number('COM TextHeight', text_height, args['text_height'], 0.01)
    return {'measurement': measurement, 'text_height': text_height}


def _verify_dimension_extensions(dxf, ext1, ext2, measurement):
    _verify_plan_readback('DXF 13', dxf['ext1'], ext1, 0.5)
    _verify_plan_readback('DXF 14', dxf['ext2'], ext2, 0.5)
    _verify_edit_number('DXF 42', dxf['measurement'], measurement, 0.5)


def create_dim_aligned(c, args, before):
    ext1, ext2, text_position = args['ext1'], args['ext2'], args['text_position']
    expected = math.dist(ext1[:2], ext2[:2])
    with _verify_mutation():
        handle, entity = _add_dimension(c, before, args, 'Aligned')
        evidence = _dimension_properties(entity, args, expected)
        dxf = dim_dxf(c, handle)
        _verify_dimension_extensions(dxf, ext1, ext2, expected)
        evidence.update(ext1=ext1, ext2=ext2, text_position=text_position)
        return _primitive_result(c, handle, entity, 'dim_aligned', evidence, dxf, '13_14_42',
                                 dxf_type='DIMENSION')


def create_dim_linear(c, args, before):
    ext1, ext2, dim_line_point = args['ext1'], args['ext2'], args['dim_line_point']
    rotation = math.radians(args['rotation_deg'])
    expected = abs((ext2[0] - ext1[0]) * math.cos(rotation) + (ext2[1] - ext1[1]) * math.sin(rotation))
    with _verify_mutation():
        handle, entity = _add_dimension(c, before, args, 'Rotated')
        evidence = _dimension_properties(entity, args, expected)
        dxf = dim_dxf(c, handle)
        _verify_dimension_extensions(dxf, ext1, ext2, expected)
        dxf_rotation = 0.0 if dxf['rotation'] is None else dxf['rotation']
        _verify_rotation('DXF 50', dxf_rotation, rotation, 1e-3)
        evidence.update(ext1=ext1, ext2=ext2, dim_line_point=dim_line_point,
                        rotation_deg=args['rotation_deg'], rotation_rad=rotation)
        return _primitive_result(c, handle, entity, 'dim_linear', evidence, dxf, '13_14_42_50',
                                 dxf_type='DIMENSION')


def create_dim_radial(c, args, before):
    center, chord_point, leader_length = args['center'], args['chord_point'], args['leader_length']
    expected = math.dist(center[:2], chord_point[:2])
    with _verify_mutation():
        handle, entity = _add_dimension(c, before, args, 'Radial')
        evidence = _dimension_properties(entity, args, expected)
        dxf = dim_dxf(c, handle)
        _verify_plan_readback('DXF 10', dxf['def_point'], center, 0.5)
        _verify_plan_readback('DXF 15', dxf['chord_point'], chord_point, 0.5)
        _verify_edit_number('DXF 42', dxf['measurement'], expected, 0.5)
        evidence.update(center=center, chord_point=chord_point, leader_length=leader_length)
        return _primitive_result(c, handle, entity, 'dim_radial', evidence, dxf, '10_15_42',
                                 dxf_type='DIMENSION')


def _dimension_ray_matches(ray, vertex, endpoint):
    start, end = ray
    return ((_plan_readback_matches(start, vertex, 0.5) and _plan_readback_matches(end, endpoint, 0.5))
            or (_plan_readback_matches(end, vertex, 0.5) and _plan_readback_matches(start, endpoint, 0.5)))


def create_dim_angular(c, args, before):
    vertex = args['vertex']
    first, second, text_position = args['first_endpoint'], args['second_endpoint'], args['text_position']
    x, y = vertex[:2]
    ang1, ang2, ang_text = (math.atan2(py - y, px - x) for px, py, _ in (first, second, text_position))
    ccw_span = (ang2 - ang1) % math.tau
    ccw_text = (ang_text - ang1) % math.tau
    expected = ccw_span if ccw_text <= ccw_span else math.tau - ccw_span
    with _verify_mutation():
        handle, entity = _add_dimension(c, before, args, 'Angular', object_names=('AcDb2LineAngularDimension', 'AcDb3PointAngularDimension'))
        evidence = _dimension_properties(entity, args, expected, tolerance=1e-3)
        dxf = dim_dxf(c, handle)
        if str(property_read(entity, 'ObjectName')) == 'AcDb2LineAngularDimension':
            ray1 = (dxf['ext1'], dxf['ext2'])
            ray2 = (dxf['chord_point'], dxf['def_point'])
            direct = _dimension_ray_matches(ray1, vertex, first) and _dimension_ray_matches(ray2, vertex, second)
            swapped = _dimension_ray_matches(ray1, vertex, second) and _dimension_ray_matches(ray2, vertex, first)
            if not (direct or swapped):
                raise OutcomeUnknown(f'DXF 13/14 and 15/10 rays mismatch: expected vertex {vertex!r} with '
                                     f'endpoints {first!r} and {second!r}, got {ray1!r} and {ray2!r}')
        else:
            _verify_plan_readback('DXF 13', dxf['ext1'], first, 0.5)
            _verify_plan_readback('DXF 14', dxf['ext2'], second, 0.5)
            _verify_plan_readback('DXF 15', dxf['chord_point'], vertex, 0.5)
        _verify_edit_number('DXF 42', dxf['measurement'], expected, 1e-3)
        _verify_edit_number('DXF 42 vs COM Measurement', dxf['measurement'], evidence['measurement'], 1e-3)
        evidence.update(vertex=vertex, first_endpoint=first, second_endpoint=second, text_position=text_position)
        return _primitive_result(c, handle, entity, 'dim_angular', evidence, dxf, '10_13_14_15_42',
                                 dxf_type='DIMENSION')


def create_dim_diameter(c, args, before):
    chord, far_chord = args['chord_point'], args['far_chord_point']
    leader_length = args['leader_length']
    expected = math.dist(chord[:2], far_chord[:2])
    with _verify_mutation():
        handle, entity = _add_dimension(c, before, args, 'Diametric')
        evidence = _dimension_properties(entity, args, expected)
        dxf = dim_dxf(c, handle)
        def_point, chord_point = dxf['def_point'], dxf['chord_point']
        direct_order = (_plan_readback_matches(def_point, far_chord, 0.5)
                        and _plan_readback_matches(chord_point, chord, 0.5))
        reversed_order = (_plan_readback_matches(def_point, chord, 0.5)
                          and _plan_readback_matches(chord_point, far_chord, 0.5))
        if not (direct_order or reversed_order):
            raise OutcomeUnknown(f'DXF 10/15 chord points mismatch: expected {chord!r} and {far_chord!r}, '
                                 f'got {def_point!r} and {chord_point!r}')
        _verify_edit_number('DXF 42', dxf['measurement'], expected, 0.5)
        evidence.update(chord_point=chord, far_chord_point=far_chord, leader_length=leader_length)
        return _primitive_result(c, handle, entity, 'dim_diameter', evidence, dxf, '10_15_42',
                                 dxf_type='DIMENSION')


def create_ellipse(c, args, before):
    center, major_axis, ratio = args['center'], args['major_axis'], args['radius_ratio']
    expected_major = math.hypot(*major_axis[:2])
    expected_minor = expected_major * ratio
    with _verify_mutation():
        handle, entity = _add_primitive(c, before, 'Ellipse', args)
        observed_center = list(property_read(entity, 'Center'))
        major_radius = float(property_read(entity, 'MajorRadius'))
        minor_radius = float(property_read(entity, 'MinorRadius'))
        observed_ratio = float(property_read(entity, 'RadiusRatio'))
        _verify_plan_readback('COM Center', observed_center, center, 0.01)
        _verify_edit_number('COM MajorRadius', major_radius, expected_major, 0.01)
        _verify_edit_number('COM MinorRadius', minor_radius, expected_minor, 0.01)
        _verify_edit_number('COM RadiusRatio', observed_ratio, ratio, 1e-4)
        dxf = ellipse_dxf(c, handle)
        _verify_plan_readback('DXF 10', dxf['center'], center, 0.5)
        if not _plan_readback_matches(dxf['major_axis'], major_axis, 0.5):
            _verify_plan_readback('DXF 11 (either major-axis direction)', dxf['major_axis'],
                                  [-component for component in major_axis], 0.5)
        _verify_edit_number('DXF 40', dxf['radius_ratio'], ratio, 1e-3)
        evidence = {'center': observed_center, 'major_axis': major_axis, 'major_radius': major_radius,
                    'minor_radius': minor_radius, 'radius_ratio': observed_ratio}
        return _primitive_result(c, handle, entity, 'ellipse', evidence, dxf, '10_11_40')


def set_entity_layer(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    canonical_layer = next((r['name'] for r in c.layer_action('list', {})['layers']
                            if r['name'].upper() == args['layer'].upper()), None)
    if canonical_layer is None:
        raise ValueError(f'Layer does not exist: {args["layer"]}')
    before_layer = str(property_read(entity, 'Layer'))
    before_type = str(property_read(entity, 'ObjectName'))
    with _verify_mutation():
        property_write(entity, 'Layer', canonical_layer)
        invoke_document(lambda: entity, 'Update')
        updated = _after_edit(c, 'entity.set_layer', handle, before, before_type)
        after_layer = str(property_read(updated, 'Layer'))
        if after_layer.upper() != canonical_layer.upper():
            raise OutcomeUnknown('COM Layer readback mismatch')
        dxf = entity_layer_dxf(c, handle)
        if (dxf['layer'] or '').upper() != canonical_layer.upper():
            raise OutcomeUnknown('DXF 8 layer readback mismatch')
        return _part_edit_result(c, handle, updated, 'set_layer', {
            'object_name': before_type, 'layer_before': before_layer, 'layer_requested': canonical_layer,
            'layer_after': after_layer, 'dxf_after': dxf,
        }, dxf='verified_8')


def set_entity_color(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    before_type = str(property_read(entity, 'ObjectName'))
    before_color = int(property_read(entity, 'Color'))
    color = args['color']
    with _verify_mutation():
        property_write(entity, 'Color', color)
        invoke_document(lambda: entity, 'Update')
        updated = _after_edit(c, 'entity.set_color', handle, before, before_type)
        after_color = int(property_read(updated, 'Color'))
        if after_color != color:
            raise OutcomeUnknown('COM Color readback mismatch')
        dxf = entity_color_dxf(c, handle)
        dxf_color = 256 if dxf['color'] is None else dxf['color']
        if dxf['type'] is None or dxf_color != color:
            raise OutcomeUnknown('DXF 62 color readback mismatch')
        return _part_edit_result(c, handle, updated, 'set_color', {
            'object_name': before_type, 'color_before': before_color, 'color_requested': color,
            'color_after': after_color, 'dxf_after': dxf,
        }, dxf='verified_62')


def query_entities(c, args):
    object_name = args.get('object_name')
    layer = args['layer'].upper() if 'layer' in args else None
    bbox = args.get('bbox')
    limit = args['limit']
    items = []
    total_matched = 0
    for _, entity in sorted(c.entities().items()):
        ent = late(entity)
        if object_name is not None and str(property_read(ent, 'ObjectName')) != object_name:
            continue
        if layer is not None and str(property_read(ent, 'Layer')).upper() != layer:
            continue
        info = None
        if bbox is not None:
            info = c.describe(ent)
            if 'bounds' not in info:
                continue
            lo, hi = info['bounds']
            box_lo, box_hi = bbox
            if hi[0] < box_lo[0] or lo[0] > box_hi[0] or hi[1] < box_lo[1] or lo[1] > box_hi[1]:
                continue
        total_matched += 1
        if len(items) >= limit:
            continue
        info = dict(c.describe(ent) if info is None else info)
        if 'layer' not in info:
            info['layer'] = str(property_read(ent, 'Layer'))
        if 'color' not in info:
            info['color'] = int(property_read(ent, 'Color'))
        items.append(info)
    filters = {key: value for key, value in args.items() if key != 'limit'}
    return {'success': True, 'document_id': c.document_id,
            'handles': [item['handle'] for item in items], 'entities': items,
            'evidence': {'query': {'filters': filters, 'total_matched': total_matched,
                                   'returned': len(items), 'truncated': total_matched > limit}},
            'validation': {'type': True, 'properties': True, 'reopen': 'not_applicable'}}


def edit_text(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    if str(entity.ObjectName) != 'AcDbText':
        raise ValueError('annotation.text_edit requires a native AcDbText')
    before_props = _edit_properties(entity, ('TextString', 'Height', 'Rotation'))
    before_dxf = text_dxf(c, handle)
    if before_dxf['type'] != 'TEXT':
        raise OutcomeUnknown('Text DXF type could not be verified before edit')
    wanted = {name: args[key] for key, name in (('text', 'TextString'), ('height', 'Height'))
              if key in args}
    if 'rotation_deg' in args:
        wanted['Rotation'] = math.radians(args['rotation_deg'])
    expected = {**before_props, **wanted}
    rotation_rad = expected['Rotation']

    with _verify_mutation():
        updated, after_props = _apply_com_edit(c, 'annotation.text_edit', handle, entity, before,
                                              'AcDbText', wanted, before_props)
        if after_props['TextString'] != expected['TextString']:
            raise OutcomeUnknown('COM TextString readback mismatch')
        _verify_edit_number('COM Height', after_props['Height'], expected['Height'], 0.01)
        _verify_rotation('COM', after_props['Rotation'], rotation_rad, 1e-4)
        after_dxf = text_dxf(c, handle)
        if after_dxf['type'] != 'TEXT' or after_dxf['text'] != expected['TextString']:
            raise OutcomeUnknown('Text DXF type or text readback mismatch')
        _verify_edit_number('DXF 40', after_dxf['height'], expected['Height'], 0.5)
        _verify_rotation('DXF 50', after_dxf['rotation'], rotation_rad, 1e-3)
        return _part_edit_result(c, handle, updated, 'edit', {
            'properties_before': before_props, 'properties_requested': wanted, 'properties_after': after_props,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
            'rotation_deg': args.get('rotation_deg', math.degrees(rotation_rad)), 'rotation_rad': rotation_rad,
        }, dxf='verified_1_40_50')


def _require_edit_column_dxf(dxf, stage):
    _require_column_dxf(dxf, stage)
    bulges = dxf.get('bulges') or ()
    if len(bulges) != 4 or not all(map(math.isfinite, bulges)):
        raise OutcomeUnknown(f'Column DXF bulges (code 50) invalid {stage}')


def edit_column(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    if not is_rectangular_column(entity):
        raise ValueError('column.edit requires a rectangular native column')
    properties = (('width', 'Width'), ('depth', 'Deep'), ('height', 'Height'))
    before_props = _edit_properties(entity, (name for _, name in properties))
    before_dxf = column_dxf(c, handle)
    _require_edit_column_dxf(before_dxf, 'before edit')
    wanted = {name: args[key] for key, name in properties if key in args}
    expected = {**before_props, **wanted}

    with _verify_mutation():
        updated, after_props = _apply_com_edit(c, 'column.edit', handle, entity, before,
                                              'TDbColumn', wanted, before_props)
        if not is_rectangular_column(updated):
            raise OutcomeUnknown('Column section shape changed during edit')
        for name, target in expected.items():
            _verify_edit_number(f'COM {name}', after_props[name], target, 0.01)
        after_dxf = column_dxf(c, handle)
        _require_edit_column_dxf(after_dxf, 'after edit')
        _verify_edit_number('DXF 149', after_dxf['height'], expected['Height'], 0.5)
        _verify_edit_number('Column DXF insertion shift',
                            math.dist(after_dxf['insertion'], before_dxf['insertion']), 0, 0.5)
        if after_dxf['flags'] != before_dxf['flags']:
            raise OutcomeUnknown('Column DXF flags changed during edit')
        for actual, original in zip(after_dxf['bulges'], before_dxf['bulges']):
            _verify_edit_number('Column DXF bulge', actual, original, 1e-6)
        vertices = after_dxf['vertices']
        d0, d1, d2, d3 = (math.dist(a, b) for a, b in zip(vertices, vertices[1:] + vertices[:1]))
        _verify_edit_number('Column DXF opposite side length', d0, d2, 0.5)
        _verify_edit_number('Column DXF opposite side length', d1, d3, 0.5)
        for actual, target in zip(sorted((d0, d1)), sorted((expected['Width'], expected['Deep']))):
            _verify_edit_number('Column DXF side length', actual, target, 0.5)
        return _part_edit_result(c, handle, updated, 'edit', {
            'properties_before': before_props, 'properties_requested': wanted, 'properties_after': after_props,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
        }, dxf='verified_10_11_50_70_71_72_149')


def edit_slab(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    if str(entity.ObjectName) != 'TDbSlab':
        raise ValueError('slab.edit requires a native slab')
    before_props = _edit_properties(entity, ('Thickness', 'Elevation'))
    before_dxf = slab_dxf(c, handle)
    if before_dxf['type'] != 'TCH_SLAB':
        raise OutcomeUnknown('Slab DXF type could not be verified before edit')
    before_bounds = bounds(c, entity)
    wanted = {}
    if 'thickness' in args:
        sign = -1.0 if before_props['Thickness'] <= 0 else 1.0
        wanted['Thickness'] = sign * args['thickness']
    if 'elevation' in args:
        wanted['Elevation'] = args['elevation']
    expected = {**before_props, **wanted}
    thickness = expected['Thickness']
    elevation = expected['Elevation']

    with _verify_mutation():
        updated, after_props = _apply_com_edit(c, 'slab.edit', handle, entity, before,
                                              'TDbSlab', wanted, before_props)
        _verify_edit_number('COM Thickness', after_props['Thickness'], thickness, 0.01)
        _verify_edit_number('COM Elevation', after_props['Elevation'], elevation, 0.01)
        after_dxf = slab_dxf(c, handle)
        if after_dxf['type'] != 'TCH_SLAB':
            raise OutcomeUnknown('Slab DXF type changed during edit')
        _verify_edit_number('DXF 149', after_dxf['thickness'], thickness, 0.5)
        _verify_edit_number('DXF 148', after_dxf['elevation'], elevation, 0.5)
        lo, hi = bounds(c, updated)
        _verify_edit_number('Slab bounds Z-span', hi[2] - lo[2], abs(thickness), 0.5)
        _verify_edit_number('Slab bounds reference Z face', hi[2] if thickness < 0 else lo[2], elevation, 0.5)
        return _part_edit_result(c, handle, updated, 'edit', {
            'properties_before': before_props, 'properties_requested': wanted, 'properties_after': after_props,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
            'bounds_before': before_bounds, 'bounds_after': (lo, hi),
        }, dxf='verified_148_149', bounds='verified_z_span_and_reference_face')


def _opening_mirror_dxf(dxf, inside_outside):
    insertion = dxf['insertion']
    if (dxf['type'] != 'TCH_OPENING' or insertion is None or not all(map(math.isfinite, insertion))
            or dxf['mirror_flag'] is None):
        raise OutcomeUnknown('Opening DXF insertion or mirror flag could not be verified')
    swing = dxf['swing_point']
    if inside_outside and (swing is None or not all(map(math.isfinite, swing))):
        raise OutcomeUnknown('Opening DXF swing point could not be verified')


def mirror_opening(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    if str(entity.ObjectName) != 'TDbOpening':
        raise ValueError('opening.mirror requires a native opening')
    host_handle, _ = _unique_wall_host(c, handle, invalid_host=ValueError)
    inside_outside = args['direction'] == 'inside_outside'
    before_props = _edit_properties(entity, ('Width', 'Height', 'WinSill'))
    before_dxf = opening_dxf(c, handle)
    _opening_mirror_dxf(before_dxf, inside_outside)
    holes_before = hole_areas(c)
    if host_handle not in holes_before:
        raise ValueError('Opening host is not a native wall in ModelSpace')
    if not all(map(math.isfinite, holes_before.values())):
        raise OutcomeUnknown('Wall HoleArea is not finite before mirror')

    command = 'TMirWinIO' if inside_outside else 'TMirWinLR'
    with _verify_mutation():
        c.run_command(f'(progn (command "{command}" (handent "{handle}") "") (princ))\n')
        updated = _after_edit(c, 'opening.mirror', handle, before, 'TDbOpening')
        after_props = _edit_properties(updated, before_props)
        for name, expected in before_props.items():
            _verify_edit_number(f'COM {name}', after_props[name], expected, 0.01)
        after_dxf = opening_dxf(c, handle)
        _opening_mirror_dxf(after_dxf, inside_outside)
        _verify_edit_number('Opening DXF insertion shift',
                            math.dist(before_dxf['insertion'], after_dxf['insertion']), 0, 0.5)
        if after_dxf['mirror_flag'] == before_dxf['mirror_flag']:
            raise OutcomeUnknown('Opening DXF mirror flag did not change')
        if inside_outside and not math.dist(before_dxf['swing_point'], after_dxf['swing_point']) > 1.0:
            raise OutcomeUnknown('Opening DXF swing point did not change')
        if _unique_wall_host(c, handle)[0] != host_handle:
            raise OutcomeUnknown('Opening host changed during mirror')
        holes_after = _wait_hole_area_match(c, host_handle, holes_before, 0.0)
        return _part_edit_result(c, handle, updated, 'mirror', {
            'direction': args['direction'], 'command': command, 'host_handle': host_handle,
            'properties_before': before_props, 'properties_after': after_props,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
            'hole_areas_before': holes_before, 'hole_areas_after': holes_after,
        }, dxf='verified_70_11' if inside_outside else 'verified_70',
            host='verified_dxf_330_and_hole_areas')


def delete_entity(c, args, before):
    """Delete a verified owned entity via entity_action, checking host updates."""
    handle, target = _validate_move_target(c, args)
    obj_name = str(target.ObjectName)
    if obj_name not in DELETABLE_OBJECT_NAMES:
        raise ValueError(f'entity.delete does not support ObjectName {obj_name}')
    host_handle = None
    holes_before = None
    expected_drop = None
    if obj_name == 'TDbWall':
        wall_hole = _split_area(c.describe(target), 'HoleArea')
        if wall_hole is None:
            raise OutcomeUnknown('Wall HoleArea could not be read before delete')
        if wall_hole > 0.002:
            raise ValueError('Cannot delete wall with openings; delete hosted openings first')
    elif obj_name == 'TDbOpening':
        host_handle, _ = _unique_wall_host(c, handle)
        holes_before = hole_areas(c)
        try:
            expected_drop = float(target.Width) * float(target.Height) / 1_000_000.0
        except Exception as exc:
            raise OutcomeUnknown('Opening dimensions could not be read before delete') from exc
    try:
        if c.entity_action('erase', args)['deleted'].upper() != handle:
            raise OutcomeUnknown('Erase RPC handle mismatch')
        after = c.entities()
        removed = set(before) - set(after)
        added = set(after) - set(before)
        if removed != {handle} or added:
            raise OutcomeUnknown(f'Unexpected handle diff during entity.delete: removed={sorted(removed)}, added={sorted(added)}')
        evidence = {'delete': {'handle': handle, 'object_name': obj_name, 'removed_handles': [handle]}}
        validation = {'type': True, 'deleted': True, 'reopen': 'pending'}
        if obj_name == 'TDbOpening':
            holes_after = _wait_hole_area_match(c, host_handle, holes_before, -expected_drop)
            evidence['delete']['host_handle'] = host_handle
            evidence['delete']['host_hole_area_before'] = holes_before[host_handle]
            evidence['delete']['host_hole_area_after'] = holes_after[host_handle]
            validation['host'] = 'verified_host_hole_area_decrement'
        else:
            validation['host'] = 'not_applicable'
        if hasattr(c, 'created_walls'):
            c.created_walls.pop(handle, None)
        return {
            'success': True,
            'document_id': c.document_id,
            'handles': [],
            'entities': [],
            'evidence': evidence,
            'validation': validation,
        }
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(str(exc)) from exc


HANDLERS = {
    'entity.bounding_box': read_bounding_box,
    'entity.query': query_entities,
    'wall.edit': edit_wall,
    'column.rotate': rotate_column,
    'entity.move': transform_entity,
    'entity.rotate': transform_entity,
    'entity.copy': copy_entity,
    'entity.scale': scale_entity,
    'entity.mirror': mirror_entity,
    'entity.set_layer': set_entity_layer,
    'entity.set_color': set_entity_color,
    'entity.delete': delete_entity,
    'point.create': create_point,
    'line.create': create_line,
    'circle.create': create_circle,
    'arc.create': create_arc,
    'ellipse.create': create_ellipse,
    'spline.create': create_spline,
    'rectangle.create': create_rectangle,
    'polyline.edit': edit_polyline,
    'annotation.mtext': create_mtext,
    'annotation.text_edit': edit_text,
    'annotation.mtext_edit': edit_mtext,
    'dim.aligned': create_dim_aligned,
    'dim.linear': create_dim_linear,
    'dim.radial': create_dim_radial,
    'dim.diameter': create_dim_diameter,
    'dim.angular': create_dim_angular,
    'opening.edit': edit_opening,
    'opening.relabel': relabel_opening,
    'opening.mirror': mirror_opening,
    'column.edit': edit_column,
    'slab.edit': edit_slab,
    'space.edit': edit_space,
    'symbol.north_thumb_edit': edit_north_thumb,
}


def block_ref_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 2: ('name', str), 10: ('insertion', _dxf_point),
              41: ('scale_x', float), 42: ('scale_y', float), 43: ('scale_z', float),
              50: ('rotation', float)}
    result = _scalar_dxf(c, handle, fields, timeout, folder, 'Block reference')
    for key, default in (('scale_x', 1.0), ('scale_y', 1.0), ('scale_z', 1.0), ('rotation', 0.0)):
        if result[key] is None:
            result[key] = default
    return result


def _table_result(c, evidence, *, read=False, entities=()):
    return {'success': True, 'document_id': c.document_id,
            'handles': [e.Handle for e in entities], 'entities': [c.describe(e) for e in entities],
            'evidence': evidence, 'validation': {'type': True, 'properties': True,
                                                'reopen': 'not_applicable' if read else 'pending'}}


def _records(call, family):
    rows = call('list', {})[family + 's']
    records = {row['name'].upper(): row for row in rows}
    if len(records) != len(rows):
        raise ValueError('Ambiguous table names')
    return records


def _block_entities(c, action, args, before, records):
    if action == 'insert':
        name = args['name'].upper()
        if name not in records or records[name]['is_xref'] or records[name]['is_layout']:
            raise ValueError('Local block definition required')
        with _verify_mutation():
            result = c.block_action(action, args)
            h, ref = _verify_primitive_creation(c, before, result['handle'], 'BlockReference')
            dxf = block_ref_dxf(c, h)
            _require_dxf_identity(dxf, 'INSERT', h)
            if ref.Name.upper() != name or dxf['name'].upper() != name:
                raise OutcomeUnknown('Block name mismatch')
            rotation = math.radians(args['rotation_deg'])
            for point, angle in [(ref.InsertionPoint, ref.Rotation), (dxf['insertion'], dxf['rotation'])]:
                _verify_plan_readback('Insertion', point, args['point'], 0.01)
                _verify_rotation('Rotation', angle, rotation, 1e-4)
            for i, key in enumerate(('scale_x', 'scale_y', 'scale_z')):
                for value in (ref.scales[i], dxf[key]):
                    _verify_edit_number(key, value, args[key], 1e-4)
            return _primitive_result(c, h, ref, 'block_insert', dict(args, insertion=ref.InsertionPoint,
                                     rotation=ref.Rotation), dxf, '2_10_41_42_43_50', dxf_type='INSERT')

    h, ref = _validate_move_target(c, args, before)
    if ref.ObjectName != 'AcDbBlockReference':
        raise ValueError('block.explode requires a block reference')
    record = records.get(ref.Name.upper())
    if not record or record['is_layout'] or record['is_xref'] or record['item_count'] < 1:
        raise ValueError('Nonempty local block required')
    scales = list(map(abs, ref.scales))
    if len(scales) != 3 or not all(map(math.isfinite, scales)) or min(scales) <= 1e-6 or max(scales)-min(scales) > 1e-6:
        raise ValueError('Uniform nonzero scale required')
    with _verify_mutation():
        handles = c.block_action(action, args)['handles']
        after = c.entities()
        if (len(set(handles)) != len(handles) or len(handles) != record['item_count']
                or after.keys() - before.keys() != set(handles)
                or before.keys() - after.keys() != ({h} if args['erase_source'] else set())):
            raise OutcomeUnknown('Unexpected explosion handle changes')
        if not args['erase_source']:
            for key in ('ObjectID', 'Name', 'InsertionPoint', 'Rotation', 'scales'):
                if getattr(after[h], key) != getattr(ref, key):
                    raise OutcomeUnknown('Source reference changed')
        if _records(c.block_action, 'block').get(ref.Name.upper()) != record:
            raise OutcomeUnknown('Block definition changed')
        for target in handles:
            data = c.read_entity_dxf(target)
            if data['handle'] != target or data['type'] != after[target].dxf_type:
                raise OutcomeUnknown('Exploded entity identity mismatch')
        return _table_result(c, {'block_explode': dict(args, name=ref.Name, exploded_handles=handles)},
                             entities=[after[key] for key in handles])


def _table_action(c, op, args):
    family, action = op.split('.')
    call = c.layer_action if family == 'layer' else c.block_action
    if action == 'list':
        result = call(action, args)
        rows = sorted(result[family + 's'], key=lambda row: row['name'].upper())
        info = {'count': len(rows), 'prefix': args.get('prefix')}
        if family == 'layer':
            evidence = {'layers': dict(info, items=rows, active_layer=result['active_layer'])}
        else:
            evidence = dict(info, blocks=rows, include_system=args['include_system'])
        return _table_result(c, evidence, read=True)

    before = c.entities()
    records = _records(call, family)
    if action in ('insert', 'explode'):
        return _block_entities(c, action, args, before, records)
    name = args['name'].upper()
    old = records.get(name)
    target = args.get('new_name', name).upper()
    if action not in ('create', 'define') and not old:
        raise ValueError('Unknown table record')
    if action in ('define', 'rename') and target in records:
        raise ValueError('Duplicate name')
    if family == 'layer':
        hiding = args.get('freeze') or args.get('layer_on') is False
        if (action in ('rename', 'delete') or hiding) and (name in ('0', 'DEFPOINTS') or old['active']):
            raise ValueError('Active or protected layer')
        if action == 'set_active' and old['freeze']:
            raise ValueError('Frozen layer')
        if action == 'delete' and any(e.Layer.upper() == name for e in before.values()):
            raise ValueError('Layer in use')
    elif action == 'delete' and (old['is_layout'] or old['is_xref'] or any(
            e.ObjectName == 'AcDbBlockReference' and e.Name.upper() == name for e in before.values())):
        raise ValueError('Protected or referenced block')

    with _verify_mutation():
        call('edit' if action == 'create' and old else action, args)
        current = _records(call, family)
        after = c.entities()
        expected = set(records)
        if action in ('rename', 'delete'):
            expected.remove(name)
        if action != 'delete':
            expected.add(target)
        if current.keys() != expected or before.keys() != after.keys():
            raise OutcomeUnknown('Unexpected table or ModelSpace changes')
        row = current.get(target)
        key = op.replace('.', '_')
        if action == 'delete':
            evidence = {'name': old['name'], 'deleted': True}
        elif action == 'define':
            if row['item_count'] != len(args['items']) or math.dist(row['base_point'], args['base_point']) > 0.01:
                raise OutcomeUnknown('Block definition mismatch')
            key, evidence = 'block', row
        else:
            if any(row[k] != args[k] for k in ('lock', 'freeze', 'layer_on', 'color') if k in args):
                raise OutcomeUnknown('Layer properties mismatch')
            if action == 'rename':
                if not old.get('handle') or dict(old, name=args['new_name']) != row:
                    raise OutcomeUnknown('Layer identity changed')
                for h, entity in before.items():
                    wanted = target if entity.Layer.upper() == name else entity.Layer.upper()
                    if after[h].Layer.upper() != wanted or entity.ObjectName != after[h].ObjectName:
                        raise OutcomeUnknown('Layer membership changed')
            if action == 'set_active':
                if not row['active']:
                    raise OutcomeUnknown('Active layer mismatch')
                key = 'active_layer'
            if action == 'create':
                key = 'layer'
            evidence = dict(row, created=old is None, properties_before=old, properties_after=row)
        return _table_result(c, {key: evidence})


def execute_batch1(c, op, args):
    if op.startswith(('layer.', 'block.')):
        return _table_action(c, op, args)
    if op == 'entity.query':
        return query_entities(c, args)
    before = c.entities()
    if op in ('entity.move', 'entity.rotate'):
        return transform_entity(c, op, args, before)
    return HANDLERS[op](c, args, before)
