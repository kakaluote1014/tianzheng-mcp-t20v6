"""Native v1.1 contracts. No running CAD or COM server required."""
import math
from pathlib import Path

import pytest

from tz_mcp import cad, cli, commands
from tz_mcp.native_cad import NativeBridgeClient, NativeCad
from test_native_cad import _MockBridgeServer

O, X, Y = [0, 0], [100, 0], [0, 100]
REF = dict(handle='A', document_id='job')
CASES = {
    'entity.bounding_box': (REF, 'entity_get'),
    'entity.query': ({}, 'entities'),
    'wall.edit': (dict(REF, height=3000), 'set_props'),
    'column.rotate': (dict(REF, angle_deg=90), 'transform_entity'),
    'entity.move': (dict(REF, delta=X), 'transform_entity'),
    'entity.rotate': (dict(REF, base_point=O, angle_deg=90), 'transform_entity'),
    'entity.copy': (dict(REF, delta=X), 'entity_action'),
    'entity.scale': (dict(REF, base_point=O, scale_factor=2), 'entity_action'),
    'entity.mirror': (dict(REF, axis_start=O, axis_end=X), 'entity_action'),
    'entity.set_layer': (dict(REF, layer='Target'), 'set_props'),
    'entity.set_color': (dict(REF, color=2), 'set_props'),
    'entity.delete': (REF, 'entity_action'),
    'point.create': (dict(point=O), 'add_geometry'),
    'line.create': (dict(start=O, end=X), 'add_geometry'),
    'circle.create': (dict(center=O, radius=10), 'add_geometry'),
    'arc.create': (dict(center=O, radius=10, start_angle_deg=0, end_angle_deg=90), 'add_geometry'),
    'ellipse.create': (dict(center=O, major_axis=X, radius_ratio=.5), 'add_geometry'),
    'spline.create': (dict(points=[O, X, Y]), 'add_geometry'),
    'rectangle.create': (dict(corner1=O, corner2=[50, 80]), 'add_geometry'),
    'polyline.edit': (dict(REF, elevation=20), 'set_props'),
    'annotation.mtext': (dict(point=O, width=100, text='box'), 'add_mtext'),
    'annotation.text_edit': (dict(REF, text='new'), 'set_props'),
    'annotation.mtext_edit': (dict(REF, width=200), 'set_props'),
    'layer.create': (dict(name='New'), 'layer_action'),
    'layer.list': ({}, 'layer_action'),
    'layer.edit': (dict(name='Target', color=2), 'layer_action'),
    'layer.rename': (dict(name='Target', new_name='New'), 'layer_action'),
    'layer.set_active': (dict(name='Target'), 'layer_action'),
    'layer.delete': (dict(name='Target'), 'layer_action'),
    'block.define': (dict(name='New', items=[dict(kind='line', start=O, end=X)]), 'block_action'),
    'block.insert': (dict(name='Target', point=O), 'block_action'),
    'block.list': ({}, 'block_action'),
    'block.explode': (REF, 'block_action'),
    'block.delete': (dict(name='Target'), 'block_action'),
    'dim.aligned': (dict(ext1=O, ext2=X, text_position=Y), 'add_dimension'),
    'dim.linear': (dict(ext1=O, ext2=X, dim_line_point=Y), 'add_dimension'),
    'dim.radial': (dict(center=O, chord_point=X), 'add_dimension'),
    'dim.diameter': (dict(chord_point=X, far_chord_point=O), 'add_dimension'),
    'dim.angular': (dict(vertex=O, first_endpoint=X, second_endpoint=Y, text_position=[10, 10]), 'add_dimension'),
    'opening.edit': (dict(REF, sill=100), 'set_props'),
    'opening.relabel': (dict(REF, label='D1'), 'set_props'),
    'opening.mirror': (dict(REF, direction='left_right'), 'send_command'),
    'column.edit': (dict(REF, width=200), 'set_props'),
    'slab.edit': (dict(REF, thickness=200), 'set_props'),
    'space.edit': (dict(REF, name='Office'), 'set_props'),
    'symbol.north_thumb_edit': (dict(REF, radius=10), 'set_props'),
}


class Loopback:
    """Stop at the first attempted write to simulate a lost acknowledgement."""
    def __init__(self, op):
        self.calls = []
        self.state = dict(hasDocument=True, documentId='db', fullPath='mock.dwg', tilemode=1,
                          ucsorg=[0, 0, 0], ucsxdir=[1, 0, 0], ucsydir=[0, 1, 0])
        kind, dxf = {
            'column': ('TDbColumn', 'TCH_COLUMN'), 'wall': ('TDbWall', 'TCH_WALL'),
            'opening': ('TDbOpening', 'TCH_OPENING'), 'slab': ('TDbSlab', 'TCH_SLAB'),
            'space': ('TDbSpace', 'TCH_SPACE'), 'symbol': ('TDbSymbNorthThumb', 'TCH_NORTHTHUMB'),
            'polyline': ('AcDbPolyline', 'LWPOLYLINE'),
        }.get(op.split('.')[0], ('AcDbLine', 'LINE'))
        if op in ('entity.copy', 'entity.delete', 'annotation.text_edit'):
            kind, dxf = 'AcDbText', 'TEXT'
        if op == 'annotation.mtext_edit':
            kind, dxf = 'AcDbMText', 'MTEXT'
        if op == 'block.explode':
            kind, dxf = 'AcDbBlockReference', 'INSERT'
        pairs = [[0, dxf], [5, 'A'], [10, O], [11, X], [41, 2], [42, 3]] + [[50, 0]] * 4
        if kind == 'AcDbPolyline':
            pairs = [[0, dxf], [10, O], [10, X], [70, 0]]
        data = dict(type=dxf, pairs=pairs, insertion_10=O, insertion_11=X, flags=[1, 0, 0],
                    height_149=100, vertices=[O, X, [100, 100], Y], hosts_330=[dict(handle='B', type='TCH_WALL')])
        self.rows = [dict(handle='A', object_name=kind, dxf=data, Layer='0', Color=1, Name='Target',
                          bounds=[[0, 0, 0], [100, 100, 0]], Height=100, Width=100, LeftWidth=50, RightWidth=50,
                          TextString='text', InsertionPoint=O, HoleArea=0, Label='D0', WinSill=0, Rotation=0,
                          Thickness=-100, Deep=100, SectionShapeText='矩形', Elevation=0, Closed=False,
                          ConstantWidth=0, scales=[1, 1, 1])]
        if kind == 'TDbOpening':
            self.rows.append(dict(handle='B', object_name='TDbWall', HoleArea=1))
        self.cad = NativeCad(client=self)
        self.cad.owned_doc, self.cad.document_id, self.cad.path = 'db', 'job', Path('mock.dwg')

    def call(self, method, params=None, **kwargs):
        p = params or {}
        self.calls.append((method, p))
        if method == 'hello':
            return dict(pid=1, hwnd=1)
        if method == 'state':
            return self.state
        if method == 'get_var':
            return dict(value='')
        if method == 'entities':
            return dict(entities=self.rows)
        if method == 'entity_get':
            return dict(entities=[r for r in self.rows if r['handle'] == p['handle']])
        if p.get('action') == 'list':
            return dict(layers=[dict(name='Target', active=False, freeze=False)], active_layer='0',
                        blocks=[dict(name='Target', is_xref=False, is_layout=False, item_count=1)])
        raise TimeoutError('lost acknowledgement')


def test_exact_batch():
    assert set(CASES) == commands.BATCH1_SCHEMAS.keys()
    assert len(commands.SCHEMAS) == 114
    assert {'ramp.create', 'elevation.create', 'step.create', 'stair.create'} <= commands.SCHEMAS.keys()


@pytest.mark.parametrize('op', CASES)
def test_schema(op):
    args, _ = CASES[op]
    cap = cli.capabilities()[op]
    pending = {'space.edit', 'symbol.north_thumb_edit'}
    expected = ('ported_from_v1.1; pending_live_t20v6' if op in pending else
                'verified_live (2026-12-15, AutoCAD 2020 + T20 V6 native_bridge)')
    assert cap['validation'] == expected
    assert commands.prepare(op, args).keys() >= args.keys()
    with pytest.raises(ValueError):
        commands.prepare(op, dict(args, raw_command='x'))
    for key in cap['required']:
        with pytest.raises(ValueError):
            commands.prepare(op, {k: v for k, v in args.items() if k != key})


@pytest.fixture(scope='module')
def tcp():
    active = {}
    with _MockBridgeServer(lambda method, params: active['router'](method, params)) as server:
        yield active, NativeBridgeClient('127.0.0.1', server.port)


@pytest.mark.parametrize('op', CASES)
def test_loopback(op, monkeypatch, tcp):
    monkeypatch.setattr(cad, 'require_drawing_window', lambda hwnd: None)
    args, rpc = CASES[op]
    bridge = Loopback(op)
    active, bridge.cad.client = tcp
    active["router"] = bridge.call
    if op in ('layer.list', 'block.list', 'entity.query', 'entity.bounding_box'):
        assert bridge.cad.execute(op, args)['success']
    else:
        with pytest.raises(cad.OutcomeUnknown, match='lost acknowledgement'):
            bridge.cad.execute(op, args)
    method, payload = bridge.calls[-1]
    assert method == rpc
    assert payload["expectedDocumentId"] == "db"
    assert 'document_id' not in payload
    if rpc.endswith('_action'):
        assert payload['action'] == ('erase' if op == 'entity.delete' else op.split('.')[1])
    if rpc in ('add_dimension', 'add_geometry'):
        assert payload['kind'] == ('polyline' if op == 'rectangle.create' else
                                   op.split('.')[1] if op.startswith('dim.') else op.split('.')[0])
    if rpc == 'set_props':
        assert payload['handle'] == 'A' and len(payload['props']) == 1
    if rpc == 'send_command':
        assert payload['payload'].startswith('(progn (command "TMirWinLR" (handent "A")')
    assert bridge.cad.client.expected_document_id is None


@pytest.mark.parametrize('key,value', [('documentId', 'other'), ('fullPath', 'different.dwg'), ('hasDocument', False)])
def test_identity(key, value):
    bridge = Loopback('entity.delete')
    bridge.state[key] = value
    with pytest.raises(ValueError):
        bridge.cad.execute('entity.delete', REF)
    assert [m for m, p in bridge.calls] == ['hello', 'state']


@pytest.mark.parametrize('op,delta', [
    ('entity.scale', dict(scale_factor=1)), ('entity.set_color', dict(color=True)),
    ('entity.mirror', dict(axis_end=O)), ('dim.angular', dict(second_endpoint=X)),
    ('layer.rename', dict(name='0')), ('block.explode', dict(erase_source=1)),
    ('point.create', dict(point=[math.inf, 1])), ('opening.mirror', dict(direction='bad')),
    ('annotation.mtext', dict(attachment=10)), ('circle.create', dict(radius=-1)),
])
def test_invalid(op, delta):
    with pytest.raises(ValueError):
        commands.prepare(op, dict(CASES[op][0], **delta))



@pytest.mark.parametrize('op,kind,values,pairs', [
    ('point.create', 'Point', dict(Coordinates=[0, 0, 0]), [[10, [0, 0, 0]]]),
    ('circle.create', 'Circle', dict(Center=O, Radius=10), [[10, O], [40, 10]]),
    ('line.create', 'Line', dict(StartPoint=O, EndPoint=X), [[10, O], [11, X]]),
    ('annotation.mtext', 'MText', dict(TextString='box', Width=100, Height=10, InsertionPoint=[0, 0, 0]),
     [[1, 'box'], [10, [0, 0, 0]], [41, 100], [40, 10]]),
    ('dim.aligned', 'AlignedDimension', dict(Measurement=100), [[13, O], [14, X], [42, 100]]),
])
@pytest.mark.parametrize('damaged', [True, False])
def test_readback(op, kind, values, pairs, damaged):
    bridge = Loopback(op)
    original = bridge.call
    args, rpc = CASES[op]

    def route(method, params=None, **kwargs):
        if method == rpc:
            tag = 'DIMENSION' if op.startswith('dim.') else kind.upper()
            groups = [[0, tag], [5, 'C']] + ([] if damaged else pairs)
            bridge.rows.append(dict(handle='C', object_name='AcDb' + kind, dxf=dict(pairs=groups), **values))
            return dict(handle='C')
        return original(method, params, **kwargs)

    bridge.call = route
    if damaged:
        with pytest.raises(cad.OutcomeUnknown):
            bridge.cad.execute(op, args)
    else:
        assert bridge.cad.execute(op, args)['handles'] == ['C']


def test_read_only_and_cross_document():
    bridge = Loopback('entity.delete')
    with pytest.raises(ValueError, match='Cross-document'):
        bridge.cad.execute('entity.delete', dict(REF, document_id='other'))
    bridge.state['isReadOnly'] = True
    with pytest.raises(ValueError, match='Read-only'):
        bridge.cad.execute('entity.delete', REF)
    assert bridge.cad.execute('entity.query', {})['handles'] == ['A']


def test_create_new_layer_readback():
    bridge = Loopback('layer.create')
    original = bridge.call
    layers = [dict(name='0', active=True)]

    def route(method, params=None, **kwargs):
        if method != 'layer_action':
            return original(method, params, **kwargs)
        if params['action'] == 'list':
            return dict(layers=list(layers), active_layer='0')
        assert params['action'] == 'create'
        layers.append(dict(name=params['name'], active=False, linetype='Continuous', color=params['color']))
        return dict(layer=layers[-1])

    bridge.call = route
    bridge.cad.execute('layer.create', dict(name='TZ_TEST_L1', color=3))
    assert layers[-1]['name'] == 'TZ_TEST_L1'


def test_layer_protection():
    bridge = Loopback('layer.edit')
    original = bridge.call

    def route(method, params=None, **kwargs):
        if method == 'layer_action':
            assert params['action'] == 'list'
            return dict(layers=[dict(name='Target', active=True)])
        return original(method, params, **kwargs)

    bridge.call = route
    for op in ('layer.rename', 'layer.delete', 'layer.edit'):
        args = dict(name='Target', freeze=True) if op == 'layer.edit' else CASES[op][0]
        with pytest.raises(ValueError, match='protected'):
            bridge.cad.execute(op, args)


def test_ref_does_not_bypass_explode_checks():
    from tz_mcp.store import validate
    with pytest.raises(ValueError, match='erase_source'):
        validate({'steps': [
            dict(id='first', op='entity.query', bind='q'),
            dict(id='second', op='block.explode', args=dict(REF, handle={'$ref': 'q.handles.0'}, erase_source=1)),
        ]})


def test_compiled_command_heads(tmp_path):
    """Compile only the CAD-independent policy so no Autodesk assembly is loaded."""
    import os
    import subprocess

    compiler = Path(os.environ.get('WINDIR', '')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    if not compiler.is_file():
        pytest.skip('Windows .NET Framework compiler needed for native policy test')
    source = (Path(__file__).resolve().parents[1] / 'bridge/TzBridge.AutoCAD2020/CadActions.cs').read_text(encoding='utf8')
    names = source[source.index('private static readonly HashSet<string> AllowedCommands'):
                   source.index('internal static JObject State')]
    check = source[source.index('internal static bool IsAllowedCommand'):
                   source.index('internal static JObject SendCommand')]
    program = r'''
    using System;
    using System.Collections.Generic;
    using System.Linq;
    class Policy {
    ''' + names + check + r'''
        public static int Main(string[] args) {
            foreach (string name in args) {
                if (!IsAllowedCommand(name + "\n") || !IsAllowedCommand(name.ToLowerInvariant() + " 1\n")
                    || IsAllowedCommand(name + "Suffix\n") || IsAllowedCommand(name + ";")) return 1;
            }
            string mirror = "(progn (command \"TMirWinLR\" (handent \"AB\") \"\") (princ))\n";
            string marker = "(setvar \"USERS5\" \"12345678-1234-1234-1234-123456789012\")\n";
            if (!IsAllowedCommand(mirror + marker) || IsAllowedCommand(mirror + "(princ)\n")
                || IsAllowedCommand(mirror.Replace("AB", "not-hex")) || IsAllowedCommand("Unknown")) return 2;
            return 0;
        }
    }
    '''
    (tmp_path / 'Policy.cs').write_text(program, encoding='utf8')
    subprocess.run([compiler, '/nologo', 'Policy.cs'], cwd=tmp_path, check=True)
    commands_to_check = (
        'TMirWinIO TMirWinLR TDim3 TDimWall TDimMP TMergeDim TDimAng TDimArc TDimRad TDimDia '
        'TSpArea TSpOutline TWall2Axis TWallThick TChHeight TAddInsulate TChWinLab TNorthThumb '
        'TSection TLeader TIndexDim TSectIndex TPointIndex TArrow TSymbCut TOutlna TBalcony '
        'TFireZoneCreate TGirder TAlignColu TPolyColu TGroupOpening TCuspRoof'
    )
    subprocess.run([tmp_path / 'Policy.exe', *commands_to_check.split()], cwd=tmp_path, check=True)
