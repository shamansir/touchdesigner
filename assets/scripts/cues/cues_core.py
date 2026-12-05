"""Cue table -> parameter states over time. TD-free: the Trigger Machine embeds
this module; the tests run it against a mock. Design: SPEC.md.

    rows    = read_cues(table_rows)                  # list of Cue
    mapping = read_mapping(mapping_rows, panel_pairs)
    resolved = resolve(rows, mapping, root, duration)
    tl = Timeline(resolved, duration, baseline)
    tl.state_at(t)        # {(op path, par name): value} for every target
    tl.status_at(t)       # event / value / progress / ease / time / duration
    tl.crossed(t0, t1)    # events to fire (pulses, callbacks) moving forward
    tl.next_time(t)       # for the Next pulse

Only duck typing on the TD side: root.op(path), op.par[name], op.inputs,
op.type, op.path, and Par's isPulse / isMenu / isToggle / isNumber / isInt /
isString / menuNames / menuLabels / name / eval().
"""

import bisect
import math
import re

DEFAULT_DURATION = 60.0
EPS = 1e-9

# --- statuses -------------------------------------------------------------------

OK = 'ok'
BAD_TIME = 'bad time'
UNKNOWN_ID = 'unknown id'
BAD_ADDRESS = 'bad address'
NO_OP = 'no such op'
NO_PAR = 'no such par'
BAD_VALUE = 'bad value'
BAD_EASE = 'bad ease'
BAD_EASE_DURATION = 'bad ease duration'
EASE_IGNORED = 'ease ignored'          # notes, not statuses: the row still works
EASE_TO_NEXT = 'ease to next'          # no ease duration: until the next event
EASE_TO_END = 'ease to end'            # ... or, for the last one, the duration
ID_HINT = 'ids start with #'           # a bare word that is a mapped id
ID_PREFIX = '#'

# how far a failed address got -- the deepest failure is the one reported
_DEPTH = {BAD_ADDRESS: 0, NO_OP: 1, NO_PAR: 2, BAD_VALUE: 3}

# --- target kinds -----------------------------------------------------------------

NUMBER, SWITCH, MENU, TOGGLE, STRING, PULSE = \
    'number', 'switch', 'menu', 'toggle', 'string', 'pulse'
EASEABLE = (NUMBER, SWITCH)


# --- easing -----------------------------------------------------------------------

def _in_out(f_in):
    """easeInOut from an easeIn: first half accelerates, second mirrors it."""
    return lambda t: f_in(2 * t) / 2 if t < .5 else 1 - f_in(2 - 2 * t) / 2


_BACK = 1.70158
_IN = {
    'quad':  lambda t: t ** 2,
    'cubic': lambda t: t ** 3,
    'quart': lambda t: t ** 4,
    'quint': lambda t: t ** 5,
    'sine':  lambda t: 1 - math.cos(t * math.pi / 2),
    'expo':  lambda t: 0.0 if t <= 0 else 2 ** (10 * t - 10),
    'circ':  lambda t: 1 - math.sqrt(max(0.0, 1 - t * t)),
    'back':  lambda t: (_BACK + 1) * t ** 3 - _BACK * t ** 2,
}
EASING = {'linear': lambda t: t}
for _name, _f in _IN.items():
    EASING[f'easein{_name}'] = _f
    EASING[f'easeout{_name}'] = (lambda f: lambda t: 1 - f(1 - t))(_f)
    EASING[f'easeinout{_name}'] = _in_out(_f)


def easing(name):
    """The easing function for a name, case-insensitive; None if unknown."""
    return EASING.get((name or '').strip().lower())


# --- time ----------------------------------------------------------------------------

_CLOCK = re.compile(r'^(?:(\d+):)?(\d+):(\d+(?:\.\d*)?)$')


def parse_time(text):
    """'12.48', '12.48s', '1:30', '1:02:03.5' -> (seconds, False);
    '75%' -> (0.75, True). Raises ValueError."""
    s = str(text).strip().lower()
    if not s:
        raise ValueError('empty time')
    if s.endswith('%'):
        v = float(s[:-1])
        if v < 0:
            raise ValueError('negative time')
        return v / 100.0, True
    m = _CLOCK.match(s)
    if m:
        h, mm, ss = m.groups()
        return (int(h or 0) * 3600 + int(mm) * 60 + float(ss)), False
    if s.endswith('s'):
        s = s[:-1]
    v = float(s)
    if v < 0 or math.isnan(v) or math.isinf(v):
        raise ValueError('bad time')
    return v, False


def to_seconds(parsed, duration):
    value, relative = parsed
    return value * duration if relative else value


def effective_duration(par=None, media=None):
    """The Duration parameter, else the media length, else DEFAULT_DURATION."""
    for d in (par, media):
        try:
            if d is not None and float(d) > 0:
                return float(d)
        except (TypeError, ValueError):
            pass
    return DEFAULT_DURATION


# --- tables ----------------------------------------------------------------------------

CUE_COLUMNS = ('time', 'event', 'ease', 'duration')


def _cells(row):
    return [str(c if c is not None else '').strip() for c in row]


def _columns(rows, default):
    """(index of each column name, rows after the header). The header is
    optional: without it the columns are in `default` order. A header is a first
    row naming the first two columns, in any order."""
    rows = [_cells(r) for r in rows]
    if rows and set(default[:2]) <= {c.lower() for c in rows[0]}:
        header = [c.lower() for c in rows[0]]
        return {n: header.index(n) for n in default if n in header}, rows[1:]
    return {n: i for i, n in enumerate(default)}, rows


PLUS = '+'              # a time cell of just '+': the time of the row above that has one
COMMENT_PREFIX = '__'   # an event starting with it: a comment row
LABEL_PREFIX = '_'      # ... with one '_': a label for the next event


def row_kind(event):
    """'comment' (event starts with __), 'label' (with _) or 'event'."""
    e = (event or '').strip()
    if e.startswith(COMMENT_PREFIX):
        return 'comment'
    if e.startswith(LABEL_PREFIX):
        return 'label'
    return 'event'


def walk_rows(cols, body):
    """The rows of a cue table body that are not blank or old-style comments
    (a time cell starting with '#'), as (n, cells, kind, time, raw time):
    `time` with '+' replaced by the time of the nearest row above that has
    one -- whatever that row is (comment, label, event) -- or kept '+' if none."""
    def get(cells, name):
        i = cols.get(name)
        return cells[i] if i is not None and i < len(cells) else ''

    last = ''
    for n, cells in enumerate(body):
        if not any(cells):
            continue
        raw = get(cells, 'time')
        if raw.startswith('#'):
            continue
        if raw == PLUS:
            t = last or PLUS
        else:
            t = raw
            if raw:
                last = raw
        yield n, cells, row_kind(get(cells, 'event')), t, raw


class Cue:
    """One row of the cue table, as written. `index` is its place in the table
    below the header, from 0 -- blank, comment and label rows keep theirs, so
    fixing or breaking one row never renumbers the others. `time` has a '+'
    resolved (`follows` says so); `label`: the label rows just above it."""
    __slots__ = ('index', 'time', 'event', 'ease', 'ease_duration', 'label', 'follows')

    def __init__(self, index, time, event, ease='', ease_duration='', label='',
                 follows=False):
        self.index, self.time, self.event = index, time, event
        self.ease, self.ease_duration = ease, ease_duration
        self.label, self.follows = label, follows

    def __repr__(self):
        return f'Cue({self.index}, {self.time!r}, {self.event!r})'


def read_cues(rows):
    """Table rows (lists of cells, header optional) -> [Cue]. Skipped: blank
    rows, comments -- an event starting with '__', or a time starting with '#'
    (an event starting with '#' is an id) -- and labels (an event starting
    with '_'), which go to the next event as its `label`. A time of '+': the
    time of the row above that has one. Each Cue's `index` is its place below
    the header."""
    cols, body = _columns(rows, CUE_COLUMNS)

    def get(cells, name):
        i = cols.get(name)
        return cells[i] if i is not None and i < len(cells) else ''

    cues, labels = [], []
    for n, cells, kind, t, raw in walk_rows(cols, body):
        event = get(cells, 'event')
        if kind == 'comment':
            continue
        if kind == 'label':
            text = event.strip()[len(LABEL_PREFIX):].strip()
            if text:
                labels.append(text)
            continue
        cues.append(Cue(n, t, event, get(cells, 'ease'), get(cells, 'duration'),
                        ' · '.join(labels), raw == PLUS))
        labels = []
    return cues


ADDRESS_SEP = '|'


def _addresses(text):
    return [a.strip() for a in str(text).split(ADDRESS_SEP) if a.strip()]


def read_mapping(rows=(), panel=()):
    """{id: [address, ...]} from `id | address` rows (header optional) and
    panel (id, address) pairs. An id given several times, or an address cell
    `a | b`, drives several paths at once. The panel wins for the same id
    (its paths replace the table's). An id may be written with or without its
    '#'; rows without an address (notes) are ignored."""
    cols, body = _columns(rows, ('id', 'address'))
    table, pane = {}, {}
    for cells in body:
        i, a = cols.get('id', 0), cols.get('address', 1)
        if len(cells) > max(i, a) and bare_id(cells[i]) and cells[a]:
            table.setdefault(bare_id(cells[i]), []).extend(_addresses(cells[a]))
    for k, v in panel:
        k = bare_id(k)
        if k and str(v).strip():
            pane.setdefault(k, []).extend(_addresses(v))
    table.update(pane)
    return table


def bare_id(text):
    """'#intro' -> 'intro'; 'intro' stays."""
    t = str(text).strip()
    return t[len(ID_PREFIX):].strip() if t.startswith(ID_PREFIX) else t


# --- addresses ---------------------------------------------------------------------

class Target:
    """A resolved address: what to set, and to what."""
    __slots__ = ('op', 'par', 'kind', 'value', 'label', 'is_int')

    def __init__(self, op, par, kind, value=None, label='', is_int=False):
        self.op, self.par, self.kind = op, par, kind
        self.value, self.label, self.is_int = value, label, is_int

    @property
    def key(self):
        return (self.op.path, self.par.name)


def _par(o, name):
    """o.par[name], else its capitalized form (custom parameters); None if neither."""
    for n in (name, name[:1].upper() + name[1:].lower()):
        try:
            p = o.par[n]
        except (KeyError, AttributeError, TypeError, IndexError):
            p = None
        if p is not None:
            return p
    return None


def _number(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _is_switch_index(o, p):
    return getattr(o, 'type', '') == 'switch' and p.name == 'index'


def _value(o, p, text):
    """(kind, value, label) for setting par p of op o to `text`; None if it
    cannot take that value."""
    if getattr(p, 'isPulse', False):
        return None                                     # pulses take no value
    if _is_switch_index(o, p):
        names = [getattr(i, 'name', '') if i is not None else '' for i in o.inputs]
        for match in (lambda n: n == text, lambda n: n.lower() == text.lower()):
            hit = [k for k, n in enumerate(names) if match(n)]
            if hit:
                return SWITCH, float(hit[0]), text
        v = _number(text)
        return (SWITCH, v, text) if v is not None else None
    if getattr(p, 'isMenu', False):
        names, labels = list(p.menuNames), list(p.menuLabels)
        low = text.lower()
        for seq in (names, labels):
            for k, n in enumerate(seq):
                if n.lower() == low:
                    return MENU, k, names[k]
        v = _number(text)
        if v is not None and v == int(v) and 0 <= v < len(names):
            return MENU, int(v), names[int(v)]
        if getattr(p, 'isString', False):               # StrMenu: free text allowed
            return STRING, text, text
        return None
    if getattr(p, 'isToggle', False):
        low = text.lower()
        if low in ('on', 'true', '1', 'yes'):
            return TOGGLE, 1, 'on'
        if low in ('off', 'false', '0', 'no'):
            return TOGGLE, 0, 'off'
        return None
    if getattr(p, 'isNumber', False):
        v = _number(text)
        return (NUMBER, v, text) if v is not None else None
    if getattr(p, 'isString', False):
        return STRING, text, text
    return None


def split_address(address):
    """Readings of an address, most specific first:
    [(op, par, value), (op, par, None)] -- either may be missing."""
    a = address.strip()
    out = []
    parts = a.rsplit('/', 2)
    if len(parts) == 3 and all(parts):
        out.append((parts[0], parts[1], parts[2]))
    parts = a.rsplit('/', 1)
    if len(parts) == 2 and all(parts):
        out.append((parts[0], parts[1], None))
    return out


def resolve_address(address, root):
    """(status, Target or None). Ops are found with root.op(path)."""
    best = BAD_ADDRESS
    for op_path, par_name, text in split_address(address):
        o = root.op(op_path)
        if o is None:
            status = NO_OP
        else:
            p = _par(o, par_name)
            if p is None:
                status = NO_PAR
            elif text is None:
                if getattr(p, 'isPulse', False):
                    return OK, Target(o, p, PULSE, None, '')
                status = BAD_VALUE                      # needs a value
            else:
                v = _value(o, p, text)
                if v is not None:
                    kind, value, label = v
                    return OK, Target(o, p, kind, value, label,
                                      bool(getattr(p, 'isInt', False)))
                status = BAD_VALUE
        if _DEPTH[status] > _DEPTH[best]:
            best = status
    return best, None


# --- resolving the table ----------------------------------------------------------------

class Row:
    """A cue after resolving: its status and, when ok, everything to apply it."""
    __slots__ = ('cue', 'status', 'note', 'id', 'address', 'time', 'target',
                 'ease', 'ease_name', 'ease_len', 'from_value', 'order', 'part')

    def __init__(self, cue):
        self.cue, self.status, self.note = cue, OK, ''
        self.id, self.address, self.time, self.target = '', '', None, None
        self.ease, self.ease_name, self.ease_len = None, '', 0.0
        self.from_value, self.order = None, cue.index
        self.part = 0               # an id with several paths: 1, 2, ... per path

    @property
    def name(self):
        """The event as shown: as written, or `#id-001`, `#id-002`, ... for
        each path of an id that has several."""
        if self.part:
            return f'{ID_PREFIX}{self.id}-{self.part:03d}'
        return self.cue.event

    @property
    def ok(self):
        return self.status == OK

    @property
    def key(self):
        return self.target.key

    def __repr__(self):
        return f'Row({self.cue.index}, {self.status}, {self.address!r} @ {self.time})'


def resolve(cues, mapping, root, duration):
    """[Cue] -> [Row], one per cue -- or one per path, for an #id that has
    several (`part` 1, 2, ...) -- in table order. Every row is kept; only rows
    with status ok take part in the Timeline."""
    out = []
    for cue in cues:
        r = Row(cue)
        try:
            r.time = to_seconds(parse_time(cue.time), duration)
        except ValueError:
            r.status = BAD_TIME
            out.append(r)
            continue

        ev = cue.event.strip()
        if ev.startswith(ID_PREFIX):                    # #id -> the mapping
            r.id = bare_id(ev)
            addresses = mapping.get(r.id)
            if not addresses:
                r.status = UNKNOWN_ID
                out.append(r)
                continue
            if isinstance(addresses, str):
                addresses = [addresses]
        else:                                           # anything else is an address
            addresses = [ev]

        many = len(addresses) > 1
        for k, address in enumerate(addresses, start=1):
            row = r if k == 1 else Row(cue)
            row.time, row.id = r.time, r.id
            row.address, row.part = address, (k if many else 0)
            out.append(row)
            _resolve_row(row, cue, ev, mapping, root, duration)
    return out


def _resolve_row(r, cue, ev, mapping, root, duration):
    """The target, the ease and the notes of one row whose address is known."""
    r.status, r.target = resolve_address(r.address, root)
    if not r.ok:
        if r.status == BAD_ADDRESS and ev in mapping:
            r.note = f'{ID_HINT}: {ID_PREFIX}{ev}'
        return

    if cue.ease.strip():
        f = easing(cue.ease)
        if f is None:
            r.status = BAD_EASE
            return
        length = None                               # blank: until the next event
        if cue.ease_duration.strip():
            try:
                length = to_seconds(parse_time(cue.ease_duration), duration)
            except ValueError:
                r.status = BAD_EASE_DURATION
                return
        if r.target.kind not in EASEABLE:
            r.note = EASE_IGNORED
        elif length is None or length > 0:
            r.ease, r.ease_name, r.ease_len = f, cue.ease.strip(), length


# --- the timeline ------------------------------------------------------------------------

def _number_text(v):
    return f'{float(v):.4f}'.rstrip('0').rstrip('.') or '0'


def display(target, value):
    """A target value as text, for people: a menu's name, on/off, the string,
    a number with up to 4 decimals (a Switch index too -- fractional while it
    eases), 'pulse'. Blank for None (a pulse holds no value: always 'pulse')."""
    kind = target.kind
    if kind == PULSE:
        return 'pulse'
    if value is None:
        return ''
    if kind == MENU:
        names = list(target.par.menuNames)
        i = int(value)
        return names[i] if 0 <= i < len(names) else str(i)
    if kind == TOGGLE:
        return 'on' if value else 'off'
    if kind == STRING:
        return str(value)
    return _number_text(value)


def display_long(target, value):
    """display(), with names next to indices: a Switch index on an input
    `2 <drums>`, between two while it eases `intro <1.33> drums`; a menu
    `3 <add>`."""
    kind = target.kind
    if kind == PULSE:
        return 'pulse'
    if value is None:
        return ''
    if kind == SWITCH:
        try:
            names = [getattr(i, 'name', '') if i is not None else ''
                     for i in target.op.inputs]
        except Exception:
            names = []

        def name(i):
            return names[i] if 0 <= i < len(names) else '?'
        v = float(value)
        lo = math.floor(v + 1e-6)
        if abs(v - round(v)) < 1e-4:
            return f'{int(round(v))} <{name(int(round(v)))}>'
        return f'{name(lo)} <{_number_text(round(v, 2))}> {name(lo + 1)}'
    if kind == MENU:
        return f'{int(value)} <{display(target, value)}>'
    return display(target, value)


def _numeric(kind, value):
    """A target value as a CHOP sample."""
    if kind in (NUMBER, SWITCH, MENU, TOGGLE):
        return float(value)
    if kind == PULSE:
        return 1.0
    return 0.0


class Timeline:
    """The ok rows, in time order (table order breaks ties), with each target's
    value as a function of time. Fills in the length of eases given none. `baseline` maps a target key to its value
    before its first event; targets missing from it start at their first event."""

    def __init__(self, rows, duration, baseline=None):
        self.duration = float(duration)
        self.events = sorted((r for r in rows if r.ok), key=lambda r: (r.time, r.order))
        self.times = [e.time for e in self.events]
        self.baseline = dict(baseline or {})

        # an ease without a duration runs to the next event (of any target),
        # or to the duration for the last one -- where `progress` restarts too
        for e in self.events:
            if e.ease is not None and e.ease_len is None:
                j = bisect.bisect_right(self.times, e.time + EPS)
                end = self.times[j] if j < len(self.times) else self.duration
                e.note = EASE_TO_NEXT if j < len(self.times) else EASE_TO_END
                e.ease_len = max(0.0, end - e.time)
                if e.ease_len <= EPS:                   # at or past the end: a jump
                    e.ease, e.ease_len = None, 0.0

        # every row with a valid time, whatever its status -- callbacks see
        # these, so an unknown id can still be handled in code
        self.timed = sorted((r for r in rows if r.time is not None),
                            key=lambda r: (r.time, r.order))
        self.timed_times = [r.time for r in self.timed]

        self.by_key = {}                 # key -> events of that target, in order
        for e in self.events:
            if e.target.kind != PULSE:
                self.by_key.setdefault(e.key, []).append(e)
        self.key_times = {k: [e.time for e in es] for k, es in self.by_key.items()}

        for key, es in self.by_key.items():      # where each ease starts from
            for i, e in enumerate(es):
                if e.ease is None:
                    continue
                if i == 0:
                    start = self.baseline.get(key)
                else:
                    start = self._eval(es[i - 1], e.time)
                e.from_value = start if isinstance(start, (int, float)) else None

    # -- one target --

    def _eval(self, e, t):
        """Value of event e's target at time t >= e.time, e being the latest."""
        to = e.target.value
        if e.ease is None or e.from_value is None or t >= e.time + e.ease_len:
            return to
        k = e.ease(max(0.0, min(1.0, (t - e.time) / e.ease_len)))
        return e.from_value + (to - e.from_value) * k

    def latest(self, key, t):
        """The target's latest event at or before t, or None."""
        i = bisect.bisect_right(self.key_times.get(key, []), t + EPS) - 1
        return self.by_key[key][i] if i >= 0 else None

    def value_at(self, key, t):
        e = self.latest(key, t)
        if e is None:
            return self.baseline.get(key)
        return self._eval(e, t)

    def state_at(self, t):
        """{key: value} for every non-pulse target. Before its first event a
        target has its baseline (None if none was given -- leave it alone)."""
        return {k: self.value_at(k, t) for k in self.by_key}

    def target_of(self, key):
        return self.by_key[key][0].target

    # -- the whole table --

    def current_index(self, t):
        return bisect.bisect_right(self.times, t + EPS) - 1

    def current_group(self, t):
        """Every event at the latest time at or before t, in table order -- they
        all run together; [] before the first."""
        i = self.current_index(t)
        if i < 0:
            return []
        lo = bisect.bisect_left(self.times, self.times[i] - EPS)
        return self.events[lo:i + 1]

    def raw_at(self, e, t):
        """Event e's target value at t, as shown: a pulse its own value."""
        return e.target.value if e.target.kind == PULSE else self.value_at(e.key, t)

    def status_at(self, t):
        """The status CHOP's channels -- `index`: the current event's place in the
        table (Cue.index) -- the current Row as 'current', and its target's
        value now as 'raw'. Events at the same time run together: 'group' is
        all of them (table order), 'current' the last of them."""
        d = self.duration
        out = {'index': -1, 'raw': None, 'value': 0.0, 'progress': 0.0, 'ease': 1.0,
               'time': float(t), 'duration': d, 'current': None, 'group': [],
               'count': 0}
        i = self.current_index(t)
        out['group'] = self.current_group(t)
        out['count'] = len(out['group'])
        if i < 0:
            end = self.times[0] if self.events else d
            out['progress'] = 1.0 if end <= 0 else _clamp(t / end)
            return out

        e = self.events[i]
        out['index'], out['current'] = e.cue.index, e
        kind = e.target.kind
        out['raw'] = self.raw_at(e, t)
        out['value'] = _numeric(kind, out['raw'])
        j = bisect.bisect_right(self.times, e.time + EPS)       # next later time
        if j < len(self.times):
            end = self.times[j]
            out['progress'] = _clamp((t - e.time) / (end - e.time))
        elif e.time >= d:
            out['progress'] = 1.0
        else:
            out['progress'] = _clamp((t - e.time) / (d - e.time))
        if e.ease is not None:
            out['ease'] = _clamp((t - e.time) / e.ease_len)
        return out

    def crossed(self, t0, t1, max_step=None, timed=False):
        """Events with t0 < time <= t1, in order -- what to fire moving from t0
        to t1. Nothing when moving backward, or further than max_step (a jump).
        timed=True: every row with a valid time, not only the ok ones."""
        if t1 <= t0 or (max_step is not None and t1 - t0 > max_step + EPS):
            return []
        times, items = self._list(timed)
        lo = bisect.bisect_right(times, t0 + EPS)
        hi = bisect.bisect_right(times, t1 + EPS)
        return items[lo:hi]

    def at(self, t, timed=False):
        """Events exactly at t -- what Start fires at 0."""
        times, items = self._list(timed)
        lo = bisect.bisect_left(times, t - EPS)
        hi = bisect.bisect_right(times, t + EPS)
        return items[lo:hi]

    def _list(self, timed):
        return (self.timed_times, self.timed) if timed else (self.times, self.events)

    def next_time(self, t):
        """The first event time after t, or None."""
        j = bisect.bisect_right(self.times, t + EPS)
        return self.times[j] if j < len(self.times) else None


_UNSET = object()


def writable(p):
    """A parameter holding a plain value -- not an expression, export or bind,
    which are left alone."""
    mode = getattr(p, 'mode', None)
    return mode is None or str(mode).upper().endswith('CONSTANT')


def sync_two_way(agreed, key, mine, theirs, cast=lambda v: v, first='theirs'):
    """Keep two parameters equal, each side free to change: whatever changed
    since the last agreed value is copied to the other (`theirs` when both
    did). On first contact (key not in `agreed`) the `first` side ('theirs' /
    'mine') is taken. A side driven by an expression is read, never written.
    -> the agreed value."""
    a, b = cast(mine.eval()), cast(theirs.eval())
    last = agreed.get(key, _UNSET)
    if last is _UNSET:
        v = b if first == 'theirs' else a
    elif b != last:
        v = b
    elif a != last:
        v = a
    else:
        return last
    for p, now in ((mine, a), (theirs, b)):
        if now != v and writable(p):
            p.val = v
    agreed[key] = v
    return v


def _clamp(x):
    return 0.0 if x < 0 else 1.0 if x > 1 else float(x)
