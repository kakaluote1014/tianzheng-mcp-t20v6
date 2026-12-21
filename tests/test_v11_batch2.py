"""Offline Batch 2 contract tests. Never connect to the configured CAD port."""
import math
import re
from pathlib import Path

import pytest

from tz_mcp import batch2, cad, cli, commands
from test_v11_batch1 import Loopback, tcp

O, X, Y, Z = [0, 0], [100, 0], [0, 100], [100, 100]
REF = dict(document_id='job', handle='A')
BOUND = dict(document_id='job', boundary_handle='D')
WALLS = dict(document_id='job', wall_handles=['A', 'B', 'C'])
SPAN = dict(start=O, end=X)
ARC = dict(pick_point=X, placement_point=Z)
POLY = dict(points=[O, X, Z, Y])
INDEX = dict(point=O, range_point=X, bend_point=Z, label_point=Y)
CASES = {
    'hatch.create': (BOUND, 'hatch_action'),
    'hatch.edit': (dict(REF, pattern_name='ANSI31', pattern_scale=2, pattern_angle_deg=45), 'hatch_action'),
    'axis.rect_create': (dict(origin=O, bays=[3000], depths=[4000]), 'TRectAxis'),
    'axis.single_create': (SPAN, 'TSingleAxis'),
    'axis.annotate': (dict(start_point=O, end_point=X), 'TMultAxisDim'),
    'axis.from_walls': (WALLS, 'TWall2Axis'),
    'dim.wall': (SPAN, 'TDimWall'),
    'dim.t20_three_line': (SPAN, 'TDim3'),
    'dim.t20_multipoint': (dict(points=[O, X], dim_line_point=Y), 'TDimMP'),
    'dim.t20_merge': (dict(document_id='job', primary_handle='A', merge_handle='B'), 'TMergeDim'),
    'dim.t20_angular': (dict(first_pick=X, second_pick=Y, arc_point=Z), 'TDimAng'),
    'dim.t20_arc': (ARC, 'TDimArc'),
    'dim.t20_radius': (ARC, 'TDimRad'),
    'dim.t20_diameter': (ARC, 'TDimDia'),
    'symbol.elevation': (dict(point=O, direction_point=X), 'TMElev'),
    'symbol.leader': (dict(start=O, elbow=X, text_point=Z), 'TLeader'),
    'symbol.leader_add_point': (dict(REF, point=Y), 'TAddLeaderPt'),
    'symbol.index': (dict(point=O), 'TIndexDim'),
    'symbol.index_pointer': (INDEX, 'TIndexPtr'),
    'symbol.point_index': (INDEX, 'TPointIndex'),
    'symbol.section_index': (dict(point=O, bend_point=X, label_point=Z, direction_point=Y), 'TSectIndex'),
    'symbol.section': (dict(SPAN, direction_point=Y), 'TSection'),
    'symbol.cut': (SPAN, 'TSymbCut'),
    'symbol.arrow': (dict(points=[O, X]), 'TArrow'),
    'symbol.north_thumb': (dict(point=O), 'TNorthThumb'),
    'section.path_sign': (dict(cut_start=O, cut_end=X, origin=Y, section_number=1), 'TSectionAll'),
    'space.create': (dict(point=O), 'TSpArea'),
    'space.outline': (dict(point=O), 'TSpOutline'),
    'fire_zone.create': (POLY, 'TFireZoneCreate'),
    'balcony.create': (POLY, 'TBalcony'),
    'apron.create': (WALLS, 'TOutlna'),
    'girder.create': (dict(document_id='job', wall_handle='A'), 'TGirder'),
    'column.poly_create': (BOUND, 'TPolyColu'),
    'column.align_wall': (dict(document_id='job', column_handle='A', wall_edge_point=X,
                               column_edge_point=O), 'TAlignColu'),
    'opening.group_create': (dict(document_id='job', handles=['A', 'B'], label='M1'), 'TGroupOpening'),
    'opening.change_label': (dict(REF, label='M1'), 'TChWinLab'),
    'roof.edit': (dict(REF, elevation=2000), 'set_props'),
    'roof.slope_elevation_create': (dict(BOUND, angle=30, elevation=2000), 'TSlopeRoof2'),
    'roof.cusp_create': (dict(center=O, radius_point=X), 'TCuspRoof'),
    'slab.align_roof': (dict(document_id='job', roof_handle='A', slab_handle='B'), 'TSlabAlignRoof'),
    'wall.fix_corner': (dict(corner1=O, corner2=Z), 'TFixWallEx'),
    'wall.set_thickness': (dict(REF, thickness=200), 'TWallThick'),
    'wall.set_height': (dict(REF, height=3000), 'TChHeight'),
    'wall.add_insulation': (REF, 'TAddInsulate'),
}


def test_inventory():
    assert len(CASES) == 44 and CASES.keys() == commands.BATCH2_SCHEMAS.keys()
    assert CASES.keys() == batch2._HANDLERS.keys() | batch2._COMMANDS.keys()
    assert len(cli.capabilities()) == 118


BATCH2_LIVE_VERIFIED = {
    'axis.from_walls', 'dim.t20_arc', 'dim.t20_multipoint', 'fire_zone.create',
    'hatch.create', 'hatch.edit',
    'symbol.arrow', 'symbol.cut', 'symbol.elevation', 'symbol.index',
    'symbol.leader', 'symbol.north_thumb', 'symbol.point_index', 'symbol.section',
    'symbol.section_index', 'wall.add_insulation', 'wall.set_height', 'wall.set_thickness',
}


@pytest.mark.parametrize('op', CASES)
def test_schema(op):
    args, head = CASES[op]
    cap = cli.capabilities()[op]
    expected_val = (
        'verified_live (2026-12-16, AutoCAD 2020 + T20 V6 native_bridge)'
        if op in BATCH2_LIVE_VERIFIED
        else 'ported_from_v1.1; pending_live_t20v6'
    )
    assert cap['validation'] == expected_val
    assert commands.prepare(op, args).keys() >= args.keys()
    with pytest.raises(ValueError):
        commands.prepare(op, dict(args, raw_command='X'))
    for key in cap['required']:
        with pytest.raises(ValueError):
            commands.prepare(op, {k: v for k, v in args.items() if k != key})


def fixture_bridge(op):
    bridge = Loopback('wall.edit')
    kinds = {
        'hatch.edit': ['AcDbHatch'], 'column.align_wall': ['TDbColumn'],
        'opening.group_create': ['TDbOpening', 'TDbOpening'], 'opening.change_label': ['TDbOpening'],
        'roof.edit': ['TDbSlopeRoof'], 'symbol.leader_add_point': ['TDbSymbMultiLeader'],
        'dim.t20_merge': ['TDbDimension2', 'TDbDimension2'], 'slab.align_roof': ['TDbSlopeRoof', 'TDbSlab'],
    }.get(op, [])
    rows = []
    for h, kind in zip('ABCDE', (kinds + ['TDbWall'] * 3)[:3] + ['AcDbPolyline', 'AcDbArc']):
        row = dict(bridge.rows[0], handle=h, object_name=kind, bounds=[[-200, -200, 0], [200, 200, 0]],
                   axisStart=[0, 0, 0], axisEnd=[100, 0, 0], axisLength=100, dxf_type='TCH_WALL',
                   Area=10000, Closed=True, Coordinates=O+X+Z+Y, SlopeAngle=30, PatternName='NET',
                   Center=[0, 0, 0], Radius=100, StartAngle=0, EndAngle=math.pi)
        row['dxf'] = dict(handle=h, type='TCH_SLOPEROOF', vertices=[O, X, Z, Y],
                          pairs=[[10, [0, 0, 0]], [11, [1, 1, 0]], [51, 0.5], [148, 0]],
                          hosts_330=[dict(handle='C', type='TCH_WALL')])
        rows.append(row)
    bridge.rows = rows
    return bridge


@pytest.mark.parametrize('op', CASES)
def test_native_loopback(op, tcp, monkeypatch):
    bridge = fixture_bridge(op)
    active, client = tcp
    c = bridge.cad
    c.client = c.doc._client = client
    args, head = CASES[op]
    monkeypatch.setattr(cad, 'require_drawing_window', lambda hwnd: None)
    # Exercise the real panel launch, with no desktop or keyboard access.
    from unittest.mock import Mock
    from tz_mcp import input_bridge, panel
    monkeypatch.setattr(input_bridge, 'NativeInput', Mock())
    monkeypatch.setattr(panel, '_axis_foreground', Mock())
    monkeypatch.setattr(panel, '_find_axis_panel', Mock(return_value=None))

    def route(method, p):
        if method == 'get_var':
            return dict(value=0)
        if method == 'set_var':
            return {}
        if method in ('send_command', 'post_command', 'hatch_action', 'set_props'):
            if p.get('payload', '').startswith('(setvar "OSMODE"'):
                bridge.state.update(cmdactive=0, users5=re.search('USERS5" "([^"]+)', p['payload'])[1])
                return {}
            bridge.calls.append((method, p))
            raise RuntimeError('lost acknowledgement')
        return bridge.call(method, p)

    active['router'] = route
    with pytest.raises(cad.OutcomeUnknown, match='lost acknowledgement'):
        c.execute(op, args)
    method, p = bridge.calls[-1]
    assert p['expectedDocumentId'] == 'db' and 'document_id' not in p
    if head in ('hatch_action', 'set_props'):
        assert method == head
        if method == 'hatch_action':
            assert p['action'] == op.split('.')[1]
    else:
        assert method == ('post_command' if head == 'TSingleAxis' else 'send_command')
        assert head in p['payload']
    assert client.expected_document_id is None


@pytest.mark.parametrize('op,delta', [
    ('hatch.create', dict(pattern_name='UNKNOWN')), ('hatch.edit', dict(pattern_scale=0)),
    ('hatch.edit', dict(pattern_name='SOLID')), ('hatch.edit', dict(pattern_angle_deg=float('nan'))),
    ('axis.from_walls', dict(wall_handles=['A', '0A'])), ('axis.single_create', dict(end=O)),
    ('opening.change_label', dict(label='(princ)')), ('opening.group_create', dict(label='X;Y')),
    ('wall.set_height', dict(handle='A;B')), ('wall.fix_corner', dict(corner2=X)),
    ('roof.edit', dict(slope_angle=90)), ('dim.t20_merge', dict(merge_handle='A')),
])
def test_invalid(op, delta):
    with pytest.raises(ValueError):
        commands.prepare(op, dict(CASES[op][0], **delta))


@pytest.mark.parametrize('op', ['hatch.create', 'hatch.edit'])
@pytest.mark.parametrize('damage', [None, 'pattern', 'association', 'scale', 'angle'])
def test_hatch_readback(op, damage):
    bridge = fixture_bridge(op)
    bridge.rows[0].update(AssociativeHatch=True, NumberOfLoops=1)
    handle = 'F' if op == 'hatch.create' else 'A'

    def route(method, p=None, **kwargs):
        if method != 'hatch_action':
            return bridge.call(method, p, **kwargs)
        pairs = [[0, 'HATCH'], [5, handle], [2, 'NET' if damage == 'pattern' else 'ANSI31'],
                 [70, 0], [71, int(damage != 'association')], [41, 3 if damage == 'scale' else 2],
                 [52, 0 if damage == 'angle' else math.pi/4]]
        row = dict(handle=handle, object_name='AcDbHatch', PatternName='ANSI31', NumberOfLoops=1,
                   PatternScale=2, PatternAngle=math.pi/4, AssociativeHatch=True, Area=10000,
                   dxf=dict(handle=handle, pairs=pairs))
        if op == 'hatch.create':
            bridge.rows.append(row)
        else:
            bridge.rows[0] = row
        return dict(handle=handle)

    from unittest.mock import Mock
    bridge.cad.client = Mock(call=route)
    args = dict(CASES[op][0], pattern_name='ANSI31', pattern_scale=2, pattern_angle_deg=45)
    if damage:
        with pytest.raises(cad.OutcomeUnknown):
            bridge.cad.execute(op, args)
    else:
        assert bridge.cad.execute(op, args)['handles'] == [handle]


@pytest.mark.parametrize('fault', ['open', 'zero', 'readonly', 'cross'])
def test_hatch_preflight(fault):
    bridge = fixture_bridge('hatch.create')
    bridge.rows[3].update(Closed=fault != 'open', Area=0 if fault == 'zero' else 100)
    bridge.state['isReadOnly'] = fault == 'readonly'
    with pytest.raises(ValueError):
        bridge.cad.execute('hatch.create', dict(BOUND, document_id='other' if fault == 'cross' else 'job'))
    assert all(m != 'hatch_action' for m, _ in bridge.calls)


def test_compiled_policy(tmp_path):
    import base64
    import os
    import subprocess
    root = Path(__file__).resolve().parents[1] / 'bridge/TzBridge.AutoCAD2020'
    source = (root / 'CadActions.cs').read_text(encoding='utf8')
    rpc = (root / 'RpcServer.cs').read_text(encoding='utf8')
    assert all(f'case "{method}":' in rpc for method in ('hatch_action', 'send_command', 'post_command'))
    names = source[source.index('private static readonly HashSet<string> AllowedCommands'):
                   source.index('internal static JObject State')]
    check = source[source.index('internal static bool IsAllowedCommand'):
                   source.index('internal static JObject SendCommand')]
    program = """
using System;
using System.Collections.Generic;
class Policy {
""" + names + check + """
    public static void Main() {
        string line;
        while ((line = Console.ReadLine()) != null)
            Console.WriteLine(IsAllowedCommand(System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(line))));
    }
}
"""
    (tmp_path / 'Policy.cs').write_text(program, encoding='utf8')
    compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    subprocess.run([compiler, '/nologo', 'Policy.cs'], cwd=tmp_path, check=True)
    marker = '(setvar "USERS5" "12345678-1234-1234-1234-123456789012")\n'
    select = '(progn (setq _ss (ssadd)) (ssadd (handent "AB") _ss) (sssetfirst nil _ss) (princ))\nTWall2Axis\n'
    valid = [select + marker, '(setvar "OSMODE" 0)\n' + marker,
             'TSlab\n(handent "AB")\n\n\n-100\n' + marker,
             '(progn (command "_.MOVE" (handent "AB") "" "_non" (list 0.000000 1.000000 0.0) '
             '"_non" (list 1.000000 2.000000 0.0)) (princ))\n' + marker]
    invalid = [select.replace('AB', 'ZZ'), select.replace('TWall2Axis', 'Other'), select + 'Other\n',
               '(setvar "OSMODE" 0)\nOther\n', 'TSectionAll\n(princ)\n', 'TRectAxis\nOther\n']
    for op, (args, head) in CASES.items():
        if head in ('hatch_action', 'set_props'):
            continue
        invalid.append(head + 'Suffix\n')
        if op.startswith('axis.'):
            valid.append(head + '\r')
        else:
            valid.append(commands.command_payload(op, args) + marker)
    inputs = ''.join(base64.b64encode(v.encode()).decode() + '\n' for v in valid + invalid)
    result = subprocess.run([tmp_path / 'Policy.exe'], input=inputs, capture_output=True, text=True, check=True)
    for value, verdict in zip(valid + invalid, result.stdout.splitlines(), strict=True):
        assert (verdict == 'True') == (value in valid), value
