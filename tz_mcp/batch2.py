"""T20 command dispatch and evidence checks, ported from c175cd8."""
import math
from contextlib import contextmanager
from itertools import accumulate

from .batch1 import (_ENTITY_DXF_FIELDS, _scalar_dxf, _dxf_point, _apply_com_edit,
                     _edit_properties, _part_edit_result, _unique_wall_host,
                     _validate_move_target, _verify_edit_number, _verify_rotation, _verify_mutation,
                     entity_bounds, hole_areas, space_dxf)
from .batch1_schema import canonical_handle
from .batch2_schema import command_payload
from .cad import (CommandNotSent, property_lookup, CommandCompletionTimeout, OutcomeUnknown, invoke_document, late,
                  property_read, retry_document_read)
from .panel import create_rect_axis, create_single_axis, annotate_axis


def curve_axes(c, handles):
    axes = {}
    for handle in handles:
        entity = c.entity(handle)
        try:
            start, end, length = entity.axisStart, entity.axisEnd, entity.axisLength
            if len(start) != 3 or len(end) != 3 or not all(map(math.isfinite, (*start, *end, length))):
                raise ValueError
            axes[handle] = dict(type=entity.dxf_type, layer=entity.Layer, start=start, end=end, length=length)
        except (AttributeError, TypeError, ValueError) as exc:
            raise OutcomeUnknown(f'No valid native curve axis for {handle}') from exc
    return axes


def roof_dxf(c, handle):
    data = c.read_entity_dxf(handle)
    return dict(type=data['type'], vertices=data['vertices'],
                elevation=next((v for k, v in data['pairs'] if k == 148), None),
                edge_slopes_rad=[v for k, v in data['pairs'] if k == 51])


def opening_group_dxf(c, handle, timeout=10.0, folder=None):
    # The scalar reader keeps the first value, which belongs to the outer
    # opening. The embedded child openings repeat these DXF codes.
    fields = {**_ENTITY_DXF_FIELDS, 302: ('label', str), 40: ('width', float),
              41: ('height', float), 71: ('kind_code', int), 140: ('text_height', float)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'OpeningGroup')


def t20_dim_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 68: ('group_68', int)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'T20 dimension')


def _new_axis_lines(before, after, count=None):
    removed = sorted(before.keys() - after.keys())
    handles = sorted(after.keys() - before.keys())
    if removed:
        raise OutcomeUnknown(f'Axis command removed existing entities: {removed}')
    if not handles or (count is not None and len(handles) != count):
        expected = count if count is not None else 'at least one'
        raise OutcomeUnknown(f'Expected {expected} new axis lines, found {len(handles)}')
    lines = []
    for handle in handles:
        entity = after[handle]

        def read_line():
            if str(entity.ObjectName) != 'AcDbLine' or str(entity.Layer).upper() != 'DOTE':
                raise OutcomeUnknown(f'New entity {handle} must be an AcDbLine on DOTE')
            return ([float(v) for v in entity.StartPoint[:2]],
                    [float(v) for v in entity.EndPoint[:2]])

        start, end = retry_document_read(read_line)
        length = math.dist(start, end)
        if (len(start) != 2 or len(end) != 2 or not math.isfinite(length)
                or length <= (0.01 if count is None else 0)):
            raise OutcomeUnknown(f'Axis line {handle} has invalid endpoints or length')
        lines.append({'handle': handle, 'start': start, 'end': end, 'length': length})
    return lines


def _verify_axis_stations(observed, expected, tolerance, label):
    if len(observed) != len(expected) or any(
            not abs(value - target) <= tolerance for value, target in zip(observed, expected)):
        raise OutcomeUnknown(f'Axis {label}: expected {expected}, observed {observed}')


def _verify_rect_axis(args, lines):
    x, y = args['origin'][:2]
    bays, depths = args['bays'], args['depths']
    skew = 90.0 - args['axis_angle']
    orthogonal = abs(skew) <= 1e-6
    vertical_x, horizontal_y, projections = [], [], []
    theta = math.radians(skew)
    width, depth = sum(bays), sum(depths)
    for line in lines:
        x0, y0 = line['start']
        x1, y1 = line['end']
        dx, dy = x1 - x0, y1 - y0
        if orthogonal:
            if abs(dx) <= 0.05 and abs(dy) >= abs(dx) and line['length'] >= depth - 0.5:
                vertical_x.append(x0)
            elif abs(dy) <= 0.05 and abs(dx) >= abs(dy) and line['length'] >= width - 0.5:
                horizontal_y.append(y0)
            else:
                raise OutcomeUnknown(f'Axis line {line["handle"]} has incorrect orientation or length')
        else:
            angle = math.degrees(math.atan2(dy, dx)) % 180.0
            vertical_error = abs(angle - 90.0)
            skew_error = abs((angle - skew + 90.0) % 180.0 - 90.0)
            if vertical_error <= min(0.1, skew_error):
                vertical_x.append(x0)
            elif skew_error <= 0.1:
                # Use the normal with positive Y so stations follow the requested depth order.
                projections.append(-(x0 - x) * math.sin(theta) + (y0 - y) * math.cos(theta))
            else:
                raise OutcomeUnknown(f'Axis line {line["handle"]} has unexpected angle {angle:g}°')

    vertical_x.sort()
    _verify_axis_stations(vertical_x, list(accumulate(bays, initial=x)), 0.05, 'vertical X')
    horizontal_y.sort()
    families = {}
    if orthogonal:
        _verify_axis_stations(horizontal_y, list(accumulate(depths, initial=y)), 0.05, 'horizontal Y')
    else:
        projections.sort()
        spacings = [right - left for left, right in zip(projections, projections[1:])]
        _verify_axis_stations(spacings, depths, 0.1, 'skew normal spacings')
        families = {
            'vertical': {'angle_deg': 90.0, 'x': vertical_x},
            'skew': {'angle_deg': skew % 180.0, 'normal_stations': projections,
                     'normal_spacings': spacings},
        }
    return {'vertical_x': vertical_x, 'horizontal_y': horizontal_y, 'families': families}


def _axis_result(c, after, lines, evidence):
    handles = [line['handle'] for line in lines]
    return {
        'success': True, 'document_id': c.document_id, 'handles': handles,
        'entities': [c.describe(after[h]) for h in handles], 'evidence': evidence,
        'validation': {'type': True, 'properties': True,
                       'geometry': 'verified_dote_lines', 'reopen': 'pending'},
    }


def create_rect_axis_part(c, args, before, backend=None):
    try:
        panel_evidence = create_rect_axis(c, args, backend=backend)
        after = c.entities()
        lines = _new_axis_lines(before, after, len(args['bays']) + len(args['depths']) + 2)
        geometry = _verify_rect_axis(args, lines)
        evidence = {'command': 'TRectAxis', 'origin': args['origin'][:2],
                    'bays': list(args['bays']), 'depths': list(args['depths']),
                    'axis_angle': args['axis_angle'], 'line_count': len(lines), 'layer': 'DOTE',
                    'panel': panel_evidence, **geometry}
        return _axis_result(c, after, lines, {'axis': evidence})
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(f'TRectAxis: {exc}') from exc


def create_single_axis_part(c, args, before, backend=None):
    try:
        panel_evidence = create_single_axis(c, args, backend=backend)
        after = c.entities()
        lines = _new_axis_lines(before, after, count=1)
        line, = lines
        start, end, overhang = args['start'], args['end'], args['overhang']
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        ux, uy = dx / length, dy / length
        exp_a = (start[0] - overhang * ux, start[1] - overhang * uy)
        exp_b = (end[0] + overhang * ux, end[1] + overhang * uy)
        if not abs(line['length'] - (length + 2 * overhang)) <= 0.1:
            raise OutcomeUnknown('TSingleAxis extended line length mismatch')
        a, b = line['start'], line['end']
        if not any(math.dist(a, first) <= 0.05 and math.dist(b, second) <= 0.05
                   for first, second in ((exp_a, exp_b), (exp_b, exp_a))):
            raise OutcomeUnknown('TSingleAxis extended line endpoint mismatch')
        evidence = {'command': 'TSingleAxis', 'start': start, 'end': end,
                    'overhang': overhang, 'line': line, 'panel': panel_evidence}
        return _axis_result(c, after, lines, {'single_axis': evidence})
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(f'TSingleAxis: {exc}') from exc


def annotate_axis_part(c, args, before, backend=None):
    try:
        panel_evidence = annotate_axis(c, args, backend=backend)
        after = c.entities()
        removed = sorted(before.keys() - after.keys())
        if removed:
            raise OutcomeUnknown(f'TMultAxisDim removed existing entities: {removed}')

        added_by_type = {'TDbAxisLabelSet': [], 'TDbDimension2': []}
        for handle in sorted(after.keys() - before.keys()):
            entity = after[handle]
            kind, layer = retry_document_read(lambda: (str(entity.ObjectName), str(entity.Layer)))
            if kind not in added_by_type or layer.upper() != 'AXIS':
                raise OutcomeUnknown(f'TMultAxisDim unexpected entity {handle}: {kind} on {layer}')
            added_by_type[kind].append(handle)
        labels = added_by_type['TDbAxisLabelSet']
        dimensions = added_by_type['TDbDimension2']
        expected = 4 if args['side'] == 'double' else 2
        if len(labels) != 1 or len(dimensions) != expected:
            raise OutcomeUnknown(
                f'TMultAxisDim expected one label set and {expected} dimensions, '
                f'found {len(labels)} label sets and {len(dimensions)} dimensions')

        handles = labels + dimensions
        evidence = {'command': 'TMultAxisDim', **args, 'label_set_handle': labels[0],
                    'dimension_handles': dimensions, 'layer': 'AXIS', 'panel': panel_evidence}
        return {'success': True, 'document_id': c.document_id, 'handles': handles,
                'entities': [c.describe(after[h]) for h in handles],
                'evidence': {'axis_annotate': evidence},
                'validation': {'type': True, 'properties': 'layer_and_counts_verified',
                               'geometry': 'label_text_unreadable_without_explode',
                               'reopen': 'pending'}}
    except OutcomeUnknown:
        raise
    except Exception as exc:
        raise OutcomeUnknown(f'TMultAxisDim: {exc}') from exc


_AXIS_WALL_TOLERANCES = {'LeftWidth': 0.01, 'RightWidth': 0.01, 'Height': 0.01, 'HoleArea': 0.02}


def _axis_wall_snapshot(entity):
    return retry_document_read(
        lambda: {name: float(getattr(entity, name)) for name in _AXIS_WALL_TOLERANCES})


def axis_from_walls(c, args, before):
    if args['document_id'] != c.document_id:
        raise ValueError('Cross-document wall reference')
    handles = args['wall_handles']
    for handle in handles:
        if handle not in before or retry_document_read(lambda: str(before[handle].ObjectName)) != 'TDbWall':
            raise ValueError(f'Axis source {handle} must be a native wall in the owned ModelSpace')
    snapshots = {handle: _axis_wall_snapshot(before[handle]) for handle in handles}
    if any(not math.isfinite(value) for wall in snapshots.values() for value in wall.values()):
        raise ValueError('Axis source wall properties must be finite')

    selection = ' '.join(f'(ssadd (handent "{handle}") _ss)' for handle in handles)
    payload = f'(progn (setq _ss (ssadd)) {selection} (sssetfirst nil _ss) (princ))\nTWall2Axis\n'
    try:
        # Keep preselection and its consumer together in the command stream.
        c.run_command(payload)
        after = c.entities()
        lines = _new_axis_lines(before, after)
        for handle in handles:
            entity = after[handle]
            if retry_document_read(lambda: str(entity.ObjectName)) != 'TDbWall':
                raise OutcomeUnknown(f'Axis source {handle} changed entity type')
            observed = _axis_wall_snapshot(entity)
            for name, tolerance in _AXIS_WALL_TOLERANCES.items():
                old, new = snapshots[handle][name], observed[name]
                if not abs(new - old) <= tolerance:
                    raise OutcomeUnknown(f'Axis source wall {handle} {name} changed: {old} -> {new}')
        evidence = {'wall_handles': list(handles), 'line_count': len(lines), 'lines': lines,
                    'walls_unchanged': True}
        return _axis_result(c, after, lines, {'axis_from_walls': evidence})
    except (OutcomeUnknown, CommandNotSent):
        raise
    except Exception as exc:
        raise OutcomeUnknown(f'TWall2Axis: {exc}') from exc


@contextmanager
def _without_snaps(c, *, verify=False):
    old_osmode = int(float(retry_document_read(lambda: c.doc.GetVariable('OSMODE'))))
    command_error = None
    try:
        c.run_command('(setvar "OSMODE" 0)\n')
        if verify and retry_document_read(lambda: c.doc.GetVariable('OSMODE')) != 0:
            raise OutcomeUnknown('OSMODE is not zero after disabling snaps')
        yield
    except Exception as exc:
        command_error = exc
        raise
    finally:
        try:
            # Use COM so the restore cannot become input to a pending prompt.
            invoke_document(lambda: c.doc, 'SetVariable', 'OSMODE', old_osmode)
            if verify and retry_document_read(lambda: c.doc.GetVariable('OSMODE')) != old_osmode:
                raise OutcomeUnknown('OSMODE readback did not match the original value')
        except Exception as exc:
            message = f'Could not restore OSMODE to {old_osmode}: {exc}'
            if command_error is not None:
                message = f'{command_error}. {message}'
            error = (CommandCompletionTimeout if isinstance(command_error, CommandCompletionTimeout)
                     else OutcomeUnknown)
            raise error(message) from exc


def _native_wall_handles(entities):
    return {handle for handle, entity in entities.items()
            if retry_document_read(lambda: str(entity.ObjectName)) == 'TDbWall'}


def create_space(c, args, before):
    if len(_native_wall_handles(before)) < 3:
        raise ValueError('space.create requires at least three native walls in ModelSpace to enclose a room')
    with _verify_mutation():
        with _without_snaps(c):
            c.run_command(command_payload('space.create', args))
        after = c.entities()
        removed = sorted(before.keys() - after.keys())
        added = sorted(after.keys() - before.keys())
        if removed or len(added) != 1:
            raise OutcomeUnknown(f'TSpArea expected one new entity and no removals: added {added}, removed {removed}')
        handle = added[0]
        entity = late(after[handle])
        if str(property_read(entity, 'ObjectName')) != 'TDbSpace':
            raise OutcomeUnknown(f'TSpArea created a non-space entity: {handle}')
        com_name = str(property_read(entity, 'Name'))
        dxf = space_dxf(c, handle)
        area, perimeter = dxf['area_m2'], dxf['perimeter_mm']
        if (dxf['type'] != 'TCH_SPACE' or dxf['point'] is None
                or area is None or not math.isfinite(area) or area <= 0.01
                or perimeter is None or not math.isfinite(perimeter) or perimeter <= 10.0):
            raise OutcomeUnknown(f'TSpArea invalid space DXF for {handle}: {dxf}')

        return {
            'success': True, 'document_id': c.document_id,
            'handles': [handle], 'entities': [c.describe(entity)],
            'evidence': {'space': {
                'command': 'TSpArea', 'point': args['point'],
                'com_name': com_name, 'name': dxf['name'], 'number': dxf['number'],
                'area_m2': area, 'perimeter_mm': perimeter, 'dxf': dxf,
            }},
            'validation': {'type': True, 'properties': True,
                           'dxf': 'verified_1_2_10_41_42', 'reopen': 'pending'},
        }


def dimension_walls(c, args, before):
    if not _native_wall_handles(before):
        raise ValueError('dim.wall requires at least one native wall in ModelSpace')
    with _verify_mutation():
        payload = command_payload('dim.wall', args)
        with _without_snaps(c):
            c.run_command(payload)
        after = c.entities()
        removed = sorted(before.keys() - after.keys())
        if removed:
            raise OutcomeUnknown(f'TDimWall removed existing entities: {removed}')
        added = sorted(after.keys() - before.keys())
        if not added:
            raise OutcomeUnknown('TDimWall created no new dimension entities')
        for handle in added:
            entity = after[handle]
            kind, layer = retry_document_read(lambda: (str(entity.ObjectName), str(entity.Layer)))
            if kind != 'TDbDimension2' or layer.upper() != 'PUB_DIM':
                raise OutcomeUnknown(f'TDimWall unexpected entity {handle}: {kind} on {layer}')

        axes = curve_axes(c, added)
        for handle in added:
            axis = axes[handle]
            if (axis['type'] != 'TCH_DIMENSION2' or axis['layer'].upper() != 'PUB_DIM'
                    or axis['length'] <= 0.01):
                raise OutcomeUnknown(f'TDimWall invalid dimension curve span for {handle}: {axis}')

        evidence = {'command': 'TDimWall', 'start': list(args['start'][:2]),
                    'end': list(args['end'][:2]), 'dimension_count': len(added),
                    'layer': 'PUB_DIM', 'dimensions': [{'handle': h, **axes[h]} for h in added]}
        return {'success': True, 'document_id': c.document_id, 'handles': added,
                'entities': [c.describe(after[h]) for h in added],
                'evidence': {'dim_wall': evidence},
                'validation': {'type': True, 'properties': 'layer_and_curve_span_verified',
                               'geometry': 'verified_vlax_curve_span', 'reopen': 'pending'}}


def create_t20_angular_dim(c, args, before):
    source_count = sum(str(property_read(late(entity), 'ObjectName')) in ('AcDbLine', 'TDbWall')
                       for entity in before.values())
    if source_count < 2:
        raise ValueError('dim.t20_angular requires at least two line or wall entities in ModelSpace')
    with _verify_mutation():
        with _without_snaps(c):
            c.run_command(command_payload('dim.t20_angular', args))
        after = c.entities()
        removed = sorted(before.keys() - after.keys())
        added = sorted(after.keys() - before.keys())
        if removed or len(added) != 1:
            raise OutcomeUnknown(f'TDimAng expected one new dimension and no removals: '
                                 f'added={added}, removed={removed}')

        handle = added[0]
        entity = late(after[handle])
        kind = str(property_read(entity, 'ObjectName'))
        layer = str(property_read(entity, 'Layer'))
        if kind != 'TDbDimension2' or layer.upper() != 'PUB_DIM':
            raise OutcomeUnknown(f'TDimAng unexpected COM entity {handle}: {kind} on {layer}')
        dxf = t20_dim_dxf(c, handle)
        if dxf['type'] != 'TCH_DIMENSION2' or (dxf['layer'] or '').upper() != 'PUB_DIM':
            raise OutcomeUnknown(f'TDimAng unexpected DXF type or layer for {handle}: {dxf}')

        evidence = {'command': 'TDimAng', 'first_pick': args['first_pick'],
                    'second_pick': args['second_pick'], 'arc_point': args['arc_point'],
                    'layer': layer, 'dxf': dxf}
        return {'success': True, 'document_id': c.document_id, 'handles': [handle],
                'entities': [c.describe(entity)], 'evidence': {'t20_angular_dim': evidence},
                'validation': {'type': True, 'properties': True, 'dxf': 'verified_0_8',
                               'reopen': 'pending'}}


_WAVE8_NATIVE_RESULTS = {
    'dim.t20_arc': ('TDbDimension2', 'TCH_DIMENSION2', 'PUB_DIM', ()),
    'symbol.north_thumb': ('TDbSymbNorthThumb', 'TCH_NORTHTHUMB', 'DIM_SYMB',
                           ('Height', 'Radius', 'Rotation', 'Text')),
    'column.poly_create': ('TDbColumn', 'TCH_COLUMN', 'COLUMN',
                           ('Width', 'Height', 'Rotation', 'Elevation')),
    'space.outline': ('AcDbPolyline', 'LWPOLYLINE', 'SPACE', ('Closed', 'Area')),
    'section.path_sign': ('TDbSectionPathSign', 'TCH_SECTIONPATHSIGN', None, ()),
}


def _xy_bounds(points):
    xs, ys = zip(*(point[:2] for point in points))
    return min(xs), min(ys), max(xs), max(ys)


def _finite_com_bounds(entity):
    low, high = entity_bounds(entity)
    if (len(low) != 3 or len(high) != 3 or not all(map(math.isfinite, (*low, *high)))
            or any(a > b for a, b in zip(low, high))):
        raise ValueError('Expected finite, ordered COM bounds')
    return low, high


def _source_xy_bounds(entity, kind):
    try:
        low, high = _finite_com_bounds(entity)
    except Exception as exc:
        raise ValueError(f'Could not read {kind} ModelSpace bounds') from exc
    return (*low[:2], *high[:2])


def _require_poly_column_boundary(c, args, before):
    if args['document_id'] != c.document_id:
        raise ValueError('Entity document_id mismatch')
    boundary = before.get(args['boundary_handle'])
    if boundary is None or property_read(boundary, 'ObjectName') != 'AcDbPolyline':
        raise ValueError('column.poly_create requires a ModelSpace AcDbPolyline boundary')
    try:
        closed = property_read(boundary, 'Closed')
        coordinates = tuple(property_read(boundary, 'Coordinates'))
        valid_vertices = (len(coordinates) >= 6 and len(coordinates) % 2 == 0
                          and all(map(math.isfinite, coordinates)))
    except Exception as exc:
        raise ValueError('column.poly_create requires a readable closed polygon boundary') from exc
    if closed is not True or not valid_vertices:
        raise ValueError('column.poly_create requires a closed polyline with at least three vertices')
    vertices = list(zip(coordinates[::2], coordinates[1::2]))
    if len(set(vertices)) < 3:
        raise ValueError('column.poly_create requires at least three distinct boundary vertices')
    # Translate before computing the shoelace sum to avoid cancellation at large offsets.
    x0, y0 = vertices[0]
    offsets = [(x - x0, y - y0) for x, y in vertices]
    try:
        area = abs(math.fsum(x * ny - y * nx
                             for (x, y), (nx, ny) in zip(offsets, offsets[1:]))) / 2.0
    except (OverflowError, ValueError) as exc:
        raise ValueError('column.poly_create requires a finite boundary area') from exc
    if not math.isfinite(area) or area <= 1e-6:
        raise ValueError('column.poly_create requires an enclosed boundary area greater than 1e-6')
    return {'input_bbox': _xy_bounds(vertices)}


def _require_arc_pick(arcs, pick):
    matching = []
    for handle, entity in arcs:
        try:
            center = tuple(property_read(entity, 'Center'))
            radius = property_read(entity, 'Radius')
            start = property_read(entity, 'StartAngle')
            end = property_read(entity, 'EndAngle')
            if (len(center) != 3 or not all(map(math.isfinite, (*center, radius, start, end)))
                    or radius <= 0):
                raise ValueError('Invalid arc geometry')
            sweep = (end % math.tau - start % math.tau) % math.tau
            if sweep == 0:
                raise ValueError('Empty arc sweep')
        except Exception as exc:
            raise ValueError(f'Could not read AcDbArc geometry for {handle}') from exc
        angle = math.atan2(pick[1] - center[1], pick[0] - center[0])
        offset = (angle - start % math.tau) % math.tau
        if (abs(math.dist(pick, center) - radius) <= max(1.0, 0.01 * radius)
                and (offset <= sweep + 0.05 or offset >= math.tau - 0.05)):
            matching.append(handle)
    if len(matching) != 1:
        raise ValueError(f'dim.t20_arc requires exactly one matching AcDbArc in ModelSpace, got {len(matching)}')
    return {'source_arc_handle': matching[0]}


def _require_outline_source(spaces, walls, point):
    x, y = point[:2]
    if spaces:
        for handle, entity in spaces:
            bounds = _source_xy_bounds(entity, 'TDbSpace')
            left, bottom, right, top = bounds
            if left <= x <= right and bottom <= y <= top:
                return {'source_space_handle': handle, 'source_bbox': bounds}
        raise ValueError('space.outline point is outside all TDbSpace bounds')
    if len(walls) < 3:
        raise ValueError('space.outline requires three TDbWall entities or a TDbSpace in ModelSpace')
    wall_bounds = [_source_xy_bounds(entity, 'TDbWall') for _, entity in walls]
    bounds = _xy_bounds(corner for box in wall_bounds for corner in (box[:2], box[2:]))
    left, bottom, right, top = bounds
    if not (left < x < right and bottom < y < top):
        raise ValueError('space.outline point must be strictly inside the combined TDbWall bounds')
    return {'source_bbox': bounds}


def _segment_intersects_wall_bounds(start, end, bounds):
    # Clip the finite segment to each axis interval of the box expanded by 1 mm.
    entry, leave = 0.0, 1.0
    for a, b, lo, hi in zip(start[:2], end[:2], bounds[:2], bounds[2:]):
        lo, hi = lo - 1.0, hi + 1.0
        if a == b:
            if not lo <= a <= hi:
                return False
            continue
        near, far = sorted(((lo - a) / (b - a), (hi - a) / (b - a)))
        entry, leave = max(entry, near), min(leave, far)
        if entry > leave:
            return False
    return True


def _require_section_source(walls, args):
    if not walls:
        raise ValueError('section.path_sign requires a TDbWall in ModelSpace')
    for handle, entity in walls:
        bounds = _source_xy_bounds(entity, 'TDbWall')
        if _segment_intersects_wall_bounds(args['cut_start'], args['cut_end'], bounds):
            return {'source_wall_handle': handle, 'source_bbox': bounds}
    raise ValueError('section.path_sign cut misses all TDbWall bounds')


def _require_wave8_source(c, op, args, before):
    if op == 'column.poly_create':
        return _require_poly_column_boundary(c, args, before)
    if op == 'symbol.north_thumb':
        return {}
    sources = {}
    for handle, entity in before.items():
        sources.setdefault(property_read(entity, 'ObjectName'), []).append((handle, entity))
    if op == 'dim.t20_arc':
        return _require_arc_pick(sources.get('AcDbArc', ()), args['pick_point'])
    walls = sources.get('TDbWall', ())
    if op == 'space.outline':
        return _require_outline_source(sources.get('TDbSpace', ()), walls, args['point'])
    return _require_section_source(walls, args)


def _native_dxf_point(value, dimension):
    coords = _dxf_point(value)
    if len(coords) != dimension or not all(map(math.isfinite, coords)):
        raise ValueError(f'Expected a finite {dimension}D DXF point')
    return coords


def _native_dxf_number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('Expected a finite DXF number')
    return number


def _read_wave8_dxf(c, op, handle, command):
    fields = dict(_ENTITY_DXF_FIELDS)
    repeated = ()
    if op in ('dim.t20_arc', 'symbol.north_thumb', 'section.path_sign'):
        fields[68] = ('group_68', int)
    if op == 'symbol.north_thumb':
        fields.update({10: ('point', lambda value: _native_dxf_point(value, 3)),
                       41: ('group_41', _native_dxf_number), 50: ('angle_rad', _native_dxf_number)})
    if op == 'column.poly_create':
        fields.update({10: ('vertices', lambda rows: [_native_dxf_point(row, 3) for row in rows]),
                       11: ('insertion', lambda value: _native_dxf_point(value, 3)),
                       149: ('height', _native_dxf_number)})
        repeated = (10,)
    if op == 'space.outline':
        fields.update({10: ('vertices', lambda rows: [_native_dxf_point(row, 2) for row in rows]),
                       70: ('flags', int)})
        repeated = (10,)
    dxf = _scalar_dxf(c, handle, fields, 10.0, folder=None, label=command, repeated=repeated)
    if any(value is None for value in dxf.values()):
        raise OutcomeUnknown(f'{command} DXF groups missing for {handle}: {dxf}')
    return dxf


def _point_in_outline(point, vertices):
    x, y = point[:2]
    inside = False
    x1, y1 = vertices[-1]
    for x2, y2 in vertices:
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length:
            ux, uy = dx / length, dy / length
            along = min(length, max(0.0, (x - x1) * ux + (y - y1) * uy))
            if math.hypot(x - x1 - along * ux, y - y1 - along * uy) <= 1e-3 + 1e-9:
                return True
        if (y1 > y) != (y2 > y) and x < x1 + ((y - y1) / dy) * dx:
            inside = not inside
        x1, y1 = x2, y2
    return inside


def _verify_wave8_geometry(op, args, com, dxf, evidence):
    if op == 'symbol.north_thumb':
        if math.dist(dxf['point'], args['point']) > 1.0:
            raise OutcomeUnknown('TNorthThumb DXF 10 insertion point differs from the request')
        expected_angle = math.radians(args['angle_deg']) % math.tau
        if abs(math.remainder(dxf['angle_rad'] - expected_angle, math.tau)) > 0.02:
            raise OutcomeUnknown('TNorthThumb DXF 50 angle differs from the request')
        return '0_8_10_50'
    if op == 'column.poly_create':
        if dxf['height'] <= 0 or len(dxf['vertices']) < 3:
            raise OutcomeUnknown('TPolyColu requires positive DXF height and at least three vertices')
        output_bbox = _xy_bounds(dxf['vertices'])
        if any(abs(expected - actual) > 1.0
               for expected, actual in zip(evidence['input_bbox'], output_bbox)):
            raise OutcomeUnknown('TPolyColu DXF footprint differs from the consumed boundary')
        if com.get('Height', 0) > 0 and abs(com['Height'] - dxf['height']) > 1.0:
            raise OutcomeUnknown('TPolyColu COM height differs from DXF 149')
        evidence['output_bbox'] = output_bbox
        return '0_8_10_11_149'
    if op == 'space.outline':
        if com['Closed'] is not True or com['Area'] <= 0:
            raise OutcomeUnknown('TSpOutline expected a closed polyline with positive area')
        if not dxf['flags'] & 1 or len(dxf['vertices']) < 3:
            raise OutcomeUnknown('TSpOutline requires the DXF 70 closed bit and at least three vertices')
        if not _point_in_outline(args['point'], dxf['vertices']):
            raise OutcomeUnknown('TSpOutline DXF polygon does not contain the requested point')
        return '0_8_10_70'
    return '0_8'


def _wave8_com_snapshot(entity, fields, *, optional_height=False):
    # These are the only COM properties qualified for the result classes.
    com = {name: property_read(entity, name) for name in ('ObjectName', 'Handle', 'Layer')}
    for name in fields:
        try:
            com[name] = property_read(entity, name)
        except AttributeError:
            if optional_height and name == 'Height' and property_lookup(entity, name) != 'rejected':
                continue
            raise
        if name == 'Closed':
            continue
        if name == 'Text':
            if not isinstance(com[name], str):
                raise OutcomeUnknown('COM Text is not a string')
            continue
        # The north symbol exposes some numeric properties as COM strings.
        if isinstance(com[name], bool):
            raise OutcomeUnknown(f'COM {name} is not numeric')
        com[name] = _native_dxf_number(com[name])
    return com


def create_wave8_native(c, op, args, before):
    source = _require_wave8_source(c, op, args, before)
    payload = command_payload(op, args)
    command = payload.splitlines()[0]
    kind, dxf_type, layer, fields = _WAVE8_NATIVE_RESULTS[op]
    consumed = {args['boundary_handle']} if op == 'column.poly_create' else set()
    with _verify_mutation():
        with _without_snaps(c, verify=True):
            c.run_command(payload)
        after = c.entities()
        added = after.keys() - before.keys()
        removed = before.keys() - after.keys()
        if len(added) != 1 or removed != consumed:
            raise OutcomeUnknown(f'{command} unexpected ModelSpace diff: '
                                 f'added={sorted(added)}, removed={sorted(removed)}')
        handle = next(iter(added))
        if handle != canonical_handle(handle) or handle == '0':
            raise OutcomeUnknown(f'{command} invalid ModelSpace handle: {handle!r}')

        entity = after[handle]
        name = property_read(entity, 'ObjectName')
        if name != kind:
            raise OutcomeUnknown(f'{command} unexpected COM entity {handle}: {name}')

        com = _wave8_com_snapshot(entity, fields, optional_height=bool(consumed))
        com_layer = com['Layer']
        if (com['ObjectName'] != kind or com['Handle'] != handle
                or not isinstance(com_layer, str) or not com_layer.strip()
                or (layer is not None and com_layer.upper() != layer)):
            raise OutcomeUnknown(f'{command} COM identity or layer mismatch for {handle}: {com}')
        dxf = _read_wave8_dxf(c, op, handle, command)
        expected_dxf_layer = com_layer if layer is None else layer
        dxf_layer = dxf['layer'] if layer is None else dxf['layer'].upper()
        if dxf['type'] != dxf_type or dxf['handle'] != handle or dxf_layer != expected_dxf_layer:
            raise OutcomeUnknown(f'{command} DXF identity or layer mismatch for {handle}: {dxf}')
        evidence = {'operation': op, 'command': command, 'inputs': args,
                    'added_handles': {handle: kind}, 'removed_handles': sorted(removed),
                    'com': com, 'dxf': dxf, **source}
        groups = _verify_wave8_geometry(op, args, com, dxf, evidence)
        validation = {'type': True, 'properties': True, 'dxf': f'verified_{groups}',
                      'reopen': 'pending'}
        if consumed:
            evidence.update(consumed_boundary_handle=args['boundary_handle'], material=args['material'])
            validation['geometry'] = True
        if op in ('dim.t20_arc', 'section.path_sign'):
            try:
                evidence['bounds'] = _finite_com_bounds(entity)
            except Exception:
                # The opaque custom result geometry is outside the verified contract.
                pass
        description = {'handle': handle, 'object_name': kind, 'document_id': c.document_id}
        return {'success': True, 'document_id': c.document_id, 'handles': [handle],
                'entities': [description], 'evidence': evidence, 'validation': validation}


def _wall_axis_snapshot(c, handles):
    axes = curve_axes(c, sorted(handles))
    for handle, axis in axes.items():
        if axis['type'] != 'TCH_WALL' or axis['length'] <= 0:
            raise OutcomeUnknown(f'Invalid native wall curve axis for {handle}: {axis}')
    total = sum(axis['length'] for axis in axes.values())
    if not math.isfinite(total):
        raise OutcomeUnknown('Total wall length is not finite')
    return axes, total


def _wall_hole_total(c, handles):
    areas = hole_areas(c)
    total = sum(areas.values())
    if areas.keys() != handles or not math.isfinite(total):
        raise OutcomeUnknown('Could not verify HoleArea for all native walls')
    return total


def _wall_axis_changed(before, after):
    return (math.dist(before['start'], after['start']) > 0.05
            or math.dist(before['end'], after['end']) > 0.05
            or abs(before['length'] - after['length']) > 0.05)


def fix_wall_corner(c, args, before):
    walls_before = _native_wall_handles(before)
    if len(walls_before) < 2:
        raise ValueError('wall.fix_corner requires at least two native walls in ModelSpace')
    non_walls_before = before.keys() - walls_before
    holes_before = _wall_hole_total(c, walls_before)
    axes_before, length_before = _wall_axis_snapshot(c, walls_before)

    with _verify_mutation():
        payload = command_payload('wall.fix_corner', args)
        with _without_snaps(c):
            c.run_command(payload)
        after = c.entities()
        walls_after = _native_wall_handles(after)
        if after.keys() - walls_after != non_walls_before:
            raise OutcomeUnknown('Non-wall entity handles changed during wall.fix_corner')
        added = sorted(walls_after - walls_before)
        removed = sorted(walls_before - walls_after)
        axes_after, length_after = _wall_axis_snapshot(c, walls_after)
        if length_after <= 0 or length_after > length_before + max(2.0, 0.5 * len(walls_after)):
            raise OutcomeUnknown('Total wall length changed unexpectedly during wall.fix_corner')
        holes_after = _wall_hole_total(c, walls_after)
        if abs(holes_after - holes_before) > 0.02 * max(1, len(walls_after)):
            raise OutcomeUnknown('Total wall HoleArea changed unexpectedly during wall.fix_corner')

        changed = sorted((walls_before ^ walls_after) | {
            h for h in walls_before & walls_after if _wall_axis_changed(axes_before[h], axes_after[h])
        })
        handles = added or changed
        evidence = {'command': 'TFixWallEx', 'corner1': list(args['corner1'][:2]),
                    'corner2': list(args['corner2'][:2]), 'repaired': bool(changed),
                    'added_wall_handles': added, 'removed_wall_handles': removed,
                    'changed_wall_handles': changed, 'wall_count_before': len(walls_before),
                    'wall_count_after': len(walls_after),
                    'total_wall_length_before': round(length_before, 4),
                    'total_wall_length_after': round(length_after, 4),
                    'trimmed_wall_length': round(max(0.0, length_before - length_after), 4),
                    'axes_before': axes_before, 'axes_after': axes_after}
        return {'success': True, 'document_id': c.document_id, 'handles': handles,
                'entities': [c.describe(after[h]) for h in handles if h in after],
                'evidence': {'wall_fix_corner': evidence},
                'validation': {'type': True,
                               'properties': 'wall_length_non_increasing_and_hole_area_conserved',
                               'geometry': 'verified_native_curve_axes', 'reopen': 'pending'}}


_WAVE10_NATIVE_OPS = {
    'balcony.create': ('create', 'TDbBalcony', 'TCH_BALCONY', 'BALCONY'),
    'roof.slope_elevation_create': ('create', 'TDbSlopeRoof', 'TCH_SLOPEROOF', 'ROOF'),
    'dim.t20_radius': ('create', 'TDbRadiusDim', 'TCH_RADIUSDIM', 'PUB_DIM'),
    'dim.t20_diameter': ('create', 'TDbRadiusDim', 'TCH_RADIUSDIM', 'PUB_DIM'),
    'wall.set_thickness': ('edit', 'TDbWall', 'TCH_WALL', None),
    'wall.set_height': ('edit', ('TDbWall', 'TDbColumn'), ('TCH_WALL', 'TCH_COLUMN'), None),
    'column.align_wall': ('edit', 'TDbColumn', 'TCH_COLUMN', None),
}


def _require_wave10_source(c, op, args, before):
    if op == 'balcony.create':
        walls = [h for h, e in before.items() if property_read(e, 'ObjectName') == 'TDbWall']
        if not walls:
            raise ValueError('balcony.create requires at least one TDbWall in ModelSpace')
        return {'wall_count_before': len(walls)}
    if op == 'roof.slope_elevation_create':
        return _require_poly_column_boundary(c, args, before)
    if op in ('dim.t20_radius', 'dim.t20_diameter'):
        pick = args['pick_point'][:2]
        circles = [(h, e) for h, e in before.items() if property_read(e, 'ObjectName') == 'AcDbCircle']
        circle_hits = []
        for h, ent in circles:
            try:
                center = [float(x) for x in property_read(ent, 'Center')]
                radius = float(property_read(ent, 'Radius'))
            except Exception:
                continue
            if len(center) == 3 and math.isfinite(radius) and radius > 0:
                if abs(math.dist(pick, center[:2]) - radius) <= max(1.0, 0.01 * radius):
                    circle_hits.append((h, center))
        if len(circle_hits) == 1:
            return {'source_arc_handle': circle_hits[0][0], 'source_center': circle_hits[0][1]}
        arcs = [(h, e) for h, e in before.items() if property_read(e, 'ObjectName') == 'AcDbArc']
        src = _require_arc_pick(arcs, args['pick_point'])
        arc_ent = before[src['source_arc_handle']]
        src['source_center'] = [float(x) for x in property_read(arc_ent, 'Center')]
        return src
    if args['document_id'] != c.document_id:
        raise ValueError('Entity document_id mismatch')
    if op == 'wall.set_thickness':
        ent = before.get(args['handle'])
        if ent is None or property_read(ent, 'ObjectName') != 'TDbWall':
            raise ValueError('wall.set_thickness requires a ModelSpace TDbWall handle')
        return {'target_handle': args['handle'], 'target_kind': 'TDbWall'}
    if op == 'wall.set_height':
        ent = before.get(args['handle'])
        kind = property_read(ent, 'ObjectName') if ent is not None else None
        if kind not in ('TDbWall', 'TDbColumn'):
            raise ValueError('wall.set_height requires a ModelSpace TDbWall or TDbColumn handle')
        return {'target_handle': args['handle'], 'target_kind': kind}
    if op == 'column.align_wall':
        ent = before.get(args['column_handle'])
        if ent is None or property_read(ent, 'ObjectName') != 'TDbColumn':
            raise ValueError('column.align_wall requires a ModelSpace TDbColumn handle')
        walls = [h for h, e in before.items() if property_read(e, 'ObjectName') == 'TDbWall']
        if not walls:
            raise ValueError('column.align_wall requires at least one TDbWall in ModelSpace')
        dxf_before = _scalar_dxf(
            c, args['column_handle'],
            {**_ENTITY_DXF_FIELDS, 11: ('insertion', lambda v: _native_dxf_point(v, 3))},
            10.0, folder=None, label='TAlignColu')
        return {'target_handle': args['column_handle'], 'target_kind': 'TDbColumn',
                'insertion_before': dxf_before.get('insertion')}
    raise ValueError(f'Unsupported Wave 10 op: {op}')


def _read_wave10_dxf(c, op, handle, command):
    fields = dict(_ENTITY_DXF_FIELDS)
    if op == 'balcony.create':
        fields.update({148: ('elevation', _native_dxf_number),
                       40: ('railing_height', _native_dxf_number)})
    elif op == 'roof.slope_elevation_create':
        fields.update({148: ('elevation', _native_dxf_number)})
    elif op in ('dim.t20_radius', 'dim.t20_diameter'):
        fields.update({68: ('group_68', int), 70: ('mode_flag', int),
                       10: ('center', lambda v: _native_dxf_point(v, 3))})
    elif op == 'wall.set_height':
        fields.update({149: ('height', _native_dxf_number)})
    elif op == 'column.align_wall':
        fields.update({11: ('insertion', lambda v: _native_dxf_point(v, 3))})
    dxf = _scalar_dxf(c, handle, fields, 10.0, folder=None, label=command)
    if any(value is None for value in dxf.values()):
        raise OutcomeUnknown(f'{command} DXF groups missing for {handle}: {dxf}')
    return dxf


def execute_wave10_native(c, op, args, before):
    source = _require_wave10_source(c, op, args, before)
    payload = command_payload(op, args)
    command = payload.splitlines()[0]
    mode, expected_kind, expected_dxf, expected_layer = _WAVE10_NATIVE_OPS[op]
    consumed = {args['boundary_handle']} if op == 'roof.slope_elevation_create' else set()

    with _verify_mutation():
        with _without_snaps(c, verify=True):
            c.run_command(payload)
        after = c.entities()
        added = after.keys() - before.keys()
        removed = before.keys() - after.keys()
        if mode == 'create':
            if len(added) != 1 or removed != consumed:
                raise OutcomeUnknown(f'{command} unexpected ModelSpace diff: '
                                     f'added={sorted(added)}, removed={sorted(removed)}')
            handle = next(iter(added))
            if handle != canonical_handle(handle) or handle == '0':
                raise OutcomeUnknown(f'{command} invalid ModelSpace handle: {handle!r}')
        else:
            if added or removed:
                raise OutcomeUnknown(f'{command} unexpected ModelSpace diff: '
                                     f'added={sorted(added)}, removed={sorted(removed)}')
            handle = source['target_handle']
            if handle not in after:
                raise OutcomeUnknown(f'{command} target handle {handle} missing after edit')

        entity = after[handle]
        name = property_read(entity, 'ObjectName')
        allowed_kinds = expected_kind if isinstance(expected_kind, tuple) else (expected_kind,)
        if name not in allowed_kinds:
            raise OutcomeUnknown(f'{command} unexpected COM entity {handle}: {name}')

        extra_fields = ()
        if op in ('balcony.create', 'roof.slope_elevation_create'):
            extra_fields = ('Elevation',)
        elif op in ('dim.t20_radius', 'dim.t20_diameter'):
            extra_fields = ('Text',)
        elif op == 'wall.set_thickness':
            extra_fields = ('LeftWidth', 'RightWidth')
        elif op == 'wall.set_height':
            extra_fields = ('Height',)
        com = _wave8_com_snapshot(entity, extra_fields)
        com_layer = com['Layer']
        if (com['Handle'] != handle or not isinstance(com_layer, str) or not com_layer.strip()
                or (expected_layer is not None and com_layer.upper() != expected_layer)):
            raise OutcomeUnknown(f'{command} COM identity or layer mismatch for {handle}: {com}')

        dxf = _read_wave10_dxf(c, op, handle, command)
        allowed_dxf = expected_dxf if isinstance(expected_dxf, tuple) else (expected_dxf,)
        expected_dxf_layer = com_layer if expected_layer is None else expected_layer
        dxf_layer = dxf['layer'] if expected_layer is None else dxf['layer'].upper()
        if dxf['type'] not in allowed_dxf or dxf['handle'] != handle or dxf_layer != expected_dxf_layer:
            raise OutcomeUnknown(f'{command} DXF identity or layer mismatch for {handle}: {dxf}')

        dxf_tag = '0_8'
        if op == 'roof.slope_elevation_create':
            if abs(dxf['elevation'] - args['elevation']) > 1.0 or abs(com['Elevation'] - args['elevation']) > 1.0:
                raise OutcomeUnknown(f'{command} elevation mismatch: com={com["Elevation"]} dxf={dxf["elevation"]}')
            dxf_tag = '0_8_148'
        elif op == 'balcony.create':
            if dxf['railing_height'] < 0:
                raise OutcomeUnknown(f'{command} invalid balcony DXF geometry: {dxf}')
            dxf_tag = '0_8_40_148'
        elif op == 'dim.t20_radius':
            if dxf['mode_flag'] not in (0, 2) or math.dist(dxf['center'], source['source_center']) > 1.0:
                raise OutcomeUnknown(f'{command} radius dim mismatch: {dxf}')
            if not com['Text'].upper().startswith('R'):
                raise OutcomeUnknown(f'{command} radius dim text unexpected: {com["Text"]!r}')
            dxf_tag = '0_8_10_68_70'
        elif op == 'dim.t20_diameter':
            if dxf['mode_flag'] != 16 or math.dist(dxf['center'], source['source_center']) > 1.0:
                raise OutcomeUnknown(f'{command} diameter dim mismatch: {dxf}')
            if '%%c' not in com['Text'].lower() and 'ø' not in com['Text'].lower() and 'φ' not in com['Text'].lower():
                raise OutcomeUnknown(f'{command} diameter dim text unexpected: {com["Text"]!r}')
            dxf_tag = '0_8_10_68_70'
        elif op == 'wall.set_thickness':
            actual_thick = com['LeftWidth'] + com['RightWidth']
            if abs(actual_thick - args['thickness']) > 1.0:
                raise OutcomeUnknown(f'{command} thickness mismatch: actual={actual_thick} requested={args["thickness"]}')
            dxf_tag = '0_8'
        elif op == 'wall.set_height':
            if abs(com['Height'] - args['height']) > 1.0 or abs(dxf['height'] - args['height']) > 1.0:
                raise OutcomeUnknown(f'{command} height mismatch: com={com["Height"]} dxf={dxf["height"]}')
            dxf_tag = '0_8_149'
        elif op == 'column.align_wall':
            dxf_tag = '0_8_11'

        evidence = {'operation': op, 'command': command, 'inputs': args,
                    'added_handles': {handle: name} if mode == 'create' else {},
                    'removed_handles': sorted(removed), 'com': com, 'dxf': dxf, **source}
        if op == 'column.align_wall':
            evidence['insertion_after'] = dxf['insertion']
        validation = {'type': True, 'properties': True, 'dxf': f'verified_{dxf_tag}', 'reopen': 'pending'}
        description = {'handle': handle, 'object_name': name, 'document_id': c.document_id}
        return {'success': True, 'document_id': c.document_id, 'handles': [handle],
                'entities': [description], 'evidence': evidence, 'validation': validation}


_WAVE11_NATIVE_OPS = {
    'opening.change_label': ('edit', 'TDbOpening', 'TCH_OPENING', None),
    'dim.t20_three_line': ('create_multi', 'TDbDimension2', 'TCH_DIMENSION2', 'PUB_DIM'),
    'symbol.elevation': ('create', 'TDbSymbElevation', 'TCH_ELEVATION', 'DIM_ELEV'),
    'symbol.leader': ('create', 'TDbSymbMultiLeader', 'TCH_MULTILEADER', 'DIM_LEAD'),
    'symbol.index': ('create', 'TDbSymbDrawingIndex', 'TCH_DRAWINGINDEX', 'DIM_IDEN'),
    'apron.create': ('create_apron', 'TDbApron', 'TCH_APRON', 'GROUND'),
    'wall.add_insulation': ('edit', 'TDbWall', 'TCH_WALL', None),
    'roof.cusp_create': ('create', 'TDbCuspRoof', 'TCH_CUSPROOF', 'ROOF'),
    'fire_zone.create': ('create', 'TDbFireZone', 'TCH_FIREZONE', 'FIRE'),
}


def _require_wave11_source(c, op, args, before):
    if op in ('symbol.elevation', 'symbol.leader', 'symbol.index', 'roof.cusp_create', 'fire_zone.create'):
        return {}
    if op == 'dim.t20_three_line':
        walls = [(h, e) for h, e in before.items() if property_read(e, 'ObjectName') == 'TDbWall']
        return _require_section_source(walls, {'cut_start': args['start'], 'cut_end': args['end']})
    if args['document_id'] != c.document_id:
        raise ValueError('Entity document_id mismatch')
    if op == 'opening.change_label':
        ent = before.get(args['handle'])
        if ent is None or property_read(ent, 'ObjectName') != 'TDbOpening':
            raise ValueError('opening.change_label requires a ModelSpace TDbOpening handle')
        return {'target_handle': args['handle'], 'target_kind': 'TDbOpening'}
    if op == 'apron.create':
        for h in args['wall_handles']:
            ent = before.get(h)
            if ent is None or property_read(ent, 'ObjectName') != 'TDbWall':
                raise ValueError(f'apron.create wall handle {h} is not a ModelSpace TDbWall')
        return {'wall_handles': list(args['wall_handles'])}
    if op == 'wall.add_insulation':
        ent = before.get(args['handle'])
        if ent is None or property_read(ent, 'ObjectName') != 'TDbWall':
            raise ValueError('wall.add_insulation requires a ModelSpace TDbWall handle')
        dxf_before = _scalar_dxf(
            c, args['handle'], {**_ENTITY_DXF_FIELDS, 90: ('flag_90', int)},
            10.0, folder=None, label='TAddInsulate')
        return {'target_handle': args['handle'], 'target_kind': 'TDbWall',
                'flag_90_before': dxf_before.get('flag_90')}
    raise ValueError(f'Unsupported Wave 11 op: {op}')


def _read_wave11_dxf(c, op, handle, command):
    fields = dict(_ENTITY_DXF_FIELDS)
    if op == 'dim.t20_three_line':
        fields.update({68: ('group_68', int)})
    elif op in ('symbol.elevation', 'symbol.leader', 'symbol.index'):
        fields.update({40: ('text_height', _native_dxf_number), 68: ('group_68', int)})
    elif op == 'wall.add_insulation':
        fields.update({90: ('flag_90', int)})
    elif op == 'fire_zone.create':
        fields.update({10: ('label_point', lambda v: _native_dxf_point(v, 3)), 70: ('flags', int)})
    dxf = _scalar_dxf(c, handle, fields, 10.0, folder=None, label=command)
    if any(value is None for value in dxf.values()):
        raise OutcomeUnknown(f'{command} DXF groups missing for {handle}: {dxf}')
    return dxf


def execute_wave11_native(c, op, args, before):
    source = _require_wave11_source(c, op, args, before)
    payload = command_payload(op, args)
    command = payload.splitlines()[0]
    mode, expected_kind, expected_dxf, expected_layer = _WAVE11_NATIVE_OPS[op]

    with _verify_mutation():
        with _without_snaps(c, verify=True):
            c.run_command(payload)
        after = c.entities()
        added = after.keys() - before.keys()
        removed = before.keys() - after.keys()
        if removed:
            raise OutcomeUnknown(f'{command} unexpected removals: removed={sorted(removed)}')

        if mode == 'create_apron':
            if len(added) != 2:
                raise OutcomeUnknown(f'{command} expected TDbApron + TDbSlab, added={sorted(added)}')
            apron_h = slab_h = None
            for h in sorted(added):
                nm = property_read(after[h], 'ObjectName')
                if nm == 'TDbApron':
                    apron_h = h
                elif nm == 'TDbSlab':
                    slab_h = h
            if not apron_h or not slab_h:
                raise OutcomeUnknown(f'{command} missing TDbApron or TDbSlab in {sorted(added)}')
            handles = [apron_h, slab_h]
            primary = apron_h
        elif mode == 'create_multi':
            if not added:
                raise OutcomeUnknown(f'{command} added no {expected_kind} entities')
            handles = sorted(added)
            for h in handles:
                if property_read(after[h], 'ObjectName') != expected_kind:
                    raise OutcomeUnknown(f'{command} unexpected COM entity {h}')
            primary = handles[0]
        elif mode == 'create':
            if len(added) != 1:
                raise OutcomeUnknown(f'{command} expected 1 entity, added={sorted(added)}')
            primary = next(iter(added))
            if primary != canonical_handle(primary) or primary == '0':
                raise OutcomeUnknown(f'{command} invalid handle: {primary!r}')
            handles = [primary]
        else:
            if added:
                raise OutcomeUnknown(f'{command} unexpected additions: added={sorted(added)}')
            primary = source['target_handle']
            if primary not in after:
                raise OutcomeUnknown(f'{command} target {primary} missing after edit')
            handles = [primary]

        entity = after[primary]
        name = property_read(entity, 'ObjectName')
        if name != expected_kind:
            raise OutcomeUnknown(f'{command} unexpected COM entity {primary}: {name}')

        extra_fields = ()
        if op == 'opening.change_label':
            extra_fields = ('Label',)
        elif op == 'symbol.elevation':
            extra_fields = ('Text', 'TextHeight')
        elif op == 'symbol.leader':
            extra_fields = ('Height',)
        elif op == 'roof.cusp_create':
            extra_fields = ('Height', 'Radius')
        com = {k: property_read(entity, k) for k in ('ObjectName', 'Handle', 'Layer')}
        for f in extra_fields:
            com[f] = property_read(entity, f)
        com_layer = com['Layer']
        if (com['Handle'] != primary or not isinstance(com_layer, str) or not com_layer.strip()
                or (expected_layer is not None and com_layer.upper() != expected_layer)):
            raise OutcomeUnknown(f'{command} COM identity or layer mismatch for {primary}: {com}')

        dxf = _read_wave11_dxf(c, op, primary, command)
        expected_dxf_layer = com_layer if expected_layer is None else expected_layer
        dxf_layer = dxf['layer'] if expected_layer is None else dxf['layer'].upper()
        if dxf['type'] != expected_dxf or dxf['handle'] != primary or dxf_layer != expected_dxf_layer:
            raise OutcomeUnknown(f'{command} DXF identity or layer mismatch for {primary}: {dxf}')

        dxf_tag = '0_8'
        if op == 'opening.change_label':
            if str(com['Label']).strip() != args['label']:
                raise OutcomeUnknown(f'{command} COM Label mismatch: {com["Label"]!r} != {args["label"]!r}')
        elif op == 'dim.t20_three_line':
            dxf_tag = '0_8_68'
        elif op in ('symbol.elevation', 'symbol.leader', 'symbol.index'):
            if dxf['text_height'] <= 0:
                raise OutcomeUnknown(f'{command} non-positive text height: {dxf}')
            if op == 'symbol.elevation' and not str(com['Text']).strip():
                raise OutcomeUnknown(f'{command} empty elevation text')
            dxf_tag = '0_8_40_68'
        elif op == 'roof.cusp_create':
            expected_r = math.dist(args['center'][:2], args['radius_point'][:2])
            if abs(float(com['Radius']) - expected_r) > 5.0 or float(com['Height']) <= 0:
                raise OutcomeUnknown(f'{command} cusp roof geometry mismatch: {com}')
        elif op == 'fire_zone.create':
            dxf_tag = '0_8_10_70'
        elif op == 'wall.add_insulation':
            dxf_tag = '0_8_90'

        evidence = {'operation': op, 'command': command, 'inputs': args,
                    'added_handles': {h: property_read(after[h], 'ObjectName') for h in handles} if mode != 'edit' else {},
                    'removed_handles': [], 'com': com, 'dxf': dxf, **source}
        validation = {'type': True, 'properties': True, 'dxf': f'verified_{dxf_tag}', 'reopen': 'pending'}
        descriptions = [{'handle': h, 'object_name': property_read(after[h], 'ObjectName'), 'document_id': c.document_id}
                        for h in handles]
        return {'success': True, 'document_id': c.document_id, 'handles': handles,
                'entities': descriptions, 'evidence': evidence, 'validation': validation}


_WAVE12_NATIVE_OPS = {
    'symbol.arrow': ('create', 'TDbSymbArrow', 'TCH_ARROW', 'DIM_SYMB'),
    'symbol.index_pointer': ('create', 'TDbSymbIndexPointer', 'TCH_INDEXPOINTER', 'DIM_IDEN'),
    'symbol.section': ('create', 'TDbSymbSection', 'TCH_SYMB_SECTION', 'DIM_SYMB'),
    'symbol.cut': ('create', 'TDbSymbRupture', 'TCH_RUPTURE', 'DIM_SYMB'),
    'symbol.leader_add_point': ('edit', 'TDbSymbMultiLeader', 'TCH_MULTILEADER', None),
    'dim.t20_multipoint': ('create', 'TDbDimension2', 'TCH_DIMENSION2', 'PUB_DIM'),
}


def _require_wave12_source(c, op, args, before):
    if op != 'symbol.leader_add_point':
        return {}
    if args['document_id'] != c.document_id:
        raise ValueError('Entity document_id mismatch')
    ent = before.get(args['handle'])
    if ent is None or property_read(ent, 'ObjectName') != 'TDbSymbMultiLeader':
        raise ValueError('symbol.leader_add_point requires a ModelSpace TDbSymbMultiLeader handle')
    dxf_before = _scalar_dxf(
        c, args['handle'],
        {**_ENTITY_DXF_FIELDS, 10: ('leader_points', lambda rows: [_native_dxf_point(row, 3) for row in rows])},
        10.0, folder=None, label='TAddLeaderPt', repeated=(10,),
    )
    pts = dxf_before.get('leader_points') or []
    if not pts:
        raise OutcomeUnknown(f'TAddLeaderPt leader points unreadable before edit: {dxf_before}')
    return {'target_handle': args['handle'], 'target_kind': 'TDbSymbMultiLeader',
            'leader_points_before': pts}


def _read_wave12_dxf(c, op, handle, command):
    fields = dict(_ENTITY_DXF_FIELDS)
    repeated = ()
    if op in ('symbol.arrow', 'symbol.section'):
        fields.update({40: ('text_height', _native_dxf_number), 68: ('group_68', int)})
    elif op == 'symbol.index_pointer':
        fields.update({
            10: ('anchor_point', lambda v: _native_dxf_point(v, 3)),
            11: ('bend_point', lambda v: _native_dxf_point(v, 3)),
            40: ('text_height', _native_dxf_number),
            68: ('group_68', int),
        })
    elif op == 'symbol.cut':
        fields.update({
            10: ('start_point', lambda v: _native_dxf_point(v, 3)),
            11: ('end_point', lambda v: _native_dxf_point(v, 3)),
            68: ('group_68', int),
        })
    elif op == 'symbol.leader_add_point':
        fields.update({
            10: ('leader_points', lambda rows: [_native_dxf_point(row, 3) for row in rows]),
            40: ('text_height', _native_dxf_number),
            68: ('group_68', int),
        })
        repeated = (10,)
    elif op == 'dim.t20_multipoint':
        fields.update({68: ('group_68', int)})
    dxf = _scalar_dxf(c, handle, fields, 10.0, folder=None, label=command, repeated=repeated)
    if any(value is None for value in dxf.values()):
        raise OutcomeUnknown(f'{command} DXF groups missing for {handle}: {dxf}')
    return dxf


def execute_wave12_native(c, op, args, before):
    source = _require_wave12_source(c, op, args, before)
    payload = command_payload(op, args)
    command = payload.splitlines()[0]
    mode, expected_kind, expected_dxf, expected_layer = _WAVE12_NATIVE_OPS[op]

    with _verify_mutation():
        with _without_snaps(c, verify=True):
            c.run_command(payload)
        after = c.entities()
        added = after.keys() - before.keys()
        removed = before.keys() - after.keys()
        if removed:
            raise OutcomeUnknown(f'{command} unexpected removals: removed={sorted(removed)}')
        if mode == 'create':
            if len(added) != 1:
                raise OutcomeUnknown(f'{command} expected 1 entity, added={sorted(added)}')
            primary = next(iter(added))
            if primary != canonical_handle(primary) or primary == '0':
                raise OutcomeUnknown(f'{command} invalid handle: {primary!r}')
        else:
            if added:
                raise OutcomeUnknown(f'{command} unexpected additions: added={sorted(added)}')
            primary = source['target_handle']
            if primary not in after:
                raise OutcomeUnknown(f'{command} target {primary} missing after edit')

        entity = after[primary]
        name = property_read(entity, 'ObjectName')
        if name != expected_kind:
            raise OutcomeUnknown(f'{command} unexpected COM entity {primary}: {name}')

        extra_fields = ()
        if op in ('symbol.arrow', 'symbol.section'):
            extra_fields = ('Height', 'Text')
        elif op in ('symbol.index_pointer', 'symbol.leader_add_point'):
            extra_fields = ('Height',)
        com = {k: property_read(entity, k) for k in ('ObjectName', 'Handle', 'Layer')}
        for f in extra_fields:
            com[f] = property_read(entity, f)
        com_layer = com['Layer']
        if (com['Handle'] != primary or not isinstance(com_layer, str) or not com_layer.strip()
                or (expected_layer is not None and com_layer.upper() != expected_layer)):
            raise OutcomeUnknown(f'{command} COM identity or layer mismatch for {primary}: {com}')

        dxf = _read_wave12_dxf(c, op, primary, command)
        expected_dxf_layer = com_layer if expected_layer is None else expected_layer
        dxf_layer = dxf['layer'] if expected_layer is None else dxf['layer'].upper()
        if dxf['type'] != expected_dxf or dxf['handle'] != primary or dxf_layer != expected_dxf_layer:
            raise OutcomeUnknown(f'{command} DXF identity or layer mismatch for {primary}: {dxf}')

        dxf_tag = '0_8_68'
        if op in ('symbol.arrow', 'symbol.section'):
            if dxf['text_height'] <= 0:
                raise OutcomeUnknown(f'{command} non-positive text height: {dxf}')
            dxf_tag = '0_8_40_68'
        elif op == 'symbol.index_pointer':
            if (dxf['text_height'] <= 0
                    or math.dist(dxf['anchor_point'][:2], args['point'][:2]) > 1.0
                    or math.dist(dxf['bend_point'][:2], args['bend_point'][:2]) > 1.0):
                raise OutcomeUnknown(f'{command} index pointer DXF mismatch: {dxf}')
            dxf_tag = '0_8_10_11_40_68'
        elif op == 'symbol.cut':
            dxf_tag = '0_8_10_11_68'
        elif op == 'symbol.leader_add_point':
            pts_after = dxf['leader_points']
            if (len(pts_after) != len(source['leader_points_before']) + 1
                    or not any(math.dist(p[:2], args['point'][:2]) <= 1.0 for p in pts_after)):
                raise OutcomeUnknown(f'{command} leader point not added: before={source["leader_points_before"]} after={pts_after}')
            dxf_tag = '0_8_10_40_68'

        evidence = {'operation': op, 'command': command, 'inputs': args,
                    'added_handles': {primary: name} if mode == 'create' else {},
                    'removed_handles': [], 'com': com, 'dxf': dxf, **source}
        validation = {'type': True, 'properties': True, 'dxf': f'verified_{dxf_tag}', 'reopen': 'pending'}
        description = {'handle': primary, 'object_name': name, 'document_id': c.document_id}
        return {'success': True, 'document_id': c.document_id, 'handles': [primary],
                'entities': [description], 'evidence': evidence, 'validation': validation}


_WAVE13_NATIVE_OPS = {
    'girder.create': ('create', 'TDbVertSlab', 'TCH_VERTSLAB', 'BEAM'),
    'slab.align_roof': ('edit', 'TDbSlab', 'TCH_SLAB', None),
    'dim.t20_merge': ('merge', 'TDbDimension2', 'TCH_DIMENSION2', 'PUB_DIM'),
    'symbol.section_index': ('create', 'TDbSymbIndexPointer', 'TCH_INDEXPOINTER', 'DIM_IDEN'),
    'symbol.point_index': ('create', 'TDbSymbIndexPointer', 'TCH_INDEXPOINTER', 'DIM_IDEN'),
}


def _require_wave13_source(c, op, args, before):
    if op in ('symbol.section_index', 'symbol.point_index'):
        return {}
    if args['document_id'] != c.document_id:
        raise ValueError('Entity document_id mismatch')
    if op == 'girder.create':
        ent = before.get(args['wall_handle'])
        if ent is None or property_read(ent, 'ObjectName') != 'TDbWall':
            raise ValueError('girder.create requires a ModelSpace TDbWall wall_handle')
        return {'wall_handle': args['wall_handle']}
    if op == 'slab.align_roof':
        roof = before.get(args['roof_handle'])
        slab = before.get(args['slab_handle'])
        if roof is None or property_read(roof, 'ObjectName') != 'TDbSlopeRoof':
            raise ValueError('slab.align_roof requires a ModelSpace TDbSlopeRoof roof_handle')
        if slab is None or property_read(slab, 'ObjectName') != 'TDbSlab':
            raise ValueError('slab.align_roof requires a ModelSpace TDbSlab slab_handle')
        return {
            'target_handle': args['slab_handle'],
            'roof_handle': args['roof_handle'],
            'thickness_before': float(property_read(slab, 'Thickness')),
        }
    if op == 'dim.t20_merge':
        p = before.get(args['primary_handle'])
        m = before.get(args['merge_handle'])
        if p is None or property_read(p, 'ObjectName') != 'TDbDimension2':
            raise ValueError('dim.t20_merge requires a ModelSpace TDbDimension2 primary_handle')
        if m is None or property_read(m, 'ObjectName') != 'TDbDimension2':
            raise ValueError('dim.t20_merge requires a ModelSpace TDbDimension2 merge_handle')
        return {'target_handle': args['primary_handle'], 'merged_handle': args['merge_handle']}
    raise ValueError(f'Unsupported Wave 13 op: {op}')


def _read_wave13_dxf(c, op, handle, command):
    fields = dict(_ENTITY_DXF_FIELDS)
    if op == 'girder.create':
        fields.update({
            10: ('start_point', lambda v: _native_dxf_point(v, 3)),
            11: ('end_point', lambda v: _native_dxf_point(v, 3)),
            40: ('thickness', _native_dxf_number),
            41: ('height_start', _native_dxf_number),
            42: ('height_end', _native_dxf_number),
            70: ('mode_flag', int),
        })
    elif op == 'slab.align_roof':
        fields.update({148: ('elevation', _native_dxf_number), 149: ('thickness', _native_dxf_number)})
    elif op == 'dim.t20_merge':
        fields.update({68: ('group_68', int)})
    elif op in ('symbol.section_index', 'symbol.point_index'):
        fields.update({
            10: ('anchor_point', lambda v: _native_dxf_point(v, 3)),
            11: ('bend_point', lambda v: _native_dxf_point(v, 3)),
            40: ('text_height', _native_dxf_number),
            68: ('group_68', int),
            70: ('style_flag', int),
        })
    dxf = _scalar_dxf(c, handle, fields, 10.0, folder=None, label=command)
    if any(value is None for value in dxf.values()):
        raise OutcomeUnknown(f'{command} DXF groups missing for {handle}: {dxf}')
    return dxf


def execute_wave13_native(c, op, args, before):
    source = _require_wave13_source(c, op, args, before)
    payload = command_payload(op, args)
    command = payload.splitlines()[0]
    mode, expected_kind, expected_dxf, expected_layer = _WAVE13_NATIVE_OPS[op]

    with _verify_mutation():
        with _without_snaps(c, verify=True):
            c.run_command(payload)
        after = c.entities()
        added = after.keys() - before.keys()
        removed = before.keys() - after.keys()
        if mode == 'create':
            if len(added) != 1 or removed:
                raise OutcomeUnknown(f'{command} unexpected diff: added={sorted(added)} removed={sorted(removed)}')
            primary = next(iter(added))
            if primary != canonical_handle(primary) or primary == '0':
                raise OutcomeUnknown(f'{command} invalid handle: {primary!r}')
        elif mode == 'merge':
            if added or removed != {source['merged_handle']}:
                raise OutcomeUnknown(f'{command} unexpected merge diff: added={sorted(added)} removed={sorted(removed)}')
            primary = source['target_handle']
            if primary not in after:
                raise OutcomeUnknown(f'{command} primary handle {primary} missing after merge')
        else:
            if added or removed:
                raise OutcomeUnknown(f'{command} unexpected diff: added={sorted(added)} removed={sorted(removed)}')
            primary = source['target_handle']
            if primary not in after:
                raise OutcomeUnknown(f'{command} target {primary} missing after edit')

        entity = after[primary]
        name = property_read(entity, 'ObjectName')
        if name != expected_kind:
            raise OutcomeUnknown(f'{command} unexpected COM entity {primary}: {name}')

        extra_fields = ()
        if op == 'girder.create':
            extra_fields = ('Thickness',)
        elif op == 'slab.align_roof':
            extra_fields = ('Thickness', 'Elevation')
        elif op in ('symbol.section_index', 'symbol.point_index'):
            extra_fields = ('Height',)
        com = {k: property_read(entity, k) for k in ('ObjectName', 'Handle', 'Layer')}
        for f in extra_fields:
            com[f] = property_read(entity, f)
        com_layer = com['Layer']
        if (com['Handle'] != primary or not isinstance(com_layer, str) or not com_layer.strip()
                or (expected_layer is not None and com_layer.upper() != expected_layer)):
            raise OutcomeUnknown(f'{command} COM identity or layer mismatch for {primary}: {com}')

        dxf = _read_wave13_dxf(c, op, primary, command)
        expected_dxf_layer = com_layer if expected_layer is None else expected_layer
        dxf_layer = dxf['layer'] if expected_layer is None else dxf['layer'].upper()
        if dxf['type'] != expected_dxf or dxf['handle'] != primary or dxf_layer != expected_dxf_layer:
            raise OutcomeUnknown(f'{command} DXF identity or layer mismatch for {primary}: {dxf}')

        dxf_tag = '0_8_68'
        if op == 'girder.create':
            if float(com['Thickness']) <= 0 or dxf['thickness'] <= 0 or dxf['height_start'] <= 0:
                raise OutcomeUnknown(f'{command} invalid girder geometry: com={com} dxf={dxf}')
            dxf_tag = '0_8_10_11_40_41_42_70'
        elif op == 'slab.align_roof':
            if (abs(float(com['Thickness']) - dxf['thickness']) > 1.0
                    or abs(float(com['Thickness']) - source['thickness_before']) <= 1.0):
                raise OutcomeUnknown(f'{command} slab thickness did not align to roof: before={source["thickness_before"]} com={com} dxf={dxf}')
            dxf_tag = '0_8_148_149'
        elif op in ('symbol.section_index', 'symbol.point_index'):
            expected_flag = 1 if op == 'symbol.section_index' else 0
            if (dxf['style_flag'] != expected_flag or dxf['text_height'] <= 0
                    or math.dist(dxf['anchor_point'][:2], args['point'][:2]) > 1.0
                    or math.dist(dxf['bend_point'][:2], args['bend_point'][:2]) > 1.0):
                raise OutcomeUnknown(f'{command} index pointer DXF mismatch: {dxf}')
            dxf_tag = '0_8_10_11_40_68_70'

        evidence = {'operation': op, 'command': command, 'inputs': args,
                    'added_handles': {primary: name} if mode == 'create' else {},
                    'removed_handles': sorted(removed), 'com': com, 'dxf': dxf, **source}
        validation = {'type': True, 'properties': True, 'dxf': f'verified_{dxf_tag}', 'reopen': 'pending'}
        description = {'handle': primary, 'object_name': name, 'document_id': c.document_id}
        return {'success': True, 'document_id': c.document_id, 'handles': [primary],
                'entities': [description], 'evidence': evidence, 'validation': validation}


def create_group_opening(c, args, before):
    if args['document_id'] != c.document_id:
        raise ValueError('Entity document_id mismatch')
    handles = args['handles']
    host_handles = set()
    for handle in handles:
        if handle not in before:
            raise ValueError(f'Opening handle not found in ModelSpace: {handle}')
        if str(property_read(late(before[handle]), 'ObjectName')) != 'TDbOpening':
            raise ValueError(f'opening.group_create requires native TDbOpening handles, got {handle}')
        host_handles.add(_unique_wall_host(c, handle, invalid_host=ValueError)[0])
    if len(host_handles) != 1:
        raise ValueError('opening.group_create requires all openings to belong to the same host wall')
    host_handle, = host_handles
    holes_before = hole_areas(c)
    if host_handle not in holes_before:
        raise ValueError('Opening host is not a native wall in ModelSpace')

    label = args['label']
    with _verify_mutation():
        with _without_snaps(c):
            c.run_command(command_payload('opening.group_create', args))
        after = c.entities()
        removed = sorted(before.keys() - after.keys())
        added = sorted(after.keys() - before.keys())
        if set(removed) != set(handles) or len(added) != 1:
            raise OutcomeUnknown(f'TGroupOpening replacement mismatch: removed {removed}, added {added}')
        group_handle = added[0]
        entity = late(after[group_handle])
        if str(property_read(entity, 'ObjectName')) != 'TDbGroupOpening':
            raise OutcomeUnknown('TGroupOpening did not create a native TDbGroupOpening')
        if str(property_read(entity, 'Label')) != label:
            raise OutcomeUnknown('Group opening COM Label readback mismatch')
        width = float(property_read(entity, 'Width'))
        height = float(property_read(entity, 'Height'))
        kind = str(property_read(entity, 'GetKind') or '')
        if not (math.isfinite(width) and width > 0 and math.isfinite(height) and height > 0 and kind.strip()):
            raise OutcomeUnknown('Group opening COM dimensions or kind are invalid')
        dxf = opening_group_dxf(c, group_handle)
        if dxf['type'] != 'TCH_OPENING' or dxf['label'] != label:
            raise OutcomeUnknown('Group opening DXF type or label readback mismatch')
        _verify_edit_number('Group opening DXF 40', dxf['width'], width, 0.5)
        _verify_edit_number('Group opening DXF 41', dxf['height'], height, 0.5)
        if dxf.get('kind_code') not in (None, 8):
            raise OutcomeUnknown('Group opening DXF 71 readback mismatch')
        if _unique_wall_host(c, group_handle, allow_duplicate_same_host=True)[0] != host_handle:
            raise OutcomeUnknown('Group opening host changed during creation')
        return {
            'success': True, 'document_id': c.document_id,
            'handles': [group_handle], 'entities': [c.describe(entity)],
            'evidence': {'group_opening': {
                'command': 'TGroupOpening', 'source_handles': handles, 'removed_handles': removed,
                'host_handle': host_handle, 'label': label, 'kind': kind,
                'width': width, 'height': height, 'dxf': dxf,
            }},
            'validation': {'type': True, 'properties': True, 'dxf': 'verified_302_40_41_71',
                           'host': 'verified_dxf_330', 'reopen': 'pending'},
        }


def edit_roof(c, args, before):
    handle, entity = _validate_move_target(c, args, before)
    if str(entity.ObjectName) != 'TDbSlopeRoof':
        raise ValueError('roof.edit requires a native slope roof')
    before_props = _edit_properties(entity, ('Elevation', 'SlopeAngle'))
    before_dxf = roof_dxf(c, handle)
    before_slopes = before_dxf['edge_slopes_rad']
    if before_dxf['type'] != 'TCH_SLOPEROOF' or not before_slopes or not all(map(math.isfinite, before_slopes)):
        raise OutcomeUnknown('Roof DXF type or edge slopes could not be verified before edit')
    wanted = {name: args[key] for key, name in (('elevation', 'Elevation'), ('slope_angle', 'SlopeAngle'))
              if key in args}
    expected = {**before_props, **wanted}

    with _verify_mutation():
        updated, after_props = _apply_com_edit(c, 'roof.edit', handle, entity, before,
                                              'TDbSlopeRoof', wanted, before_props)
        _verify_edit_number('COM Elevation', after_props['Elevation'], expected['Elevation'], 0.5)
        _verify_edit_number('COM SlopeAngle', after_props['SlopeAngle'], expected['SlopeAngle'], 0.05)
        after_dxf = roof_dxf(c, handle)
        after_slopes = after_dxf['edge_slopes_rad']
        if (after_dxf['type'] != 'TCH_SLOPEROOF'
                or len(after_dxf['vertices']) != len(before_dxf['vertices'])
                or len(after_slopes) != len(before_slopes)):
            raise OutcomeUnknown('Roof DXF type, vertex count or edge slope count changed during edit')
        _verify_edit_number('DXF 148', after_dxf['elevation'], expected['Elevation'], 0.5)
        _verify_edit_number('DXF 51[0]', after_slopes[0], math.radians(expected['SlopeAngle']), 0.002)
        for i, slope in enumerate(before_slopes[1:], start=1):
            _verify_edit_number(f'DXF 51[{i}]', after_slopes[i], slope, 0.002)
        return _part_edit_result(c, handle, updated, 'edit', {
            'properties_before': before_props, 'properties_requested': wanted, 'properties_after': after_props,
            'dxf_before': before_dxf, 'dxf_after': after_dxf,
            'slope_angle_scope': 'primary_edge_dxf_51_0',
        }, dxf='verified_10_51_148')


def hatch_dxf(c, handle, timeout=10.0, folder=None):
    fields = {**_ENTITY_DXF_FIELDS, 2: ('pattern_name', str), 70: ('solid_fill', int),
              71: ('associative', int), 41: ('pattern_scale', float), 52: ('pattern_angle_rad', float)}
    return _scalar_dxf(c, handle, fields, timeout, folder, 'Hatch')


def hatch(c, op, args, before):
    create = op == 'hatch.create'
    key = args['boundary_handle' if create else 'handle']
    source = before.get(key)
    if create:
        if source is None or source.ObjectName != 'AcDbPolyline' or not source.Closed:
            raise ValueError('A closed ModelSpace polyline is required')
        if not math.isfinite(source.Area) or source.Area <= 0.001:
            raise ValueError('Invalid boundary area')
    elif source is None or source.ObjectName != 'AcDbHatch':
        raise ValueError('A ModelSpace hatch is required')
    name = args['pattern_name'] if 'pattern_name' in args else source.PatternName
    if name == 'SOLID' and {'pattern_angle_deg', 'pattern_scale'} & args.keys():
        raise ValueError('SOLID does not support scale or angle')
    with _verify_mutation():
        handle = c.hatch_action(op.split('.')[1], args)['handle']
        after = c.entities()
        if create:
            if handle in before or after.keys() != before.keys() | {handle}:
                raise OutcomeUnknown('Unexpected hatch creation delta')
        elif handle != key or after.keys() != before.keys():
            raise OutcomeUnknown('Unexpected hatch edit delta')
        entity = after[handle]
        dxf = hatch_dxf(c, handle)
        assoc = True if create else source.AssociativeHatch
        if (entity.ObjectName != 'AcDbHatch' or entity.PatternName != name
                or entity.AssociativeHatch != assoc or entity.NumberOfLoops != (1 if create else source.NumberOfLoops)
                or dxf['type'] != 'HATCH' or dxf['handle'] != handle or dxf['pattern_name'] != name
                or dxf['solid_fill'] != int(name == 'SOLID') or dxf['associative'] != int(assoc)):
            raise OutcomeUnknown('Hatch identity, pattern or association mismatch')
        entity_area = getattr(entity, 'Area', None)
        if entity_area is not None and getattr(source, 'Area', None) is not None:
            _verify_edit_number('Area', entity_area, source.Area, max(1.0, 0.005 * source.Area))
        if 'pattern_scale' in args:
            for value in (entity.PatternScale, dxf['pattern_scale']):
                _verify_edit_number('Scale', value, args['pattern_scale'], 1e-3)
        if 'pattern_angle_deg' in args:
            for value in (entity.PatternAngle, dxf['pattern_angle_rad']):
                _verify_rotation('Angle', value, math.radians(args['pattern_angle_deg']), 1e-3)
        return dict(success=True, document_id=c.document_id, handles=[handle], entities=[c.describe(entity)],
                    evidence={'hatch': dict(dxf=dxf, associative=assoc, area=entity_area, **args)},
                    validation=dict(type=True, properties=True, dxf='verified_2_70_71_41_52', reopen='pending'))


_HANDLERS = {
    'axis.rect_create': create_rect_axis_part, 'axis.single_create': create_single_axis_part,
    'axis.from_walls': axis_from_walls, 'axis.annotate': annotate_axis_part,
    'space.create': create_space, 'dim.wall': dimension_walls, 'dim.t20_angular': create_t20_angular_dim,
    'opening.group_create': create_group_opening, 'wall.fix_corner': fix_wall_corner, 'roof.edit': edit_roof,
}
_COMMANDS = {
    **dict.fromkeys(_WAVE8_NATIVE_RESULTS, create_wave8_native),
    **dict.fromkeys(_WAVE10_NATIVE_OPS, execute_wave10_native),
    **dict.fromkeys(_WAVE11_NATIVE_OPS, execute_wave11_native),
    **dict.fromkeys(_WAVE12_NATIVE_OPS, execute_wave12_native),
    **dict.fromkeys(_WAVE13_NATIVE_OPS, execute_wave13_native),
    'hatch.create': hatch, 'hatch.edit': hatch,
}


def execute_batch2(c, op, args):
    before = c.entities()
    if op in _HANDLERS:
        return _HANDLERS[op](c, args, before)
    return _COMMANDS[op](c, op, args, before)
