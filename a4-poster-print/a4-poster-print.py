#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A4 Poster Print — GIMP 3 plug-in.

Splits the current image across several A4 sheets, scaled up to poster size,
and writes a print-ready multi-page PDF (and/or sends it straight to the
system print dialog). Each sheet gets crop marks, overlap guides and a label
saying where it goes; an optional first page shows the assembly map.

Menu: File ▸ Print as A4 Poster…
"""

import math
import os
import sys
import tempfile

import gi
gi.require_version('Gimp', '3.0')
gi.require_version('GimpUi', '3.0')
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('Gegl', '0.4')
from gi.repository import Gimp, GimpUi, GObject, GLib, Gio, Gtk, Gdk, Gegl

try:
    import cairo
except ImportError:          # reported when the plug-in is run, see run()
    cairo = None

__version__ = '1.0.0'
PROC_NAME = 'plug-in-a4-poster-print'

A4_MM = (210.0, 297.0)

# mm per unit, label, decimals shown, spin step
UNITS = {
    'mm': (1.0,    'mm', 1, 1.0),
    'cm': (10.0,   'cm', 2, 0.5),
    'm':  (1000.0, 'm',  3, 0.01),
    'in': (25.4,   'in', 2, 0.125),
    'ft': (304.8,  'ft', 3, 0.05),
}


def fmt(mm_value, unit, digits=None):
    """Format a length given in mm in the chosen unit."""
    f, label, d, _ = UNITS[unit]
    v = mm_value / f
    if digits is None:
        digits = {'mm': 0, 'cm': 1, 'm': 2, 'in': 1, 'ft': 2}[unit]
    return '%.*f %s' % (digits, v, label)


def fmt_size(w_mm, h_mm, unit):
    f, label, _, _ = UNITS[unit]
    digits = {'mm': 0, 'cm': 1, 'm': 2, 'in': 1, 'ft': 2}[unit]
    return '%.*f × %.*f %s' % (digits, w_mm / f, digits, h_mm / f, label)
PT_PER_MM = 72.0 / 25.4


# --------------------------------------------------------------------------
# Layout maths (all in millimetres)
# --------------------------------------------------------------------------

class Layout:
    """Where the image sits on the grid of sheets."""

    def __init__(self, orientation, cols, rows, margin, overlap,
                 img_w_mm, img_h_mm, pan_x=0.0, pan_y=0.0, zoom=1.0):
        self.orientation = orientation
        self.page_w, self.page_h = (A4_MM if orientation == 'portrait'
                                    else (A4_MM[1], A4_MM[0]))
        self.margin = margin
        self.overlap = overlap
        self.print_w = self.page_w - 2 * margin    # printable area per sheet
        self.print_h = self.page_h - 2 * margin
        self.step_x = self.print_w - overlap       # new poster width per sheet
        self.step_y = self.print_h - overlap
        self.cols, self.rows = cols, rows
        self.area_w = cols * self.step_x + overlap  # whole poster area
        self.area_h = rows * self.step_y + overlap
        self.img_w, self.img_h = img_w_mm, img_h_mm
        self.zoom = zoom
        self.unit = 'mm'          # display unit, set by layout_from_config
        self.skip = set()         # (col, row) of blank sheets not printed
        # pan -1..1: -1 = left/top edge of the image at the poster's
        # left/top, 0 = centred, 1 = right/bottom edges aligned
        self.img_x = (self.area_w - img_w_mm) * (1 + pan_x) / 2.0
        self.img_y = (self.area_h - img_h_mm) * (1 + pan_y) / 2.0

    @property
    def cropped(self):
        """Fraction of the image that falls outside the poster."""
        vx = (min(self.area_w, self.img_x + self.img_w) - max(0, self.img_x))
        vy = (min(self.area_h, self.img_y + self.img_h) - max(0, self.img_y))
        shown = max(0, vx) * max(0, vy)
        return 1 - shown / (self.img_w * self.img_h)

    @property
    def sheets(self):
        return self.cols * self.rows

    @property
    def printed(self):
        return self.sheets - len(self.skip)

    def number(self, col, row):
        """1-based number among printed sheets, or None if skipped."""
        if (col, row) in self.skip:
            return None
        n = 0
        for r in range(self.rows):
            for c in range(self.cols):
                if (c, r) not in self.skip:
                    n += 1
                if (c, r) == (col, row):
                    return n
        return None

    def owned(self, col, row):
        """Poster region (mm) only this sheet is responsible for. Overlap
        strips belong to the earlier sheet, so a sheet whose content lies
        only in its overlap is redundant."""
        x0 = col * self.step_x + (self.overlap if col > 0 else 0)
        y0 = row * self.step_y + (self.overlap if row > 0 else 0)
        return (x0, y0, col * self.step_x + self.print_w,
                row * self.step_y + self.print_h)


def _sheets_for(length, step, overlap):
    return max(1, math.ceil((length - overlap) / step - 1e-9))


def compute_layout(orientation, mode, cols, rows, width_mm, margin, overlap,
                   px_w, px_h, zoom=100.0, fill=False, pan_x=0.0, pan_y=0.0):
    """Return a Layout, or raise ValueError with a readable message."""
    if orientation == 'auto':
        options = []
        for o in ('portrait', 'landscape'):
            try:
                options.append(compute_layout(o, mode, cols, rows, width_mm,
                                              margin, overlap, px_w, px_h,
                                              zoom, fill, pan_x, pan_y))
            except ValueError:
                pass
        if not options:
            raise ValueError('Margin/overlap leave no room to print.')
        # fewest sheets, then most of the image kept, then biggest poster,
        # then portrait
        options.sort(key=lambda l: (l.sheets, round(l.cropped, 3),
                                    -(l.img_w * l.img_h),
                                    l.orientation != 'portrait'))
        return options[0]

    pw, ph = A4_MM if orientation == 'portrait' else (A4_MM[1], A4_MM[0])
    print_w, print_h = pw - 2 * margin, ph - 2 * margin
    step_x, step_y = print_w - overlap, print_h - overlap
    if print_w <= 20 or print_h <= 20:
        raise ValueError('Margins are too large for an A4 sheet.')
    if step_x <= 10 or step_y <= 10:
        raise ValueError('Overlap is too large for the printable area.')

    aspect = px_w / float(px_h)

    if mode == 'grid':
        area_w = cols * step_x + overlap
        area_h = rows * step_y + overlap
        scale = min(area_w / px_w, area_h / px_h)
        w, h = px_w * scale, px_h * scale
    elif mode == 'wide':
        w = cols * step_x + overlap
        h = w / aspect
        rows = _sheets_for(h, step_y, overlap)
    elif mode == 'high':
        h = rows * step_y + overlap
        w = h * aspect
        cols = _sheets_for(w, step_x, overlap)
    elif mode == 'width':
        w = width_mm
        h = w / aspect
        cols = _sheets_for(w, step_x, overlap)
        rows = _sheets_for(h, step_y, overlap)
    else:
        raise ValueError('Unknown size mode %r' % mode)

    # The grid is now fixed. Zoom/fill only change the image size, so
    # anything that spills past the outer sheets is cropped.
    area_w = cols * step_x + overlap
    area_h = rows * step_y + overlap
    if fill:
        k = max(area_w / w, area_h / h)
        w, h = w * k, h * k
    w, h = w * zoom / 100.0, h * zoom / 100.0
    return Layout(orientation, cols, rows, margin, overlap, w, h,
                  pan_x / 100.0, pan_y / 100.0, zoom / 100.0)


def layout_from_config(config, px_w, px_h):
    unit = config.get_property('units')
    f = UNITS[unit][0]
    layout = compute_layout(
        config.get_property('orientation'),
        config.get_property('size-mode'),
        config.get_property('columns'),
        config.get_property('rows'),
        config.get_property('poster-width') * f,
        config.get_property('margin') * f,
        config.get_property('overlap') * f,
        px_w, px_h,
        config.get_property('zoom'),
        config.get_property('fill'),
        config.get_property('pan-x'),
        config.get_property('pan-y'))
    layout.unit = unit
    return layout


def cnc_trace(tracer, config, layout, clip=None):
    offset_mm = (config.get_property('cnc-offset')
                 * UNITS[config.get_property('units')][0])
    offset_px = offset_mm * tracer.w / layout.img_w
    return tracer.trace(config.get_property('cnc-source'),
                        config.get_property('cnc-tolerance'), offset_px, clip)


def describe(layout, px_w):
    u = layout.unit
    dpi = px_w / (layout.img_w / 25.4)
    alt = 'in' if u in ('mm', 'cm', 'm') else 'cm'
    lines = [
        '%d × %d sheets (%d A4 pages, %s)' % (
            layout.cols, layout.rows, layout.sheets, layout.orientation),
        'Poster area: %s' % fmt_size(layout.area_w, layout.area_h, u),
        'Image: %s  (%s)' % (fmt_size(layout.img_w, layout.img_h, u),
                             fmt_size(layout.img_w, layout.img_h, alt)),
        'Image resolution at this size: %.0f dpi%s' % (
            dpi, '  — will look soft' if dpi < 100 else ''),
    ]
    if layout.skip:
        lines.append('Blank sheets skipped: %d  — prints %d of %d' % (
            len(layout.skip), layout.printed, layout.sheets))
    if layout.cropped > 0.005:
        lines.append('Cropped off: %.0f%% of the image' % (layout.cropped * 100))
    return '\n'.join(lines)


# --------------------------------------------------------------------------
# Rendering the tiles
# --------------------------------------------------------------------------

class TileSource:
    """Hands out cairo surfaces for regions of the image, resampled to dpi."""

    def __init__(self, image, layout, target_dpi):
        self.layout = layout
        self.tmpdir = tempfile.mkdtemp(prefix='a4poster-')
        # Flattened RGB working copy, at native resolution.
        work = image.duplicate()
        if work.get_base_type() != Gimp.ImageBaseType.RGB:
            work.convert_rgb()
        work.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        self.work = work
        self.px_w, self.px_h = work.get_width(), work.get_height()
        self.mm_per_px = layout.img_w / self.px_w
        native_dpi = 25.4 / self.mm_per_px
        # 0 = keep native pixels. Otherwise resample towards target_dpi.
        self.factor = 1.0 if target_dpi <= 0 else target_dpi / native_dpi

    def region(self, x0_mm, y0_mm, x1_mm, y1_mm, max_px=None):
        """Cairo surface + its placement (mm, image-relative) for a region."""
        pad = 2  # px, so resampling doesn't fade at the tile edge
        px0 = max(0, int(math.floor(x0_mm / self.mm_per_px)) - pad)
        py0 = max(0, int(math.floor(y0_mm / self.mm_per_px)) - pad)
        px1 = min(self.px_w, int(math.ceil(x1_mm / self.mm_per_px)) + pad)
        py1 = min(self.px_h, int(math.ceil(y1_mm / self.mm_per_px)) + pad)
        cw, ch = px1 - px0, py1 - py0
        if cw <= 0 or ch <= 0:
            return None

        tile = self.work.duplicate()
        tile.crop(cw, ch, px0, py0)
        factor = self.factor
        if max_px:
            factor = min(factor, max_px / float(max(cw, ch)))
        out_w = max(1, int(round(cw * factor)))
        out_h = max(1, int(round(ch * factor)))
        if (out_w, out_h) != (cw, ch):
            tile.scale(out_w, out_h)
        path = os.path.join(self.tmpdir, 'tile.png')
        try:
            Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, tile,
                           Gio.File.new_for_path(path), None)
        finally:
            tile.delete()
        surf = cairo.ImageSurface.create_from_png(path)
        os.remove(path)
        return (surf,
                px0 * self.mm_per_px, py0 * self.mm_per_px,      # place at
                cw * self.mm_per_px / out_w)                       # mm per px

    def close(self):
        self.work.delete()
        try:
            os.rmdir(self.tmpdir)
        except OSError:
            pass


class PreviewSource:
    """Same interface as TileSource, but serves a small thumbnail so the
    dialog preview can reuse the real page-drawing code."""

    def __init__(self, image, max_px=1024):
        w, h = image.get_width(), image.get_height()
        k = min(1.0, max_px / float(max(w, h)))
        tw, th = max(1, int(w * k)), max(1, int(h * k))
        pixbuf = image.get_thumbnail(tw, th,
                                     Gimp.PixbufTransparency.KEEP_ALPHA)
        tw, th = pixbuf.get_width(), pixbuf.get_height()
        self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, tw, th)
        c = cairo.Context(self.surface)
        Gdk.cairo_set_source_pixbuf(c, pixbuf, 0, 0)
        c.paint()
        self.tw = tw
        self.layout = None

    def region(self, x0_mm, y0_mm, x1_mm, y1_mm, max_px=None):
        # whole thumbnail; the page code clips it to the sheet
        return self.surface, 0.0, 0.0, self.layout.img_w / self.tw


class BlankDetector:
    """Finds sheets with nothing on them to print.

    'outside' = the image doesn't reach the sheet at all;
    'white'   = also skip sheets that only show plain white (or transparent)
                background of the image."""

    INK_LEVEL = 0.94      # channel value below this counts as ink
    INK_SHARE = 0.0005    # sheet is blank if under 0.05% of pixels are ink

    def __init__(self, image, max_px=1500):
        img = image.duplicate()
        if img.get_base_type() != Gimp.ImageBaseType.RGB:
            img.convert_rgb()
        Gimp.context_push()
        Gimp.context_set_background(Gegl.Color.new('white'))
        self.drawable = img.flatten()          # transparency -> white
        Gimp.context_pop()
        w, h = img.get_width(), img.get_height()
        k = min(1.0, max_px / float(max(w, h)))
        if k < 1.0:
            img.scale(max(1, int(w * k)), max(1, int(h * k)))
            self.drawable = img.get_layers()[0]
        self.img = img
        self.w, self.h = img.get_width(), img.get_height()

    def _is_white(self, x0, y0, x1, y1, img_w_mm):
        f = self.w / img_w_mm
        px0 = max(0, int(math.floor(x0 * f)))
        py0 = max(0, int(math.floor(y0 * f)))
        px1 = min(self.w, int(math.ceil(x1 * f)))
        py1 = min(self.h, int(math.ceil(y1 * f)))
        if px1 <= px0 or py1 <= py0:
            return True
        self.img.select_rectangle(Gimp.ChannelOps.REPLACE, px0, py0,
                                  px1 - px0, py1 - py0)
        try:
            for ch in (Gimp.HistogramChannel.RED, Gimp.HistogramChannel.GREEN,
                       Gimp.HistogramChannel.BLUE):
                res = self.drawable.histogram(ch, 0.0, self.INK_LEVEL)
                if res[0] and res[6] > self.INK_SHARE:
                    return False
        finally:
            Gimp.Selection.none(self.img)
        return True

    def find(self, layout, mode):
        skip = set()
        if mode == 'off':
            return skip
        for r in range(layout.rows):
            for c in range(layout.cols):
                ox0, oy0, ox1, oy1 = layout.owned(c, r)
                # owned region ∩ image, in image-relative mm
                x0 = max(ox0, layout.img_x) - layout.img_x
                y0 = max(oy0, layout.img_y) - layout.img_y
                x1 = min(ox1, layout.img_x + layout.img_w) - layout.img_x
                y1 = min(oy1, layout.img_y + layout.img_h) - layout.img_y
                if x1 - x0 < 0.5 or y1 - y0 < 0.5:
                    skip.add((c, r))
                elif mode == 'white' and self._is_white(x0, y0, x1, y1,
                                                        layout.img_w):
                    skip.add((c, r))
        if len(skip) == layout.sheets:     # never skip everything
            skip.clear()
        return skip

    def close(self):
        self.img.delete()


# --------------------------------------------------------------------------
# CNC outline (SVG + DXF)
# --------------------------------------------------------------------------

class OutlineTracer:
    """Traces the subject of the image into closed Bézier outlines.

    Results are in normalised image coordinates (0..1 on both axes), so the
    same trace can be drawn at any poster size."""

    def __init__(self, image, max_px=2500):
        base = image.duplicate()            # keeps the user's selection
        if base.get_base_type() != Gimp.ImageBaseType.RGB:
            base.convert_rgb()
        self.user_selection = not Gimp.Selection.is_empty(base)
        base.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        w, h = base.get_width(), base.get_height()
        k = min(1.0, max_px / float(max(w, h)))
        if k < 1.0:
            base.scale(max(1, int(w * k)), max(1, int(h * k)))
        self.base = base
        self.w, self.h = base.get_width(), base.get_height()
        layer = base.get_layers()[0]
        self.transparent = False
        if layer.has_alpha():
            res = layer.histogram(Gimp.HistogramChannel.ALPHA, 0.0, 0.5)
            self.transparent = bool(res[0] and res[6] > 0.001)
        self._cache = {}

    def trace(self, source, tolerance, offset_px, clip=None):
        """Return [(points, closed)] where points are Bézier triplets
        [(cin), (anchor), (cout), ...] normalised to 0..1.
        clip: (x0, y0, x1, y1) normalised rectangle to keep, or None."""
        key = (source, round(tolerance, 2), round(offset_px, 1), clip)
        if key in self._cache:
            return self._cache[key]
        img = self.base.duplicate()
        try:
            layer = img.get_layers()[0]
            if source == 'selection' and self.user_selection:
                pass                                 # keep it
            elif self.transparent:
                img.select_item(Gimp.ChannelOps.REPLACE, layer)
            else:
                Gimp.context_push()
                Gimp.context_set_sample_threshold(tolerance / 100.0)
                Gimp.context_set_antialias(False)
                Gimp.context_set_sample_merged(False)
                Gimp.context_set_sample_criterion(
                    Gimp.SelectCriterion.COMPOSITE)
                op = Gimp.ChannelOps.REPLACE
                for x, y in ((0, 0), (self.w - 1, 0), (0, self.h - 1),
                             (self.w - 1, self.h - 1)):
                    img.select_contiguous_color(op, layer, x, y)
                    op = Gimp.ChannelOps.ADD
                Gimp.context_pop()
                Gimp.Selection.invert(img)
            # drop single-pixel specks
            Gimp.Selection.shrink(img, 1)
            Gimp.Selection.grow(img, 1)
            if offset_px >= 0.5:
                Gimp.Selection.grow(img, int(round(offset_px)))
            if clip:
                x0, y0, x1, y1 = clip
                img.select_rectangle(Gimp.ChannelOps.INTERSECT,
                                     x0 * self.w, y0 * self.h,
                                     (x1 - x0) * self.w, (y1 - y0) * self.h)
            if Gimp.Selection.is_empty(img):
                strokes = []
            else:
                proc = Gimp.get_pdb().lookup_procedure('plug-in-sel2path')
                cfg = proc.create_config()
                cfg.set_property('run-mode', Gimp.RunMode.NONINTERACTIVE)
                cfg.set_property('image', img)
                cfg.set_core_object_array('drawables', [layer])
                proc.run(cfg)
                strokes = []
                for path in img.get_paths():
                    for sid in path.get_strokes():
                        _t, pts, closed = path.stroke_get_points(sid)
                        trip = [(pts[i] / self.w, pts[i + 1] / self.h)
                                for i in range(0, len(pts) - 1, 2)]
                        if len(trip) >= 6:
                            strokes.append((trip, closed))
        finally:
            img.delete()
        self._cache = {key: strokes}         # keep only the latest
        return strokes

    def close(self):
        self.base.delete()


def _bezier_segments(trip, closed):
    """Yield (p0, c1, c2, p1) cubic segments from GIMP triplets."""
    n = len(trip) // 3
    anchors = [trip[3 * i + 1] for i in range(n)]
    c_in = [trip[3 * i] for i in range(n)]
    c_out = [trip[3 * i + 2] for i in range(n)]
    for i in range(n - 1 if not closed else n):
        j = (i + 1) % n
        yield anchors[i], c_out[i], c_in[j], anchors[j]


def _flatten(seg, tol_mm, to_mm):
    """Points along one cubic segment (in mm), excluding the start."""
    p0, c1, c2, p1 = [to_mm(p) for p in seg]
    # subdivide by how far the curve bends away from its chord, so straight
    # edges become one line and curves stay within tol_mm
    def off_chord(c):
        cx, cy = p1[0] - p0[0], p1[1] - p0[1]
        L = math.hypot(cx, cy)
        if L < 1e-9:
            return math.dist(c, p0)
        return abs((c[0] - p0[0]) * cy - (c[1] - p0[1]) * cx) / L
    dev = max(off_chord(c1), off_chord(c2))
    n = 1 if dev < tol_mm / 4 else min(
        64, int(math.ceil(math.sqrt(0.75 * dev / max(tol_mm, 0.01)))) + 1)
    out = []
    for k in range(1, n + 1):
        t = k / float(n)
        u = 1 - t
        out.append((u**3 * p0[0] + 3*u*u*t * c1[0] + 3*u*t*t * c2[0] + t**3 * p1[0],
                    u**3 * p0[1] + 3*u*u*t * c1[1] + 3*u*t*t * c2[1] + t**3 * p1[1]))
    return out


def outline_clip(layout):
    """Normalised part of the image that's on the poster, or None."""
    x0 = max(0.0, -layout.img_x) / layout.img_w
    y0 = max(0.0, -layout.img_y) / layout.img_h
    x1 = min(layout.img_w, layout.area_w - layout.img_x) / layout.img_w
    y1 = min(layout.img_h, layout.area_h - layout.img_y) / layout.img_h
    if x0 <= 1e-4 and y0 <= 1e-4 and x1 >= 1 - 1e-4 and y1 >= 1 - 1e-4:
        return None
    return (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))


def write_cnc(base_path, layout, strokes, title):
    """Write <base>-outline.svg and .dxf in real millimetres.
    The document covers the visible image; origin at its top-left (SVG)
    or bottom-left (DXF)."""
    clip = outline_clip(layout) or (0.0, 0.0, 1.0, 1.0)
    ox, oy = clip[0] * layout.img_w, clip[1] * layout.img_h
    doc_w = (clip[2] - clip[0]) * layout.img_w
    doc_h = (clip[3] - clip[1]) * layout.img_h

    def to_mm(p):
        return (p[0] * layout.img_w - ox, p[1] * layout.img_h - oy)

    # ---- SVG (keeps the Bézier curves)
    parts = []
    for trip, closed in strokes:
        segs = list(_bezier_segments(trip, closed))
        if not segs:
            continue
        d = ['M %.3f %.3f' % to_mm(segs[0][0])]
        for _p0, c1, c2, p1 in segs:
            d.append('C %.3f %.3f %.3f %.3f %.3f %.3f' % (
                to_mm(c1) + to_mm(c2) + to_mm(p1)))
        if closed:
            d.append('Z')
        parts.append(' '.join(d))
    svg_path = base_path + '-outline.svg'
    with open(svg_path, 'w') as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<svg xmlns="http://www.w3.org/2000/svg" '
                'width="%.3fmm" height="%.3fmm" viewBox="0 0 %.3f %.3f">\n'
                '  <title>%s — CNC outline</title>\n'
                '  <g id="outline" fill="none" stroke="#000000" '
                'stroke-width="0.1">\n' % (doc_w, doc_h, doc_w, doc_h,
                                            _xml(title)))
        for d in parts:
            f.write('    <path d="%s"/>\n' % d)
        f.write('  </g>\n</svg>\n')

    # ---- DXF (R12 polylines, mm, Y up)
    def pair(code, value):
        return '%d\n%s\n' % (code, value)
    out = [pair(0, 'SECTION'), pair(2, 'HEADER'),
           pair(9, '$ACADVER'), pair(1, 'AC1009'),
           pair(9, '$INSUNITS'), pair(70, 4),          # millimetres
           pair(9, '$MEASUREMENT'), pair(70, 1),
           pair(9, '$EXTMIN'), pair(10, '0.0'), pair(20, '0.0'),
           pair(9, '$EXTMAX'), pair(10, '%.3f' % doc_w),
           pair(20, '%.3f' % doc_h),
           pair(0, 'ENDSEC'),
           pair(0, 'SECTION'), pair(2, 'TABLES'),
           pair(0, 'TABLE'), pair(2, 'LAYER'), pair(70, 1),
           pair(0, 'LAYER'), pair(2, 'OUTLINE'), pair(70, 0),
           pair(62, 7), pair(6, 'CONTINUOUS'),
           pair(0, 'ENDTAB'), pair(0, 'ENDSEC'),
           pair(0, 'SECTION'), pair(2, 'ENTITIES')]
    polylines = 0
    for trip, closed in strokes:
        segs = list(_bezier_segments(trip, closed))
        if not segs:
            continue
        pts = [to_mm(segs[0][0])]
        for seg in segs:
            pts.extend(_flatten(seg, 0.1, to_mm))
        if closed and len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-6:
            pts.pop()
        out += [pair(0, 'POLYLINE'), pair(8, 'OUTLINE'), pair(66, 1),
                pair(10, '0.0'), pair(20, '0.0'), pair(30, '0.0'),
                pair(70, 1 if closed else 0)]
        for x, y in pts:
            out += [pair(0, 'VERTEX'), pair(8, 'OUTLINE'),
                    pair(10, '%.4f' % x), pair(20, '%.4f' % (doc_h - y)),
                    pair(30, '0.0')]
        out.append(pair(0, 'SEQEND'))
        polylines += 1
    out += [pair(0, 'ENDSEC'), pair(0, 'EOF')]
    dxf_path = base_path + '-outline.dxf'
    with open(dxf_path, 'w') as f:
        f.write(''.join(out))
    return svg_path, dxf_path, polylines, doc_w, doc_h


def _xml(t):
    return (t.replace('&', '&amp;').replace('<', '&lt;')
             .replace('>', '&gt;'))


def draw_outline(ctx, layout, strokes, line_w):
    """Draw outline strokes; ctx is in poster space (pt, origin = poster
    top-left)."""
    if not strokes:
        return
    ctx.save()
    def P(p):
        return (mm(layout.img_x + p[0] * layout.img_w),
                mm(layout.img_y + p[1] * layout.img_h))
    for trip, closed in strokes:
        segs = list(_bezier_segments(trip, closed))
        if not segs:
            continue
        ctx.move_to(*P(segs[0][0]))
        for _p0, c1, c2, p1 in segs:
            ctx.curve_to(*(P(c1) + P(c2) + P(p1)))
        if closed:
            ctx.close_path()
    ctx.set_source_rgba(0.0, 0.75, 0.2, 0.95)
    ctx.set_line_width(line_w)
    ctx.set_dash([line_w * 4, line_w * 2])
    ctx.stroke()
    ctx.restore()


def mm(v):
    return v * PT_PER_MM


def _text(ctx, x, y, s, size=6.5, align='left', grey=0.35, bold=False):
    ctx.save()
    ctx.select_font_face('Sans', cairo.FONT_SLANT_NORMAL,
                         cairo.FONT_WEIGHT_BOLD if bold
                         else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    ext = ctx.text_extents(s)
    if align == 'center':
        x -= ext.width / 2 + ext.x_bearing
    elif align == 'right':
        x -= ext.width + ext.x_bearing
    ctx.set_source_rgb(grey, grey, grey)
    ctx.move_to(x, y)
    ctx.show_text(s)
    ctx.restore()


def draw_overview(ctx, layout, src, title):
    """Page 0: the whole image with the sheet grid over it."""
    pw, ph = mm(layout.page_w), mm(layout.page_h)
    m = mm(15)
    box_w, box_h = pw - 2 * m, ph - 2 * m - mm(30)
    s = min(box_w / mm(layout.area_w), box_h / mm(layout.area_h))
    ox = (pw - mm(layout.area_w) * s) / 2
    oy = m + mm(22)

    _text(ctx, m, m + 4, 'Poster assembly map', 14, bold=True, grey=0.1)
    _text(ctx, m, m + 18, '%s  —  %d × %d A4 sheets, poster %s.'
          '  Print at 100%% / "Actual size", not "Fit to page".' % (
              title, layout.cols, layout.rows,
              fmt_size(layout.area_w, layout.area_h, layout.unit)),
          7.5, grey=0.25)

    ctx.save()
    # anything beyond the map box is not drawn
    ctx.rectangle(m, oy, box_w, box_h)
    ctx.clip()
    ctx.translate(ox, oy)
    ctx.scale(s, s)
    reg = src.region(0, 0, layout.img_w, layout.img_h, max_px=1600)
    if reg:
        surf, rx, ry, mmpp = reg
        for clip_to_poster, alpha in ((False, 0.25), (True, 1.0)):
            if alpha < 1 and layout.cropped <= 0.005:
                continue
            ctx.save()
            if clip_to_poster:
                ctx.rectangle(0, 0, mm(layout.area_w), mm(layout.area_h))
                ctx.clip()
            ctx.translate(mm(layout.img_x + rx), mm(layout.img_y + ry))
            ctx.scale(mm(mmpp), mm(mmpp))
            ctx.set_source_surface(surf, 0, 0)
            ctx.get_source().set_filter(cairo.FILTER_GOOD)
            ctx.paint_with_alpha(alpha)
            ctx.restore()
    # grid
    lw = 0.8 / s
    for r in range(layout.rows):
        for c in range(layout.cols):
            x, y = c * layout.step_x, r * layout.step_y
            ctx.rectangle(mm(x), mm(y), mm(layout.print_w), mm(layout.print_h))
            ctx.set_source_rgba(0.85, 0.1, 0.1, 0.9)
            ctx.set_line_width(lw)
            ctx.stroke()
            n = layout.number(c, r)
            cx = mm(x + layout.print_w / 2)
            cy = mm(y + layout.print_h / 2)
            # label in device space so text size stays readable
            dx, dy = ctx.user_to_device(cx, cy)
            ctx.save()
            ctx.identity_matrix()
            if n is None:
                # blank sheet: grey it out, it won't be printed
                ctx.restore()
                ctx.save()
                ox0, oy0, ox1, oy1 = layout.owned(c, r)
                ctx.rectangle(mm(ox0), mm(oy0), mm(ox1 - ox0), mm(oy1 - oy0))
                ctx.set_source_rgba(0.5, 0.5, 0.5, 0.25)
                ctx.fill()
                dx, dy = ctx.user_to_device(cx, cy)
                ctx.identity_matrix()
                _text(ctx, dx, dy + 3, 'skip', 8, align='center', grey=0.4)
                ctx.restore()
                continue
            ctx.arc(dx, dy, 9, 0, 2 * math.pi)
            ctx.set_source_rgba(1, 1, 1, 0.85)
            ctx.fill_preserve()
            ctx.set_source_rgba(0.85, 0.1, 0.1, 0.9)
            ctx.set_line_width(1)
            ctx.stroke()
            _text(ctx, dx, dy + 3.5, str(n), 10, align='center',
                  grey=0.05, bold=True)
            ctx.restore()
    ctx.restore()

    _text(ctx, m, ph - m,
          'Trim the left and top margins off every sheet except those in the '
          'first column / row, then lay each sheet over its neighbour so the '
          'trimmed edge meets the grey overlap ticks.'
          + ('  Greyed sheets are blank and not printed.'
             if layout.skip else ''), 6.5)


def draw_sheet(ctx, layout, src, col, row, title):
    pw, ph = mm(layout.page_w), mm(layout.page_h)
    m = layout.margin
    # poster-space window this sheet prints
    wx0, wy0 = col * layout.step_x, row * layout.step_y
    wx1, wy1 = wx0 + layout.print_w, wy0 + layout.print_h

    # image part
    ix0 = max(wx0, layout.img_x) - layout.img_x
    iy0 = max(wy0, layout.img_y) - layout.img_y
    ix1 = min(wx1, layout.img_x + layout.img_w) - layout.img_x
    iy1 = min(wy1, layout.img_y + layout.img_h) - layout.img_y
    if ix1 > ix0 and iy1 > iy0:
        reg = src.region(ix0, iy0, ix1, iy1)
        if reg:
            surf, rx, ry, mmpp = reg
            ctx.save()
            # clip to the printable area and to the image itself
            ctx.rectangle(mm(m), mm(m), mm(layout.print_w), mm(layout.print_h))
            ctx.clip()
            ctx.rectangle(mm(m + layout.img_x - wx0), mm(m + layout.img_y - wy0),
                          mm(layout.img_w), mm(layout.img_h))
            ctx.clip()
            ctx.translate(mm(m + layout.img_x + rx - wx0),
                          mm(m + layout.img_y + ry - wy0))
            ctx.scale(mm(mmpp), mm(mmpp))
            ctx.set_source_surface(surf, 0, 0)
            ctx.get_source().set_filter(cairo.FILTER_GOOD)
            ctx.paint()
            ctx.restore()

    # crop marks at the printable-area corners (in the margin only)
    x0, y0 = mm(m), mm(m)
    x1, y1 = mm(m + layout.print_w), mm(m + layout.print_h)
    tick = min(mm(m) - 1.5, mm(6))
    gap = 1.5
    if tick > 1:
        ctx.set_source_rgb(0, 0, 0)
        ctx.set_line_width(0.4)
        for x in (x0, x1):
            ctx.move_to(x, y0 - gap); ctx.line_to(x, y0 - gap - tick)
            ctx.move_to(x, y1 + gap); ctx.line_to(x, y1 + gap + tick)
        for y in (y0, y1):
            ctx.move_to(x0 - gap, y); ctx.line_to(x0 - gap - tick, y)
            ctx.move_to(x1 + gap, y); ctx.line_to(x1 + gap + tick, y)
        ctx.stroke()

        # overlap guides: where the next sheet's trimmed edge should land
        ov = mm(layout.overlap)
        if layout.overlap > 0:
            ctx.set_source_rgb(0.45, 0.45, 0.45)
            ctx.set_line_width(0.4)
            ctx.set_dash([1.5, 1.2])
            if col < layout.cols - 1:
                for ya, yb in ((y0 - gap, y0 - gap - tick),
                               (y1 + gap, y1 + gap + tick)):
                    ctx.move_to(x1 - ov, ya); ctx.line_to(x1 - ov, yb)
            if row < layout.rows - 1:
                for xa, xb in ((x0 - gap, x0 - gap - tick),
                               (x1 + gap, x1 + gap + tick)):
                    ctx.move_to(xa, y1 - ov); ctx.line_to(xb, y1 - ov)
            ctx.stroke()
            ctx.set_dash([])

    # label
    if m >= 4:
        n = layout.number(col, row)
        fs = min(6.5, mm(m) * 0.45)
        base = ph - mm(m) / 2 + fs / 3
        _text(ctx, mm(m) + 8, base,
              'Sheet %d of %d  ·  row %d, column %d' % (
                  n, layout.printed, row + 1, col + 1), fs, bold=True,
              grey=0.2)
        hint = []
        if col > 0:
            hint.append('trim left edge')
        if row > 0:
            hint.append('trim top edge')
        right = pw - mm(m) - 8
        if col < layout.cols - 1 and layout.overlap > 0:
            right -= mm(layout.overlap)   # stay clear of the overlap tick
        _text(ctx, right, base,
              (', '.join(hint) + '  ·  ' if hint else '') + title, fs,
              align='right')


def render(target_ctx_factory, layout, src, title, overview):
    """Draw all pages. target_ctx_factory(page_index) -> (ctx, finish_fn)."""
    pages = []
    if overview:
        pages.append(('overview', None, None))
    for r in range(layout.rows):
        for c in range(layout.cols):
            if (c, r) not in layout.skip:
                pages.append(('sheet', c, r))
    return pages


def draw_page(ctx, page, layout, src, title):
    kind, c, r = page
    if kind == 'overview':
        draw_overview(ctx, layout, src, title)
    else:
        draw_sheet(ctx, layout, src, c, r, title)


def write_pdf(path, layout, src, title, overview):
    pages = render(None, layout, src, title, overview)
    w, h = mm(layout.page_w), mm(layout.page_h)
    surface = cairo.PDFSurface(path, w, h)
    surface.set_metadata(cairo.PDF_METADATA_TITLE, title + ' — A4 poster')
    surface.set_metadata(cairo.PDF_METADATA_CREATOR, 'GIMP A4 Poster Print')
    ctx = cairo.Context(surface)
    try:
        for i, page in enumerate(pages):
            Gimp.progress_set_text('Rendering page %d of %d'
                                   % (i + 1, len(pages)))
            Gimp.progress_update(i / float(len(pages)))
            draw_page(ctx, page, layout, src, title)
            ctx.show_page()
        surface.finish()
    except Exception:
        surface.finish()
        try:
            os.remove(path)        # don't leave a half-written PDF behind
        except OSError:
            pass
        raise
    Gimp.progress_update(1.0)
    return len(pages)


def print_now(layout, src, title, overview):
    """Send the pages to the GTK print dialog. Returns True if printed."""
    pages = render(None, layout, src, title, overview)
    op = Gtk.PrintOperation()
    op.set_job_name(title + ' (A4 poster)')
    op.set_n_pages(len(pages))
    op.set_use_full_page(True)
    op.set_unit(Gtk.Unit.POINTS)
    setup = Gtk.PageSetup()
    setup.set_paper_size(Gtk.PaperSize.new(Gtk.PAPER_NAME_A4))
    setup.set_orientation(Gtk.PageOrientation.PORTRAIT
                          if layout.orientation == 'portrait'
                          else Gtk.PageOrientation.LANDSCAPE)
    op.set_default_page_setup(setup)
    settings = Gtk.PrintSettings()
    settings.set_scale(100.0)
    op.set_print_settings(settings)

    def on_draw(operation, context, page_nr):
        draw_page(context.get_cairo_context(), pages[page_nr], layout, src,
                  title)

    op.connect('draw-page', on_draw)
    res = op.run(Gtk.PrintOperationAction.PRINT_DIALOG, None)
    return res == Gtk.PrintOperationResult.APPLY


# --------------------------------------------------------------------------
# Plug-in plumbing
# --------------------------------------------------------------------------

def _choice(*items):
    ch = Gimp.Choice.new()
    for i, (nick, label) in enumerate(items):
        ch.add(nick, i, label, '')
    return ch


def default_pdf_path(image):
    f = image.get_file() or image.get_imported_file() or image.get_exported_file()
    if f and f.get_path():
        base = os.path.splitext(f.get_path())[0]
    else:
        pics = (GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
                or os.path.expanduser('~'))
        base = os.path.join(pics, 'untitled')
    return base + '-A4-poster.pdf'


def image_title(image):
    f = image.get_file() or image.get_imported_file()
    if f and f.get_basename():
        return f.get_basename()
    return image.get_name() or 'Untitled'


class A4PosterPrint(Gimp.PlugIn):

    def do_query_procedures(self):
        return [PROC_NAME]

    def do_set_i18n(self, name):
        return False

    def do_create_procedure(self, name):
        proc = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN,
                                       self.run, None)
        proc.set_image_types('*')
        proc.set_sensitivity_mask(Gimp.ProcedureSensitivityMask.DRAWABLE |
                                  Gimp.ProcedureSensitivityMask.DRAWABLES |
                                  Gimp.ProcedureSensitivityMask.NO_DRAWABLES)
        proc.set_menu_label('Print as A4 _Poster…')
        proc.add_menu_path('<Image>/File')
        proc.set_documentation(
            'Print the image enlarged across several A4 sheets',
            'Scales the image to poster size, splits it over a grid of A4 '
            'sheets with crop marks and overlap guides, and writes a '
            'multi-page PDF and/or opens the print dialog.',
            name)
        proc.set_attribution('Daz Hughes', 'Daz Hughes',
                             '2026 (v%s)' % __version__)

        rw = GObject.ParamFlags.READWRITE
        proc.add_choice_argument(
            'size-mode', 'Size by', 'How the poster size is chosen',
            _choice(('wide', 'Sheets across (rows follow)'),
                    ('high', 'Sheets down (columns follow)'),
                    ('grid', 'Fit inside columns × rows'),
                    ('width', 'Poster width in mm')),
            'wide', rw)
        proc.add_int_argument('columns', 'Columns (sheets across)', None,
                              1, 20, 2, rw)
        proc.add_int_argument('rows', 'Rows (sheets down)', None,
                              1, 20, 2, rw)
        proc.add_choice_argument(
            'units', 'Units',
            'Unit for poster width, margin and overlap',
            _choice(('mm', 'Millimetres (mm)'),
                    ('cm', 'Centimetres (cm)'),
                    ('m', 'Metres (m)'),
                    ('in', 'Inches (in)'),
                    ('ft', 'Feet (ft)')),
            'mm', rw)
        proc.add_double_argument('poster-width', 'Poster width',
                                 'Image width on the wall, in the chosen unit',
                                 0.01, 100000.0, 600.0, rw)
        proc.add_boolean_argument('fill', 'Fill all sheets (crop edges)',
                                  'Enlarge the image until it covers the '
                                  'whole sheet grid, cropping what spills '
                                  'over', False, rw)
        proc.add_double_argument('zoom', 'Zoom (%)',
                                 'Scale the image on the fixed sheet grid; '
                                 'over 100 crops the edges',
                                 10.0, 1000.0, 100.0, rw)
        proc.add_double_argument('pan-x', 'Horizontal position',
                                 '-100 = keep left edge, 0 = centre, '
                                 '100 = keep right edge',
                                 -100.0, 100.0, 0.0, rw)
        proc.add_double_argument('pan-y', 'Vertical position',
                                 '-100 = keep top edge, 0 = centre, '
                                 '100 = keep bottom edge',
                                 -100.0, 100.0, 0.0, rw)
        proc.add_choice_argument(
            'skip-blank', 'Blank sheets',
            'Detect sheets with nothing to print and leave them out',
            _choice(('white', 'Skip if empty or plain white'),
                    ('outside', 'Skip only if the image misses them'),
                    ('off', 'Print every sheet')),
            'white', rw)
        proc.add_choice_argument(
            'orientation', 'Sheet orientation', None,
            _choice(('auto', 'Automatic (fewest sheets)'),
                    ('portrait', 'Portrait'),
                    ('landscape', 'Landscape')),
            'auto', rw)
        proc.add_double_argument('margin', 'Margin',
                                 'Blank border, in the chosen unit — most '
                                 'printers need at least 5 mm (0.2 in)',
                                 0.0, 1000.0, 8.0, rw)
        proc.add_double_argument('overlap', 'Overlap',
                                 'Image repeated on neighbouring sheets, for '
                                 'gluing, in the chosen unit',
                                 0.0, 1000.0, 8.0, rw)
        proc.add_int_argument('dpi', 'Print resolution (dpi)',
                              'Resample tiles to this resolution '
                              '(0 = keep original pixels)',
                              0, 600, 200, rw)
        proc.add_boolean_argument('overview', 'Add assembly map page', None,
                                  True, rw)
        proc.add_choice_argument(
            'output', 'Output',
            None,
            _choice(('pdf', 'Save PDF'),
                    ('print', 'Print now'),
                    ('both', 'Save PDF and print')),
            'pdf', rw)
        proc.add_file_argument('pdf-file', 'PDF file',
                               'Where to save (blank = next to the image)',
                               Gimp.FileChooserAction.SAVE, True, None, rw)
        proc.add_boolean_argument('open-pdf', 'Open PDF when done', None,
                                  True, rw)
        proc.add_boolean_argument('cnc-export',
                                  'Export CNC outline (SVG + DXF)',
                                  'Trace the outline of the image and save it '
                                  'as cut paths at poster size, next to the '
                                  'PDF', False, rw)
        proc.add_choice_argument(
            'cnc-source', 'Outline of',
            None,
            _choice(('auto', 'Subject (transparency or plain background)'),
                    ('selection', 'Current selection')),
            'auto', rw)
        proc.add_double_argument('cnc-tolerance', 'Background tolerance (%)',
                                 'How different from the corner colour a '
                                 'pixel must be to count as the subject',
                                 0.0, 100.0, 15.0, rw)
        proc.add_double_argument('cnc-offset', 'Outline offset',
                                 'Extra border around the subject, in the '
                                 'chosen unit', 0.0, 1000.0, 0.0, rw)
        return proc

    # ---------------------------------------------------------------- run
    def run(self, procedure, run_mode, image, drawables, config, data):
        if cairo is None:
            return self.fail(procedure,
                             'A4 Poster Print needs pycairo (the Python '
                             'bindings for cairo), which this GIMP build '
                             'does not include. On Linux install your '
                             'distribution\'s python3-cairo / python-cairo '
                             'package, or use the GIMP Flatpak.')
        px_w, px_h = image.get_width(), image.get_height()

        if run_mode == Gimp.RunMode.INTERACTIVE:
            if not self.dialog(procedure, config, image, px_w, px_h):
                return procedure.new_return_values(Gimp.PDBStatusType.CANCEL,
                                                   GLib.Error())

        try:
            layout = layout_from_config(config, px_w, px_h)
        except ValueError as e:
            return self.fail(procedure, str(e))

        output = config.get_property('output')
        pdf_file = config.get_property('pdf-file')
        pdf_path = (pdf_file.get_path() if pdf_file and pdf_file.get_path()
                    else default_pdf_path(image))
        if not pdf_path.lower().endswith('.pdf'):
            pdf_path += '.pdf'
        title = image_title(image)
        overview = config.get_property('overview')

        Gimp.progress_init('A4 poster: %d × %d sheets' % (layout.cols,
                                                         layout.rows))
        detector = BlankDetector(image)
        try:
            layout.skip = detector.find(layout,
                                        config.get_property('skip-blank'))
        finally:
            detector.close()
        src = TileSource(image, layout, config.get_property('dpi'))
        try:
            if output in ('pdf', 'both'):
                n = write_pdf(pdf_path, layout, src, title, overview)
                if (run_mode == Gimp.RunMode.INTERACTIVE
                        and config.get_property('open-pdf')):
                    try:
                        Gio.AppInfo.launch_default_for_uri(
                            Gio.File.new_for_path(pdf_path).get_uri(), None)
                    except GLib.Error:
                        pass
                Gimp.message('A4 poster saved: %s\n%d pages — %s\n\n'
                             'Print at 100%% / "Actual size".' % (
                                 pdf_path, n, describe(layout, px_w)))
            if output in ('print', 'both'):
                print_now(layout, src, title, overview)
            if config.get_property('cnc-export'):
                Gimp.progress_set_text('Tracing outline for CNC')
                tracer = OutlineTracer(image)
                try:
                    strokes = cnc_trace(tracer, config, layout,
                                        outline_clip(layout))
                finally:
                    tracer.close()
                if not strokes:
                    Gimp.message('CNC outline: nothing to trace. Try a higher '
                                 'background tolerance, or make a selection '
                                 'and choose "Current selection".')
                else:
                    svg, dxf, n, dw, dh = write_cnc(pdf_path[:-4], layout,
                                                    strokes, title)
                    Gimp.message('CNC outline saved (%d closed path%s, %s):\n'
                                 '%s\n%s' % (n, '' if n == 1 else 's',
                                             fmt_size(dw, dh, layout.unit),
                                             svg, dxf))
        except Exception as e:  # report rather than crash the plug-in
            return self.fail(procedure, 'Poster failed: %s' % e)
        finally:
            src.close()

        return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS,
                                           GLib.Error())

    def fail(self, procedure, msg):
        return procedure.new_return_values(
            Gimp.PDBStatusType.EXECUTION_ERROR,
            GLib.Error.new_literal(GLib.quark_from_string('a4-poster'), msg, 0))

    # ------------------------------------------------------------- dialog
    def dialog(self, procedure, config, image, px_w, px_h):
        GimpUi.init(PROC_NAME)
        dlg = GimpUi.ProcedureDialog.new(procedure, config,
                                         'Print as A4 Poster')
        props = ['units', 'size-mode', 'columns', 'rows', 'poster-width',
                 'fill', 'zoom', 'pan-x', 'pan-y', 'orientation',
                 'skip-blank', 'margin', 'overlap', 'dpi', 'overview',
                 'output', 'pdf-file', 'open-pdf',
                 'cnc-export', 'cnc-source', 'cnc-tolerance', 'cnc-offset']
        dlg.fill(props)

        # Move the generated settings into a left column, preview on the right
        content = dlg.get_content_area()
        settings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                               spacing=6)
        # Move each setting's row (but not the button rows) into the column
        rows = []
        for prop in props:
            w = dlg.get_widget(prop, GObject.TYPE_NONE)
            while w is not None and w.get_parent() is not content:
                w = w.get_parent()
            if w is not None and w not in rows:
                rows.append(w)
        for w in content.get_children():       # keep the dialog's order
            if w in rows:
                content.remove(w)
                settings_box.pack_start(w, False, False, 0)

        summary = Gtk.Label(xalign=0)
        summary.set_margin_top(6)
        summary.set_margin_bottom(6)
        summary.set_margin_start(6)
        summary.set_selectable(True)
        frame = Gtk.Frame(label='Result')
        frame.add(summary)
        settings_box.pack_start(frame, False, False, 6)

        # ---- preview
        title = image_title(image)
        psrc = PreviewSource(image)
        detector = BlankDetector(image)
        pv_tracer = {'t': None}            # created on first use (slowish)
        state = {'page': 0, 'layout': None, 'pages': []}

        area = Gtk.DrawingArea()
        area.set_size_request(420, 460)
        page_label = Gtk.Label()
        prev_btn = Gtk.Button.new_from_icon_name('go-previous',
                                                 Gtk.IconSize.BUTTON)
        next_btn = Gtk.Button.new_from_icon_name('go-next',
                                                 Gtk.IconSize.BUTTON)
        nav = Gtk.Box(spacing=6)
        nav.pack_start(prev_btn, False, False, 0)
        nav.set_center_widget(page_label)
        nav.pack_end(next_btn, False, False, 0)

        pv_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        pv_box.pack_start(area, True, True, 0)
        pv_box.pack_start(nav, False, False, 0)
        pv_frame = Gtk.Frame(label='Preview')
        pv_box.set_margin_start(6); pv_box.set_margin_end(6)
        pv_box.set_margin_bottom(6)
        pv_frame.add(pv_box)

        hbox = Gtk.Box(spacing=12)
        hbox.pack_start(settings_box, False, False, 0)
        hbox.pack_start(pv_frame, True, True, 0)
        content.pack_start(hbox, True, True, 0)
        content.reorder_child(hbox, 0)
        hbox.show_all()

        def on_draw(widget, ctx):
            alloc_w = widget.get_allocated_width()
            alloc_h = widget.get_allocated_height()
            ctx.set_source_rgb(0.42, 0.42, 0.44)
            ctx.paint()
            layout = state['layout']
            if layout is None:
                return False
            pw, ph = mm(layout.page_w), mm(layout.page_h)
            k = min((alloc_w - 24) / pw, (alloc_h - 24) / ph)
            ox = (alloc_w - pw * k) / 2
            oy = (alloc_h - ph * k) / 2
            # paper + shadow
            ctx.set_source_rgba(0, 0, 0, 0.35)
            ctx.rectangle(ox + 3, oy + 3, pw * k, ph * k)
            ctx.fill()
            ctx.set_source_rgb(1, 1, 1)
            ctx.rectangle(ox, oy, pw * k, ph * k)
            ctx.fill()
            ctx.save()
            ctx.translate(ox, oy)
            ctx.scale(k, k)
            ctx.rectangle(0, 0, pw, ph)
            ctx.clip()
            page = state['pages'][state['page']]
            draw_page(ctx, page, layout, psrc, title)
            if state.get('outline'):
                ctx.save()
                if page[0] == 'overview':
                    _k, _ox, _oy, s2, gx, gy = page_geometry()
                    m15 = mm(15)
                    ctx.rectangle(m15, gy, pw - 2 * m15, ph - 2 * m15 - mm(30))
                    ctx.clip()
                    ctx.translate(gx, gy)
                    ctx.scale(s2, s2)
                    line_w = 1.2 / (k * s2)
                else:
                    _kind, c, r = page
                    mg = layout.margin
                    ctx.rectangle(mm(mg), mm(mg), mm(layout.print_w),
                                  mm(layout.print_h))
                    ctx.clip()
                    ctx.translate(mm(mg - c * layout.step_x),
                                  mm(mg - r * layout.step_y))
                    line_w = 1.2 / k
                ctx.rectangle(0, 0, mm(layout.area_w), mm(layout.area_h))
                ctx.clip()
                draw_outline(ctx, layout, state['outline'], line_w)
                ctx.restore()
            ctx.restore()
            return False

        def update_nav():
            pages = state['pages']
            n = len(pages)
            i = state['page']
            kind, c, r = pages[i]
            if kind == 'overview':
                txt = 'Assembly map'
                if not config.get_property('overview'):
                    txt += ' (not printed)'
            else:
                layout = state['layout']
                txt = 'Sheet %d of %d  (row %d, col %d)' % (
                    layout.number(c, r), layout.printed, r + 1, c + 1)
            page_label.set_text(txt)
            prev_btn.set_sensitive(i > 0)
            next_btn.set_sensitive(i < n - 1)
            area.queue_draw()

        def step(_btn, d):
            state['page'] = max(0, min(len(state['pages']) - 1,
                                       state['page'] + d))
            update_nav()

        def page_geometry():
            """Widget px -> page pt transform, plus map-grid transform."""
            layout = state['layout']
            alloc_w, alloc_h = area.get_allocated_width(), \
                area.get_allocated_height()
            pw, ph = mm(layout.page_w), mm(layout.page_h)
            k = min((alloc_w - 24) / pw, (alloc_h - 24) / ph)
            ox, oy = (alloc_w - pw * k) / 2, (alloc_h - ph * k) / 2
            m = mm(15)
            box_w, box_h = pw - 2 * m, ph - 2 * m - mm(30)
            s2 = min(box_w / mm(layout.area_w), box_h / mm(layout.area_h))
            gx = (pw - mm(layout.area_w) * s2) / 2
            gy = m + mm(22)
            return k, ox, oy, s2, gx, gy

        def on_map():
            return state['pages'][state['page']][0] == 'overview'

        def mm_per_widget_px():
            k, _ox, _oy, s2, _gx, _gy = page_geometry()
            return 1.0 / (k * (s2 if on_map() else 1.0) * PT_PER_MM)

        drag = {'x': 0, 'y': 0, 'moved': False, 'down': False}

        def on_press(_w, event):
            if state['layout'] is None or event.button != 1:
                return False
            drag.update(x=event.x, y=event.y, moved=False, down=True)
            return True

        def on_motion(_w, event):
            layout = state['layout']
            if not drag['down'] or layout is None:
                return False
            dx, dy = event.x - drag['x'], event.y - drag['y']
            if not drag['moved'] and abs(dx) + abs(dy) < 4:
                return True
            drag['moved'] = True
            drag['x'], drag['y'] = event.x, event.y
            f = mm_per_widget_px()
            for prop, d_mm, room in (
                    ('pan-x', dx * f, layout.area_w - layout.img_w),
                    ('pan-y', dy * f, layout.area_h - layout.img_h)):
                if abs(room) < 0.5:
                    continue          # image exactly fits: nothing to move
                v = config.get_property(prop) + d_mm * 2.0 / room * 100.0
                config.set_property(prop, max(-100.0, min(100.0, v)))
            return True

        def on_release(_w, event):
            was_drag = drag['moved']
            drag['down'] = False
            layout = state['layout']
            if was_drag or layout is None or not on_map():
                return True
            # a click on the map opens that sheet
            k, ox, oy, s2, gx, gy = page_geometry()
            px = ((event.x - ox) / k - gx) / s2 / PT_PER_MM
            py = ((event.y - oy) / k - gy) / s2 / PT_PER_MM
            c = int(px // layout.step_x)
            r = int(py // layout.step_y)
            if 0 <= c < layout.cols and 0 <= r < layout.rows:
                page = ('sheet', c, r)
                if page in state['pages']:        # blank sheets have none
                    state['page'] = state['pages'].index(page)
                    update_nav()
            return True

        def on_scroll(_w, event):
            if event.direction == Gdk.ScrollDirection.UP:
                d = 1
            elif event.direction == Gdk.ScrollDirection.DOWN:
                d = -1
            elif event.direction == Gdk.ScrollDirection.SMOOTH:
                ok_, _sx, sy = event.get_scroll_deltas()
                d = -sy if ok_ else 0
            else:
                return False
            if d:
                z = config.get_property('zoom') * (1.05 ** d)
                config.set_property('zoom', max(10.0, min(1000.0, round(z, 1))))
            return True

        area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK |
                        Gdk.EventMask.SCROLL_MASK |
                        Gdk.EventMask.SMOOTH_SCROLL_MASK)
        area.connect('draw', on_draw)
        area.connect('button-press-event', on_press)
        area.connect('motion-notify-event', on_motion)
        area.connect('button-release-event', on_release)
        area.connect('scroll-event', on_scroll)
        area.set_tooltip_text('Drag to move the image, scroll to zoom. '
                              'Click a sheet on the map to see it.')
        prev_btn.connect('clicked', step, -1)
        next_btn.connect('clicked', step, 1)

        LENGTHS = (('poster-width', 'Poster width'),
                   ('margin', 'Margin'), ('overlap', 'Overlap'),
                   ('cnc-offset', 'Outline offset'))
        unit_state = {'unit': config.get_property('units'), 'busy': False}

        def relabel(unit):
            _f, label, digits, step = UNITS[unit]
            for prop, nick in LENGTHS:
                w = dlg.get_widget(prop, GObject.TYPE_NONE)
                if w is None:
                    continue
                text = '%s (%s)' % (nick, label)
                if hasattr(w, 'set_text'):
                    w.set_text(text)
                elif hasattr(w, 'set_label'):
                    w.set_label(text)
                if hasattr(w, 'set_digits'):
                    w.set_digits(digits)
                if hasattr(w, 'set_increments'):
                    w.set_increments(step, step * 10)

        def on_unit_change():
            new = config.get_property('units')
            old = unit_state['unit']
            if new == old:
                return
            k = UNITS[old][0] / UNITS[new][0]
            unit_state['busy'] = True
            try:
                for prop, _nick in LENGTHS:
                    v = round(config.get_property(prop) * k, UNITS[new][2])
                    config.set_property(prop, v)
            finally:
                unit_state['busy'] = False
            unit_state['unit'] = new
            relabel(new)

        relabel(unit_state['unit'])

        def refresh(*_):
            if unit_state['busy']:
                return
            on_unit_change()
            mode = config.get_property('size-mode')
            dlg.set_sensitive('columns', mode in ('wide', 'grid'),
                              None, None, False)
            dlg.set_sensitive('rows', mode in ('high', 'grid'),
                              None, None, False)
            dlg.set_sensitive('poster-width', mode == 'width',
                              None, None, False)
            out = config.get_property('output')
            dlg.set_sensitive('pdf-file', out != 'print', None, None, False)
            dlg.set_sensitive('open-pdf', out != 'print', None, None, False)
            cnc = config.get_property('cnc-export')
            for prop in ('cnc-source', 'cnc-tolerance', 'cnc-offset'):
                dlg.set_sensitive(prop, cnc, None, None, False)
            try:
                layout = layout_from_config(config, px_w, px_h)
            except ValueError as e:
                summary.set_text('⚠ ' + str(e))
                state['layout'] = None
                page_label.set_text('')
                area.queue_draw()
                return
            layout.skip = detector.find(layout,
                                        config.get_property('skip-blank'))
            text = describe(layout, px_w)
            state['outline'] = None
            if config.get_property('cnc-export'):
                if pv_tracer['t'] is None:
                    pv_tracer['t'] = OutlineTracer(image, max_px=900)
                outline = cnc_trace(pv_tracer['t'], config, layout)
                state['outline'] = outline
                text += ('\nCNC outline: %d path%s (green, dashed)' % (
                    len(outline), '' if len(outline) == 1 else 's')
                    if outline else '\nCNC outline: nothing found to trace')
            summary.set_text(text)
            psrc.layout = layout
            state['layout'] = layout
            # preview always offers the map first, printed or not
            state['pages'] = render(None, layout, psrc, title, True)
            state['page'] = min(state['page'], len(state['pages']) - 1)
            update_nav()

        config.connect('notify', refresh)
        refresh()
        try:
            ok = dlg.run()
        finally:
            dlg.destroy()
            detector.close()
            if pv_tracer['t'] is not None:
                pv_tracer['t'].close()
        return ok


Gimp.main(A4PosterPrint.__gtype__, sys.argv)
