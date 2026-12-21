"""Isolated-copy PDF/PNG sheet plotting and PyMuPDF raster verification for native_bridge."""
from __future__ import annotations

import hashlib
import math
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from .cad import OutcomeUnknown, OUTPUTS
from .v14_schema import PAPER_SIZES_MM


def _safe_output_path(value: str, expected_suffix: str) -> Path:
    p = Path(value)
    if not p.is_absolute():
        p = (OUTPUTS / p).resolve()
    else:
        p = p.resolve()
    if p.suffix.lower() != expected_suffix:
        raise ValueError(f'Output path must end with {expected_suffix}: {value}')
    allowed_root = OUTPUTS.resolve()
    if not p.is_relative_to(allowed_root):
        raise ValueError(f'Output path must lie inside outputs directory ({allowed_root}): {p}')
    return p


def _paper_viewport_mm(paper: str) -> tuple[float, float, float, float, float]:
    pw, ph = PAPER_SIZES_MM[paper]
    margin, top_h, bot_h = 10.0, 8.0, 22.0
    vp_w = (pw - 2.0 * margin) - 4.0
    vp_h = (ph - 2.0 * margin - top_h - bot_h) - 4.0
    return pw, ph, vp_w, vp_h, margin


def _viewport_interior_norm_rect(paper: str) -> tuple[float, float, float, float]:
    """Return normalized [x0, y0, x1, y1] (PDF top-down) of the interior viewport window."""
    pw, ph, _, _, m = _paper_viewport_mm(paper)
    top_h, bot_h, pad = 8.0, 22.0, 4.0
    x0 = (m + pad) / pw
    x1 = (pw - m - pad) / pw
    # PDF page coordinates are top-down: top header is at y=m+top_h, bottom title strip is at y=ph-(m+bot_h)
    y0 = (m + top_h + pad) / ph
    y1 = (ph - m - bot_h - pad) / ph
    return x0, y0, x1, y1


def _check_viewport_fit(bbox_mm: list[float], scale: float, paper: str, allow_clip: bool) -> dict:
    _, _, vp_w, vp_h, _ = _paper_viewport_mm(paper)
    need_w = (bbox_mm[2] - bbox_mm[0]) / float(scale)
    need_h = (bbox_mm[3] - bbox_mm[1]) / float(scale)
    fits = need_w <= vp_w + 1e-6 and need_h <= vp_h + 1e-6
    info = {
        'model_width_mm': round(bbox_mm[2] - bbox_mm[0], 2),
        'model_height_mm': round(bbox_mm[3] - bbox_mm[1], 2),
        'paper_need_w_mm': round(need_w, 2),
        'paper_need_h_mm': round(need_h, 2),
        'viewport_w_mm': round(vp_w, 2),
        'viewport_h_mm': round(vp_h, 2),
        'fits': fits,
    }
    if not fits and not allow_clip:
        raise ValueError(
            f'Model bbox ({info["model_width_mm"]}x{info["model_height_mm"]} mm) at 1:{scale} '
            f'needs {info["paper_need_w_mm"]}x{info["paper_need_h_mm"]} mm on paper, '
            f'exceeding {paper} viewport {info["viewport_w_mm"]}x{info["viewport_h_mm"]} mm '
            f'(increase scale or paper_size, or set allow_clip=True)'
        )
    return info


def _auto_model_bbox(c) -> list[float]:
    ents = c.entities()
    xs, ys = [], []
    for ent in ents.values():
        b = getattr(ent, 'bounds', None)
        if not b or len(b) != 2:
            continue
        p0, p1 = b[0], b[1]
        if len(p0) >= 2 and len(p1) >= 2:
            vals = (float(p0[0]), float(p0[1]), float(p1[0]), float(p1[1]))
            if all(math.isfinite(v) for v in vals):
                xs.extend((vals[0], vals[2]))
                ys.extend((vals[1], vals[3]))
    if not xs or not ys:
        raise ValueError('Cannot infer bbox_mm from empty ModelSpace; provide explicit bbox_mm')
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pad = max(200.0, 0.05 * max(x1 - x0, y1 - y0))
    return [x0 - pad, y0 - pad, x1 + pad, y1 + pad]


def _pixmap_ink_stats(pix, norm_crop: tuple[float, float, float, float] | None = None) -> dict:
    w, h, n = pix.width, pix.height, pix.n
    samples = pix.samples
    x0, y0, x1, y1 = 0, 0, w, h
    if norm_crop is not None:
        x0 = max(0, min(w - 1, int(norm_crop[0] * w)))
        y0 = max(0, min(h - 1, int(norm_crop[1] * h)))
        x1 = max(x0 + 1, min(w, int(norm_crop[2] * w)))
        y1 = max(y0 + 1, min(h, int(norm_crop[3] * h)))
    total = (x1 - x0) * (y1 - y0)
    non_white = 0
    stride = w * n
    for row in range(y0, y1):
        base = row * stride
        for col in range(x0, x1):
            idx = base + col * n
            if samples[idx] < 245 or samples[idx + 1] < 245 or samples[idx + 2] < 245:
                non_white += 1
    return {
        'total_pixels': total,
        'non_white_pixels': non_white,
        'ink_ratio': round(non_white / total, 6) if total > 0 else 0.0,
    }


def _inspect_and_rasterize_pdf(pdf_path: Path, paper: str, output_png: Path | None, dpi: int) -> dict:
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        raise OutcomeUnknown(f'Plotted PDF missing or empty: {pdf_path}')
    pdf_bytes = pdf_path.read_bytes()
    pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
    info: dict = {
        'pdf_size_bytes': len(pdf_bytes),
        'pdf_sha256': pdf_sha,
        'raster_verified': False,
    }
    try:
        import fitz  # PyMuPDF
    except ImportError:
        if output_png is not None:
            raise OutcomeUnknown('PyMuPDF (fitz) is required to render output_png')
        return info

    doc = fitz.open(str(pdf_path))
    try:
        if doc.page_count < 1:
            raise OutcomeUnknown('Plotted PDF has 0 pages')
        page = doc[0]
        rect = page.rect
        pix_chk = page.get_pixmap(dpi=72, colorspace=fitz.csRGB, alpha=False)
        full_stats = _pixmap_ink_stats(pix_chk)
        vp_stats = _pixmap_ink_stats(pix_chk, _viewport_interior_norm_rect(paper))
        info.update(
            page_count=doc.page_count,
            page_width_mm=round(rect.width * 25.4 / 72.0, 2),
            page_height_mm=round(rect.height * 25.4 / 72.0, 2),
            full_ink_stats=full_stats,
            viewport_ink_stats=vp_stats,
            raster_verified=True,
        )
        if vp_stats['non_white_pixels'] < 10:
            raise OutcomeUnknown(
                f'Plotted PDF viewport interior is blank ({vp_stats["non_white_pixels"]} non-white pixels); '
                'refusing to publish empty sheet'
            )
        if output_png is not None:
            pix_out = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
            pix_out.save(str(output_png))
            png_bytes = output_png.read_bytes()
            info['png_size_bytes'] = len(png_bytes)
            info['png_sha256'] = hashlib.sha256(png_bytes).hexdigest()
            info['png_dimensions'] = [pix_out.width, pix_out.height]
    finally:
        doc.close()
    return info


def _publish_atomically(pairs: list[tuple[Path, Path]], overwrite: bool):
    for _, dst in pairs:
        if dst.exists() and not overwrite:
            raise ValueError(f'Output file already exists (pass overwrite=True to replace): {dst}')
    for _, dst in pairs:
        dst.parent.mkdir(parents=True, exist_ok=True)
    for src, dst in pairs:
        tmp = dst.with_name(f'.{dst.name}.{uuid.uuid4().hex[:8]}.tmp')
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)


def plot_sheet_pdf(c, args: dict) -> dict:
    paper = args.get('paper_size', 'A3')
    scale = args.get('scale', 100)
    keep_layout = bool(args.get('keep_layout', False))
    overwrite = bool(args.get('overwrite', True))
    allow_clip = bool(args.get('allow_clip', False))
    dpi = int(args.get('dpi', 150))

    dst_pdf = _safe_output_path(args['output_pdf'], '.pdf')
    dst_png = _safe_output_path(args['output_png'], '.png') if 'output_png' in args else None
    if not overwrite:
        for dst in (dst_pdf, dst_png):
            if dst is not None and dst.exists():
                raise ValueError(f'Output file already exists (pass overwrite=True): {dst}')

    bbox = list(args['bbox_mm']) if 'bbox_mm' in args else _auto_model_bbox(c)
    fit_info = _check_viewport_fit(bbox, scale, paper, allow_clip)
    pw, ph, _, _, _ = _paper_viewport_mm(paper)

    with tempfile.TemporaryDirectory(prefix='tz_plot_') as td:
        tmp_pdf = Path(td) / 'sheet.pdf'
        tmp_png = (Path(td) / 'sheet.png') if dst_png is not None else None
        payload = {
            'temp_pdf': str(tmp_pdf),
            'paper_width_mm': pw,
            'paper_height_mm': ph,
            'scale': float(scale),
            'bbox_mm': bbox,
            'keep_layout': keep_layout,
            'title': args.get('title', ''),
            'subtitle': args.get('subtitle', ''),
            'sheet_code': args.get('sheet_code', ''),
            'header_left': args.get('header_left', ''),
            'header_right': args.get('header_right', ''),
        }
        if 'layout_name' in args:
            payload['layout_name'] = args['layout_name']
        rpc_res = c.plot_sheet_pdf(payload)
        raster = _inspect_and_rasterize_pdf(tmp_pdf, paper, tmp_png, dpi)
        pairs = [(tmp_pdf, dst_pdf)]
        if tmp_png is not None and dst_png is not None:
            pairs.append((tmp_png, dst_png))
        _publish_atomically(pairs, overwrite=overwrite)

    return {
        'success': True,
        'document_id': c.document_id,
        'handles': [],
        'entities': [],
        'evidence': {
            'output_pdf': dst_pdf.as_posix(),
            'output_png': dst_png.as_posix() if dst_png is not None else None,
            'paper_size': paper,
            'scale': scale,
            'isolated_copy': bool(rpc_res.get('isolated_copy', not keep_layout)),
            'layout_name': rpc_res.get('layout_name'),
            'media': rpc_res.get('media'),
            'bbox_mm': bbox,
            'fit': fit_info,
            'raster': raster,
        },
        'validation': {'type': True, 'properties': True, 'raster': raster.get('raster_verified', False)},
    }
