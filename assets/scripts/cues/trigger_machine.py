"""Trigger Machine runtime -- embedded in the component as the `machine` DAT.

The `frame` Execute DAT calls tick() every frame, the `par_exec` Parameter
Execute DAT calls on_par() for the panel's pulses. The cue logic itself is in
the `core` DAT (cues_core.py); this file is the TD side of it: the clock,
writing parameters, firing pulses and callbacks, and the outputs.

From anywhere:

    m = op('trigger_machine/machine').module.get(op('trigger_machine'))
    m.timeline.status_at(12)        # what the status CHOP would say at 12 s
    m.rows                          # every row of the table, resolved

Design: SPEC.md. Tests (against a mock): tests/test_machine.py.
"""

import re
import traceback

STATUS_CHANNELS = ('index', 'value', 'progress', 'ease', 'time', 'duration',
                   'fired', 'playing', 'position', 'count')
RESOLVED_HEADER = ('index', 'time', 'seconds', 'event', 'id', 'address', 'status',
                   'note', 'ease', 'ease_s', 'part')
CURRENT_HEADER = ('index', 'event', 'id', 'address', 'at', 'time', 'elapsed', 'value')
LIVE_COLUMNS = 5        # from `time` on, rewritten every frame
STATES_HEADER = ('path', 'value', 'shown', 'events')
STATES_SEP = ' · '       # between the events of one path

TRACKER_TEXT = ('bright', 'dim', 'dark', 'accent', 'label')   # tracker_<colour> DAT -> _top TOP
TRACKER_SIZE = (960, 540)

BASELINE_KEY = 'cues_baseline'
ARM_FRAMES = 30          # frames a Start / Next waits for the clock to arrive
MEDIA_END = 0.05         # a media section running to the file's end: loop this much before it
MEDIA_NUDGE = 0.001      # a step selected on a media clock: cue just past it, not before
MAX_DT = 0.5            # a longer frame (a hitch, a pause) advances the internal clock this much
_MAP = re.compile(r'^Map(\d+)(id|address)$', re.I)
_MISSING = object()

_machines = {}


def get(comp, core=None):
    """The Machine of a Trigger Machine COMP, made on first use. Survives as
    long as this module does -- editing this DAT starts a fresh one."""
    m = _machines.get(comp.id)
    if m is None:
        if core is None:
            core = comp.op('core').module
        m = _machines[comp.id] = Machine(comp, core)
    m.comp = comp
    return m


def tick(comp, now):
    get(comp).tick(now)


def seek(comp, t):
    """Move the clock to t seconds -- a jump: state follows, nothing fires."""
    get(comp).seek(t)


def toggle_play(comp):
    get(comp).toggle_play()


def on_key(comp, args):
    """The `keys` Keyboard In DAT: only to know whether Shift is down for a
    click on the tracker (panels do not report modifiers)."""
    get(comp).on_key(args)


def cook_tracker(comp, script_op):
    """The `tracker` Script TOP's onCook: copy the tracker picture."""
    get(comp).cook_tracker(script_op)


def on_par(par):
    m = get(par.owner)
    action = {'Start': m.start, 'Next': m.next, 'Reload': m.force_reload,
              'Capture': m.capture, 'Clock': m.reset_clock, 'Stop': m.stop,
              'Takeaudio': m.take_editor_audio,
              'Makedemo': lambda: make_demo(par.owner)}.get(par.name)
    if action:
        action()


# --- the Mapping page -------------------------------------------------------------------

def _sequence(comp):
    try:
        return comp.seq.Map
    except Exception:
        return None


def _block_par(block, name):
    for n in (name, name.capitalize()):
        try:
            p = block.par[n]
        except Exception:
            p = None
        if p is not None:
            return p
    return None


def map_blocks(comp):
    """[(id par, address par)] of the Mapping page: the blocks of the `Map`
    sequence, else parameters named Map<n>id / Map<n>address (the fallback)."""
    seq = _sequence(comp)
    if seq is not None:
        out = [(_block_par(b, 'id'), _block_par(b, 'address')) for b in seq.blocks]
        out = [(a, b) for a, b in out if a is not None and b is not None]
        if out:
            return out
    blocks = {}
    for p in comp.customPars:
        m = _MAP.match(p.name)
        if m:
            blocks.setdefault(int(m.group(1)), {})[m.group(2).lower()] = p
    return [(b['id'], b['address']) for _, b in sorted(blocks.items())
            if 'id' in b and 'address' in b]


def set_mapping(comp, pairs):
    """Fill the Mapping page with [(id, address)], adding blocks as needed."""
    pairs = list(pairs)
    seq = _sequence(comp)
    if seq is not None and len(map_blocks(comp)) < len(pairs):
        try:
            seq.numBlocks = len(pairs)
        except Exception as e:
            print(f'{comp.path}: could not add mapping blocks ({e})')
    blocks = map_blocks(comp)
    if len(blocks) < len(pairs):
        raise RuntimeError(
            f'{comp.path}: the Mapping page has {len(blocks)} id/address slots for '
            f'{len(pairs)} pairs -- custom parameters: {[p.name for p in comp.customPars]}')
    for (pid, pad), (k, v) in zip(blocks, pairs):
        pid.val, pad.val = k, v


# --- parameters as values -------------------------------------------------------------

def _secs(t):
    return f'{t:.3f}'


def read_value(core, target):
    """A target parameter's current value, in the Timeline's terms."""
    p, k = target.par, target.kind
    try:
        if k == core.MENU:
            return int(p.menuIndex)
        if k == core.TOGGLE:
            return 1 if p.eval() else 0
        if k == core.STRING:
            return str(p.eval())
        return float(p.eval())
    except Exception:
        return None


def _constant(p):
    """A parameter driven by an expression or export ignores .val -- take it
    over. Returns True when it had to. A bound one is kept bound (see
    _bound_to)."""
    try:
        constant = ParMode.CONSTANT          # noqa: F821 -- TD global
    except NameError:
        return False
    if p.mode != constant and _bound_to(p) is None:
        p.mode = constant
        return True
    return False


def _bound_to(p):
    """The bind master of a bound parameter (None if p is not bound): writing
    there moves both, and the bind stays."""
    try:
        bind = ParMode.BIND                  # noqa: F821 -- TD global
    except NameError:
        return None
    if getattr(p, 'mode', None) != bind:
        return None
    m = getattr(p, 'bindMaster', None)
    return m if m is not None and hasattr(m, 'val') else p


def write_value(core, target, v):
    p, k = target.par, target.kind
    took_over = _constant(p)
    p = _bound_to(target.par) or p
    if k == core.MENU:
        p.menuIndex = int(v)
    elif k == core.TOGGLE:
        p.val = bool(v)
    elif k == core.STRING:
        p.val = str(v)
    else:
        p.val = int(round(v)) if target.is_int else float(v)
    return took_over


def state_path(row):
    """A row's address without its value part, as written: `level/opacity`
    for `level/opacity/0.5`; a pulse's `movie/cuepulse` stays."""
    a = row.address.strip()
    parts = a.rsplit('/', 2)
    if len(parts) == 3 and parts[1].lower() == row.target.par.name.lower():
        return f'{parts[0]}/{parts[1]}'
    return a


def _menu_pick(par, needle):
    for i, n in enumerate(par.menuNames):
        if needle in n.lower():
            par.menuIndex = i
            return True
    return False


# --- the machine -------------------------------------------------------------------------

class Machine:

    def __init__(self, comp, core):
        self.comp, self.core = comp, core
        self.t = 0.0             # the internal clock
        self.prev = None         # clock time at the last tick; None: fire nothing yet
        self.last_now = None     # absTime.seconds at the last tick
        self.armed = None        # [time, frames left]: a Start / Next on its way
        self.sig = None          # what the timeline was built from
        self.timeline = None
        self.rows = []
        self.duration = core.DEFAULT_DURATION
        self.written = {}        # target key -> value last written
        self.shown = {}          # status channel -> value last written
        self.current = _MISSING  # the row shown in `current`
        self.states = None       # [(path, target, events)] shown in `states`, one per target
        self.warned = set()
        self.tracker = None      # tracker_view.Tracker, made on first use
        self.tracker_failed = ''
        self.buttons = (False, False)  # the tracker panel's left / right button last frame
        self.shift = False
        self.wheel = 0.0         # the tracker panel's wheel last frame
        self.now_t = 0.0         # the clock at the last tick
        self.ended = False       # paused at the section's end: Play starts it over

    # -- panel ---------------------------------------------------------------

    def _par(self, name, default=None):
        p = self.comp.par[name]
        return default if p is None else p.eval()

    def mode(self):
        return str(self._par('Clock', 'internal')).lower()

    def warn(self, key, text):
        if key not in self.warned:
            self.warned.add(key)
            print(f'{self.comp.path}: {text}')

    # -- inputs --------------------------------------------------------------

    def _dat(self, name):
        return self.comp.op(name)

    def _text(self, name):
        d = self._dat(name)
        return d.text if d is not None else ''

    def _table(self, name):
        """Rows of an input DAT: a Table DAT's cells, or a Text DAT's tab-separated lines."""
        d = self._dat(name)
        if d is None:
            return []
        if getattr(d, 'isTable', True):
            return [[c.val for c in row] for row in d.rows()]
        return [line.split('\t') for line in d.text.splitlines()]

    def panel_mapping(self):
        """[(id, address)] from the Mapping page, in block order."""
        return [(str(a.eval()), str(b.eval())) for a, b in map_blocks(self.comp)]

    # -- media ---------------------------------------------------------------

    def media(self):
        try:
            return self._par('Media')
        except Exception:
            return None

    def media_info(self):
        """(position, length) of the Media operator in seconds, from the
        `media_info` Info CHOP; (None, None) when there is nothing to read."""
        m, info = self.media(), self.comp.op('media_info')
        if m is None or info is None:
            return None, None

        def val(name):
            c = info[name]
            return float(c.eval()) if c is not None else None

        rate = val('sample_rate')
        if getattr(m, 'family', '') == 'TOP':           # Movie File In: frames
            pos, length = val('index'), val('length')
        else:                                           # Audio File In: samples
            pos, length = val('sample'), val('file_length')
        if not rate or pos is None:
            self.warn('media-info', f'cannot read the position of {m.path} '
                      f'(Info CHOP channels: {[c.name for c in info.chans()]})')
            return None, None
        return pos / rate, (length / rate if length else None)

    def cue_media(self, t, play):
        m = self.media()
        if m is None:
            print(f'{self.comp.path}: Clock is Media but no Media operator is set')
            return False
        if m.par['cuepulse'] is None or m.par['cuepoint'] is None:
            print(f'{self.comp.path}: {m.path} has no Cue Point -- use an Audio File '
                  f'In CHOP or a Movie File In TOP')
            return False
        pm = m.par['playmode']
        if pm is not None and 'seq' not in str(pm.eval()).lower():
            self.warn('playmode', f'{m.path} Play Mode is not Sequential -- TD only '
                      f'cues in Sequential, Start / Next will not move it')
        m.par.cuepoint = self.cue_value(m, t)
        m.par.cuepulse.pulse()
        if play and m.par['play'] is not None:
            m.par.play = True
        return True

    def cue_value(self, m, t):
        """t seconds in the media's own Cue Point Unit (left as it is)."""
        unit = m.par['cuepointunit']
        name = str(unit.eval()).lower() if unit is not None else 'sec'
        if 'sec' in name:
            return t
        _, length = self.media_info()
        if 'frac' in name:
            return t / length if length else 0.0
        info = self.comp.op('media_info')
        rate = info['sample_rate'] if info is not None else None
        rate = float(rate.eval()) if rate is not None else 0.0
        if rate:
            return t * rate                         # samples / frames
        self.warn('cue-unit', f'{m.path} Cue Point Unit is {name}, rate unknown -- '
                  'set it to seconds')
        return t

    # -- duration and loading ------------------------------------------------

    def current_duration(self):
        _, length = self.media_info() if self.media() is not None else (None, None)
        return self.core.effective_duration(self._par('Duration', 0), length)

    def reload(self, force=False):
        """Rebuild the timeline when the tables, the mapping or the duration changed."""
        duration = self.current_duration()
        sig = (self._text('cues'), self._text('mapping'), tuple(self.panel_mapping()),
               duration)
        if not force and sig == self.sig and self.timeline is not None:
            return False
        self.sig, self.duration = sig, duration
        core = self.core
        cues = core.read_cues(self._table('cues'))
        mapping = core.read_mapping(self._table('mapping'), self.panel_mapping())
        self.rows = core.resolve(cues, mapping, self.comp.parent(), duration)
        self.timeline = core.Timeline(self.rows, duration, self._baseline(self.rows))
        self.written, self.current, self.states = {}, _MISSING, None
        self._write_resolved()
        self._callback('onLoad', self.rows)
        return True

    def force_reload(self):
        self.reload(force=True)

    def _baseline(self, rows, fresh=False):
        """Each target's value before its first event: kept from when the table
        first named it (so a reload mid-show does not take the show's values),
        new targets read now. Stored on the COMP, so it survives a save."""
        stored = {} if fresh else dict(self.comp.fetch(BASELINE_KEY, {}, search=False))
        for r in rows:
            if r.ok and r.target.kind != self.core.PULSE and r.key not in stored:
                v = read_value(self.core, r.target)
                if v is not None:
                    stored[r.key] = v
        self.comp.store(BASELINE_KEY, stored)
        return stored

    def capture(self):
        """Take every target's present value as its baseline."""
        self.comp.store(BASELINE_KEY, {})
        self.reload(force=True)

    # -- the clock -----------------------------------------------------------

    def clock_time(self, dt):
        mode = self.mode()
        if mode == 'media':
            return self.media_info()[0]
        if mode == 'chop':
            c = self.comp.op('clock')
            if c is None or not c.numChans:
                return None
            ch = c['seconds'] or c[0]
            return float(ch.eval())
        p = self.comp.par                               # internal
        if p.Play.eval():
            start, end = self.section()
            if self.ended and self.t >= end - 1e-6:     # Play again at the end: from the start
                self.t, self.armed = start, [start, ARM_FRAMES]
            self.ended = False
            old = self.t
            self.t += dt * float(p.Speed.eval())
            d = self.duration
            stop_at = end if old < end <= self.t else (d if self.t >= d else None)
            if stop_at is not None:
                if p.Loop.eval() and stop_at > start:
                    self.t = start
                    self.armed = [start, ARM_FRAMES]    # fire what is at the start again
                else:
                    self.t = stop_at
                    p.Play = False
                    self.ended = True
            self.t = max(0.0, self.t)
        return self.t

    # -- the section: Fix (start step) .. Till (end step) --

    def _int_par(self, name):
        try:
            return int(self._par(name, -1))
        except (TypeError, ValueError):
            return -1

    def _row_for_index(self, n):
        """The row with a time whose cue index is n, else the next index above,
        else the last; None without timed rows."""
        timed = sorted((r for r in (self.rows or []) if r.time is not None),
                       key=lambda r: r.cue.index)
        if not timed:
            return None
        return next((r for r in timed if r.cue.index >= n), timed[-1])

    def section(self):
        """(start, end) seconds of what is played: from the Fix step's time
        (else 0) to the time of the first step after the Till step (else the
        duration)."""
        d = self.duration
        start, end = 0.0, d
        fix, till = self._int_par('Fixstep'), self._int_par('Tillstep')
        if fix >= 0:
            r = self._row_for_index(fix)
            if r is not None and r.time < d:
                start = r.time
        if till >= 0:
            r = self._row_for_index(till)
            if r is not None:
                later = sorted(x.time for x in self.rows
                               if x.time is not None and x.time > r.time + 1e-9)
                end = min(later[0], d) if later else d
        if end <= start + 1e-9:
            end = d
        return start, end

    def has_section(self):
        return self._int_par('Fixstep') >= 0 or self._int_par('Tillstep') >= 0

    def _media_section(self, last, t):
        """Media clock: at the section's end, loop to its start (Loop) or pause;
        Play again at the end starts from the start."""
        if not self.has_section() or t is None or not self._par('Play', False):
            return t
        start, end = self.section()
        _, length = self.media_info()
        if length and end >= length - MEDIA_END:        # the file's own end: a bit before
            end = length - MEDIA_END
        if self.ended and t >= end - 0.01:
            self.ended = False
            self.cue_media(start, play=True)
            self.armed = [start, ARM_FRAMES]
            return t
        self.ended = False
        if last is not None and last < end <= t:
            if self._par('Loop', False) and end > start:
                self.cue_media(start, play=True)
                self.armed = [start, ARM_FRAMES]
            else:
                self._set_play(False)
                self.ended = True
        return t

    def reset_clock(self):
        self.prev, self.armed = None, None

    def _set_play(self, on):
        p = self.comp.par['Play']
        if p is not None and bool(p.eval()) != bool(on):
            p.val = bool(on)

    def start(self):
        """From 0 -- or the Fix step -- playing."""
        mode = self.mode()
        start, _ = self.section()
        self.ended = False
        if mode == 'internal':
            self.t = start
        elif mode == 'media':
            if not self.cue_media(start, play=True):
                return
        else:
            print(f'{self.comp.path}: Start -- the clock is a CHOP, start it at its source')
            return
        self._set_play(True)
        self.armed = [start, ARM_FRAMES]

    def next(self):
        mode = self.mode()
        if self.timeline is None:
            self.reload()
        now = self.prev if self.prev is not None else (self.t if mode == 'internal' else 0.0)
        target = self.timeline.next_time(now)
        if target is None:
            print(f'{self.comp.path}: Next -- no event after {now:.3f}s')
            return
        if mode == 'internal':
            self.t = target
        elif mode == 'media':
            if not self.cue_media(target, play=False):
                return
        else:
            print(f'{self.comp.path}: Next -- the clock is a CHOP, move it at its source')
            return
        self.armed = [target, ARM_FRAMES]

    def seek(self, t):
        t = max(0.0, float(t))
        mode = self.mode()
        if mode == 'internal':
            self.t = min(t, self.duration)
        elif mode == 'media':
            if not self.cue_media(t, play=False):
                return
        else:
            self.warn('seek-chop', 'seek -- the clock is a CHOP, move it at its source')
            return
        self.ended = False
        self.prev, self.armed = None, None          # a jump: fire nothing

    def jump(self, t):
        """Go to t and play on from there, firing what is at t."""
        t = max(0.0, float(t))
        mode = self.mode()
        if mode == 'internal':
            self.t = min(t, self.duration)
        elif mode == 'media':
            if not self.cue_media(t, play=True):
                return
        else:
            self.warn('seek-chop', 'jump -- the clock is a CHOP, move it at its source')
            return
        self._set_play(True)
        self.ended = False
        self.prev, self.armed = None, [t, ARM_FRAMES]

    def stop(self):
        """Stop and go back to 0 -- or the Fix step."""
        self._set_play(False)
        mode = self.mode()
        start, _ = self.section()
        self.ended = False
        if mode == 'internal':
            self.t = start
        elif mode == 'media':
            self.sync_media()
            self.cue_media(start, play=False)
        self.prev, self.armed = None, None

    # Play and Speed on the panel drive every clock: the tracker's buttons set
    # them. With a media clock they are shared with the media both ways --
    # playing, pausing or changing its speed on the operator itself shows here.

    def speed(self):
        return float(self._par('Speed', 1.0) or 0.0)

    def set_speed(self, v):
        p = self.comp.par['Speed']
        if p is not None:
            p.val = v

    def toggle_play(self):
        self._set_play(not self._par('Play', False))

    def sync_media(self):
        """Media clock: Play and Speed shared with the media both ways (its own
        state is taken when it is first seen); its position (a Cue on it, too)
        is the clock. A media operator left behind (Media changed) is stopped."""
        m = self.media()
        old = getattr(self, 'last_media', None)
        if old is not m:
            self.media_agreed = {}                      # a new operator: take its state
        if old is not None and old is not m:
            try:
                if old.par['play'] is not None:
                    old.par.play = False
                print(f'{self.comp.path}: Media is now {m.path if m is not None else "none"}'
                      f' -- stopped {old.path}')
            except Exception:
                pass
        self.last_media = m
        if m is None:
            self.warn('no-media', 'Clock is Media but Media is empty or not found -- '
                      'Play does nothing')
            return
        for name, theirs, cast in (('Play', 'play', bool), ('Speed', 'speed', float)):
            mine, p = self.comp.par[name], m.par[theirs]
            if mine is None or p is None:
                continue
            try:
                self.core.sync_two_way(self.media_agreed, name, mine, p, cast)
            except Exception as e:
                self.warn(('media', theirs), f'cannot sync {m.path} {theirs}: {e}')

    def adopt_media(self, a):
        """About to make `a` the Media: it takes this machine's Play / Speed first,
        so pointing at it neither starts nor stops anything."""
        for name, theirs in (('Play', 'play'), ('Speed', 'speed')):
            mine, p = self.comp.par[name], a.par[theirs]
            if mine is not None and p is not None and self.core.writable(p):
                p.val = mine.eval()

    def _point_media(self, a):
        """Media = a. How a COMP's own OP parameter reads a path differs: keep
        the first spelling that finds the operator. `a` takes Play / Speed
        from here first."""
        self.adopt_media(a)
        try:
            rel = self.comp.parent().relativePath(a)
        except Exception:
            rel = None
        for path_ in (f'{self.comp.name}/{a.name}', a.name, rel, a.path, f'./{a.name}'):
            if not path_:
                continue
            self.comp.par.Media = path_
            if self.comp.par.Media.eval() == a:
                return True
        print(f'{self.comp.path}: Media cannot be pointed at {a.path} -- set it by hand')
        return False

    def take_editor_audio(self):
        """Use the Anchor Editor's audio: the `audio` Audio File In here plays
        it and becomes Media, Clock goes to Media, Duration to its length
        (change it after, if you want another)."""
        eds = self.editors()
        if not eds:
            print(f'{self.comp.path}: Audio from Editor -- no Anchor Editor has this '
                  'machine as its Machine')
            return
        if len(eds) > 1:
            print(f'{self.comp.path}: {len(eds)} Anchor Editors follow this machine, '
                  f'taking {eds[0].path}: {[x.path for x in eds]}')
        e = eds[0]
        ed = e.op('editor').module.get(e)
        given = ed.audio_op() if hasattr(ed, 'audio_op') else None
        if given is not None:                       # the editor's own operator: use it
            self._point_media(given)
            self.comp.par.Clock = 'media'
            length = ed.peaks.length if ed.peaks is not None else 0.0
            self.comp.par.Duration = round(length, 3)
            self.reset_clock()
            self.reload(force=True)
            print(f'{self.comp.path}: audio from {e.path}: its operator {given.path}, '
                  f'Media = {self.comp.par.Media.eval()}')
            return
        path = ed.audio_path()
        if not path:
            print(f'{self.comp.path}: {e.path} has no audio')
            return
        a = self.comp.op('audio')
        if a is None:
            print(f'{self.comp.path}: no `audio` operator inside -- rebuild with build_cues')
            return
        a.par.file = path
        a.bypass = False
        pm = a.par['playmode']
        if pm is not None:
            _menu_pick(pm, 'seq')
        self._point_media(a)
        self.comp.par.Clock = 'media'
        length = ed.peaks.length if ed.peaks is not None else 0.0
        self.comp.par.Duration = round(length, 3)
        self.reset_clock()
        self.reload(force=True)
        print(f'{self.comp.path}: audio from {e.path}: {path} -> {a.path}, '
              f'Media = {self.comp.par.Media.eval()}'
              + (f' ({length:.3f} s)' if length else ' (length: from the media)'))
    # -- every frame -----------------------------------------------------------

    def tick(self, now):
        dt = 0.0 if self.last_now is None else min(max(now - self.last_now, 0.0), MAX_DT)
        self.last_now = now
        self.reload()
        self.position_in()
        if self.mode() == 'media':
            self.sync_media()

        t = self.clock_time(dt)
        if self.mode() == 'media':
            t = self._media_section(self.now_t, t)
        if t is None:
            self.prev = None
            return
        jump = float(self._par('Jump', 0.5))

        if self.armed is not None:                      # Start / Next arriving
            at, left = self.armed
            if at - jump <= t <= at + jump:
                self.prev = at - 1e-6 if t >= at - 1e-6 else t
                self.armed = None
            else:
                self.armed = [at, left - 1] if left > 1 else None

        fired = []
        if self.prev is not None:
            fired = self.timeline.crossed(self.prev, t, jump, timed=True)

        self.apply(t)
        for r in fired:
            if r.ok and r.target.kind == self.core.PULSE:
                try:
                    r.target.par.pulse()
                except Exception as e:
                    self.warn(('pulse',) + r.key, f'cannot pulse {r.address}: {e}')
            self._callback('onEvent', r)
        self._show_states()
        self.prev = self.now_t = t
        st = self._show(t, len(fired))
        self._show_tracker(t, st)
        self.position_out(t)

    # -- Position: 0..1 of the duration, out and in --

    def position_in(self):
        """Position changed from outside (by hand, an expression, an export): seek."""
        p = self.comp.par['Position']
        if p is None or self.duration <= 0:
            return
        v = float(p.eval())
        seen = getattr(self, 'pos_seen', None)
        if seen is not None and abs(v - seen) > 1e-6:
            self.seek(v * self.duration)
        self.pos_seen = v

    def position_out(self, t):
        """Position shows where playback is -- unless something else drives it."""
        p = self.comp.par['Position']
        if p is None or self.duration <= 0:
            return
        try:
            constant = ParMode.CONSTANT                     # noqa: F821 -- TD global
        except NameError:
            constant = None
        if constant is not None and getattr(p, 'mode', constant) != constant:
            return
        v = round(min(max(t / self.duration, 0.0), 1.0), 6)
        if abs(float(p.eval()) - v) > 1e-7:
            p.val = v
        self.pos_seen = v

    def apply(self, t):
        """Write every target's value at t that differs from what was last written."""
        tl = self.timeline
        for key, v in tl.state_at(t).items():
            if v is None:
                continue
            old = self.written.get(key, _MISSING)
            if old is not _MISSING and old == v:     # exact: an ease must land on its end value
                continue
            target = tl.target_of(key)
            try:
                if write_value(self.core, target, v):
                    self.warn(('took',) + key, f'{target.op.path} {target.par.name} '
                              f'had an expression or export -- now constant, driven by the cues')
                self.written[key] = v
            except Exception as e:
                self.warn(('write',) + key, f'cannot set {target.op.path} '
                          f'{target.par.name}: {e}')
                self.written[key] = v                   # do not retry every frame

    # -- outputs -----------------------------------------------------------------

    def playing(self):
        if self.mode() == 'chop':
            return 1.0
        return 1.0 if self._par('Play') else 0.0

    def _show(self, t, fired):
        st = self.timeline.status_at(t)
        values = {'index': st['index'], 'value': st['value'], 'progress': st['progress'],
                  'ease': st['ease'], 'time': st['time'], 'duration': st['duration'],
                  'fired': fired, 'playing': self.playing(),
                  'position': (t / st['duration']) if st['duration'] > 0 else 0.0,
                  'count': st['count']}
        const = self.comp.op('status')
        if const is not None:
            for i, name in enumerate(STATUS_CHANNELS):
                v = float(values[name])
                if self.shown.get(name) != v:
                    const.par[f'const{i}value'].val = v
                    self.shown[name] = v

        cur = self.comp.op('current')
        if cur is None:
            return st
        group = tuple(st['group'])                  # events at the same time run together
        blank = [''] * (len(CURRENT_HEADER) - LIVE_COLUMNS)
        if group != self.current or cur.numRows != max(len(group), 1) + 1:
            self.current = group                    # a new step: the whole rows
            cur.clear()
            cur.appendRow(CURRENT_HEADER)
            if not group:
                cur.appendRow([-1, '', '', '', ''] + blank)
            for row in group:
                cur.appendRow([row.cue.index, row.name, row.id, row.address,
                               _secs(row.time)] + blank)
        for n, row in enumerate(group or (None,), start=1):
            live = [_secs(t)]
            if row is None:
                live += ['', '']
            else:
                live += [_secs(t - row.time),
                         self.core.display(row.target, self.timeline.raw_at(row, t))]
            for k, v in enumerate(live, start=LIVE_COLUMNS):
                if cur[n, k].val != v:                      # only what changed
                    cur[n, k] = v
        return st

    def _show_states(self):
        """`states`: every parameter the cue table drives, once, and its value
        now -- read back from the parameter after this frame's writes, so it
        shows what is really there (a bound one: its master's value) -- plainly
        and as the tracker's value cell shows it (`2 <drums>`); and the events
        that set it. Path and events are written when the table reloads, the
        values every frame (only the cells that changed)."""
        d = self.comp.op('states')
        if d is None:
            return
        fresh = self.states is None
        if fresh:
            order, by_key = [], {}
            for r in self.rows:
                if not r.ok:
                    continue
                if r.key not in by_key:
                    order.append(r.key)
                    by_key[r.key] = (state_path(r), r.target, [])
                by_key[r.key][2].append(f'{r.cue.index} {r.name}')
            self.states = [(path, target, STATES_SEP.join(events))
                           for path, target, events in (by_key[k] for k in order)]
        if (d.numRows != len(self.states) + 1
                or getattr(d, 'numCols', len(STATES_HEADER)) != len(STATES_HEADER)):
            d.clear()
            d.appendRow(STATES_HEADER)
            for _ in self.states:
                d.appendRow([''] * len(STATES_HEADER))
            fresh = True
        core = self.core
        long_ = getattr(core, 'display_long', core.display)
        for n, (path, target, events) in enumerate(self.states, start=1):
            if fresh:
                d[n, 0], d[n, 3] = path, events
            raw = read_value(core, target)
            for k, v in ((1, core.display(target, raw)), (2, long_(target, raw))):
                if d[n, k].val != v:                        # only what changed
                    d[n, k] = v

    def _show_tracker(self, t, st):
        """Feed the tracker view (the viewer): a new picture when the steps,
        the current step or the size changed; the labels that changed."""
        view = self.comp.op('tracker_view')
        if view is None:
            return
        try:
            if self.tracker is None:
                self.tracker = view.module.Tracker()
            group = st['group']
            show = getattr(self.core, 'display_long', self.core.display)
            values = [show(r.target, self.timeline.raw_at(r, t)) for r in group]
            w = int(self._par('Viewerw', TRACKER_SIZE[0]) or TRACKER_SIZE[0])
            h = int(self._par('Viewerh', TRACKER_SIZE[1]) or TRACKER_SIZE[1])
            flow = str(self._par('Flow', 'vertical')).lower()
            drawn, changed = self.tracker.update(
                self.core, self.rows, group, t, values, flow, w, h, self.comp.name.upper(),
                self.duration, self.playing(), self.speed(),
                show=str(self._par('Showvalues', 'current')).lower(),
                expand=str(self._par('Expandids', 'never')).lower(),
                timeline=self.timeline,
                section=(self._int_par('Fixstep'), self._int_par('Tillstep')) + self.section())
        except Exception:
            text = traceback.format_exc()
            if text != self.tracker_failed:
                print(f'{self.comp.path}: tracker view failed\n{text}')
            self.tracker_failed = text
            return
        ui = self.comp.op('ui')
        if ui is not None:
            for par, v in (('w', w), ('h', h)):
                if ui.par[par] is not None and ui.par[par].eval() != v:
                    ui.par[par].val = v
            self._tracker_mouse(ui, w, h)
        if drawn:
            top = self.comp.op('tracker')
            if top is not None:
                top.cook(force=True)
            for name in TRACKER_TEXT:
                o = self.comp.op(f'tracker_{name}_top')
                if o is not None:
                    for par, v in (('resolutionw', w), ('resolutionh', h)):
                        if o.par[par] is not None and o.par[par].eval() != v:
                            o.par[par].val = v
        for name, items in changed.items():
            d = self.comp.op(f'tracker_{name}')
            if d is None:
                continue
            d.clear()
            d.appendRow(['x', 'y', 'text'])
            for x, y, text in items:
                d.appendRow([f'{x:.0f}', f'{h - y:.0f}', text])

    def _tracker_mouse(self, ui, w, h):
        def val(name):
            try:
                v = getattr(ui.panel, name)
                return float(getattr(v, 'val', v) or 0.0)
            except Exception:
                return 0.0
        left, right = val('lselect') > 0.5, val('rselect') > 0.5
        was_left, was_right = self.buttons
        self.buttons = (left, right)
        if (left and not was_left) or (right and not was_right):
            x, y = val('u') * w, (1.0 - val('v')) * h
            self.click(x, y, select=(right and not was_right) or self.shift)
        wheel = val('wheel')
        if wheel != self.wheel and wheel != 0 and self.tracker is not None:
            rows = self.comp.op('tracker_view').module.WHEEL_ROWS
            self.tracker.scroll_by(-rows if wheel > self.wheel else rows)
        self.wheel = wheel

    def click(self, x, y, select=False):
        """A click on the tracker: a button, or a step -- jump there and play
        on; with Shift (or the right button) select it in the Anchor Editor."""
        hit = self.tracker.hit(x, y) if self.tracker is not None else None
        if self.tracker is not None and hit not in (('button', 'step'), ('button', 'till')):
            self.tracker.edit_cancel()              # a click elsewhere: typing ends
        if hit is None:
            return
        kind, what = hit
        if kind == 'button':
            mod = self.comp.op('tracker_view').module
            if what in ('prev', 'next'):
                self.step_by(1 if what == 'next' else -1)
            elif what in ('step', 'till'):
                self.tracker.edit_start(what)
            elif what == 'fix':
                self.fix_here()
            elif what in ('tprev', 'tnext'):
                self.set_section('Tillstep', self.tracker.till_neighbour(
                    1 if what == 'tnext' else -1))
            elif what == 'play':
                self.toggle_play()
            elif what == 'stop':
                self.stop()
            elif what == 'restart':
                self.start()
            elif what in ('slower', 'faster'):
                self.set_speed(mod.step_speed(self.speed(), 1 if what == 'faster' else -1))
            elif what == 'speed':
                self.set_speed(1.0)
        elif select:
            self.select_in_editors(what.index)
        elif what.time is not None:
            self.jump(what.time)

    # -- the step selector --

    def step_by(self, d):
        """Prev (d < 0) / Next (d > 0) in the tracker: the step before / after
        the playhead (Prev while playing on from a step: that step first)."""
        if self.tracker is None:
            return
        k = self.tracker.neighbour(self.now_t, d)
        if k is not None:
            self.go_step(k)

    def set_section(self, name, index):
        p = self.comp.par[name]
        if p is None:
            self.warn('no-section', 'no Fix / Till parameters -- rebuild with build_cues')
            return
        if int(p.eval()) != int(index):
            p.val = int(index)

    def fix_here(self):
        """FIX: the step at the playhead becomes the section's start -- Start,
        Stop and Loop go back to it. Again on the same step: unfixed."""
        k = self.tracker.step_at(self.now_t) if self.tracker is not None else None
        if k is None:
            return
        index = self.tracker.items[k].index
        self.set_section('Fixstep', -1 if self._int_par('Fixstep') == index else index)
        till = self._int_par('Tillstep')
        if till >= 0:                               # Till before the new start: dropped
            r, f = self._row_for_index(till), self._row_for_index(index)
            if r is not None and f is not None and r.time < f.time:
                self.set_section('Tillstep', -1)

    def go_step(self, k):
        """Move the playhead to step k and scroll it to the top. Playing: play
        on from it, firing what is at it; paused: stay paused there."""
        s = self.tracker.items[k] if self.tracker is not None and k is not None else None
        if s is None or s.time is None:
            return
        t = s.time + (MEDIA_NUDGE if self.mode() == 'media' else 0.0)
        if self.playing() and self.mode() != 'chop':
            self.jump(t)
        else:
            self.seek(t)
        self.tracker.pin_to(k)

    def editors(self):
        """Anchor Editors near this machine whose Machine is this one."""
        out = []
        try:
            found = self.comp.parent().findChildren(tags=['cues:editor'], maxDepth=4)
        except Exception:
            return out
        for e in found:
            try:
                if e.par.Machine.eval() == self.comp:
                    out.append(e)
            except Exception:
                pass
        return out

    def select_in_editors(self, index):
        eds = self.editors()
        if not eds:
            self.warn('no-editor', 'Shift+click selects in an Anchor Editor -- none has '
                      'this machine as its Machine')
        for e in eds:
            try:
                e.op('editor').module.select_cue(e, index)
            except Exception as ex:
                print(f'{self.comp.path}: could not select in {e.path}: {ex}')

    def on_key(self, args):
        """Shift for clicks; while the step field is being typed in, its keys
        (digits, Backspace, Enter: go there, Escape)."""
        view = self.comp.op('tracker_view')
        if view is None:
            return
        key, shift, down = view.module.key_event(args)
        self.shift = down if 'shift' in key else shift
        if down and self.tracker is not None and self.tracker.editing is not None:
            field = self.tracker.edit_field
            n = self.tracker.edit_key(key)
            if n is None:
                return
            if field == 'till':                     # empty: to the end
                k = self.tracker.step_for_index(n) if n != '' else None
                self.set_section('Tillstep', self.tracker.items[k].index if k is not None else -1)
            elif n != '':
                self.go_step(self.tracker.step_for_index(n))

    def cook_tracker(self, script_op):
        img = self.tracker.image if self.tracker is not None else None
        if img is None:
            return
        script_op.copyNumpyArray(img[::-1].copy())          # TD: row 0 at the bottom

    def _write_resolved(self):
        d = self.comp.op('resolved')
        if d is None:
            return
        d.clear()
        d.appendRow(RESOLVED_HEADER)
        for r in self.rows:
            q = r.cue
            d.appendRow([q.index, q.time, '' if r.time is None else f'{r.time:g}', r.name,
                         r.id, r.address, r.status, r.note, q.ease,
                         f'{r.ease_len:g}' if r.ease is not None else q.ease_duration,
                         r.part or ''])

    # -- callbacks ---------------------------------------------------------------

    def _callbacks(self):
        d = None
        try:
            d = self._par('Callbacks')
        except Exception:
            pass
        d = d or self.comp.op('callbacks')
        return getattr(d, 'module', None) if d is not None else None

    def _callback(self, name, *args):
        mod = self._callbacks()
        f = getattr(mod, name, None) if mod is not None else None
        if f is None:
            return
        try:
            f(self.comp, *args)
        except Exception:
            print(f'{self.comp.path}: callbacks {name} failed\n{traceback.format_exc()}')


# --- a scene to try it on -----------------------------------------------------------------

DEMO_AUDIO = 'Audio/JeremyCaulfield_www.dumb-unit.com.mp3'    # TD's Samples folder, 70 s
DEMO_CUES = [
    ('time', 'event', 'ease', 'duration'),
    ('0', '#intro', '', ''),
    ('4', 'demo_level/opacity/0.3', 'easeInOutCubic', '3'),
    ('12', '#drums', '', ''),
    ('25%', 'demo_level/opacity/1', 'easeOutBack', '2'),
    ('24', '#bass', 'linear', '4'),
    ('0:36', 'demo_comp/operand/add', '', ''),
    ('44', '#outro', '', ''),                  # not mapped: `unknown id`, still reaches onEvent
    ('48', 'demo_switch/index/intro', 'easeInOutSine', ''),   # until 56
    ('56', 'demo_comp/operand/over', '', ''),
]
DEMO_MAP = [('intro', 'demo_switch/index/intro'), ('drums', 'demo_switch/index/drums'),
            ('bass', 'demo_switch/index/bass')]
DEMO_COLORS = {'intro': (0.9, 0.3, 0.2), 'drums': (0.2, 0.8, 0.4), 'bass': (0.3, 0.4, 0.95)}


def demo_plan(fed_by, taken):
    """(table name, connect?) for Create Demo Scene. fed_by: the name of what
    feeds input 0 (None: nothing); taken: names already in the parent. Input
    0 free, or fed by demo_cues: that table, connected. Else a new table
    beside it, not connected -- the machine's setup is left alone."""
    if fed_by is None or fed_by == 'demo_cues':
        return 'demo_cues', True
    name, k = 'demo_cues', 1
    while name in taken:
        name, k = f'demo_cues{k}', k + 1
    return name, False


def _fed_by(comp):
    try:
        c = comp.inputConnectors[0].connections
        return c[0].owner if c else None
    except Exception:
        return None


def _merge_mapping(comp, pairs):
    """Add (or update) these ids on the Mapping page, keeping the others."""
    have = [(k, v) for k, v in ((str(a.eval()), str(b.eval())) for a, b in map_blocks(comp))]
    out = [(k, v) for k, v in have if k and k.lstrip('#') not in {i for i, _ in pairs}]
    set_mapping(comp, out + list(pairs) + [('', '')] * max(0, len(have) - len(out) - len(pairs)))


def make_demo(comp):
    """The demo scene beside this Trigger Machine (its parent), see demo_plan.
    Returns the cue table."""
    dest = comp.parent()
    x0, y0 = comp.nodeX - 850, comp.nodeY - 250

    def make(optype, name, dx, dy):
        o = dest.op(name)
        if o is None:
            o = dest.create(optype, name)
            o.nodeX, o.nodeY = x0 + dx, y0 + dy
        return o

    def feed(dst, src):
        if src not in dst.inputs:
            dst.inputConnectors[len(dst.inputConnectors) - 1].connect(src)

    sw = make(switchTOP, 'demo_switch', 200, 0)                     # noqa: F821 -- TD types
    sw.par.blend = True
    for i, (name, rgb) in enumerate(DEMO_COLORS.items()):
        c = make(constantTOP, name, 0, 150 - 150 * i)               # noqa: F821
        c.par.colorr, c.par.colorg, c.par.colorb = rgb
        feed(sw, c)
    level = make(levelTOP, 'demo_level', 400, 0)                    # noqa: F821
    feed(level, sw)
    noise = make(noiseTOP, 'demo_noise', 400, -200)                 # noqa: F821
    cmp = make(compositeTOP, 'demo_comp', 600, 0)                   # noqa: F821
    feed(cmp, level)
    feed(cmp, noise)
    audio = make(audiofileinCHOP, 'demo_audio', 600, 600)          # noqa: F821
    audio.par.file.expr = f"app.samplesFolder + '/{DEMO_AUDIO}'"
    _menu_pick(audio.par.playmode, 'seq')
    feed(make(audiodeviceoutCHOP, 'demo_out', 800, 600), audio)   # noqa: F821

    src = _fed_by(comp)
    name, connect = demo_plan(src.name if src is not None else None,
                              {c.name for c in dest.children})
    cues = dest.op(name)
    if cues is None:
        cues = dest.create(tableDAT, name)                          # noqa: F821
        cues.nodeX, cues.nodeY = (x0 + 600, y0 + 400) if connect else \
            (comp.nodeX - 250, comp.nodeY + 200)                    # beside the machine
    cues.clear()
    for r in DEMO_CUES:
        cues.appendRow(list(r))

    if not connect:
        print(f'{comp.path}: Create Demo Scene -- input 0 is fed by {src.path}, so the demo '
              f'is beside it, not connected: {cues.path}. To try it, wire {cues.name} into '
              f'input 0, set Media to demo_audio and Clock to Media, and add the ids '
              f'{[k for k, _ in DEMO_MAP]} on the Mapping page')
        return cues
    if src is None:
        comp.inputConnectors[0].connect(cues)
    _merge_mapping(comp, DEMO_MAP)
    get(comp)._point_media(audio)
    comp.par.Duration = 0
    comp.par.Loop = False
    comp.par.Clock = 'media'
    get(comp).reload(force=True)
    print(f'{comp.path}: demo scene ready, fed by {cues.path} -- press Start')
    return cues


CALLBACKS_TEMPLATE = '''\
# Trigger Machine callbacks -- edit freely; build_cues never overwrites this DAT.
#
# machine  the Trigger Machine COMP
# row      a cue row, resolved:
#            row.cue.event  the event as written ('#id' or an address)
#            row.name       as shown: the event, or '#id-001', '#id-002', ... for
#                           an id with several paths (one row each; row.part 1, 2, ...)
#            row.cue.label  the label rows just above it ('_intro' -> 'intro')
#            row.time       seconds;  row.status  'ok', 'unknown id', ...
#            row.id, row.address, row.target (.op, .par, .value) when ok
#
# onEvent fires for every row with a valid time -- ok or not -- when the clock
# crosses it moving forward; jumps do not fire it. An unknown id lands here
# too, so anything the table cannot say can be done in code.

def onLoad(machine, rows):
    return

def onEvent(machine, row):
    return
'''
