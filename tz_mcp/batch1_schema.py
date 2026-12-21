"""Batch 1 from upstream c175cd8, adapted for AutoCAD 2020 native_bridge."""
import math
import re

BATCH1_SCHEMAS = {
    'entity.bounding_box': ({'handle'}, {'document_id'}),
    'wall.edit': ({'document_id', 'handle'}, {'left_width', 'right_width', 'height'}),
    'opening.edit': ({'document_id', 'handle'}, {'width', 'height', 'sill', 'text_height'}),
    'opening.relabel': ({'document_id', 'handle', 'label'}, set()),
    'opening.mirror': ({'document_id', 'handle', 'direction'}, set()),
    'column.edit': ({'document_id', 'handle'}, {'width', 'depth', 'height'}),
    'column.rotate': ({'document_id', 'handle', 'angle_deg'}, set()),
    'entity.copy': ({'document_id', 'handle', 'delta'}, set()),
    'entity.move': ({'document_id', 'handle', 'delta'}, set()),
    'entity.rotate': ({'document_id', 'handle', 'base_point', 'angle_deg'}, set()),
    'entity.scale': ({'document_id', 'handle', 'base_point', 'scale_factor'}, set()),
    'entity.mirror': ({'document_id', 'handle', 'axis_start', 'axis_end'}, {'erase_source'}),
    'entity.set_layer': ({'document_id', 'handle', 'layer'}, set()),
    'entity.set_color': ({'document_id', 'handle', 'color'}, set()),
    'entity.query': (set(), {'object_name', 'layer', 'bbox', 'limit'}),
    'entity.delete': ({'document_id', 'handle'}, set()),
    'slab.edit': ({'document_id', 'handle'}, {'thickness', 'elevation'}),
    'annotation.mtext': ({'text', 'point', 'width'}, {'height', 'rotation_deg', 'attachment'}),
    'annotation.mtext_edit': ({'document_id', 'handle'}, {'text', 'height', 'width', 'rotation_deg'}),
    'annotation.text_edit': ({'document_id', 'handle'}, {'text', 'height', 'rotation_deg'}),
    'line.create': ({'start', 'end'}, set()),
    'point.create': ({'point'}, set()),
    'circle.create': ({'center', 'radius'}, set()),
    'arc.create': ({'center', 'radius', 'start_angle_deg', 'end_angle_deg'}, set()),
    'ellipse.create': ({'center', 'major_axis', 'radius_ratio'}, set()),
    'spline.create': ({'points'}, {'start_tangent', 'end_tangent'}),
    'layer.create': ({'name'}, {'color'}),
    'layer.rename': ({'name', 'new_name'}, set()),
    'layer.delete': ({'name'}, set()),
    'layer.list': (set(), {'prefix'}),
    'layer.edit': ({'name'}, {'color', 'layer_on', 'freeze', 'lock'}),
    'layer.set_active': ({'name'}, set()),
    'block.define': ({'name', 'items'}, {'base_point'}),
    'block.delete': ({'name'}, set()),
    'block.explode': ({'document_id', 'handle'}, {'erase_source'}),
    'block.insert': ({'name', 'point'}, {'scale_x', 'scale_y', 'scale_z', 'rotation_deg'}),
    'block.list': (set(), {'prefix', 'include_system'}),
    'polyline.edit': ({'document_id', 'handle'}, {'closed', 'constant_width', 'elevation'}),
    'rectangle.create': ({'corner1', 'corner2'}, {'elevation', 'constant_width'}),
    'space.edit': ({'document_id', 'handle', 'name'}, set()),
    'symbol.north_thumb_edit': ({'document_id', 'handle'}, {'radius', 'height', 'rotation_deg', 'text'}),
    'dim.aligned': ({'ext1', 'ext2', 'text_position'}, {'text_height'}),
    'dim.linear': ({'ext1', 'ext2', 'dim_line_point'}, {'rotation_deg', 'text_height'}),
    'dim.radial': ({'center', 'chord_point'}, {'leader_length', 'text_height'}),
    'dim.angular': ({'vertex', 'first_endpoint', 'second_endpoint', 'text_position'}, {'text_height'}),
    'dim.diameter': ({'chord_point', 'far_chord_point'}, {'leader_length', 'text_height'}),
}


MAX_LIST_LIMIT = 100


def point(value):
    if not isinstance(value, (list, tuple)) or len(value) not in (2, 3):
        raise ValueError('Point requires 2 or 3 finite numbers')
    out = list(value) + ([0] if len(value) == 2 else [])
    for n in out:
        if isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n):
            raise ValueError('Coordinates must be finite numbers')
    return [float(n) for n in out]


def canonical_handle(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9A-Fa-f]+', value):
        raise ValueError('Expected a hexadecimal handle without 0x prefix')
    return value.upper().lstrip('0') or '0'


def _plan_points(out, first_key, second_key, label):
    try:
        first, second = point(out[first_key]), point(out[second_key])
    except OverflowError as exc:
        raise ValueError(f'{label} coordinates must be finite numbers') from exc
    if first[2] != 0 or second[2] != 0:
        raise ValueError(f'{label} points must lie in the plan (Z=0)')
    return first, second


def _prepare_axis_points(out, start_key, end_key, label='Axis'):
    start, end = _plan_points(out, start_key, end_key, label)
    if math.hypot(end[0] - start[0], end[1] - start[1]) <= 1e-6:
        raise ValueError(f'{label} points must be distinct')
    out[start_key], out[end_key] = start, end


def _validate_annotation_text(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 160 or any(c in value for c in '\r\n\x00'):
        raise ValueError('Annotation must be a short single-line string')


def _finite_number(value, error):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(error)
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(error) from exc
    if not math.isfinite(number):
        raise ValueError(error)
    return number


def _prepare_plan_point(op, out, key):
    try:
        coords = point(out[key])
    except OverflowError as exc:
        raise ValueError(f'{op} {key} coordinates must be finite numbers') from exc
    if coords[2] != 0:
        raise ValueError(f'{op} {key} must lie in the plan (Z=0)')
    out[key] = coords


def _positive_number(op, key, value):
    error = f'{op} {key} must be a positive finite number'
    number = _finite_number(value, error)
    if number <= 0:
        raise ValueError(error)
    return number


def _validate_mtext_content(op, value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 2000 or not value.strip()
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ValueError(f'{op} text requires 1..2000 characters without control characters')


def _prepare_mtext(out):
    op = 'annotation.mtext'
    _validate_mtext_content(op, out['text'])
    _prepare_plan_point(op, out, 'point')
    out['width'] = _positive_number(op, 'width', out['width'])
    if 'height' in out:
        out['height'] = _positive_number(op, 'height', out['height'])
    if 'rotation_deg' in out:
        out['rotation_deg'] = _finite_number(out['rotation_deg'], 'annotation.mtext rotation_deg must be finite')
    if 'attachment' in out:
        attachment = out['attachment']
        if type(attachment) is not int or not 1 <= attachment <= 9:
            raise ValueError('annotation.mtext attachment must be an integer in 1..9')
    return out


def _prepare_angular_dimension(out):
    op = 'dim.angular'
    for key in ('vertex', 'first_endpoint', 'second_endpoint', 'text_position'):
        _prepare_plan_point(op, out, key)
    x, y = out['vertex'][:2]
    x1, y1 = out['first_endpoint'][:2]
    x2, y2 = out['second_endpoint'][:2]
    dx1, dy1 = x1 - x, y1 - y
    dx2, dy2 = x2 - x, y2 - y
    len1, len2 = math.hypot(dx1, dy1), math.hypot(dx2, dy2)
    if not all(math.isfinite(length) and length > 1e-6 for length in (len1, len2)):
        raise ValueError(f'{op} rays must have finite length greater than 1e-6')
    # Normalize before multiplying to avoid overflow for long rays.
    cross = (dx1 / len1) * (dy2 / len2) - (dy1 / len1) * (dx2 / len2)
    if abs(cross) <= 1e-6:
        raise ValueError(f'{op} rays must be non-collinear')
    if 'text_height' in out:
        out['text_height'] = _positive_number(op, 'text_height', out['text_height'])
    return out


def _prepare_dimension(op, out):
    if op in ('dim.radial', 'dim.diameter'):
        first, second = ('center', 'chord_point') if op == 'dim.radial' else ('chord_point', 'far_chord_point')
        _prepare_plan_point(op, out, first)
        _prepare_plan_point(op, out, second)
        span = math.dist(out[first][:2], out[second][:2])
        if span <= 1e-6:
            raise ValueError(f'{op} requires distinct {first} and {second}')
        error = f'{op} leader_length must be a non-negative finite number'
        leader_length = _finite_number(out.get('leader_length', 0.0), error)
        if leader_length < 0:
            raise ValueError(error)
        out['leader_length'] = leader_length
    else:
        _prepare_plan_point(op, out, 'ext1')
        _prepare_plan_point(op, out, 'ext2')
        ext1, ext2 = out['ext1'], out['ext2']
        if op == 'dim.aligned':
            _prepare_plan_point(op, out, 'text_position')
            span = math.dist(ext1[:2], ext2[:2])
            if span <= 1e-6:
                raise ValueError('dim.aligned requires distinct ext1 and ext2 points')
        else:
            _prepare_plan_point(op, out, 'dim_line_point')
            out['rotation_deg'] = _finite_number(out.get('rotation_deg', 0.0), 'dim.linear rotation_deg must be finite')
            rad = math.radians(out['rotation_deg'])
            span = abs((ext2[0] - ext1[0]) * math.cos(rad) + (ext2[1] - ext1[1]) * math.sin(rad))
            if span <= 1e-6:
                raise ValueError('dim.linear projected measurement along rotation_deg must be nonzero')
    if not math.isfinite(span):
        raise ValueError(f'{op} measurement must be finite')
    if 'text_height' in out:
        out['text_height'] = _positive_number(op, 'text_height', out['text_height'])
    return out


def _prepare_ellipse(out):
    op = 'ellipse.create'
    _prepare_plan_point(op, out, 'center')
    _prepare_plan_point(op, out, 'major_axis')
    major_radius = math.hypot(*out['major_axis'][:2])
    if not math.isfinite(major_radius) or major_radius <= 1e-6:
        raise ValueError(f'{op} major_axis must have finite length greater than 1e-6')
    error = f'{op} radius_ratio must be a finite number in (1e-6, 1]'
    ratio = _finite_number(out['radius_ratio'], error)
    if not 1e-6 < ratio <= 1.0:
        raise ValueError(error)
    out['radius_ratio'] = ratio
    return out


def _validate_layer_name(value, label='Layer name'):
    name = value.strip() if isinstance(value, str) else ''
    if not 1 <= len(name) <= 255:
        raise ValueError(f'{label} must contain 1..255 characters after trimming')
    if any(ch in '<>/"\\:;?*|=' or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f'{label} contains a forbidden character')
    return name


def _validate_block_name(value):
    if isinstance(value, str) and value.strip().startswith('*'):
        raise ValueError('Block name must not start with *')
    return _validate_layer_name(value, 'Block name')


def _prepare_prefix(op, out):
    if 'prefix' in out:
        prefix = out['prefix']
        if (not isinstance(prefix, str) or not 1 <= len(prefix.strip()) <= 255
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in prefix)):
            raise ValueError(f'{op} prefix must contain 1..255 characters without control characters')
        out['prefix'] = prefix.strip()
    return out


def _prepare_arc_angles(op, out, tolerance):
    for key in ('start_angle_deg', 'end_angle_deg'):
        out[key] = _finite_number(out[key], f'{op} {key} must be a finite number')
    start, end = out['start_angle_deg'], out['end_angle_deg']
    delta = end - start
    if not math.isfinite(delta):
        delta = end % 360.0 - start % 360.0
    if not tolerance < delta % 360.0 < 360.0 - tolerance:
        raise ValueError(f'{op} requires a nonzero sweep smaller than 360 degrees')


def _prepare_round_primitive(op, out):
    _prepare_plan_point(op, out, 'center')
    out['radius'] = _positive_number(op, 'radius', out['radius'])
    if op == 'arc.create':
        _prepare_arc_angles(op, out, tolerance=1e-6)
    return out


_BLOCK_ITEM_SCHEMAS = {
    'line': ({'start', 'end'}, set()),
    'circle': ({'center', 'radius'}, set()),
    'arc': ({'center', 'radius', 'start_angle_deg', 'end_angle_deg'}, set()),
    'polyline': ({'points'}, {'closed'}),
    'text': ({'text', 'point', 'height'}, set()),
}


def _prepare_block_polyline(item, label):
    closed = item.setdefault('closed', False)
    if type(closed) is not bool:
        raise ValueError(f'{label} closed must be boolean')
    points = item['points']
    minimum = 3 if closed else 2
    if not isinstance(points, list) or not minimum <= len(points) <= 100:
        raise ValueError(f'{label} requires {minimum}..100 points')
    try:
        points = [point(value) for value in points]
    except OverflowError as exc:
        raise ValueError(f'{label} coordinates must be finite numbers') from exc
    if any(p[2] != 0 for p in points):
        raise ValueError(f'{label} points must lie in the plan (Z=0)')
    if any(a == b for a, b in zip(points, points[1:])) or (closed and points[-1] == points[0]):
        raise ValueError(f'{label} adjacent points must be distinct')
    item['points'] = points


def _prepare_block_item(value, index):
    label = f'block.define items[{index}]'
    if not isinstance(value, dict):
        raise ValueError(f'{label} must be a primitive descriptor')
    kind = value.get('kind')
    if not isinstance(kind, str) or kind not in _BLOCK_ITEM_SCHEMAS:
        raise ValueError(f'{label} has an unsupported kind: {kind!r}')
    required, optional = _BLOCK_ITEM_SCHEMAS[kind]
    if not required <= value.keys() or value.keys() - required - optional - {'kind'}:
        raise ValueError(f'{label} {kind} requires {sorted(required)}, optional {sorted(optional)}')
    item = dict(value)
    if kind == 'line':
        start, end = _plan_points(item, 'start', 'end', label)
        if start == end:
            raise ValueError(f'{label} line endpoints must be distinct')
        item['start'], item['end'] = start, end
    elif kind in ('circle', 'arc'):
        _prepare_plan_point(label, item, 'center')
        item['radius'] = _positive_number(label, 'radius', item['radius'])
        if kind == 'arc':
            _prepare_arc_angles(label, item, tolerance=0.0)
    elif kind == 'polyline':
        _prepare_block_polyline(item, label)
    elif kind == 'text':
        _validate_annotation_text(item['text'])
        _prepare_plan_point(label, item, 'point')
        item['height'] = _positive_number(label, 'height', item['height'])
    return item


def _prepare_block(op, out):
    if op == 'block.list':
        if type(out.setdefault('include_system', False)) is not bool:
            raise ValueError('block.list include_system must be boolean')
        return _prepare_prefix(op, out)
    out['name'] = _validate_block_name(out['name'])
    if op == 'block.define':
        out.setdefault('base_point', [0.0, 0.0, 0.0])
        _prepare_plan_point(op, out, 'base_point')
        items = out['items']
        if not isinstance(items, list) or not 1 <= len(items) <= 50:
            raise ValueError('block.define items must be a list of 1..50 primitives')
        out['items'] = [_prepare_block_item(item, index) for index, item in enumerate(items)]
    else:
        _prepare_plan_point(op, out, 'point')
        for key in ('scale_x', 'scale_y', 'scale_z'):
            out[key] = _positive_number(op, key, out.get(key, 1.0))
        out['rotation_deg'] = _finite_number(
            out.get('rotation_deg', 0.0), 'block.insert rotation_deg must be a finite number')
    return out


def _prepare_polyline_properties(op, out):
    if 'closed' in out and type(out['closed']) is not bool:
        raise ValueError(f'{op} closed must be boolean')
    if 'constant_width' in out:
        error = f'{op} constant_width must be a non-negative finite number'
        out['constant_width'] = _finite_number(out['constant_width'], error)
        if out['constant_width'] < 0:
            raise ValueError(error)
    if 'elevation' in out:
        out['elevation'] = _finite_number(out['elevation'], f'{op} elevation must be a finite number')
    return out


def _prepare_entity_query(out):
    if 'object_name' in out:
        value = out['object_name']
        name = value.strip() if isinstance(value, str) else ''
        if not 1 <= len(name) <= 128 or re.search(r'[\x00-\x1f\x7f-\x9f]', value):
            raise ValueError('entity.query object_name must contain 1..128 characters without control characters')
        out['object_name'] = name
    if 'layer' in out:
        out['layer'] = _validate_layer_name(out['layer'])
    if 'bbox' in out:
        bbox = out['bbox']
        if not isinstance(bbox, list) or len(bbox) != 2:
            raise ValueError('entity.query bbox must be a list of two plan points')
        corners = {'min_pt': bbox[0], 'max_pt': bbox[1]}
        lo, hi = _plan_points(corners, 'min_pt', 'max_pt', 'entity.query bbox')
        if lo[0] > hi[0] or lo[1] > hi[1]:
            raise ValueError('entity.query bbox min_pt must be at or below max_pt on both axes')
        out['bbox'] = [lo, hi]
    limit = out.setdefault('limit', MAX_LIST_LIMIT)
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ValueError(f'entity.query limit must be an integer 1..{MAX_LIST_LIMIT}')
    return out


def _prepare_com_edit(op, out, optional):
    keys = optional & out.keys()
    if not keys:
        raise ValueError(f'{op} requires at least one of {", ".join(sorted(optional))}')
    if 'text' in keys:
        _validate_annotation_text(out['text'])
    for key in sorted(keys - {'text'}):
        value = out[key]
        error = f'{op} {key} must be a finite number'
        number = _finite_number(value, error)
        if key in ('height', 'width', 'depth', 'thickness') and number <= 0:
            raise ValueError(f'{op} {key} must be positive')
        out[key] = number
    return out


def _prepare_entity_transform(op, out):
    document_id = out['document_id']
    if not isinstance(document_id, str) or not document_id.strip():
        raise ValueError(f'{op} document_id must be a non-empty string')
    handle = out['handle']
    if not isinstance(handle, str) or not re.fullmatch(r'[0-9A-Fa-f]+', handle):
        raise ValueError(f'{op} handle must be a hexadecimal handle without 0x prefix')
    out.update(document_id=document_id.strip(), handle=handle.upper())

    if op == 'entity.mirror':
        start, end = _plan_points(out, 'axis_start', 'axis_end', op)
        if math.dist(start[:2], end[:2]) <= 1e-6:
            raise ValueError('entity.mirror requires distinct axis_start and axis_end points')
        if type(out.setdefault('erase_source', False)) is not bool:
            raise ValueError('erase_source must be boolean')
        out.update(axis_start=start, axis_end=end)
        return out

    key = 'delta' if op == 'entity.move' else 'base_point'
    try:
        coords = point(out[key])
    except OverflowError as exc:
        raise ValueError(f'{op} {key} coordinates must be finite numbers') from exc
    if coords[2] != 0:
        raise ValueError(f'{op} {key} must lie in the plan (Z=0)')
    if op == 'entity.move':
        if max(abs(coords[0]), abs(coords[1])) <= 1e-6:
            raise ValueError(f'{op} delta must be nonzero')
    elif op == 'entity.rotate':
        angle = _finite_number(out['angle_deg'], f'{op} angle_deg must be a finite number')
        if not 1e-6 < angle % 360.0 < 360.0 - 1e-6:
            raise ValueError(f'{op} angle_deg must represent a nonzero rotation')
        out['angle_deg'] = angle
    else:
        error = 'entity.scale scale_factor must be positive, finite, and differ from 1 by more than 1e-6'
        factor = _finite_number(out['scale_factor'], error)
        if factor <= 0 or abs(factor - 1.0) <= 1e-6:
            raise ValueError(error)
        out['scale_factor'] = factor
    out[key] = coords
    return out


def _prepare_companion_target(op, out, optional):
    out['handle'] = canonical_handle(out['handle'])
    if 'document_id' in out:
        document_id = out['document_id']
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        out['document_id'] = document_id.strip()
    if op == 'entity.bounding_box':
        return out

    changed = optional & out.keys()
    if not changed:
        raise ValueError(f'{op} requires at least one of {", ".join(sorted(optional))}')
    if 'text' in changed:
        value = out['text']
        if op == 'annotation.mtext_edit':
            _validate_mtext_content(op, value)
        else:
            if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 32
                    or re.search(r'[\x00-\x1f\x7f-\x9f]', value)):
                raise ValueError(f'{op} text requires 1..32 characters without control characters')
            out['text'] = value.strip()
    for key in sorted(changed - {'text'}):
        if key in ('radius', 'height', 'pattern_scale'):
            out[key] = _positive_number(op, key, out[key])
        else:
            out[key] = _finite_number(out[key], f'{op} {key} must be a finite number')
            if key == 'width' and out[key] < 0:
                raise ValueError(f'{op} width must be non-negative')
    return out


def _prepare_spline(out):
    points = out['points']
    if not isinstance(points, list) or not 3 <= len(points) <= 100:
        raise ValueError('spline.create requires 3..100 planar fit points')
    normalized = []
    for index, value in enumerate(points):
        key = f'points[{index}]'
        coordinate = {key: value}
        _prepare_plan_point('spline.create', coordinate, key)
        current = coordinate[key]
        if normalized and math.dist(normalized[-1], current) <= 1e-6:
            raise ValueError('spline.create requires distinct adjacent fit points')
        normalized.append(current)
    out['points'] = normalized
    for key in ('start_tangent', 'end_tangent'):
        out.setdefault(key, [0.0, 0.0, 0.0])
        _prepare_plan_point('spline.create', out, key)
    return out


def _prepare_block_explode(args, *, defer_references=False):
    """Validate each known literal while retaining direct refs for runtime prepare."""
    out = dict(args)

    def deferred(value):
        return (defer_references and isinstance(value, dict) and value.keys() == {'$ref'}
                and isinstance(value['$ref'], str))

    document_id = out['document_id']
    if not deferred(document_id):
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError('block.explode document_id must be a non-empty string')
        out['document_id'] = document_id.strip()
    if not deferred(out['handle']):
        handle = canonical_handle(out['handle'])
        if handle == '0':
            raise ValueError('block.explode handle must be nonzero')
        out['handle'] = handle
    erase_source = out.setdefault('erase_source', True)
    if not deferred(erase_source) and not isinstance(erase_source, bool):
        raise ValueError('block.explode erase_source must be boolean')
    return out


def prepare(op, args):
    if op not in BATCH1_SCHEMAS:
        raise ValueError('Unsupported operation')
    required, optional = BATCH1_SCHEMAS[op]
    if not required <= args.keys() or args.keys() - required - optional:
        raise ValueError(f'{op}: requires {sorted(required)}, optional {sorted(optional)}')
    out = dict(args)
    if op in ('symbol.north_thumb_edit', 'annotation.mtext_edit', 'entity.bounding_box'):
        return _prepare_companion_target(op, out, optional)
    if op == 'spline.create':
        return _prepare_spline(out)
    if op == 'annotation.mtext':
        return _prepare_mtext(out)
    if op == 'dim.angular':
        return _prepare_angular_dimension(out)

    if op in ('dim.aligned', 'dim.linear', 'dim.radial', 'dim.diameter'):
        return _prepare_dimension(op, out)
    if op in ('entity.move', 'entity.rotate', 'entity.scale', 'entity.mirror'):
        return _prepare_entity_transform(op, out)
    if op == 'line.create':
        _prepare_axis_points(out, 'start', 'end', op)
        return out
    if op == 'point.create':
        _prepare_plan_point(op, out, 'point')
        out['point'][2] = 0.0
        return out
    if op in ('circle.create', 'arc.create'):
        return _prepare_round_primitive(op, out)
    if op == 'ellipse.create':
        return _prepare_ellipse(out)
    if op == 'rectangle.create':
        first, second = _plan_points(out, 'corner1', 'corner2', op)
        if any(abs(a - b) <= 1e-6 for a, b in zip(first[:2], second[:2])):
            raise ValueError('rectangle.create requires corner1 and corner2 with positive width and height')
        out['corner1'], out['corner2'] = first, second
        return _prepare_polyline_properties(op, out)
    if op == 'entity.query':
        return _prepare_entity_query(out)


    if op == 'layer.list':
        return _prepare_prefix(op, out)
    if op in ('block.define', 'block.insert', 'block.list'):
        return _prepare_block(op, out)
    if op == 'block.explode':
        return _prepare_block_explode(out)
    if op == 'block.delete':
        out['name'] = _validate_block_name(out['name'])
        return out
    if op == 'layer.delete':
        out['name'] = _validate_layer_name(out['name'])
        return out
    if op == 'layer.rename':
        for key in ('name', 'new_name'):
            name = _validate_layer_name(out[key], f'layer.rename {key}')
            if not re.fullmatch(r'[A-Za-z0-9_$-]{1,31}', name):
                raise ValueError(f'layer.rename {key} must match [A-Za-z0-9_$-]{{1,31}}')
            if name.upper() in ('0', 'DEFPOINTS'):
                raise ValueError(f'layer.rename {key} is a protected layer name: {name}')
            out[key] = name
        if out['name'].upper() == out['new_name'].upper():
            raise ValueError('layer.rename requires different names ignoring case')
        return out
    if op in ('layer.create', 'layer.edit', 'layer.set_active'):
        out['name'] = _validate_layer_name(out['name'])
        if op == 'layer.edit' and not optional & out.keys():
            raise ValueError('layer.edit requires at least one property to change')
        if 'color' in out and (type(out['color']) is not int or not 1 <= out['color'] <= 255):
            raise ValueError(f'{op} color must be an ACI integer from 1 to 255')
        for key in ('layer_on', 'freeze', 'lock'):
            if key in out and type(out[key]) is not bool:
                raise ValueError(f'{op} {key} must be boolean')
        return out

    for key in ('point', 'start', 'end', 'delta'):
        if key in out:
            out[key] = point(out[key])

    if op == 'entity.copy':
        action = 'Copy'
        if not isinstance(out['document_id'], str) or not out['document_id'].strip():
            raise ValueError(f'{action} document_id must be a non-empty string')
        handle = out['handle']
        if not isinstance(handle, str) or not re.fullmatch(r'[0-9A-Fa-f]+', handle):
            raise ValueError(f'{action} handle must be a hexadecimal handle without 0x prefix')
        if out['delta'][2] != 0:
            raise ValueError(f'{action} delta must lie in the plan (Z=0)')
        if abs(out['delta'][0]) <= 1e-6 and abs(out['delta'][1]) <= 1e-6:
            raise ValueError(f'{action} delta must be nonzero')
    com_edit = op in ('annotation.text_edit', 'column.edit', 'slab.edit')
    normalized_ref = com_edit or op in ('opening.mirror', 'opening.relabel', 'entity.set_layer',
                                        'entity.set_color', 'polyline.edit', 'space.edit')
    if normalized_ref or op in ('column.rotate', 'wall.edit', 'opening.edit', 'entity.delete'):
        if not isinstance(out['document_id'], str) or not out['document_id'].strip():
            raise ValueError(f'{op} document_id must be a non-empty string')
        handle = out['handle']
        if op == 'space.edit' and isinstance(handle, str):
            handle = handle.strip()
        if not isinstance(handle, str) or not re.fullmatch(r'[0-9A-Fa-f]+', handle):
            raise ValueError(f'{op} handle must be a hexadecimal handle without 0x prefix')
    if normalized_ref:
        out['handle'] = handle.upper()
        out['document_id'] = out['document_id'].strip()
        if com_edit:
            return _prepare_com_edit(op, out, optional)
        if op == 'entity.set_layer':
            out['layer'] = _validate_layer_name(out['layer'])
            return out
        if op == 'entity.set_color':
            color = out['color']
            if type(color) is not int or not 0 <= color <= 256:
                raise ValueError('entity.set_color color must be an integer 0..256 (0=ByBlock, 1..255=ACI, 256=ByLayer)')
            return out
        if op == 'polyline.edit':
            if not optional & out.keys():
                raise ValueError('polyline.edit requires at least one property to change')
            return _prepare_polyline_properties(op, out)
        if op in ('opening.relabel', 'space.edit'):
            key = 'label' if op == 'opening.relabel' else 'name'
            value = out[key]
            if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 64
                    or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
                raise ValueError(f'{op} {key} must contain 1..64 characters without control characters')
            out[key] = value.strip()
            return out
        if out['direction'] not in ('left_right', 'inside_outside'):
            raise ValueError("opening.mirror direction must be 'left_right' or 'inside_outside'")
        return out
    if op == 'opening.edit':
        keys = ('width', 'height', 'sill', 'text_height')
        if not any(key in out for key in keys):
            raise ValueError('opening.edit requires at least one of width, height, sill, text_height')
        for key in keys:
            if key not in out:
                continue
            value = out[key]
            requirement = 'nonnegative' if key == 'sill' else 'positive'
            error = f'opening.edit {key} must be a {requirement} finite number'
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(error)
            try:
                number = float(value)
            except OverflowError as exc:
                raise ValueError(error) from exc
            if not math.isfinite(number) or number < 0 or (number == 0 and key != 'sill'):
                raise ValueError(error)
            out[key] = number
        out['handle'] = handle.upper()
        return out
    if op == 'column.rotate':
        angle = out['angle_deg']
        if isinstance(angle, bool) or not isinstance(angle, (int, float)) or not math.isfinite(angle):
            raise ValueError('angle_deg must be a finite number')
        rem = float(angle) % 360.0
        if rem <= 1e-6 or abs(360.0 - rem) <= 1e-6:
            raise ValueError('angle_deg must represent a nonzero rotation')
        out['angle_deg'] = float(angle)
    if op == 'wall.edit':
        if not any(k in out for k in ('left_width', 'right_width', 'height')):
            raise ValueError('wall.edit requires at least one of left_width, right_width, height')
        for k in ('left_width', 'right_width', 'height'):
            if k in out:
                v = out[k]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                    raise ValueError(f'wall.edit {k} must be a positive finite number')
                out[k] = float(v)

    for key in ('width', 'height', 'left_width', 'right_width', 'step_width', 'steps', 'sill', 'overhang', 'depth','thickness'):
        if key in out:
            n = out[key]
            if isinstance(n, bool) or not isinstance(n, (float, int)) or not math.isfinite(n) or n < 0:
                raise ValueError(f'{key} must be nonnegative finite number')

    return out
