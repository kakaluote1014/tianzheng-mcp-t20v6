"""Offline unit tests for ported v1.4.0 sanitary, escalator, and isolated sheet.plot_pdf ops."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import pytest

from tz_mcp import cli, commands, v14_sanitary, v14_sheet
from tz_mcp.cad import OUTPUTS, OutcomeUnknown


class _FakeCad:
    def __init__(self, plot_fn=None):
        self.document_id = 'doc-v14'
        self.owned_doc = 'DEAD'
        self.layers = [{'name': '0'}]
        self.blocks = {}
        self.ents = {}
        self._seq = 0x100
        self._plot_fn = plot_fn

    def _next_handle(self):
        self._seq += 1
        return f'{self._seq:X}'

    def guard(self):
        return None

    def layer_action(self, action, args):
        if action == 'list':
            return {'layers': list(self.layers)}
        if action == 'create':
            self.layers.append({'name': args['name']})
            return {'name': args['name']}
        raise AssertionError(action)

    def block_action(self, action, args):
        if action == 'list':
            return {'blocks': [{'name': k} for k in self.blocks]}
        if action == 'define':
            self.blocks[args['name']] = args['items']
            return {'name': args['name']}
        if action == 'insert':
            h = self._next_handle()
            self.ents[h] = SimpleNamespace(Handle=h, ObjectName='AcDbBlockReference', Layer='0',
                                           bounds=[[0, 0, 0], [500, 500, 0]], _data={'handle': h, 'object_name': 'AcDbBlockReference'})
            return {'handle': h}
        raise AssertionError(action)

    def entity_action(self, action, args):
        if action == 'set_layer':
            self.ents[args['handle']].Layer = args['layer']
            return {'handle': args['handle']}
        raise AssertionError(action)

    def add_polyline(self, pts, closed=False):
        h = self._next_handle()
        ent = SimpleNamespace(Handle=h, ObjectName='AcDbPolyline', Layer='0',
                              bounds=[[0, 0, 0], [1000, 1000, 0]], _data={'handle': h, 'object_name': 'AcDbPolyline'})
        self.ents[h] = ent
        return ent

    def add_geometry(self, kind, args):
        h = self._next_handle()
        self.ents[h] = SimpleNamespace(Handle=h, ObjectName=f'AcDb{kind.title()}', Layer='0',
                                       bounds=[[0, 0, 0], [1000, 1000, 0]], _data={'handle': h, 'object_name': f'AcDb{kind.title()}'})
        return {'handle': h}

    def entities(self):
        return dict(self.ents)

    def describe(self, ent):
        return {'handle': ent.Handle, 'object_name': ent.ObjectName, 'layer': ent.Layer, 'document_id': self.document_id}

    def plot_sheet_pdf(self, payload):
        assert self._plot_fn is not None
        return self._plot_fn(payload)


def test_v14_registered_in_capabilities():
    caps = cli.capabilities()
    assert len(caps) == 118
    for op in ('sanitary.fixture_create', 'sanitary.restroom_layout', 'escalator.create', 'sheet.plot_pdf'):
        assert op in caps
        assert 'verified_live (2026-12-16, AutoCAD 2020 + T20 V6 native_bridge)' in caps[op]['validation']


@pytest.mark.parametrize('ft', sorted(v14_sanitary.FIXTURE_TYPES))
def test_fixture_create_all_types(ft):
    c = _FakeCad()
    args = commands.prepare('sanitary.fixture_create', {'fixture_type': ft, 'point': [1000, 2000]})
    res = v14_sanitary.execute_v14_sanitary(c, 'sanitary.fixture_create', args)
    assert res['success'] is True
    assert len(res['handles']) == 1
    assert res['evidence']['fixture_type'] == ft
    assert res['evidence']['block_primitive_count'] >= 3


@pytest.mark.parametrize('mode', ['stalls', 'urinal_row', 'basin_counter', 'accessible_stall'])
def test_restroom_layout_all_modes(mode):
    c = _FakeCad()
    args = commands.prepare('sanitary.restroom_layout', {'mode': mode, 'origin': [0, 0]})
    res = v14_sanitary.execute_v14_sanitary(c, 'sanitary.restroom_layout', args)
    assert res['success'] is True
    assert len(res['handles']) >= 3
    if mode == 'accessible_stall':
        assert res['evidence']['turning_circle_drawn'] is True
        assert res['evidence']['turning_circle_min_clearance_mm'] >= 0.0


def test_accessible_stall_rejects_collision():
    c = _FakeCad()
    args = commands.prepare('sanitary.restroom_layout', {
        'mode': 'accessible_stall', 'origin': [0, 0], 'stall_width': 1800, 'stall_depth': 1800,
        'show_turning_circle': True,
    })
    with pytest.raises(ValueError, match='turning circle'):
        v14_sanitary.execute_v14_sanitary(c, 'sanitary.restroom_layout', args)


@pytest.mark.parametrize('cfg', ['single', 'parallel', 'scissor'])
def test_escalator_all_configs(cfg):
    c = _FakeCad()
    args = commands.prepare('escalator.create', {'point': [0, 0], 'config': cfg})
    res = v14_sanitary.execute_v14_sanitary(c, 'escalator.create', args)
    assert res['success'] is True
    assert res['evidence']['config'] == cfg


def test_sheet_plot_pdf_raster_check_and_blank_rejection(tmp_path):
    fitz = pytest.importorskip('fitz')
    out_dir = OUTPUTS / '_test_v14_sheet'
    out_dir.mkdir(parents=True, exist_ok=True)
    dst_pdf = out_dir / 'test_sheet.pdf'
    dst_png = out_dir / 'test_sheet.png'

    def write_pdf(payload, draw_content=True):
        doc = fitz.open()
        # A3 landscape in points (420x297 mm)
        page = doc.new_page(width=420 * 72 / 25.4, height=297 * 72 / 25.4)
        if draw_content:
            page.draw_rect(fitz.Rect(150, 150, 600, 450), color=(0, 0, 0), width=2)
        doc.save(payload['temp_pdf'])
        doc.close()
        return {'pdf_path': payload['temp_pdf'], 'isolated_copy': True, 'layout_name': 'TZ_PLOT_1', 'media': 'ISO_full_bleed_A3'}

    # 1. Non-blank PDF succeeds and produces atomic PDF + PNG
    c = _FakeCad(plot_fn=lambda p: write_pdf(p, True))
    args = commands.prepare('sheet.plot_pdf', {
        'output_pdf': dst_pdf.as_posix(),
        'output_png': dst_png.as_posix(),
        'paper_size': 'A3', 'scale': 100, 'bbox_mm': [0, 0, 10000, 8000], 'overwrite': True,
    })
    res = v14_sheet.plot_sheet_pdf(c, args)
    assert res['success'] is True
    assert res['evidence']['raster']['raster_verified'] is True
    assert res['evidence']['raster']['viewport_ink_stats']['non_white_pixels'] >= 10
    assert dst_pdf.is_file() and dst_png.is_file()

    # 2. Blank viewport PDF is rejected by raster guard
    c_blank = _FakeCad(plot_fn=lambda p: write_pdf(p, False))
    with pytest.raises(OutcomeUnknown, match='blank'):
        v14_sheet.plot_sheet_pdf(c_blank, args)

    # Cleanup test outputs
    for p in (dst_pdf, dst_png):
        if p.exists():
            p.unlink()
    try:
        out_dir.rmdir()
    except OSError:
        pass
