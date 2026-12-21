"""Schemas and argument validators for v1.4.0 sanitary, escalator, and isolated sheet plotting ops."""
from __future__ import annotations

import math
import re

from .batch1_schema import point, _finite_number, _positive_number, _prepare_plan_point

FIXTURE_DEFAULTS: dict[str, tuple[float, float]] = {
    'toilet': (380.0, 700.0),
    'squat_toilet': (520.0, 620.0),
    'urinal': (360.0, 360.0),
    'basin': (550.0, 450.0),
    'counter_basin': (750.0, 550.0),
    'mop_sink': (500.0, 500.0),
    'accessible_toilet': (900.0, 1200.0),
    'shower': (900.0, 900.0),
}
FIXTURE_TYPES = frozenset(FIXTURE_DEFAULTS.keys())
RESTROOM_MODES = frozenset({'stalls', 'urinal_row', 'basin_counter', 'accessible_stall'})
ESCALATOR_CONFIGS = frozenset({'single', 'parallel', 'scissor'})
PAPER_SIZES_MM: dict[str, tuple[float, float]] = {
    'A4': (297.0, 210.0),
    'A3': (420.0, 297.0),
    'A2': (594.0, 420.0),
    'A1': (841.0, 594.0),
}
_LAYER_RE = re.compile(r'^[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}$')

V14_SCHEMAS = {
    'sanitary.fixture_create': (
        {'fixture_type', 'point'},
        {'rotation_deg', 'width', 'depth', 'layer', 'block_name'},
    ),
    'sanitary.restroom_layout': (
        {'mode', 'origin'},
        {
            'rotation_deg', 'count', 'stall_width', 'stall_depth',
            'partition_thickness', 'door_width', 'door_swing', 'fixture_type',
            'start_divider', 'end_divider', 'spacing', 'has_dividers',
            'divider_depth', 'bay_width', 'counter_depth',
            'show_turning_circle', 'layer', 'partition_layer', 'auxiliary_layer',
        },
    ),
    'escalator.create': (
        {'point'},
        {'config', 'step_width', 'rise_height', 'incline_deg',
         'rotation_deg', 'layer', 'block_name'},
    ),
    'sheet.plot_pdf': (
        {'output_pdf'},
        {
            'document_id', 'paper_size', 'scale', 'bbox_mm', 'title', 'subtitle',
            'sheet_code', 'header_left', 'header_right', 'apply_arch_lineweights',
            'output_png', 'dpi', 'keep_layout', 'layout_name', 'overwrite', 'allow_clip',
        },
    ),
}


def _clean_ident(op: str, key: str, value) -> str:
    if not isinstance(value, str) or not _LAYER_RE.fullmatch(value.strip()):
        raise ValueError(f'{op} {key} must be a valid 1..64 char identifier')
    return value.strip()


def _clean_text(op: str, key: str, value, max_len: int = 120) -> str:
    if not isinstance(value, str) or len(value) > max_len or any(c in value for c in '\r\n\x00'):
        raise ValueError(f'{op} {key} must be a single-line string (<= {max_len} chars)')
    return value


def prepare(op: str, args: dict) -> dict:
    if op not in V14_SCHEMAS:
        raise ValueError(f'Unsupported v1.4 operation: {op}')
    out = dict(args)

    if op == 'sanitary.fixture_create':
        ft = out['fixture_type']
        if not isinstance(ft, str) or ft not in FIXTURE_TYPES:
            raise ValueError(f'fixture_type must be one of {sorted(FIXTURE_TYPES)}')
        _prepare_plan_point(op, out, 'point')
        out['rotation_deg'] = _finite_number(out.get('rotation_deg', 0.0), 'rotation_deg must be finite')
        def_w, def_d = FIXTURE_DEFAULTS[ft]
        out['width'] = _positive_number(op, 'width', out.get('width', def_w))
        out['depth'] = _positive_number(op, 'depth', out.get('depth', def_d))
        if 'layer' in out:
            out['layer'] = _clean_ident(op, 'layer', out['layer'])
        if 'block_name' in out:
            out['block_name'] = _clean_ident(op, 'block_name', out['block_name'])
        return out

    if op == 'sanitary.restroom_layout':
        mode = out['mode']
        if not isinstance(mode, str) or mode not in RESTROOM_MODES:
            raise ValueError(f'mode must be one of {sorted(RESTROOM_MODES)}')
        _prepare_plan_point(op, out, 'origin')
        out['rotation_deg'] = _finite_number(out.get('rotation_deg', 0.0), 'rotation_deg must be finite')
        if 'count' in out:
            if type(out['count']) is not int or not 1 <= out['count'] <= 20:
                raise ValueError('sanitary.restroom_layout count must be an integer in 1..20')
        for k in ('stall_width', 'stall_depth', 'partition_thickness', 'door_width',
                  'spacing', 'divider_depth', 'bay_width', 'counter_depth'):
            if k in out:
                out[k] = _positive_number(op, k, out[k])
        if 'door_swing' in out and out['door_swing'] not in ('inward', 'outward'):
            raise ValueError("door_swing must be 'inward' or 'outward'")
        if 'fixture_type' in out and out['fixture_type'] not in FIXTURE_TYPES:
            raise ValueError(f'fixture_type must be one of {sorted(FIXTURE_TYPES)}')
        for bk in ('start_divider', 'end_divider', 'has_dividers', 'show_turning_circle'):
            if bk in out and type(out[bk]) is not bool:
                raise ValueError(f'{bk} must be boolean')
        for lk in ('layer', 'partition_layer', 'auxiliary_layer'):
            if lk in out:
                out[lk] = _clean_ident(op, lk, out[lk])
        return out

    if op == 'escalator.create':
        _prepare_plan_point(op, out, 'point')
        cfg = out.get('config', 'parallel')
        if not isinstance(cfg, str) or cfg not in ESCALATOR_CONFIGS:
            raise ValueError(f'config must be one of {sorted(ESCALATOR_CONFIGS)}')
        out['config'] = cfg
        out['step_width'] = _positive_number(op, 'step_width', out.get('step_width', 1000.0))
        out['rise_height'] = _positive_number(op, 'rise_height', out.get('rise_height', 4500.0))
        deg = _positive_number(op, 'incline_deg', out.get('incline_deg', 30.0))
        if not 15.0 <= deg <= 45.0:
            raise ValueError('escalator.create incline_deg must be in [15, 45]')
        out['incline_deg'] = deg
        out['rotation_deg'] = _finite_number(out.get('rotation_deg', 0.0), 'rotation_deg must be finite')
        if 'layer' in out:
            out['layer'] = _clean_ident(op, 'layer', out['layer'])
        if 'block_name' in out:
            out['block_name'] = _clean_ident(op, 'block_name', out['block_name'])
        return out

    if op == 'sheet.plot_pdf':
        pdf = out['output_pdf']
        if not isinstance(pdf, str) or not pdf.strip().lower().endswith('.pdf'):
            raise ValueError('sheet.plot_pdf output_pdf must be a .pdf path')
        out['output_pdf'] = pdf.strip()
        paper = str(out.get('paper_size', 'A3')).strip().upper()
        if paper not in PAPER_SIZES_MM:
            raise ValueError(f'sheet.plot_pdf paper_size must be one of {sorted(PAPER_SIZES_MM)}')
        out['paper_size'] = paper
        scale = out.get('scale', 100)
        if type(scale) not in (int, float) or not math.isfinite(scale) or not 1 <= scale <= 5000:
            raise ValueError('sheet.plot_pdf scale must be a finite number in 1..5000')
        out['scale'] = int(scale) if float(scale).is_integer() else float(scale)
        if 'bbox_mm' in out:
            bb = out['bbox_mm']
            if not isinstance(bb, (list, tuple)) or len(bb) != 4:
                raise ValueError('sheet.plot_pdf bbox_mm requires [x0, y0, x1, y1]')
            vals = [_finite_number(v, 'bbox_mm values must be finite') for v in bb]
            if vals[2] <= vals[0] or vals[3] <= vals[1]:
                raise ValueError('sheet.plot_pdf bbox_mm requires x1 > x0 and y1 > y0')
            out['bbox_mm'] = vals
        if 'output_png' in out:
            png = out['output_png']
            if not isinstance(png, str) or not png.strip().lower().endswith('.png'):
                raise ValueError('sheet.plot_pdf output_png must be a .png path')
            out['output_png'] = png.strip()
        if 'dpi' in out:
            if type(out['dpi']) is not int or not 72 <= out['dpi'] <= 600:
                raise ValueError('sheet.plot_pdf dpi must be an integer 72..600')
        for bk in ('apply_arch_lineweights', 'keep_layout', 'overwrite', 'allow_clip'):
            if bk in out and type(out[bk]) is not bool:
                raise ValueError(f'{bk} must be boolean')
        for tk in ('title', 'subtitle', 'sheet_code', 'header_left', 'header_right', 'layout_name'):
            if tk in out:
                out[tk] = _clean_text(op, tk, out[tk])
        return out

    raise ValueError(f'Unsupported v1.4 operation: {op}')
