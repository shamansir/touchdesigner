"""Anchor Editor runtime -- embedded in the component as the `editor` DAT.

The `frame` Execute DAT calls tick() every frame: it reads the panel (mouse),
the cue table, the Trigger Machine and the audio, and redraws when anything
visible changed. The `canvas` Script TOP copies the picture in cook(); the
`keys` Keyboard In DAT calls on_key(); `par_exec` calls on_par().

The picture, top to bottom: ruler (click / drag: seek), the waveform with the
anchors (drag: move, double-click: add or edit, right-click: delete, drag the
background: scroll, wheel: zoom), the chips -- one per anchor, in time order
(click: select and scroll to it).

Design: SPEC.md. Tests (against a mock): tests/test_editor.py.
"""

import colorsys
import os
import shutil
import subprocess
import tempfile
import traceback
import wave

try:
    import numpy as np
except ImportError:                     # TD always has it; the tests need it too
    np = None

# layout, pixels
RULER = 22
CHIPS = 24
LABEL_H = 16
LABEL_ROWS = 3
CHAR_W = 7              # a label character, roughly, at the Text TOP's font size
FONT_SIZE = 11
BASELINE = 4            # a Text TOP label's y is its baseline: this far below the middle
GRAB = 6                # how near an anchor a click takes it
DRAG_PX = 3             # a press moving less than this is a click
CHIP_MAX = 160

DOUBLE = 0.4            # seconds between the clicks of a double-click
NUDGE, FINE = 0.1, 0.01
UNDO_DEPTH = 64
ZOOM_STEP = 1.25
MIN_SPAN = 0.25         # seconds across the view, zoomed in fully
FOLLOW_AT = (0.1, 0.9)  # the playhead is kept between these fractions of the view

PEAK_RATE = 100         # peak bins per second
DECODE_RATE = 8000      # what ffmpeg decodes to: enough for a waveform
FFMPEG_PATHS = ('/opt/homebrew/bin/ffmpeg', '/usr/local/bin/ffmpeg', '/usr/bin/ffmpeg',
                'C:/ffmpeg/bin/ffmpeg.exe')
DEMO_AUDIO = 'Audio/JeremyCaulfield_www.dumb-unit.com.mp3'   # in TD's Samples folder, 70 s
TICKS = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 3600)
TICK_PX = 80
GOLDEN = 0.618033988749895
HUE_LO, HUE_HI = 0.08, 0.92      # orange .. magenta: no red

# colours, 0-255 RGBA
BG = (21, 23, 28, 255)
RULER_BG = (34, 36, 43, 255)
PAST_END = (12, 13, 16, 255)
GRID = (36, 39, 47, 255)
TICK = (120, 125, 140, 255)
WAVE = (70, 86, 112, 255)
WAVE_RMS = (128, 152, 190, 255)
END_LINE = (200, 70, 70, 255)
PLAYHEAD = (255, 255, 255, 255)
CHIPS_BG = (28, 30, 36, 255)

TIME, EVENT, EASE, DURATION = 'time', 'event', 'ease', 'duration'
ANCHOR_PARS = {'Atime': TIME, 'Aevent': EVENT, 'Aease': EASE, 'Aduration': DURATION}

_editors = {}
_UNSET = object()


def _constant_mode(p):
    """True when the parameter holds a plain value (not an expression, export
    or bind) -- only then is it written."""
    try:
        constant = ParMode.CONSTANT                     # noqa: F821 -- TD global
    except NameError:
        return True
    return getattr(p, 'mode', constant) == constant


def get(comp, core=None):
    """The Editor of an Anchor Editor COMP, made on first use."""
    e = _editors.get(comp.id)
    if e is None:
        if core is None:
            core = comp.op('core').module
        e = _editors[comp.id] = Editor(comp, core)
    e.comp = comp
    return e


def tick(comp, now):
    e = get(comp)
    try:
        e.tick(now)
    except Exception:
        e.fail('tick')


def cook(comp, script_op):
    e = get(comp)
    try:
        e.cook(script_op)
    except Exception:
        e.fail('cook')


def diagnose(comp):
    """Print what each stage of the picture holds -- for when the panel is
    blank. From the Textport: op('anchor_editor/editor').module.diagnose(op('anchor_editor'))"""
    e = get(comp)
    print(f'--- {comp.path}: Anchor Editor')
    print('ticks', e.ticks, '| size', e.size, '| duration', e.duration,
          '| playhead', e.playhead, '| playing', e.playing)
    t = e.table()
    print('table', t.path if t is not None else None, '| anchors', len(e.anchors),
          '| timed', len(e.timed()))
    print('audio', repr(e.audio_path()), '| note', repr(e.audio_note), '| peaks',
          None if e.peaks is None else (len(e.peaks.peak), round(e.peaks.length, 2)),
          '| ffmpeg', find_ffmpeg(str(e._par('Ffmpeg', '') or '')),
          '| decoding', e.proc is not None)
    img = e.image
    print('image', None if img is None else (img.shape, str(img.dtype),
                                             [round(float(v), 1) for v in img.mean(axis=(0, 1))]))
    print('last error', e.last_error or 'none')
    bg = comp.par['top']
    print('panel Background TOP:', 'no such parameter' if bg is None else repr(bg.eval()))
    for name in ('frame', 'canvas', 'canvas_callbacks', 'labels', 'labels_top', 'view',
                 'keys', 'keys_callbacks', 'par_exec'):
        o = comp.op(name)
        if o is None:
            print(f'  {name}: MISSING')
            continue
        info = [o.OPType]
        for attr in ('errors', 'warnings'):
            try:
                v = getattr(o, attr)()
                if v:
                    info.append(f'{attr}: {v}')
            except Exception:
                pass
        if getattr(o, 'family', '') == 'TOP':
            try:
                a = o.numpyArray()
                info.append(f'{o.width}x{o.height} mean rgba '
                            f'{[round(float(v), 3) for v in a.mean(axis=(0, 1))]}')
            except Exception as ex:
                info.append(f'no pixels ({ex})')
        for p in ('callbacks', 'specdat', 'framestart', 'active'):
            try:
                if o.par[p] is not None:
                    info.append(f'{p}={o.par[p].eval()!r}')
            except Exception:
                pass
        if name == 'view':
            info.append(f'inputs {[i.name for i in o.inputs]}')
        print(f'  {name}:', ' | '.join(str(i) for i in info))


def select_cue(comp, index):
    """Select the anchor of cue `index` and scroll to it -- for the Trigger
    Machine's Shift+click."""
    e = get(comp)
    a = next((a for a in e.anchors if a.index == index), None)
    if a is not None:
        e.select(a.row, scroll='center')


def on_key(comp, args):
    get(comp).on_key(key_info(args))


def on_par(par):
    get(par.owner).on_par(par)


# --- keys ---------------------------------------------------------------------------

_KEY_FIELDS = ('key', 'character', 'alt', 'lAlt', 'rAlt', 'ctrl', 'lCtrl', 'rCtrl',
               'shift', 'lShift', 'rShift', 'state', 'time', 'cmd', 'lCmd', 'rCmd')
_KEY_NAMES = {' ': 'space', 'del': 'delete', 'bs': 'backspace', 'esc': 'escape',
              'return': 'enter', 'pageup': 'pgup', 'pagedown': 'pgdn', 'equal': '=',
              'minus': '-', 'plus': '+', 'digit0': '0', 'numpadadd': '+',
              'numpadsubtract': '-'}


class Key:
    __slots__ = ('name', 'shift', 'ctrl', 'alt', 'down')

    def __init__(self, name, shift=False, ctrl=False, alt=False, down=True):
        self.name, self.shift, self.ctrl, self.alt, self.down = name, shift, ctrl, alt, down

    def __repr__(self):
        mods = ''.join(m for m, on in (('shift+', self.shift), ('ctrl+', self.ctrl),
                                       ('alt+', self.alt)) if on)
        return f'Key({mods}{self.name}, {"down" if self.down else "up"})'


def key_info(args):
    """A Keyboard In DAT's onKey arguments -> Key. TD 2025 passes one
    `keyInfo` namedtuple, earlier versions the fields one by one."""
    if len(args) == 1 and hasattr(args[0], 'key'):
        info = args[0]

        def field(n):
            return getattr(info, n, False)
    else:
        d = dict(zip(_KEY_FIELDS, args))

        def field(n):
            return d.get(n, False)
    name = str(field('key') or '').strip().lower() or str(field('character') or '').lower()
    web = str(field('webCode') or '').lower()
    if web.startswith('arrow'):
        name = web[5:]
    name = name.replace('arrow', '') if name.startswith('arrow') else name
    name = _KEY_NAMES.get(name, name)
    return Key(name, bool(field('shift')), bool(field('ctrl') or field('cmd')),
               bool(field('alt')), bool(field('state')))


# --- time as text -----------------------------------------------------------------------

def _trim(text):
    return text.rstrip('0').rstrip('.') if '.' in text else text


def format_time(seconds, like='', duration=0.0):
    """`seconds` written the way `like` (the cell's present text) is: `75%`
    stays a percentage of the duration, `1:30` a clock, `12.5s` keeps its s."""
    s = str(like).strip().lower()
    seconds = max(0.0, float(seconds))
    if s.endswith('%'):
        pct = seconds / duration * 100.0 if duration > 0 else 0.0
        return _trim(f'{pct:.4f}') + '%'
    ms = int(round(seconds * 1000))
    if ':' in s:
        h, rest = divmod(ms, 3600000)
        m, rest = divmod(rest, 60000)
        sec = _trim(f'{rest / 1000:06.3f}')
        if len(sec.split('.')[0]) < 2:
            sec = '0' + sec
        if h or s.count(':') == 2:
            return f'{h}:{m:02d}:{sec}'
        return f'{m}:{sec}'
    text = _trim(f'{ms / 1000:.3f}')
    return text + 's' if s.endswith('s') else text


def clock_label(t, step):
    """Ruler text: m:ss, with tenths when the ticks are under a second."""
    neg = t < 0
    t = abs(t)
    if step < 1:
        tenths = int(round(t * 10))
        m, rest = divmod(tenths, 600)
        text = f'{m}:{rest // 10:02d}.{rest % 10}'
    else:
        whole = int(round(t))
        h, rest = divmod(whole, 3600)
        m, sec = divmod(rest, 60)
        text = f'{h}:{m:02d}:{sec:02d}' if h else f'{m}:{sec:02d}'
    return '-' + text if neg else text


def tick_step(seconds_per_px):
    for s in TICKS:
        if s / seconds_per_px >= TICK_PX:
            return s
    return TICKS[-1]


# --- colour -------------------------------------------------------------------------------

def hue_of(index):
    """Anchors are told apart by hue: the golden ratio spreads neighbours far
    apart, and an anchor keeps its hue whatever is added or removed. Red is
    left out -- it marks rows that don't resolve."""
    return HUE_LO + (HUE_HI - HUE_LO) * ((index * GOLDEN) % 1.0)


def rgb(hue, s=0.65, v=0.95, a=255):
    r, g, b = colorsys.hsv_to_rgb(hue, s, v)
    return (int(r * 255), int(g * 255), int(b * 255), a)


# --- the audio overview ------------------------------------------------------------------

class Peaks:
    """Peak and RMS level per bin, both 0..1 of the loudest peak."""

    def __init__(self, peak, rms, rate, length):
        self.peak, self.rms, self.rate, self.length = peak, rms, rate, length

    def columns(self, t0, spp, width):
        """(peak, rms) per pixel column from t0, spp seconds per pixel."""
        n = len(self.peak)
        z = np.zeros(width, np.float32)
        if n == 0 or width <= 0:
            return z, z
        left = t0 + np.arange(width + 1) * spp
        idx = np.floor(left * self.rate).astype(np.int64)
        valid = (idx[:-1] < n) & (idx[1:] >= 0)
        cl = np.clip(idx, 0, n - 1)
        # max over [cl[i], cl[i+1]); an empty range gives the element at cl[i]
        pk = np.maximum.reduceat(self.peak, cl)[:width]
        rm = np.maximum.reduceat(self.rms, cl)[:width]
        pk = np.where(valid, pk, 0)
        rm = np.where(valid, rm, 0)
        return pk.astype(np.float32), rm.astype(np.float32)


def peaks_from_samples(samples, rate):
    """Mono samples (-1..1) at `rate` -> Peaks at about PEAK_RATE."""
    samples = np.asarray(samples, np.float32)
    size = max(1, int(round(rate / PEAK_RATE)))
    n = len(samples) // size
    length = len(samples) / float(rate) if rate else 0.0
    if n == 0:
        return Peaks(np.zeros(0, np.float32), np.zeros(0, np.float32), rate / size, length)
    x = samples[:n * size].reshape(n, size)
    peak = np.abs(x).max(axis=1)
    rms = np.sqrt((x.astype(np.float64) ** 2).mean(axis=1)).astype(np.float32)
    top = float(peak.max()) or 1.0
    return Peaks(peak / top, rms / top, rate / float(size), length)


def read_wav(path):
    """Mono float samples and the rate of a PCM .wav, with the standard library."""
    with wave.open(path, 'rb') as w:
        ch, width, rate, frames = (w.getnchannels(), w.getsampwidth(),
                                   w.getframerate(), w.getnframes())
        raw = w.readframes(frames)
    if width == 1:
        data = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128.0
    elif width == 2:
        data = np.frombuffer(raw, '<i2').astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        data = v.astype(np.float32) / 8388608.0
    elif width == 4:
        data = np.frombuffer(raw, '<i4').astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f'{width * 8}-bit samples')
    if ch > 1:
        data = data[:len(data) // ch * ch].reshape(-1, ch).mean(axis=1)
    return data, rate


def demo_audio():
    """The music that comes with TouchDesigner -- what the editor shows when
    neither Audio nor the Machine names a file."""
    try:
        return os.path.join(app.samplesFolder, DEMO_AUDIO)     # noqa: F821 -- TD global
    except Exception:
        return ''


def find_ffmpeg(override=''):
    for c in ([override] if override else []) + [shutil.which('ffmpeg') or ''] \
            + list(FFMPEG_PATHS):
        if c and os.path.isfile(c):
            return c
    return None


# --- the cue table as anchors ----------------------------------------------------------------

class Anchor:
    """A row of the cue table with a time. `row` is the table row (header
    included), `index` the cue index (as the Trigger Machine numbers it)."""
    __slots__ = ('row', 'index', 'text', 'seconds', 'relative', 'event', 'ease',
                 'ease_dur', 'status', 'ease_s')

    def __init__(self, row, index, text, seconds, relative, event, ease, ease_dur):
        self.row, self.index, self.text = row, index, text
        self.seconds, self.relative = seconds, relative
        self.event, self.ease, self.ease_dur = event, ease, ease_dur
        self.status, self.ease_s = 'ok', 0.0

    @property
    def label(self):
        return f'{self.index} {self.event}' if self.event else str(self.index)

    def __repr__(self):
        return f'Anchor({self.index}, {self.text!r}, {self.event!r})'


def read_anchors(core, rows, duration):
    """(anchors, column indices, header row count) from table rows. Rows with
    a bad time are kept with seconds None -- they cannot be drawn but can be
    selected and fixed."""
    cols, body = core._columns(rows, core.CUE_COLUMNS)
    offset = len(rows) - len(body)

    def get(cells, name):
        i = cols.get(name)
        return cells[i] if i is not None and i < len(cells) else ''

    out = []
    walk = getattr(core, 'walk_rows', None)
    if walk is None:                                # an older core: rows as they are
        walk = lambda c, b: ((n, cells, 'event', get(cells, TIME), get(cells, TIME))
                             for n, cells in enumerate(b)
                             if any(cells) and not get(cells, TIME).startswith('#'))
    for n, cells, kind, t, raw in walk(cols, body):
        if kind != 'event':                         # comments (__) and labels (_)
            continue
        try:
            parsed = core.parse_time(t)
            seconds, relative = core.to_seconds(parsed, duration), parsed[1]
        except ValueError:
            seconds, relative = None, t.strip().endswith('%')
        out.append(Anchor(n + offset, n, t, seconds, relative, get(cells, EVENT),
                          get(cells, EASE), get(cells, DURATION)))
    return out, cols, offset


# --- the view ---------------------------------------------------------------------------------

class View:
    """Which seconds are on screen: t0 at the left edge, span across `width`."""

    def __init__(self, t0=0.0, span=60.0, width=1000):
        self.t0, self.span, self.width = t0, span, max(1, width)

    @property
    def spp(self):
        return self.span / self.width

    def t2x(self, t):
        return (t - self.t0) / self.spp

    def x2t(self, x):
        return self.t0 + x * self.spp

    def visible(self, t):
        return self.t0 <= t <= self.t0 + self.span

    def fit(self, end):
        end = max(end, MIN_SPAN)
        self.span = end * 1.04
        self.t0 = -end * 0.02

    def zoom(self, factor, x, end):
        """Zoom by `factor` (<1: in) keeping the time under pixel x in place."""
        t = self.x2t(x)
        self.span = min(max(self.span * factor, MIN_SPAN), max(end, MIN_SPAN) * 2)
        self.t0 = t - x * self.spp
        self.clamp(end)

    def center(self, t, end):
        self.t0 = t - self.span / 2
        self.clamp(end)

    def clamp(self, end):
        lo = -self.span * 0.05
        hi = max(end - self.span * 0.95, lo)
        self.t0 = min(max(self.t0, lo), hi)


# --- drawing helpers ----------------------------------------------------------------------------

def _vline(img, x, y0, y1, color, width=1, dash=0):
    h, w = img.shape[:2]
    x0 = int(round(x))
    for xx in range(x0, x0 + width):
        if 0 <= xx < w:
            if dash:
                ys = np.arange(max(0, y0), min(h, y1))
                ys = ys[(ys // dash) % 2 == 0]
                img[ys, xx] = color
            else:
                img[max(0, y0):min(h, y1), xx] = color


def _rect(img, x0, y0, x1, y1, color):
    h, w = img.shape[:2]
    x0, x1 = max(0, int(round(x0))), min(w, int(round(x1)))
    y0, y1 = max(0, int(y0)), min(h, int(y1))
    if x1 > x0 and y1 > y0:
        img[y0:y1, x0:x1] = color


def _fit_text(text, px):
    n = max(0, int((px - 6) // CHAR_W))
    if len(text) <= n:
        return text
    return text[:max(0, n - 1)] + '…' if n > 1 else ''


# --- the editor -----------------------------------------------------------------------------------

class Editor:

    def __init__(self, comp, core):
        self.comp, self.core = comp, core
        self.view = View()
        self.fitted = False
        self.follow_paused = False
        self.prev_visible = True
        self.selected = None        # table row of the selected anchor
        self.hover = None
        self.press = None           # what the left button is doing
        self.last_click = (-1e9, 0.0, 0.0)
        self.buttons = {}
        self.prev_wheel = 0.0
        self.undo_stack = []
        self.undo_tag = None
        self.anchors, self.cols, self.header = [], {}, 0
        self.table_sig = None
        self.status_sig = None
        self.statuses = {}
        self.duration = core.DEFAULT_DURATION
        self.peaks = None
        self.audio_key = None
        self.audio_note = ''
        self.proc = None
        self.image = None
        self.scene = None
        self.labels = None
        self.chip_rects = []
        self.synced = {}
        self.now = 0.0
        self.size = (0, 0)
        self.playhead = None
        self.playing = False
        self.warned = set()
        self.ticks = 0
        self.last_error = ''
        self.t = 0.0                # the own clock, without a Machine or an audio operator
        self.last_now = None
        self.controls = {}          # Play / Speed / Loop as last agreed with the Machine
        self.pos_seen = None        # Position as last written or read
        self.last_audio_op = None

    # -- small things ----------------------------------------------------------

    def _par(self, name, default=None):
        p = self.comp.par[name]
        if p is None:
            return default
        try:
            return p.eval()
        except Exception:
            return default

    def fail(self, where):
        """Print an exception once (not every frame) and keep it for diagnose()."""
        text = traceback.format_exc()
        if text != self.last_error:
            print(f'{self.comp.path}: {where} failed\n{text}')
        self.last_error = text

    def warn(self, key, text):
        if key not in self.warned:
            self.warned.add(key)
            print(f'{self.comp.path}: {text}')

    def panel(self, name):
        try:
            v = getattr(self.comp.panel, name)
        except Exception:
            return 0.0
        try:
            return float(getattr(v, 'val', v) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def inside(self):
        return self.panel('inside') > 0.5 or self.panel('rollover') > 0.5

    # -- what it edits and follows ---------------------------------------------

    def machine(self):
        m = self._par('Machine')
        return m or None

    def table(self):
        """The cue table: the Cues parameter, else what feeds the Machine's
        first input."""
        t = self._par('Cues')
        if t:
            return t
        m = self.machine()
        try:
            ins = m.inputs if m is not None else []
            return ins[0] if ins else None
        except Exception:
            return None

    def rows(self):
        t = self.table()
        if t is None:
            return []
        if getattr(t, 'isTable', True):
            return [[c.val for c in r] for r in t.rows()]
        return [line.split('\t') for line in t.text.splitlines()]

    def machine_state(self):
        """(time, duration, playing) from the Machine: a Trigger Machine COMP
        (its `status` CHOP) or any CHOP with `time` and `duration` channels."""
        m = self.machine()
        if m is None:
            return None, None, False
        src = m.op('status') if getattr(m, 'isCOMP', False) else m
        if src is None:
            return None, None, False

        def ch(name):
            try:
                c = src[name]
                return float(c.eval()) if c is not None else None
            except Exception:
                return None
        return ch('time'), ch('duration'), bool(ch('playing'))

    def machine_module(self):
        m = self.machine()
        try:
            d = m.op('machine') if m is not None and getattr(m, 'isCOMP', False) else None
            return d.module if d is not None else None
        except Exception:
            return None

    def read_statuses(self):
        """index -> (status, ease seconds) from the Machine's `resolved` DAT."""
        m = self.machine()
        d = m.op('resolved') if m is not None and getattr(m, 'isCOMP', False) else None
        if d is None:
            if self.statuses:
                self.statuses, self.status_sig = {}, None
            return
        text = d.text
        if text == self.status_sig:
            return
        self.status_sig = text
        rows = [[c.val for c in r] for r in d.rows()]
        out = {}
        if rows:
            head = [c.lower() for c in rows[0]]
            ix = {n: head.index(n) for n in ('index', 'status', 'ease_s') if n in head}
            for r in rows[1:]:
                try:
                    i = int(r[ix['index']])
                except (KeyError, ValueError, IndexError):
                    continue
                st = r[ix['status']] if 'status' in ix else 'ok'
                try:
                    es = float(r[ix['ease_s']]) if 'ease_s' in ix else 0.0
                except ValueError:
                    es = 0.0
                out[i] = (st, es)
        self.statuses = out

    def end(self):
        """Where the content ends: the duration, or the last anchor past it."""
        last = max([a.seconds for a in self.anchors if a.seconds is not None] or [0.0])
        return max(self.duration, last)

    # -- loading -----------------------------------------------------------------

    def load(self, force=False):
        rows = self.rows()
        sig = (tuple(tuple(r) for r in rows), self.duration)
        if not force and sig == self.table_sig:
            return False
        self.table_sig = sig
        self.anchors, self.cols, self.header = read_anchors(self.core, rows, self.duration)
        if self.selected is not None and self.anchor(self.selected) is None:
            self.selected = None
        return True

    def anchor(self, row):
        return next((a for a in self.anchors if a.row == row), None)

    def timed(self):
        return sorted((a for a in self.anchors if a.seconds is not None),
                      key=lambda a: (a.seconds, a.row))

    # -- audio ---------------------------------------------------------------------

    def audio_op(self):
        """The Audio File In CHOP (or Movie File In TOP) of the Audio OP parameter."""
        o = self._par('Audioop')
        return o or None

    def audio_path(self):
        p = str(self._par('Audio', '') or '').strip()
        a = self.audio_op()
        if a is not None:
            try:
                f = a.par['file']
                p = str(f.eval()).strip() if f is not None else ''
            except Exception:
                p = ''
        if not p:
            m = self.machine()
            try:
                media = m.par.Media.eval() if m is not None and m.par['Media'] is not None else None
                f = media.par['file'] if media is not None else None
                p = str(f.eval()).strip() if f is not None else ''
            except Exception:
                p = ''
        if not p:
            p = demo_audio()
        if p and not os.path.isabs(p):
            try:
                p = os.path.join(project.folder, p)            # noqa: F821 -- TD global
            except NameError:
                pass
        return p

    def load_audio(self, force=False):
        path = self.audio_path()
        key = (path, os.path.getmtime(path) if path and os.path.isfile(path) else None)
        if self.proc is not None:
            self._poll_ffmpeg()
        if key == self.audio_key and not force:
            return
        self.audio_key = key
        self._stop_ffmpeg()
        self.peaks = None
        if not path:
            self.audio_note = ''
            return
        if not os.path.isfile(path):
            self.audio_note = 'audio file not found'
            return
        if path.lower().endswith(('.wav', '.wave')):
            try:
                data, rate = read_wav(path)
                self.peaks = peaks_from_samples(data, rate)
                self.audio_note = ''
                return
            except Exception as e:
                print(f'{self.comp.path}: reading {path} directly failed ({e}), trying ffmpeg')
        self._start_ffmpeg(path)

    def _start_ffmpeg(self, path):
        exe = find_ffmpeg(str(self._par('Ffmpeg', '') or '').strip())
        if exe is None:
            self.audio_note = 'no ffmpeg: no waveform (wav files work without it)'
            self.warn('ffmpeg', 'ffmpeg not found -- set Ffmpeg to its path for a waveform '
                      'of non-wav files')
            return
        fd, out = tempfile.mkstemp(prefix='cues_peaks_', suffix='.raw')
        os.close(fd)
        try:
            self.proc = (subprocess.Popen(
                [exe, '-v', 'error', '-y', '-i', path, '-vn', '-ac', '1',
                 '-ar', str(DECODE_RATE), '-f', 's16le', out],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL), out)
            self.audio_note = 'reading audio…'
        except OSError as e:
            self.audio_note = f'ffmpeg failed: {e}'
            self._remove(out)

    def _poll_ffmpeg(self):
        proc, out = self.proc
        code = proc.poll()
        if code is None:
            return
        self.proc = None
        try:
            if code != 0:
                self.audio_note = f'ffmpeg could not read the audio (exit {code})'
                return
            data = np.fromfile(out, '<i2').astype(np.float32) / 32768.0
            self.peaks = peaks_from_samples(data, DECODE_RATE)
            self.audio_note = ''
            self.scene = None
        finally:
            self._remove(out)

    def _stop_ffmpeg(self):
        if self.proc is not None:
            proc, out = self.proc
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass
            self._remove(out)
            self.proc = None

    @staticmethod
    def _remove(path):
        try:
            os.remove(path)
        except OSError:
            pass

    # -- every frame ---------------------------------------------------------------

    def tick(self, now):
        self.ticks += 1
        self.now = now
        w = int(self._par('w', 1000) or 1000)
        h = int(self._par('h', 300) or 300)
        self.size = (max(w, 32), max(h, RULER + CHIPS + 20))
        self.view.width = self.size[0]

        self.position_in()
        t, d, playing = self.transport(now)
        self.load_audio()
        self.duration = self.pick_duration(d)
        self.playhead, self.playing = t, playing
        self.position_out()
        self.load()
        self.read_statuses()
        for a in self.anchors:
            a.status, a.ease_s = self.statuses.get(a.index, ('ok', 0.0))

        if not self.fitted:
            self.view.fit(self.end())
            self.fitted = True
        self.mouse()
        self.follow()
        self.sync_pars()
        self.render_if_changed()

    def pick_duration(self, machine_d):
        """Own Duration, else the Machine's when it has a real one (its
        Duration or Media set -- not its 60 s fallback), else the audio
        length, else 60."""
        own = self._par('Duration', 0)
        try:
            if own and float(own) > 0:
                return float(own)
        except (TypeError, ValueError):
            pass
        m = self.machine()
        if machine_d and m is not None:
            real = not getattr(m, 'isCOMP', False)          # a plain CHOP: trust it
            for name in ('Duration', 'Media'):
                try:
                    p = m.par[name]
                    real = real or bool(p is not None and p.eval())
                except Exception:
                    pass
            if real:
                return float(machine_d)
        return self.core.effective_duration(
            None, self.peaks.length if self.peaks is not None else None)

    def follow(self):
        ph, v = self.playhead, self.view
        if ph is None:
            return
        visible = v.visible(ph)
        if self.follow_paused:
            if visible and not self.prev_visible:
                self.follow_paused = False
        elif self._par('Follow', True) and self.playing and self.press is None:
            lo, hi = FOLLOW_AT
            if ph > v.t0 + v.span * hi or ph < v.t0:
                v.t0 = ph - v.span * lo
                v.clamp(self.end())
        self.prev_visible = v.visible(ph)

    def pause_follow(self):
        if self.playhead is not None:
            self.follow_paused = True
            self.prev_visible = self.view.visible(self.playhead)

    def resume_follow(self):
        self.follow_paused = False

    # -- the mouse -------------------------------------------------------------------

    def zone(self, y):
        h = self.size[1]
        if y < RULER:
            return 'ruler'
        if y >= h - CHIPS:
            return 'chips'
        return 'wave'

    def mouse(self):
        w, h = self.size
        x = self.panel('u') * w
        y = (1.0 - self.panel('v')) * h
        left, right = self.panel('lselect') > 0.5, self.panel('rselect') > 0.5
        was_left = self.buttons.get('l', False)
        was_right = self.buttons.get('r', False)
        self.buttons = {'l': left, 'r': right}

        if left and not was_left:
            self.on_press(x, y)
        elif left and self.press is not None:
            self.on_drag(x, y)
        elif not left and was_left:
            self.on_release(x, y)
        if right and not was_right:
            self.on_right(x, y)

        wheel = self.panel('wheel')
        if wheel != self.prev_wheel and wheel != 0:
            step = wheel - self.prev_wheel
            self.view.zoom(1 / ZOOM_STEP if step > 0 else ZOOM_STEP, x, self.end())
            self.pause_follow()
        self.prev_wheel = wheel

        a = self.anchor_at(x) if self.inside() and self.zone(y) == 'wave' else None
        self.hover = a.row if a is not None else None

    def anchor_at(self, x):
        best, dist = None, GRAB + 1
        for a in self.timed():
            d = abs(self.view.t2x(a.seconds) - x)
            if d < dist or (d == dist and best is not None and a.row == self.selected):
                best, dist = a, d
        return best

    def chip_at(self, x):
        for x0, x1, row in self.chip_rects:
            if x0 <= x < x1:
                return self.anchor(row)
        return None

    def on_press(self, x, y):
        t0, x0, y0 = self.last_click
        double = self.now - t0 < DOUBLE and abs(x - x0) < 6 and abs(y - y0) < 6
        self.last_click = (-1e9, 0.0, 0.0) if double else (self.now, x, y)
        zone = self.zone(y)
        self.press = None
        if zone == 'ruler':
            self.press = {'kind': 'seek', 'x': x}
            self.resume_follow()
            self.seek(self.view.x2t(x))
        elif zone == 'chips':
            a = self.chip_at(x)
            if a is not None:
                self.select(a.row, scroll='center')
                if double:
                    self.open_params()
        else:
            a = self.anchor_at(x)
            if a is not None:
                self.select(a.row)
                if double:
                    self.open_params()
                self.press = {'kind': 'move', 'x': x, 'row': a.row, 'from': a.seconds,
                              'moved': False}
            elif double:
                self.add(self.view.x2t(x))
            else:
                self.press = {'kind': 'pan', 'x': x, 't0': self.view.t0, 'moved': False}

    def on_drag(self, x, y):
        p = self.press
        if p['kind'] == 'seek':
            if abs(x - p['x']) >= 1:
                p['x'] = x
                self.seek(self.view.x2t(x))
            return
        if not p['moved'] and abs(x - p['x']) < DRAG_PX:
            return
        if p['kind'] == 'move':
            if not p['moved']:
                self.push_undo(('move', p['row'], self.now))
            p['moved'] = True
            self.set_time(p['row'], p['from'] + (x - p['x']) * self.view.spp)
        elif p['kind'] == 'pan':
            p['moved'] = True
            self.view.t0 = p['t0'] - (x - p['x']) * self.view.spp
            self.view.clamp(self.end())
            self.pause_follow()

    def on_release(self, x, y):
        p, self.press = self.press, None
        if p is None:
            return
        if p['kind'] == 'pan' and not p['moved']:
            self.select(None)
        elif p['kind'] == 'move' and p['moved']:
            self.autosave()

    def on_right(self, x, y):
        if self.zone(y) == 'wave':
            a = self.anchor_at(x)
        elif self.zone(y) == 'chips':
            a = self.chip_at(x)
        else:
            a = None
        if a is not None:
            self.delete(a.row)

    # -- keys -------------------------------------------------------------------------

    def on_key(self, k):
        if self._par('Logkeys', False):
            print(f'{self.comp.path}: {k} inside={self.inside()}')
        if not k.down or not self.inside():
            return
        n = k.name
        sel = self.anchor(self.selected) if self.selected is not None else None
        if n in ('left', 'right'):
            step = (FINE if k.shift else NUDGE) * (-1 if n == 'left' else 1)
            if sel is not None and sel.seconds is not None:
                self.push_undo(('nudge', sel.row))
                self.set_time(sel.row, sel.seconds + step)
                self.keep_visible(sel.seconds + step)
                self.autosave()
            elif self.playhead is not None:
                self.seek(self.playhead + step * 10)
        elif n in ('up', 'down', 'tab'):
            self.select_step(-1 if n == 'up' or (n == 'tab' and k.shift) else 1)
        elif n in ('delete', 'backspace'):
            if sel is not None:
                self.delete(sel.row)
        elif n == 'z' and k.ctrl:
            self.undo()
        elif n == 's' and k.ctrl:
            self.save()
        elif n == 'escape':
            self.select(None)
        elif n == 'f':
            self.resume_follow()
            if self.playhead is not None:
                self.view.center(self.playhead, self.end())
        elif n in ('0', 'home'):
            self.fit()
        elif n in ('=', '+'):
            self.zoom_key(1 / ZOOM_STEP)
        elif n == '-':
            self.zoom_key(ZOOM_STEP)
        elif n == 'space':
            self.toggle_play()
        elif n in ('t', 'enter'):
            if self.playhead is not None:
                self.add(self.playhead)

    def zoom_key(self, factor):
        v = self.view
        at = self.playhead if self.playhead is not None and v.visible(self.playhead) \
            else v.t0 + v.span / 2
        v.zoom(factor, v.t2x(at), self.end())
        self.pause_follow()

    def select_step(self, d):
        timed = self.timed()
        if not timed:
            return
        cur = self.anchor(self.selected) if self.selected is not None else None
        if cur is not None and cur in timed:
            i = timed.index(cur) + d
        else:
            ref = self.playhead if self.playhead is not None else self.view.t0
            later = [i for i, a in enumerate(timed) if a.seconds > ref]
            i = (later[0] if later else len(timed)) + (0 if d > 0 else -1)
        i = min(max(i, 0), len(timed) - 1)
        self.select(timed[i].row, scroll='visible')

    # -- edits --------------------------------------------------------------------------

    def editable(self):
        t = self.table()
        if t is None:
            self.warn('no-table', 'no cue table -- set Cues, or wire one into the Machine')
            return None
        if not getattr(t, 'isTable', False) or getattr(t, 'inputs', None):
            self.warn(('readonly', t.path), f'{t.path} cannot be edited -- use a Table DAT '
                      'without inputs (Sync to File keeps it in a .tsv)')
            return None
        return t

    def column(self, t, name):
        """The column of `name`, added (to the header, if there is one) when missing."""
        if name in self.cols:
            c = self.cols[name]
        elif self.header:
            c = t.numCols
            t.appendCol([name])
            self.cols[name] = c
        else:
            c = self.core.CUE_COLUMNS.index(name)
        while t.numCols <= c:
            t.appendCol([''])
        return c

    def set_cell(self, row, name, text):
        t = self.editable()
        if t is None:
            return False
        c = self.column(t, name)
        if t[row, c].val != text:
            t[row, c] = text
        self.load(force=True)
        return True

    def set_time(self, row, seconds):
        a = self.anchor(row)
        if a is None:
            return
        self.set_cell(row, TIME, format_time(max(0.0, seconds), a.text, self.duration))

    def add(self, seconds):
        t = self.editable()
        if t is None:
            return
        self.push_undo(('add',))
        if t.numRows == 0:
            t.appendRow(list(self.core.CUE_COLUMNS))
            self.cols, self.header = {n: i for i, n in enumerate(self.core.CUE_COLUMNS)}, 1
        width = max(t.numCols, 1 + max(self.cols.values() or [0]))
        cells = [''] * width
        cells[self.cols.get(TIME, 0)] = format_time(seconds)
        t.appendRow(cells)
        self.load(force=True)
        self.select(t.numRows - 1)
        self.autosave()

    def delete(self, row):
        """Blank the row: the rows after it keep their index."""
        t = self.editable()
        if t is None or self.anchor(row) is None:
            return
        self.push_undo(('delete',))
        for c in range(t.numCols):
            t[row, c] = ''
        if self.selected == row:
            self.selected = None
        self.load(force=True)
        self.autosave()

    def push_undo(self, tag=None):
        """Remember the table before an edit. A repeat of the same nudge
        within a second is one step."""
        if tag is not None and tag[0] == 'nudge' and self.undo_tag is not None \
                and self.undo_tag[0][:2] == tag[:2] and self.now - self.undo_tag[1] < 1.0:
            self.undo_tag = (tag, self.now)
            return
        self.undo_tag = (tag or ('',), self.now)
        self.undo_stack.append(self.rows())
        del self.undo_stack[:-UNDO_DEPTH]

    def undo(self):
        t = self.editable()
        if t is None or not self.undo_stack:
            return
        rows = self.undo_stack.pop()
        self.undo_tag = None
        t.clear()
        for r in rows:
            t.appendRow(r)
        self.load(force=True)
        self.autosave()

    def select(self, row, scroll=None):
        self.selected = row
        a = self.anchor(row) if row is not None else None
        if a is None or a.seconds is None:
            return
        if scroll == 'center':
            self.view.center(a.seconds, self.end())
            self.pause_follow()
        elif scroll == 'visible':
            self.keep_visible(a.seconds)

    def keep_visible(self, t):
        v = self.view
        if not (v.t0 + v.span * 0.02 <= t <= v.t0 + v.span * 0.98):
            v.center(t, self.end())
            self.pause_follow()

    def fit(self):
        self.view.fit(self.end())
        self.pause_follow()

    # -- playback: through the Machine, else the audio operator, else silent ---

    def source(self):
        if self.machine() is not None:
            return 'machine'
        return 'media' if self.audio_op() is not None else 'internal'

    def machine_obj(self):
        """The Machine object of a Trigger Machine COMP (None for a plain CHOP)."""
        mod = self.machine_module()
        try:
            return mod.get(self.machine()) if mod is not None else None
        except Exception:
            return None

    def transport(self, now):
        """(time, duration or None, playing) -- and the own clock advanced."""
        dt = 0.0 if self.last_now is None else min(max(now - self.last_now, 0.0), 0.5)
        self.last_now = now
        src = self.source()
        if src == 'machine':
            self.sync_controls()
            return self.machine_state()
        playing = bool(self._par('Play', False))
        if src == 'media':
            self.sync_media()
            t = self.media_time()
            return t, None, playing
        if playing:
            self.t += dt * float(self._par('Speed', 1.0) or 0.0)
            d = self.duration
            if self.t >= d:
                if self._par('Loop', False) and d > 0:
                    self.t %= d
                else:
                    self.t = d
                    self.set_play(False)
                    playing = False
            self.t = max(0.0, self.t)
        return self.t, None, playing

    def sync_controls(self):
        """Play / Speed / Loop shared with the Machine: a change on either side
        is copied to the other; at first the Machine's are taken."""
        m = self.machine()
        for name in ('Play', 'Speed', 'Loop'):
            mine, theirs = self.comp.par[name], m.par[name] if m is not None else None
            if mine is None or theirs is None:
                continue
            a, b = mine.eval(), theirs.eval()
            last = self.controls.get(name, _UNSET)
            if last is _UNSET or (a == last and b != last):
                if a != b:
                    mine.val = b
                self.controls[name] = b
            elif a != last:
                theirs.val = a
                self.controls[name] = a

    def set_play(self, on):
        p = self.comp.par['Play']
        if p is not None and bool(p.eval()) != bool(on):
            p.val = bool(on)

    def toggle_play(self):
        self.set_play(not self._par('Play', False))

    # the audio operator, without a Machine: played like the Machine plays Media

    def sync_media(self):
        """Play / Speed shared with the audio operator both ways (its own state
        is taken when it is first seen); its position, a Cue on it too, is
        the playhead."""
        a = self.audio_op()
        old = self.last_audio_op
        if old is not a:
            self.media_agreed = {}
        if old is not None and old is not a:
            try:
                if old.par['play'] is not None:
                    old.par.play = False
            except Exception:
                pass
        self.last_audio_op = a
        if a is None:
            return
        for name, theirs, cast in (('Play', 'play', bool), ('Speed', 'speed', float)):
            mine, p = self.comp.par[name], a.par[theirs]
            if mine is None or p is None:
                continue
            try:
                self.core.sync_two_way(self.media_agreed, name, mine, p, cast)
            except Exception as e:
                self.warn(('media', theirs), f'cannot sync {a.path} {theirs}: {e}')

    def media_time(self):
        """Seconds into the audio operator, from the `media_info` Info CHOP."""
        a, info = self.audio_op(), self.comp.op('media_info')
        if a is None or info is None:
            return None

        def val(name):
            c = info[name]
            return float(c.eval()) if c is not None else None
        rate = val('sample_rate')
        pos = val('index') if getattr(a, 'family', '') == 'TOP' else val('sample')
        if not rate or pos is None:
            self.warn('media-info', f'cannot read the position of {a.path}')
            return None
        return pos / rate

    def cue_media(self, t):
        a = self.audio_op()
        if a is None or a.par['cuepoint'] is None or a.par['cuepulse'] is None:
            self.warn('cue', 'the audio operator has no Cue Point -- use an Audio File In CHOP')
            return
        pm = a.par['playmode']
        if pm is not None and 'seq' not in str(pm.eval()).lower():
            self.warn('playmode', f'{a.path} Play Mode is not Sequential -- TD only cues in '
                      'Sequential')
        a.par.cuepoint = self.cue_value(a, t)
        a.par.cuepulse.pulse()

    def cue_value(self, a, t):
        """t seconds in the operator's own Cue Point Unit (left as it is)."""
        unit = a.par['cuepointunit']
        name = str(unit.eval()).lower() if unit is not None else 'sec'
        if 'sec' in name:
            return t
        if 'frac' in name:
            length = self.peaks.length if self.peaks is not None else self.duration
            return t / length if length else 0.0
        info = self.comp.op('media_info')
        rate = info['sample_rate'] if info is not None else None
        rate = float(rate.eval()) if rate is not None else 0.0
        if rate:
            return t * rate                         # samples (or frames)
        self.warn('cue-unit', f'{a.path} Cue Point Unit is {name}, rate unknown -- '
                  'set it to seconds')
        return t

    def seek(self, t):
        t = min(max(0.0, t), self.duration)
        src = self.source()
        if src == 'machine':
            mod = self.machine_module()
            if mod is None or not hasattr(mod, 'seek'):
                self.warn('seek', 'seeking needs a Trigger Machine as Machine')
                return
            mod.seek(self.machine(), t)
        elif src == 'media':
            self.cue_media(t)
        else:
            self.t = t

    def start(self):
        m = self.machine_obj()
        if self.source() == 'machine':
            if m is not None:
                m.start()
            return
        self.seek(0.0)
        self.set_play(True)

    def stop(self):
        m = self.machine_obj()
        if self.source() == 'machine':
            if m is not None:
                m.stop()
            return
        self.set_play(False)
        self.seek(0.0)

    def next(self):
        m = self.machine_obj()
        if self.source() == 'machine':
            if m is not None:
                m.next()
            return
        ph = self.playhead or 0.0
        later = [a.seconds for a in self.timed() if a.seconds > ph + 1e-6]
        if later:
            self.seek(min(later))

    # -- Position: 0..1 of the duration, out and in --

    def _position_par(self):
        p = self.comp.par['Position']
        return p if p is not None and self.duration > 0 else None

    def position_in(self):
        """Position changed from outside (by hand, an expression, an export): seek."""
        p = self._position_par()
        if p is None:
            return
        v = float(p.eval())
        if self.pos_seen is not None and abs(v - self.pos_seen) > 1e-6:
            self.seek(v * self.duration)
            if self.source() == 'internal':
                self.t = v * self.duration
        self.pos_seen = v

    def position_out(self):
        """Position shows where playback is -- unless something else drives it."""
        p = self._position_par()
        if p is None or self.playhead is None or not _constant_mode(p):
            return
        v = round(min(max(self.playhead / self.duration, 0.0), 1.0), 6)
        if abs(float(p.eval()) - v) > 1e-7:
            p.val = v
        self.pos_seen = v

    def open_params(self):
        try:
            self.comp.currentPage = 'Anchor'
        except Exception:
            pass
        try:
            self.comp.openParameters()
        except Exception:
            pass

    # -- files -----------------------------------------------------------------------------

    def file_path(self):
        p = str(self._par('File', '') or '').strip()
        if p and not os.path.isabs(p):
            try:
                p = os.path.join(project.folder, p)            # noqa: F821
            except NameError:
                pass
        return p

    def load_file(self):
        path, t = self.file_path(), self.editable()
        if not path or t is None:
            return
        try:
            with open(path, encoding='utf-8') as f:
                lines = f.read().splitlines()
        except OSError as e:
            print(f'{self.comp.path}: cannot read {path}: {e}')
            return
        self.push_undo(('load',))
        t.clear()
        for line in lines:
            t.appendRow(line.split('\t'))
        self.load(force=True)
        print(f'{self.comp.path}: loaded {len(lines)} row(s) from {path}')

    def save(self, quiet=False):
        path = self.file_path()
        if not path:
            if not quiet:
                print(f'{self.comp.path}: Save -- set File first')
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write('\n'.join('\t'.join(r) for r in self.rows()) + '\n')
        except OSError as e:
            print(f'{self.comp.path}: cannot write {path}: {e}')
            return
        if not quiet:
            print(f'{self.comp.path}: saved {path}')

    def autosave(self):
        if self._par('Autosave', False):
            self.save(quiet=True)

    # -- the Anchor page ---------------------------------------------------------------------

    def _set_par(self, name, value):
        p = self.comp.par[name]
        if p is None:
            return
        if self.synced.get(name) != value or str(p.eval()) != value:
            self.synced[name] = value
            ro = getattr(p, 'readOnly', False)
            if ro:
                p.readOnly = False
            p.val = value
            if ro:
                p.readOnly = True

    def sync_pars(self):
        a = self.anchor(self.selected) if self.selected is not None else None
        if a is None:
            self._set_par('Selected', 'none')
            self._set_par('Aseconds', '')
            for name in ANCHOR_PARS:
                self._set_par(name, '')
            return
        self._set_par('Aseconds', 'bad time' if a.seconds is None else
                      f'{a.seconds:.3f} s' + (f'  ({a.text} of {self.duration:g} s)'
                                              if a.relative else ''))
        state = '' if a.status == 'ok' else f' ({a.status})'
        self._set_par('Selected', f'{a.index}: {a.event or "(no event)"}{state}')
        for name, field in (('Atime', a.text), ('Aevent', a.event), ('Aease', a.ease),
                            ('Aduration', a.ease_dur)):
            self._set_par(name, field)

    def on_par(self, par):
        name = par.name
        try:
            if name in ANCHOR_PARS:
                value = str(par.eval())
                if self.synced.get(name) == value:
                    return                              # our own write coming back
                self.synced[name] = value
                a = self.anchor(self.selected) if self.selected is not None else None
                if a is None:
                    print(f'{self.comp.path}: select an anchor first')
                    return
                self.push_undo(('par', name))
                self.set_cell(a.row, ANCHOR_PARS[name], value.strip())
                self.autosave()
            elif name == 'Fit':
                self.fit()
            elif name in ('Start', 'Stop', 'Next'):
                {'Start': self.start, 'Stop': self.stop, 'Next': self.next}[name]()
            elif name == 'Audio':                   # the file or the operator: the last set
                if str(par.eval()).strip() and self.audio_op() is not None:
                    self.comp.par.Audioop.val = ''
            elif name == 'Audioop':
                if par.eval() and str(self._par('Audio', '') or '').strip():
                    self.comp.par.Audio.val = ''
            elif name == 'Undo':
                self.undo()
            elif name == 'Add':
                self.add(self.playhead if self.playhead is not None
                         else self.view.t0 + self.view.span / 2)
            elif name == 'Delete':
                if self.selected is not None:
                    self.delete(self.selected)
            elif name == 'Load':
                self.load_file()
            elif name == 'Save':
                self.save()
            elif name == 'Reloadaudio':
                self.load_audio(force=True)
        except Exception:
            print(f'{self.comp.path}: {name} failed\n{traceback.format_exc()}')

    # -- the picture ---------------------------------------------------------------------------

    def render_if_changed(self):
        v, (w, h) = self.view, self.size
        ph = None if self.playhead is None else int(round(v.t2x(self.playhead)))
        scene = (w, h, round(v.t0, 9), round(v.span, 9), ph, self.selected, self.hover,
                 self.table_sig, self.status_sig, id(self.peaks), self.audio_note,
                 self.duration)
        if scene == self.scene:
            return False
        self.scene = scene
        self.image, labels = self.render()
        canvas = self.comp.op('canvas')
        if canvas is not None:
            try:
                canvas.cook(force=True)
            except Exception:
                pass
        self.write_labels(labels)
        return True

    def render(self):
        """(image rows top-down, uint8 RGBA; [(x, y from top, text)])."""
        w, h = self.size
        v = self.view
        img = np.empty((h, w, 4), np.uint8)
        img[:] = BG
        labels = []
        top, bottom = RULER, h - CHIPS
        wave_h = bottom - top

        # past the end
        xe = v.t2x(self.duration)
        _rect(img, xe, top, w, bottom, PAST_END)
        _rect(img, 0, top, v.t2x(0), bottom, PAST_END)

        # grid and ruler
        _rect(img, 0, 0, w, RULER, RULER_BG)
        step = tick_step(v.spp)
        minor = step / 5 if step / 5 / v.spp >= 8 else None
        if minor:
            k = int(np.floor(v.t0 / minor))
            while k * minor <= v.t0 + v.span:
                _vline(img, v.t2x(k * minor), RULER - 4, RULER, TICK)
                k += 1
        k = int(np.floor(v.t0 / step))
        while k * step <= v.t0 + v.span:
            t = k * step
            x = v.t2x(t)
            _vline(img, x, top, bottom, GRID)
            _vline(img, x, RULER - 9, RULER, TICK)
            labels.append((x + 3, RULER / 2 - 2, clock_label(t, step)))
            k += 1

        # waveform
        if self.peaks is not None:
            pk, rm = self.peaks.columns(v.t0, v.spp, w)
            half = wave_h / 2.0 - 2
            yy = np.abs(np.arange(wave_h, dtype=np.float32) + 0.5 - wave_h / 2.0)[:, None]
            area = img[top:bottom]
            area[yy <= np.maximum(pk * half, 0.0)[None, :]] = WAVE
            area[yy <= np.maximum(rm * half, 0.0)[None, :]] = WAVE_RMS
            area[(yy < 0.6) & (pk[None, :] == 0)] = GRID

        _vline(img, xe, top, bottom, END_LINE)

        # anchors, with their ease as a band along the bottom
        rows_end = [-1e9] * LABEL_ROWS
        for a in self.timed():
            x = v.t2x(a.seconds)
            if x < -CHIP_MAX or x > w + 2:
                continue
            past = a.seconds > self.duration + 1e-9
            sel, hov = a.row == self.selected, a.row == self.hover
            col = rgb(hue_of(a.index), 0.12 if past else 0.65, 1.0 if sel else 0.9)
            dim = rgb(hue_of(a.index), 0.12 if past else 0.7, 0.75 if sel else 0.42)
            bad = a.status != 'ok'
            if a.ease_s > 0:
                _rect(img, x, bottom - 4, v.t2x(a.seconds + a.ease_s), bottom, dim)
            _vline(img, x - (1 if sel else 0), top, bottom, col,
                   width=3 if sel else (2 if hov else 1), dash=4 if bad else 0)
            text = ('! ' if bad else '') + a.label
            lw = min(len(text) * CHAR_W + 8, CHIP_MAX)
            r = next((i for i, e in enumerate(rows_end) if e < x), None)
            if r is None:
                r = int(np.argmin(rows_end))
            rows_end[r] = x + lw
            y0 = top + 2 + r * LABEL_H
            _rect(img, x, y0, x + lw, y0 + LABEL_H - 2, col if sel else dim)
            labels.append((x + 4, y0 + (LABEL_H - 2) / 2, _fit_text(text, lw)))

        # playhead
        if self.playhead is not None:
            _vline(img, v.t2x(self.playhead), 0, bottom, PLAYHEAD, width=1)

        # chips
        _rect(img, 0, bottom, w, h, CHIPS_BG)
        timed = self.timed()
        self.chip_rects = []
        if timed:
            cw = min(w / len(timed), CHIP_MAX)
            for i, a in enumerate(timed):
                x0, x1 = i * cw, (i + 1) * cw
                sel = a.row == self.selected
                past = a.seconds > self.duration + 1e-9
                fill = rgb(hue_of(a.index), 0.12 if past else 0.7, 0.85 if sel else 0.38)
                if sel:
                    _rect(img, x0, bottom + 1, x1 - 1, h, PLAYHEAD)
                    _rect(img, x0 + 2, bottom + 3, x1 - 3, h - 2, fill)
                else:
                    _rect(img, x0, bottom + 2, x1 - 2, h - 1, fill)
                text = ('! ' if a.status != 'ok' else '') + a.label
                labels.append((x0 + 4, bottom + CHIPS / 2, _fit_text(text, cw - 4)))
                self.chip_rects.append((x0, x1, a.row))

        if self.audio_note:
            labels.append((w - len(self.audio_note) * CHAR_W - 8, RULER / 2 - 2,
                           self.audio_note))
        return img, labels

    def cook(self, script_op):
        img = self.image
        if img is None:
            img = np.zeros((max(self.size[1], 2), max(self.size[0], 2), 4), np.uint8)
            img[:] = BG
        script_op.copyNumpyArray(np.ascontiguousarray(img[::-1]))   # TD: row 0 at the bottom

    def write_labels(self, labels):
        """The Text TOP's Specification DAT: x, y (from the bottom), text."""
        h = self.size[1]
        rows = [('x', 'y', 'text')] + [(f'{x:.0f}', f'{h - y - BASELINE:.0f}', t)
                                       for x, y, t in labels if t]
        if rows == self.labels:
            return
        self.labels = rows
        d = self.comp.op('labels')
        if d is not None:
            d.clear()
            for r in rows:
                d.appendRow(list(r))
        top = self.comp.op('labels_top')
        if top is not None:
            for name, value in (('resolutionw', self.size[0]), ('resolutionh', h)):
                p = top.par[name]
                if p is not None and p.eval() != value:
                    p.val = value
