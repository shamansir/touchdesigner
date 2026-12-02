"""Tracker view of the Trigger Machine -- embedded in the component as the
`tracker_view` DAT; the `machine` DAT feeds it every frame, and the component's
viewer shows it.

One step per cue row with a time, in time order: index, time, event (#id or
address) and, on the current step only, the value now. Vertical flow (rows,
like a music tracker) or horizontal (columns).

    current   background in the anchor's colour, dark text; the time counts
              up from the step's time, the value cell shows the value now
    passed    dimmed
    ahead     dark background, the anchor's colour as the border
    not ok    red border (passed: dim red)
    ease      a little plot of the easing curve in the event cell

The anchor colour is the Anchor Editor's: hue from the cue index.

The picture (rounded cells, glyphs) is a numpy image, drawn only when the
rows, the current step, the scroll or the size change; the text is four
lists of labels, one per colour (TEXT_COLORS), for one Text TOP each.
Design: SPEC.md. Tests: tests/test_tracker.py.
"""

import colorsys
import math

import numpy as np

FONT = 14
CHAR_W = 8.4            # a Menlo character at FONT, pixels
ROW_H = 26
GAP = 5
PAD = 12                # around the frame
INSET = 10              # inside the frame
HEAD = 40               # title strip
RADIUS = 6
SCROLL_W = 6
COLUMNS = (('index', '#', 56), ('time', 'TIME', 118), ('event', 'EVENT', None),
           ('value', 'VALUE', 132))
H_HEAD_W = 76           # horizontal flow: the column of titles
H_COL_W = 176           # horizontal flow: one step
CURRENT_AT = 1 / 3      # where the current step is kept when the steps scroll
GOLDEN = 0.618033988749895

BG = (0.02, 0.045, 0.06)
CELL = (0.035, 0.075, 0.095)
FRAME = (0.25, 0.8, 0.88)
BAD = (0.95, 0.28, 0.28)
TEXT_COLORS = {'bright': (0.9, 0.97, 1.0), 'dim': (0.36, 0.45, 0.5),
               'dark': (0.03, 0.05, 0.06), 'accent': (1.0, 0.84, 0.12)}
ACCENT = TEXT_COLORS['accent']


def hue_of(index):
    """As anchor_editor.hue_of: the golden ratio spreads neighbours apart."""
    return (index * GOLDEN) % 1.0


def anchor_rgb(index, s=0.65, v=0.95):
    return colorsys.hsv_to_rgb(hue_of(index), s, v)


def clock(t):
    """m:ss.mmm"""
    if t is None:
        return '-:--.---'
    ms = int(round(max(0.0, t) * 1000))
    m, rest = divmod(ms, 60000)
    return f'{m}:{rest // 1000:02d}.{rest % 1000:03d}'


def fit(text, px):
    n = max(0, int(px // CHAR_W))
    if len(text) <= n:
        return text
    return text[:max(0, n - 1)] + '~' if n > 1 else ''


# --- steps -----------------------------------------------------------------------------

class Step:
    __slots__ = ('row', 'index', 'time', 'event', 'ok', 'ease')

    def __init__(self, row, ease):
        self.row, self.index, self.time = row, row.cue.index, row.time
        self.event, self.ok, self.ease = row.cue.event, row.ok, ease


def steps(core, rows):
    """Rows -> [Step]: those with a time in time order (table order breaks
    ties, as the Timeline does), then those without."""
    out = []
    for r in sorted(rows, key=lambda r: (r.time is None, r.time or 0.0, r.cue.index)):
        ease = r.ease
        if ease is None and r.cue.ease.strip():
            ease = core.easing(r.cue.ease)          # a bad row: still show what it asks
        out.append(Step(r, ease))
    return out


# --- layout ----------------------------------------------------------------------------

class Layout:
    """Where everything goes. `cells[i]` is {column: (x0, y0, x1, y1)} for
    the i-th visible step, steps[first + i]."""

    def __init__(self, n, current, flow, w, h):
        self.w, self.h, self.flow = w, h, flow
        self.frame = (PAD, PAD, w - PAD, h - PAD)
        left, right = PAD + INSET, w - PAD - INSET
        top, bottom = PAD + HEAD, h - PAD - INSET
        self.title_y = PAD + HEAD / 2
        self.titles = []                                # (column, x0, y0, x1, y1)
        self.cells = []
        if flow == 'horizontal':
            x0 = left + H_HEAD_W + GAP
            block = len(COLUMNS) * (ROW_H + GAP) + GAP + SCROLL_W
            top = max(top, (top + bottom - block) / 2)          # centred in the space
            ys = [top + k * (ROW_H + GAP) for k in range(len(COLUMNS))]
            self.visible = max(1, int((right - x0 + GAP) // (H_COL_W + GAP)))
            self.first = self._first(n, current)
            for (name, _, _), y in zip(COLUMNS, ys):
                self.titles.append((name, left, y, left + H_HEAD_W, y + ROW_H))
            for i in range(min(self.visible, n - self.first)):
                x = x0 + i * (H_COL_W + GAP)
                self.cells.append({name: (x, y, x + H_COL_W, y + ROW_H)
                                   for (name, _, _), y in zip(COLUMNS, ys)})
            self.track = (x0, ys[-1] + ROW_H + 2 * GAP, right,
                          ys[-1] + ROW_H + 2 * GAP + SCROLL_W)
        else:
            right_rows = right - SCROLL_W - GAP
            fixed = sum(wd for _, _, wd in COLUMNS if wd) + GAP * (len(COLUMNS) - 1)
            event_w = max(80, right_rows - left - fixed)
            xs, x = [], left
            for name, _, wd in COLUMNS:
                wd = wd or event_w
                xs.append((name, x, x + wd))
                x += wd + GAP
            y0 = top + ROW_H + GAP
            self.visible = max(1, int((bottom - y0 + GAP) // (ROW_H + GAP)))
            self.first = self._first(n, current)
            for name, a, b in xs:
                self.titles.append((name, a, top, b, top + ROW_H))
            for i in range(min(self.visible, n - self.first)):
                y = y0 + i * (ROW_H + GAP)
                self.cells.append({name: (a, y, b, y + ROW_H) for name, a, b in xs})
            self.track = (right - SCROLL_W, y0, right, bottom)
        self.n = n

    def _first(self, n, current):
        if n <= self.visible or current is None or current < 0:
            return 0
        return min(max(current - int(self.visible * CURRENT_AT), 0), n - self.visible)

    def key(self):
        return (self.w, self.h, self.flow, self.first, self.visible, self.n)


# --- drawing ---------------------------------------------------------------------------

def rrect(img, x0, y0, x1, y1, r, fill=None, border=None, bw=1.5, alpha=1.0):
    """A rounded rectangle, antialiased: filled and/or outlined."""
    h, w = img.shape[:2]
    ix0, iy0 = max(int(x0) - 1, 0), max(int(y0) - 1, 0)
    ix1, iy1 = min(int(math.ceil(x1)) + 1, w), min(int(math.ceil(y1)) + 1, h)
    if ix1 <= ix0 or iy1 <= iy0:
        return
    X = np.arange(ix0, ix1, dtype=np.float32) + 0.5
    Y = np.arange(iy0, iy1, dtype=np.float32)[:, None] + 0.5
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    r = min(r, hx, hy)
    qx, qy = np.abs(X - cx) - (hx - r), np.abs(Y - cy) - (hy - r)
    d = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r
    reg = img[iy0:iy1, ix0:ix1, :3]
    outer = np.clip(0.5 - d, 0, 1)
    inner = np.clip(0.5 - (d + bw), 0, 1)
    if fill is not None:
        cov = (inner if border is not None else outer) * alpha
        reg += (np.asarray(fill, np.float32) - reg) * cov[..., None]
    if border is not None:
        cov = (outer - inner) * alpha
        reg += (np.asarray(border, np.float32) - reg) * cov[..., None]


def triangle(img, x, cy, size, color):
    """A right-pointing play glyph, its left edge at x."""
    h, w = img.shape[:2]
    for k in range(int(size)):
        half = (size - k) / 2.0
        xx = int(x + k)
        if 0 <= xx < w:
            img[max(0, int(cy - half)):min(h, int(cy + half) + 1), xx, :3] = color


def square(img, x, cy, size, color):
    h, w = img.shape[:2]
    img[max(0, int(cy - size / 2)):min(h, int(cy + size / 2)),
        max(0, int(x)):min(w, int(x + size)), :3] = color


def ease_icon(img, f, x0, y0, x1, y1, color):
    """The curve of easing f over 0..1, in the box, thick enough to read."""
    h, w = img.shape[:2]
    n = int(x1 - x0)
    if n < 3 or f is None:
        return
    try:
        vs = [float(f(i / (n - 1))) for i in range(n)]
    except Exception:
        return
    hgt = y1 - y0
    ys = [y1 - max(-0.35, min(1.35, v)) * hgt for v in vs]
    for i, y in enumerate(ys):
        xx = int(x0) + i
        if not 0 <= xx < w:
            continue
        nxt = ys[i + 1] if i + 1 < n else y
        a, b = int(min(y, nxt)) - 1, int(max(y, nxt)) + 1
        img[max(0, a):min(h, b), xx, :3] = color


EASE_W = 22


def paint(lay, items, current, playing):
    """The image for a layout: float32 RGBA, rows top-down."""
    img = np.empty((lay.h, lay.w, 4), np.float32)
    img[..., :3] = BG
    img[..., 3] = 1.0
    rrect(img, *lay.frame, 14, border=FRAME, bw=2.0, alpha=0.9)
    rrect(img, *lay.frame, 14, border=FRAME, bw=6.0, alpha=0.12)        # glow
    gx = lay.frame[2] - INSET - 210
    if playing:
        triangle(img, gx, lay.title_y, 14, ACCENT)
    else:
        square(img, gx, lay.title_y, 12, FRAME)

    for i, cells in enumerate(lay.cells):
        k = lay.first + i
        s = items[k]
        is_cur = k == current
        passed = current is not None and k < current
        col = anchor_rgb(s.index)
        if is_cur:
            for name, rect in cells.items():
                rrect(img, *rect, RADIUS + 3, border=col, bw=5.0, alpha=0.25)   # glow
                rrect(img, *rect, RADIUS, fill=col, border=col)
            x0, y0, x1, y1 = cells['index']
            triangle(img, x0 + 9, (y0 + y1) / 2, 11, TEXT_COLORS['dark'])
        else:
            edge = (BAD if not s.ok else col)
            a = 0.35 if passed else 1.0
            for name, rect in cells.items():
                rrect(img, *rect, RADIUS, fill=CELL, border=edge,
                      alpha=a * (0.35 if name == 'value' else 1.0))
        if s.ease is not None:
            x0, y0, x1, y1 = cells['event']
            ease_icon(img, s.ease, x1 - EASE_W - 6, y0 + 7, x1 - 6, y1 - 7,
                      TEXT_COLORS['dark'] if is_cur
                      else tuple(c * (0.45 if passed else 1.0) for c in col))

    if lay.n > lay.visible:                                      # scrollbar
        x0, y0, x1, y1 = lay.track
        rrect(img, x0, y0, x1, y1, SCROLL_W / 2, fill=CELL)
        if lay.flow == 'horizontal':
            span = x1 - x0
            a = x0 + span * lay.first / lay.n
            rrect(img, a, y0, a + max(span * lay.visible / lay.n, 12), y1, SCROLL_W / 2,
                  fill=ACCENT)
        else:
            span = y1 - y0
            a = y0 + span * lay.first / lay.n
            rrect(img, x0, a, x1, a + max(span * lay.visible / lay.n, 12), SCROLL_W / 2,
                  fill=ACCENT)
    return img


def labels(lay, items, current, t, value, title, duration):
    """{colour: [(x, y from top, text)]} -- one list per Text TOP."""
    out = {k: [] for k in TEXT_COLORS}
    out['accent'].append((lay.frame[0] + INSET + 4, lay.title_y, title))
    out['accent'].append((lay.frame[2] - INSET - 186, lay.title_y,
                          f'{clock(t)} / {clock(duration)}'))
    names = {name: label for name, label, _ in COLUMNS}
    for name, x0, y0, x1, y1 in lay.titles:
        text = names[name]
        x = (x0 + x1) / 2 - len(text) * CHAR_W / 2 if lay.flow != 'horizontal' else x0 + 6
        out['accent'].append((x, (y0 + y1) / 2, text))
    for i, cells in enumerate(lay.cells):
        k = lay.first + i
        s = items[k]
        is_cur = k == current
        passed = current is not None and k < current
        cls = 'dark' if is_cur else ('dim' if passed or not s.ok else 'bright')
        texts = {'index': str(s.index),
                 'time': clock(t if is_cur else s.time),
                 'event': s.event,
                 'value': value if is_cur else ''}
        for name, (x0, y0, x1, y1) in cells.items():
            room = x1 - x0 - 12 - (EASE_W + 8 if name == 'event' and s.ease else 0) \
                - (14 if name == 'index' and is_cur else 0)
            text = fit(texts[name], room)
            if not text:
                continue
            if name == 'event':
                x = x0 + 10
            else:
                x = (x0 + x1) / 2 - len(text) * CHAR_W / 2 + (5 if name == 'index' and is_cur
                                                              else 0)
            out[cls].append((x, (y0 + y1) / 2, text))
    return out


# --- what the machine holds ----------------------------------------------------------------

class Tracker:
    """Keeps the last picture and labels; update() says what changed."""

    def __init__(self):
        self.items, self.rows = [], None
        self.scene = None
        self.image = None
        self.text = {}

    def update(self, core, rows, current_row, t, value, flow, w, h, title, duration,
               playing):
        """-> (image changed, {colour: labels} of the colours whose labels changed)."""
        if rows is not self.rows:
            self.rows, self.items = rows, steps(core, rows)
        current = next((k for k, s in enumerate(self.items) if s.row is current_row), None) \
            if current_row is not None else None
        lay = Layout(len(self.items), current, flow, int(w), int(h))
        scene = (lay.key(), id(self.items), current, bool(playing))
        drawn = scene != self.scene
        if drawn:
            self.scene = scene
            self.image = paint(lay, self.items, current, playing)
        text = labels(lay, self.items, current, t, value, title, duration)
        changed = {k: v for k, v in text.items() if self.text.get(k) != v}
        self.text = text
        return drawn, changed
