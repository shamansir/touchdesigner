"""Tracker view of the Trigger Machine -- embedded in the component as the
`tracker_view` DAT; the `machine` DAT feeds it every frame, the `ui` panel
(the component's viewer) shows it and reports clicks back.

One step per cue row with a time, in time order: index, time, event (#id or
address) and, on the current step only, the value now. Vertical flow (rows,
like a music tracker) or horizontal (columns).

    current   background in the anchor's colour, dark text; the time counts
              up from the step's time, the value cell shows the value now
    passed    dimmed
    ahead     dark background, the anchor's colour as the border
    not ok    red border (passed: dim red)
    ease      a little plot of the easing curve in the event cell

Header: the name, Play/Pause, Stop, Restart, speed - / x / +, the clock.
Footer: the step selector -- < / > and the current step index(es), typed in
when clicked. A selected step scrolls to the top; the wheel scrolls.

The anchor colour is the Anchor Editor's: hue from the cue index.

The picture (rounded cells, buttons, glyphs) is a numpy image, drawn only when
something in it changes; the text is four lists of labels, one per colour
(TEXT_COLORS), for one Text TOP each.
Design: SPEC.md. Tests: tests/test_tracker.py.
"""

import colorsys
import math

import numpy as np

# Text TOP metrics, measured in TD (Menlo, font size 14): a character is about
# 10.6 px wide, and a label's y is its baseline -- BASELINE below the middle.
FONT = 14
CHAR_W = 10.6
BASELINE = 6.0

ROW_H = 28
GAP = 5
PAD = 12                # around the frame
INSET = 12              # inside the frame
HEAD = 46               # title strip
BTN_H = 30
BTN_W = 44
RADIUS = 6
SCROLL_W = 6
COLUMNS = (('index', '#', 52), ('time', 'TIME', 112), ('event', 'EVENT', None),
           ('value', 'VALUE', 236))
H_HEAD_W = 80           # horizontal flow: the column of titles
H_COL_W = 196           # horizontal flow: one step
CURRENT_AT = 1 / 3      # where the current step is kept when the steps scroll
LABEL_FONT = 9          # labels ('_text' rows): a smaller Text TOP
LABEL_CHAR_W = CHAR_W * LABEL_FONT / FONT
LABEL_BASELINE = BASELINE * LABEL_FONT / FONT
LABEL_H = 15            # a label's chip, centred on the gap above its step's event cell
LABEL_PAD = 6
FOOT = 46               # step selector strip
STEP_W = (78, 320)      # the step field: min, max width
WHEEL_ROWS = 3          # steps scrolled per wheel notch
PIN_GRACE = 30          # updates a selected step may take to become current
NEXT_EPS = 0.002        # Next: a step this close after the playhead counts as here
PREV_EPS = 0.05         # Prev: ... before the playhead (playing on from a step)
GOLDEN = 0.618033988749895
HUE_LO, HUE_HI = 0.08, 0.92      # orange .. magenta: no red
SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)

BG = (0.02, 0.045, 0.06)
CELL = (0.035, 0.075, 0.095)
FRAME = (0.25, 0.8, 0.88)
BAD = (0.95, 0.28, 0.28)
TEXT_COLORS = {'bright': (0.9, 0.97, 1.0), 'dim': (0.36, 0.45, 0.5),
               'dark': (0.03, 0.05, 0.06), 'accent': (1.0, 0.84, 0.12),
               'label': (0.03, 0.05, 0.06)}      # small: LABEL_FONT
ACCENT = TEXT_COLORS['accent']
DARK = TEXT_COLORS['dark']


def hue_of(index):
    """As anchor_editor.hue_of: the golden ratio spreads neighbours apart. Red is
    left out -- it marks rows that don't resolve."""
    return HUE_LO + (HUE_HI - HUE_LO) * ((index * GOLDEN) % 1.0)


def anchor_rgb(index, s=0.65, v=0.95):
    return colorsys.hsv_to_rgb(hue_of(index), s, v)


def clock(t):
    """m:ss.mmm"""
    if t is None:
        return '-:--.---'
    ms = int(round(max(0.0, t) * 1000))
    m, rest = divmod(ms, 60000)
    return f'{m}:{rest // 1000:02d}.{rest % 1000:03d}'


def speed_text(v):
    return f'{v:.2f}x'


def step_speed(v, d):
    """The next speed in SPEEDS up (d > 0) or down from v."""
    if d > 0:
        return next((s for s in SPEEDS if s > v + 1e-6), SPEEDS[-1])
    return next((s for s in reversed(SPEEDS) if s < v - 1e-6), SPEEDS[0])


def text_w(text):
    return len(text) * CHAR_W


def fit(text, px):
    """Cut to what fits in px, marked with ~ -- nothing spills into the next cell."""
    n = max(0, int(px // CHAR_W))
    if len(text) <= n:
        return text
    return text[:max(0, n - 1)] + '~' if n > 1 else ''


# --- steps -----------------------------------------------------------------------------

class Step:
    __slots__ = ('row', 'index', 'time', 'event', 'ok', 'ease', 'label')

    def __init__(self, row, ease):
        self.row, self.index, self.time = row, row.cue.index, row.time
        self.event, self.ok, self.ease = getattr(row, 'name', row.cue.event), row.ok, ease
        # the label rows above it -- on the first path of an id with several
        self.label = getattr(row.cue, 'label', '') if getattr(row, 'part', 0) <= 1 else ''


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


# --- what a step says ------------------------------------------------------------------

SHOW = ('current', 'past', 'future', 'all')            # Show Values
EXPAND = ('never', 'current', 'past', 'future', 'always')   # Expand Event IDs


def _current(current):
    """The current steps as a set of step numbers: given as one number, several,
    or None. Steps at the same time are all current -- they run together."""
    if current is None:
        return frozenset()
    if isinstance(current, int):
        return frozenset((current,))
    return frozenset(current)


def _when(items, k, current, at=None):
    """'past' / 'current' / 'future' for step k. `current`: a set of step
    numbers; `at`: their time (None: the earliest current step's)."""
    current = _current(current)
    if k in current:
        return 'current'
    if not current:
        return 'future'
    if at is None:
        at = items[min(current)].time
    t = items[k].time
    if at is not None and t is not None:
        return 'past' if t <= at + 1e-9 else 'future'
    return 'past' if k < min(current) else 'future'


def shows(option, when):
    """Whether a step `when` ('past' / 'current' / 'future') gets this: for
    both menus, 'current' always does, 'past' / 'future' add their side,
    'all' / 'always' both."""
    return (when == 'current' and option != 'never') or option in ('all', 'always') \
        or option == when


def event_text(step, when, expand):
    """The event as written; an #id as its address when Expand Event IDs says so."""
    r = step.row
    if step.event.strip().startswith('#') and r.address and shows(expand, when):
        return r.address
    return step.event


def step_value(core, timeline, items, k, when):
    """A step's value when it is not current: past -- what it held when the
    next later step took over (or at the end); future -- what it will set,
    `from -> to` when it eases."""
    r = items[k].row
    if not r.ok or timeline is None:
        return ''
    show = getattr(core, 'display_long', core.display)
    if r.target.kind == core.PULSE:
        return 'pulse'
    if when == 'future':
        to = show(r.target, r.target.value)
        if r.ease is not None and r.from_value is not None:
            return f'{show(r.target, r.from_value)} → {to}'
        return to
    j = next((i for i, x in enumerate(timeline.times) if x > r.time + 1e-9), None)
    end = timeline.times[j] if j is not None else timeline.duration
    return show(r.target, timeline._eval(r, max(end, r.time)))


# --- layout ----------------------------------------------------------------------------

BUTTONS = ('play', 'stop', 'restart', 'slower', 'speed', 'faster',
           'prev', 'step', 'next', 'fix', 'tprev', 'till', 'tnext')
STEP_LABEL = 'STEP'
TILL_LABEL = 'TILL'
FIX_W = 82


def foot_texts(foot):
    """The footer's state as a dict: step / fix / till texts, which field is
    being typed in ('step' / 'till' / None), whether a section is fixed. A
    plain string is the step text alone."""
    out = {'step': '', 'fix': 'FIX', 'till': '-', 'editing': None, 'fixed': False,
           'section': None}
    if isinstance(foot, str):
        out['step'] = foot
    elif foot:
        out.update(foot)
    return out


def step_field_w(text):
    return min(max(text_w(text) + 24, STEP_W[0]), STEP_W[1])


class Layout:
    """Where everything goes. `cells[i]` is {column: (x0, y0, x1, y1)} for
    the i-th visible step, steps[first + i]; `buttons` {name: rect}.
    `first`: the first visible step when scrolled by hand (None: keep the
    current step a third in)."""

    def __init__(self, n, current, flow, w, h, title='', foot=None, first=None):
        self.w, self.h, self.flow = w, h, flow
        self.frame = (PAD, PAD, w - PAD, h - PAD)
        left, right = PAD + INSET, w - PAD - INSET
        top, bottom = PAD + HEAD + 4, h - PAD - FOOT - 2
        self.title_y = PAD + HEAD / 2 + 2
        self.title_x = left + 4
        self.clock_right = right
        self.pinned = first

        # footer: STEP [<] [ ids ] [>] [FIX n]   TILL [<] [ id ] [>]
        f = self.foot = foot_texts(foot)
        self.foot_y = h - PAD - HEAD / 2 - 2
        fy0, fy1 = self.foot_y - BTN_H / 2, self.foot_y + BTN_H / 2
        x = self.title_x + text_w(STEP_LABEL) + 14
        foot = {}
        for name, wd, gap in (('prev', BTN_H, 2), ('step', step_field_w(f['step']), 2),
                              ('next', BTN_H, 8), ('fix', FIX_W, 0)):
            foot[name] = (x, fy0, x + wd, fy1)
            x += wd + gap
        self.till_label_x = x + 24
        x = self.till_label_x + text_w(TILL_LABEL) + 14
        for name, wd in (('tprev', BTN_H), ('till', step_field_w(f['till'])), ('tnext', BTN_H)):
            foot[name] = (x, fy0, x + wd, fy1)
            x += wd + 2

        # header: title, then the buttons
        by0, by1 = self.title_y - BTN_H / 2, self.title_y + BTN_H / 2
        x = self.title_x + text_w(title) + 24
        self.buttons = {}
        for name, wd in (('play', BTN_W + 12), ('stop', BTN_W), ('restart', BTN_W),
                         ('slower', BTN_H), ('speed', 78), ('faster', BTN_H)):
            if name == 'slower':
                x += 14
            self.buttons[name] = (x, by0, x + wd, by1)
            x += wd + (2 if name in ('slower', 'speed') else 8)
        self.buttons.update(foot)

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
        if n <= self.visible:
            return 0
        if self.pinned is not None:
            return min(max(int(self.pinned), 0), n - self.visible)
        if current is None or current < 0:
            return 0
        return min(max(current - int(self.visible * CURRENT_AT), 0), n - self.visible)

    def shows(self, k):
        return self.first <= k < self.first + self.visible

    def key(self):
        f = self.foot
        return (self.w, self.h, self.flow, self.first, self.visible, self.n,
                tuple(self.buttons.values()), f['editing'], f['fixed'], f['section'])

    def hit(self, x, y):
        """('button', name) or ('step', k) under (x, y from the top), or None."""
        for name, (x0, y0, x1, y1) in self.buttons.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return 'button', name
        for i, cells in enumerate(self.cells):
            for x0, y0, x1, y1 in cells.values():
                if x0 <= x <= x1 and y0 <= y <= y1:
                    return 'step', self.first + i
        return None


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


def box(img, x0, y0, x1, y1, color):
    h, w = img.shape[:2]
    img[max(0, int(y0)):min(h, int(round(y1))), max(0, int(x0)):min(w, int(round(x1))), :3] = color


def triangle(img, x, cy, size, color, left=False):
    """A play glyph (pointing right, or left), its left edge at x."""
    h, w = img.shape[:2]
    for k in range(int(size)):
        half = ((k + 1) if left else (size - k)) / 2.0
        xx = int(x + k)
        if 0 <= xx < w:
            img[max(0, int(cy - half)):min(h, int(cy + half) + 1), xx, :3] = color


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


def paint_buttons(img, lay, playing):
    b = lay.buttons
    # play / pause: filled when playing
    x0, y0, x1, y1 = b['play']
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if playing:
        rrect(img, x0, y0, x1, y1, 9, border=ACCENT, bw=5, alpha=0.25)
        rrect(img, x0, y0, x1, y1, 9, fill=ACCENT, border=ACCENT)
        box(img, cx - 7, cy - 8, cx - 2, cy + 8, DARK)
        box(img, cx + 2, cy - 8, cx + 7, cy + 8, DARK)
    else:
        rrect(img, x0, y0, x1, y1, 9, fill=CELL, border=ACCENT, bw=2)
        triangle(img, cx - 6, cy, 14, ACCENT)
    # stop
    x0, y0, x1, y1 = b['stop']
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rrect(img, x0, y0, x1, y1, 9, fill=CELL, border=FRAME, bw=2)
    box(img, cx - 6, cy - 6, cx + 6, cy + 6, FRAME)
    # restart: |<
    x0, y0, x1, y1 = b['restart']
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rrect(img, x0, y0, x1, y1, 9, fill=CELL, border=FRAME, bw=2)
    box(img, cx - 8, cy - 7, cx - 5, cy + 7, FRAME)
    triangle(img, cx - 5, cy, 13, FRAME, left=True)
    # speed - / x / +
    for name in ('slower', 'faster'):
        x0, y0, x1, y1 = b[name]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rrect(img, x0, y0, x1, y1, 9, fill=CELL, border=FRAME, bw=1.5, alpha=0.8)
        box(img, cx - 6, cy - 1, cx + 6, cy + 1, FRAME)
        if name == 'faster':
            box(img, cx - 1, cy - 6, cx + 1, cy + 6, FRAME)
    x0, y0, x1, y1 = b['speed']
    rrect(img, x0, y0, x1, y1, 4, fill=CELL, border=FRAME, bw=1, alpha=0.5)


def paint_steps(img, lay, editing=None):
    """The step selector and the section: < and > as the speed's - and +,
    the ids between; FIX lit when a section is fixed."""
    b, f = lay.buttons, lay.foot
    editing = editing if isinstance(editing, str) else f['editing']
    for name in ('prev', 'next', 'tprev', 'tnext'):
        x0, y0, x1, y1 = b[name]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rrect(img, x0, y0, x1, y1, 9, fill=CELL, border=FRAME, bw=1.5, alpha=0.8)
        triangle(img, cx - 5, cy, 11, FRAME, left=name in ('prev', 'tprev'))
    for name in ('step', 'till'):
        x0, y0, x1, y1 = b[name]
        if editing == name:
            rrect(img, x0, y0, x1, y1, 4, border=ACCENT, bw=5, alpha=0.2)
            rrect(img, x0, y0, x1, y1, 4, fill=CELL, border=ACCENT, bw=2)
        else:
            rrect(img, x0, y0, x1, y1, 4, fill=CELL, border=FRAME, bw=1, alpha=0.5)
    x0, y0, x1, y1 = b['fix']
    if f['fixed']:
        rrect(img, x0, y0, x1, y1, 9, border=ACCENT, bw=5, alpha=0.25)
        rrect(img, x0, y0, x1, y1, 9, fill=ACCENT, border=ACCENT)
    else:
        rrect(img, x0, y0, x1, y1, 9, fill=CELL, border=ACCENT, bw=2)


def label_chip(cells, text):
    """(rect, text fitted) of a step's label: right side of its event cell,
    centred on the gap above it -- over the grid, which does not move."""
    x0, y0, x1, _ = cells['event']
    room = (x1 - x0) * 0.7
    n = max(1, min(len(text), int((room - 2 * LABEL_PAD) // LABEL_CHAR_W)))
    if n < len(text):
        text = text[:max(1, n - 1)] + '~'
    w = len(text) * LABEL_CHAR_W + 2 * LABEL_PAD
    cy = y0 - GAP / 2
    return (x1 - 8 - w, cy - LABEL_H / 2, x1 - 8, cy + LABEL_H / 2), text


def paint_labels(img, lay, items, current):
    """Label chips: the step's colour, dark text (the cells, inverted)."""
    for i, cells in enumerate(lay.cells):
        k = lay.first + i
        s = items[k]
        if not getattr(s, 'label', ''):
            continue
        (x0, y0, x1, y1), _ = label_chip(cells, s.label)
        col = anchor_rgb(s.index)
        if _when(items, k, current) == 'past':
            col = tuple(c * 0.5 for c in col)
        rrect(img, x0, y0, x1, y1, LABEL_H / 2, fill=col, border=BG, bw=1.5)


def paint_section(img, lay, items):
    """A bar beside the steps inside the section (Fix .. Till)."""
    sec = lay.foot['section']
    if sec is None:
        return
    start, end = sec
    for i, cells in enumerate(lay.cells):
        s = items[lay.first + i]
        if s.time is None or not (start - 1e-9 <= s.time < end - 1e-9):
            continue
        if lay.flow == 'horizontal':                # one bar along the steps' top
            x0, y0, x1, _ = cells['index']
            box(img, x0 - GAP / 2, y0 - 7, x1 + GAP / 2, y0 - 4, ACCENT)
        else:                                       # ... down their left side
            x0, y0, _, y1 = cells['index']
            box(img, x0 - 7, y0 - GAP / 2, x0 - 4, y1 + GAP / 2, ACCENT)


def paint(lay, items, current, playing, editing=None):
    """The image for a layout: float32 RGBA, rows top-down. `current`: the
    current step number, or a set of them (steps at the same time)."""
    current = _current(current)
    img = np.empty((lay.h, lay.w, 4), np.float32)
    img[..., :3] = BG
    img[..., 3] = 1.0
    rrect(img, *lay.frame, 14, border=FRAME, bw=2.0, alpha=0.9)
    rrect(img, *lay.frame, 14, border=FRAME, bw=6.0, alpha=0.12)        # glow
    paint_buttons(img, lay, playing)
    paint_steps(img, lay, editing)
    paint_section(img, lay, items)

    for i, cells in enumerate(lay.cells):
        k = lay.first + i
        s = items[k]
        when = _when(items, k, current)
        is_cur, passed = when == 'current', when == 'past'
        col = anchor_rgb(s.index)
        if is_cur:
            for name, rect in cells.items():
                rrect(img, *rect, RADIUS + 3, border=col, bw=5.0, alpha=0.25)   # glow
                rrect(img, *rect, RADIUS, fill=col, border=col)
            x0, y0, x1, y1 = cells['index']
            triangle(img, x0 + 8, (y0 + y1) / 2, 11, DARK)
        else:
            edge = (BAD if not s.ok else col)
            a = 0.35 if passed else 1.0
            for name, rect in cells.items():
                rrect(img, *rect, RADIUS, fill=CELL, border=edge,
                      alpha=a * (0.35 if name == 'value' else 1.0))
        if s.ease is not None:
            x0, y0, x1, y1 = cells['event']
            ease_icon(img, s.ease, x1 - EASE_W - 6, y0 + 8, x1 - 6, y1 - 8,
                      DARK if is_cur else tuple(c * (0.45 if passed else 1.0) for c in col))

    paint_labels(img, lay, items, current)                       # over the cells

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


def labels(lay, items, current, t, value, title, duration, speed, events=None,
           values=None, step_text='', editing=False):
    """{colour: [(x, baseline y from the top, text)]} -- one list per Text TOP.
    `current`: a step number or a set of them; `value`: the current steps'
    value now -- one text for all, or {step: text}. events / values:
    {step: text} for the steps that show something else than the event as
    written / nothing."""
    events, values = events or {}, values or {}
    current = _current(current)
    if not isinstance(value, dict):
        value = {k: value for k in current}
    out = {k: [] for k in TEXT_COLORS}

    def put(cls, x, cy, text):
        if text:
            out[cls].append((x, cy + BASELINE, text))

    def centred(cls, x0, x1, cy, text):
        put(cls, (x0 + x1) / 2 - text_w(text) / 2, cy, text)

    put('accent', lay.title_x, lay.title_y, title)
    x0, _, x1, _ = lay.buttons['speed']
    centred('accent', x0, x1, lay.title_y, speed_text(speed))
    after = x1 + 16
    text = f'{clock(t)} / {clock(duration)}'
    if lay.clock_right - text_w(text) < after:                  # no room: the time alone
        text = clock(t)
    put('accent', max(after, lay.clock_right - text_w(text)), lay.title_y, text)

    f = lay.foot
    put('accent', lay.title_x, lay.foot_y, STEP_LABEL)
    put('accent', lay.till_label_x, lay.foot_y, TILL_LABEL)
    for name in ('step', 'till'):
        x0, _, x1, _ = lay.buttons[name]
        centred('bright' if f['editing'] == name else 'accent', x0, x1, lay.foot_y,
                fit(f[name], x1 - x0 - 14))
    x0, _, x1, _ = lay.buttons['fix']
    centred('dark' if f['fixed'] else 'accent', x0, x1, lay.foot_y, fit(f['fix'], x1 - x0 - 10))

    names = {name: label for name, label, _ in COLUMNS}
    for name, x0, y0, x1, y1 in lay.titles:
        if lay.flow == 'horizontal':
            put('accent', x0 + 6, (y0 + y1) / 2, names[name])
        else:
            centred('accent', x0, x1, (y0 + y1) / 2, names[name])
    for i, cells in enumerate(lay.cells):
        k = lay.first + i
        s = items[k]
        when = _when(items, k, current)
        is_cur, passed = when == 'current', when == 'past'
        cls = 'dark' if is_cur else ('dim' if passed or not s.ok else 'bright')
        texts = {'index': str(s.index),
                 'time': clock(t if is_cur else s.time),
                 'event': events.get(k, s.event),
                 'value': value.get(k, '') if is_cur else values.get(k, '')}
        for name, (x0, y0, x1, y1) in cells.items():
            cy = (y0 + y1) / 2
            if name == 'event':
                room = x1 - x0 - 16 - (EASE_W + 8 if s.ease else 0)
                put(cls, x0 + 10, cy, fit(texts[name], room))
            elif name == 'index' and is_cur:                    # right of the ▶
                text = fit(texts[name], x1 - x0 - 26)
                centred(cls, x0 + 20, x1, cy, text)
            else:
                centred(cls, x0, x1, cy, fit(texts[name], x1 - x0 - 10))
    for i, cells in enumerate(lay.cells):                       # label chips, small font
        s = items[lay.first + i]
        if getattr(s, 'label', ''):
            (x0, y0, x1, y1), text = label_chip(cells, s.label)
            out['label'].append((x0 + LABEL_PAD, (y0 + y1) / 2 + LABEL_BASELINE, text))
    return out


# --- keys ---------------------------------------------------------------------------------

_KEY_ALIASES = {'bs': 'backspace', 'esc': 'escape', 'return': 'enter', 'del': 'delete',
                'numpadenter': 'enter', ' ': 'space'}


def key_event(args):
    """A Keyboard In DAT's onKey arguments -> (name, shift, down). TD 2025
    passes one keyInfo namedtuple, earlier versions the fields one by one
    (key, character, alt, lAlt, rAlt, ctrl, lCtrl, rCtrl, shift, lShift,
    rShift, state, ...)."""
    if len(args) == 1 and hasattr(args[0], 'key'):
        info = args[0]
        key, char, web = (getattr(info, 'key', ''), getattr(info, 'character', ''),
                          getattr(info, 'webCode', ''))
        shift, down = bool(getattr(info, 'shift', False)), bool(getattr(info, 'state', False))
    else:
        key = args[0] if args else ''
        char = args[1] if len(args) > 1 else ''
        web = ''
        shift = bool(args[8]) if len(args) > 8 else False
        down = bool(args[11]) if len(args) > 11 else False
    name = str(key or '').strip().lower() or str(char or '').lower()
    web, char = str(web or '').lower(), str(char or '')
    if len(char) == 1 and char.isdigit():
        name = char
    elif (web.startswith('digit') or web.startswith('numpad')) and web[-1:].isdigit():
        name = web[-1]
    elif name.startswith('numpad') and name[-1:].isdigit():
        name = name[-1]
    return _KEY_ALIASES.get(name, name), shift, down


# --- what the machine holds ----------------------------------------------------------------

class Tracker:
    """Keeps the last picture, labels and layout; update() says what changed.
    Also the view's own state: the scroll pinned by a selected step or the
    wheel, and the step field being typed in."""

    def __init__(self):
        self.items, self.rows = [], None
        self.scene = None
        self.image = None
        self.text = {}
        self.layout = None
        self.current = frozenset()
        self.pin = None             # {'mode': 'select' | 'wheel', 'first': k, ...}
        self.editing = None         # the text typed in a footer field, or None
        self.edit_field = 'step'    # ... which one: 'step' / 'till'
        self.fix, self.till = -1, -1                # the section, as cue indexes
        self.section = None                         # ... as (start, end) seconds

    # -- the steps --

    def group_top(self, k):
        """The first step at step k's time -- where a selected group starts."""
        t = self.items[k].time
        if t is None:
            return k
        return next(j for j, s in enumerate(self.items)
                    if s.time is not None and abs(s.time - t) <= 1e-9)

    def neighbour(self, t, d):
        """The step to go to from playhead t: d > 0 the first after it, d < 0
        the last before it (playing on from a step, that step itself). -> k
        (the first of its group) or None."""
        times = sorted({s.time for s in self.items if s.time is not None})
        if d > 0:
            hit = [x for x in times if x > t + NEXT_EPS]
            at = hit[0] if hit else None
        else:
            hit = [x for x in times if x < t - PREV_EPS]
            at = hit[-1] if hit else (times[0] if times else None)
        if at is None:
            return None
        return next(k for k, s in enumerate(self.items)
                    if s.time is not None and abs(s.time - at) <= 1e-9)

    def step_for_index(self, n):
        """The step whose cue index is n -- or the next index above n that is a
        step with a time; past the last, the last; below the first, the first."""
        timed = sorted((s.index, k) for k, s in enumerate(self.items) if s.time is not None)
        if not timed:
            return None
        for index, k in timed:
            if index >= n:
                return k
        return timed[-1][1]

    def group_times(self):
        return sorted({s.time for s in self.items if s.time is not None})

    def top_at(self, at):
        """The first step at time `at`."""
        return next(k for k, s in enumerate(self.items)
                    if s.time is not None and abs(s.time - at) <= 1e-9)

    def step_at(self, t):
        """The step (first of its group) at or before playhead t -- with or
        without a resolved event; else the first step. None without steps."""
        times = self.group_times()
        if not times:
            return None
        before = [x for x in times if x <= t + NEXT_EPS]
        return self.top_at(before[-1] if before else times[0])

    def till_neighbour(self, d):
        """TILL < / >: the cue index of the step before / after the Till step;
        from none, < takes the last; > past the last, none (-1). Never before
        the Fix step."""
        times = self.group_times()
        if not times:
            return -1
        floor = -1.0
        if self.fix >= 0:
            k = self.step_for_index(self.fix)
            floor = self.items[k].time if k is not None else -1.0
        if self.till < 0:
            if d > 0:
                return -1
            at = times[-1]
        else:
            k = self.step_for_index(self.till)
            now = self.items[k].time
            if d > 0:
                later = [x for x in times if x > now + 1e-9]
                if not later:
                    return -1
                at = later[0]
            else:
                earlier = [x for x in times if x < now - 1e-9 and x >= floor - 1e-9]
                at = earlier[-1] if earlier else now
        return self.items[self.top_at(at)].index

    def foot(self):
        """The footer's texts, for the layout."""
        typing = self.editing is not None
        till = str(self.till) if self.till >= 0 else '-'
        return {'step': self.editing + '_' if typing and self.edit_field == 'step'
                else self.step_text(plain=True),
                'till': self.editing + '_' if typing and self.edit_field == 'till' else till,
                'fix': f'FIX {self.fix}' if self.fix >= 0 else 'FIX',
                'fixed': self.fix >= 0,
                'editing': self.edit_field if typing else None,
                'section': self.section if (self.fix >= 0 or self.till >= 0) else None}

    def step_text(self, plain=False):
        if self.editing is not None and not plain and self.edit_field == 'step':
            return self.editing + '_'
        ids = []
        for k in sorted(self.current):              # the paths of one id: its index once
            if k < len(self.items) and str(self.items[k].index) not in ids:
                ids.append(str(self.items[k].index))
        return ' | '.join(ids) if ids else '-'

    # -- scrolling --

    def pin_to(self, k):
        """Scroll step k (its group) to the top, and keep it there while the
        playhead stays in view."""
        self.pin = {'mode': 'select', 'first': self.group_top(k), 'target': k,
                    'seen': False, 'grace': PIN_GRACE, 'cur': None}

    def scroll_by(self, rows):
        """The wheel: scroll by rows, until the next step starts."""
        lay = self.layout
        base = lay.first if lay is not None else 0
        top = max(0, len(self.items) - (lay.visible if lay is not None else 1))
        self.pin = {'mode': 'wheel', 'first': min(max(base + rows, 0), top),
                    'cur': self.current}

    def _pinned(self, current):
        """The pinned first step, or None (auto) -- releasing the pin when its time is up."""
        pin = self.pin
        if pin is None:
            return None
        if pin['mode'] == 'wheel':
            if current != pin['cur']:
                self.pin = None
                return None
            return pin['first']
        if not pin['seen']:                     # the selected step on its way
            pin['grace'] -= 1
            if pin['target'] in current or pin['grace'] <= 0:
                pin['seen'], pin['cur'] = True, current
        return pin['first']             # released in update(), once out of view

    # -- the step field --

    def edit_start(self, field='step'):
        self.editing, self.edit_field = '', field

    def edit_cancel(self):
        self.editing = None

    def edit_key(self, name):
        """A key while typing in a footer field -> on Enter the index typed, or
        '' when nothing was; else None. Digits, Backspace, Enter, Escape;
        anything else is ignored."""
        if self.editing is None:
            return None
        if len(name) == 1 and name.isdigit():
            if len(self.editing) < 6:
                self.editing += name
        elif name == 'backspace':
            self.editing = self.editing[:-1]
        elif name == 'escape':
            self.editing = None
        elif name == 'enter':
            text, self.editing = self.editing, None
            return int(text) if text else ''
        return None

    # -- every frame --

    def update(self, core, rows, current_rows, t, values_now, flow, w, h, title, duration,
               playing, speed=1.0, show='current', expand='never', timeline=None,
               section=None):
        """-> (image changed, {colour: labels} of the colours whose labels changed).
        section: (fix index, till index, start s, end s) -- the footer's FIX /
        TILL and the bar beside the steps in it.
        current_rows: the rows running now -- all those at the latest time (one
        Row or None is taken as one or none); values_now: their values now, as
        text, in the same order (or one text for all)."""
        if rows is not self.rows:
            self.rows, self.items = rows, steps(core, rows)
            self.pin = None
        if current_rows is None:
            current_rows = []
        elif not isinstance(current_rows, (list, tuple)):
            current_rows = [current_rows]
        if not isinstance(values_now, (list, tuple)):
            values_now = [values_now] * len(current_rows)
        place = {id(s.row): k for k, s in enumerate(self.items)}
        now = {place[id(r)]: v for r, v in zip(current_rows, values_now) if id(r) in place}
        current = self.current = frozenset(now)
        if section is not None:
            self.fix, self.till = int(section[0]), int(section[1])
            self.section = (float(section[2]), float(section[3]))
        foot = self.foot()
        step_text = foot['step']
        top = min(current) if current else None
        args = (len(self.items), top, flow, int(w), int(h), title, foot)
        lay = Layout(*args, first=self._pinned(current))
        pin = self.pin
        if pin is not None and pin['mode'] == 'select' and pin['seen'] and current \
                and current != pin['cur'] and not any(lay.shows(k) for k in current):
            self.pin = None                     # played on past the view: follow again
            lay = Layout(*args)
        self.layout = lay
        editing = foot['editing']
        scene = (lay.key(), id(self.items), current, bool(playing), editing)
        drawn = scene != self.scene
        if drawn:
            self.scene = scene
            self.image = paint(lay, self.items, current, playing, editing)
        events, values = {}, {}
        for i in range(len(lay.cells)):
            k = lay.first + i
            when = _when(self.items, k, current)
            events[k] = event_text(self.items[k], when, expand)
            if when != 'current' and shows(show, when):
                values[k] = step_value(core, timeline, self.items, k, when)
        text = labels(lay, self.items, current, t, now, title, duration, speed,
                      events, values, step_text, editing)
        changed = {k: v for k, v in text.items() if self.text.get(k) != v}
        self.text = text
        return drawn, changed

    def hit(self, x, y):
        """('button', name) or ('step', Step) under (x, y from the top)."""
        h = self.layout.hit(x, y) if self.layout is not None else None
        if h is not None and h[0] == 'step':
            return 'step', self.items[h[1]]
        return h
