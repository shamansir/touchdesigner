"""trigger_machine against a mock Trigger Machine COMP.

    python3 -m unittest discover assets/scripts/cues/tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import cues_core as core  # noqa: E402
import trigger_machine as tm  # noqa: E402


# --- a minimal TD -------------------------------------------------------------------

class Par:
    def __init__(self, name, style, val=0, menu=(), owner=None):
        self.name, self.style, self.val, self.owner = name, style, val, owner
        self.menuNames = list(menu)
        self.menuLabels = list(menu)
        self.pulses = 0
        self.writes = 0

    isPulse = property(lambda s: s.style == 'Pulse')
    isMenu = property(lambda s: s.style == 'Menu')
    isToggle = property(lambda s: s.style == 'Toggle')
    isNumber = property(lambda s: s.style in ('Float', 'Int'))
    isInt = property(lambda s: s.style == 'Int')
    isString = property(lambda s: s.style == 'Str')

    @property
    def menuIndex(self):
        return self.menuNames.index(self.val)

    @menuIndex.setter
    def menuIndex(self, i):
        self.val = self.menuNames[i]

    def __setattr__(self, k, v):
        if k == 'val' and 'val' in self.__dict__:
            self.__dict__['writes'] = self.__dict__.get('writes', 0) + 1
        object.__setattr__(self, k, v)

    def eval(self):
        return self.val

    def pulse(self):
        self.pulses += 1


class Pars:
    def __init__(self, owner, pars):
        object.__setattr__(self, '_p', {})
        for p in pars:
            p.owner = owner
            self._p[p.name] = p

    def __getitem__(self, name):
        return self._p.get(name)

    def __getattr__(self, name):
        try:
            return self._p[name]
        except KeyError:
            raise AttributeError(name)

    def __setattr__(self, name, v):
        self._p[name].val = v


class Op:
    family = 'TOP'

    def __init__(self, path, type_='null', pars=(), inputs=()):
        self.path, self.type, self.inputs = path, type_, list(inputs)
        self.name = path.rsplit('/', 1)[-1]
        self.id = id(self)
        self.par = Pars(self, pars)


class Cell:
    def __init__(self, v):
        self.val = v


class Table(Op):
    isTable = True

    def __init__(self, path, rows=()):
        super().__init__(path, 'table')
        self.data = [list(r) for r in rows]

    @property
    def text(self):
        return '\n'.join('\t'.join(r) for r in self.data)

    def rows(self):
        return [[Cell(v) for v in r] for r in self.data]

    def clear(self):
        self.data = []

    def appendRow(self, r):
        self.data.append([str(v) for v in r])

    @property
    def numRows(self):
        return len(self.data)

    @property
    def numCols(self):
        return max((len(r) for r in self.data), default=0)

    def __getitem__(self, rc):
        return Cell(self.data[rc[0]][rc[1]])

    def __setitem__(self, rc, v):
        self.writes = getattr(self, 'writes', 0) + 1
        self.data[rc[0]][rc[1]] = str(v)


class Callbacks:
    def __init__(self):
        self.events, self.loads = [], 0
        self.module = self

    def onEvent(self, machine, row):
        self.events.append(row.cue.event)

    def onLoad(self, machine, rows):
        self.loads += 1


class Comp(Op):
    def __init__(self, root, children):
        pars = [Par('Clock', 'Menu', 'internal', menu=('internal', 'media', 'chop')),
                Par('Media', 'OP', None), Par('Speed', 'Float', 1.0),
                Par('Play', 'Toggle', False), Par('Loop', 'Toggle', False),
                Par('Duration', 'Float', 10.0), Par('Jump', 'Float', 0.5),
                Par('Fixstep', 'Int', -1), Par('Tillstep', 'Int', -1),
                Par('Callbacks', 'DAT', None),
                Par('Map0id', 'Str', ''), Par('Map0address', 'Str', '')]
        super().__init__('/project1/trigger_machine', 'base', pars)
        self.customPars = pars
        self._root, self._children, self._storage = root, children, {}

    def op(self, name):
        return self._children.get(name)

    def parent(self):
        return self._root

    def fetch(self, key, default=None, search=True):
        return self._storage.get(key, default)

    def store(self, key, value):
        self._storage[key] = value


class Root:
    def __init__(self, *ops):
        self._ops = {o.path: o for o in ops}

    def op(self, path):
        return self._ops.get(path)


def scene(cue_rows, **pars):
    a, b = Op('a'), Op('b')
    world = dict(
        level=Op('level', 'level', [Par('opacity', 'Float', 1.0)]),
        switch=Op('switch', 'switch', [Par('index', 'Int', 0)], inputs=[a, b]),
        movie=Op('movie', 'moviefilein', [Par('cuepulse', 'Pulse')]),
        comp=Op('comp', 'composite', [Par('operand', 'Menu', 'over',
                                          menu=('over', 'add', 'multiply'))]),
    )
    status = Op('status', 'constant',
                [Par(f'const{i}value', 'Float', 0.0) for i in range(len(tm.STATUS_CHANNELS))])
    children = {'cues': Table('cues', cue_rows), 'mapping': Table('mapping'),
                'status': status, 'resolved': Table('resolved'),
                'current': Table('current'), 'states': Table('states'),
                'callbacks': Callbacks()}
    comp = Comp(Root(a, b, *world.values()), children)
    for k, v in pars.items():
        comp.par[k].val = v
    tm._machines.clear()
    return comp, world, tm.get(comp, core)


class Run:
    """Drive ticks at 50 fps."""
    def __init__(self, m):
        self.m, self.now = m, 0.0

    def frames(self, n, dt=0.02):
        for _ in range(n):
            self.now += dt
            self.m.tick(self.now)

    def until(self, t, dt=0.02):
        while self.m.t < t - 1e-9 and self.m.comp.par.Play.val:
            self.frames(1, dt)


def status(comp):
    return {n: comp.op('status').par[f'const{i}value'].val
            for i, n in enumerate(tm.STATUS_CHANNELS)}


# --- tests ---------------------------------------------------------------------------

CUES = [('time', 'event', 'ease', 'duration'),
        ('0', 'level/opacity/0.5'),
        ('1', 'movie/cuepulse'),
        ('2', 'switch/index/b'),
        ('3', '#mystery'),
        ('4', 'level/opacity/0', 'linear', '2')]


class Internal(unittest.TestCase):

    def setUp(self):
        self.comp, self.w, self.m = scene(CUES)
        self.run = Run(self.m)
        self.run.frames(1)

    def test_loading_lists_every_row(self):
        res = self.comp.op('resolved').data
        self.assertEqual(res[0], list(tm.RESOLVED_HEADER))
        self.assertEqual([r[6] for r in res[1:]], ['ok', 'ok', 'ok', 'unknown id', 'ok'])
        self.assertEqual(self.comp.op('callbacks').loads, 1)

    def test_seek_jumps_without_firing(self):
        self.m.start()
        self.run.frames(5)
        self.m.seek(2.5)                                  # over the pulse at 1
        self.run.frames(1)
        self.assertEqual(self.w['movie'].par.cuepulse.pulses, 0)
        self.assertEqual(self.w['switch'].par.index.val, 1)          # state followed
        self.m.toggle_play()
        self.assertFalse(self.comp.par.Play.val)

    def test_play_and_speed_drive_the_media(self):
        media = Op('/project1/song', 'audiofilein',
                   [Par('play', 'Toggle', False), Par('speed', 'Float', 1.0)])
        media.family = 'CHOP'
        self.comp.par._p['Media'].val = media
        self.comp.par.Clock = 'media'
        self.m.sync_media()                               # first contact: a frame
        self.m.toggle_play()
        self.m.set_speed(1.5)
        self.m.sync_media()
        self.assertEqual((media.par.play.val, media.par.speed.val), (True, 1.5))
        self.assertEqual(self.m.playing(), 1.0)
        self.m.toggle_play()
        self.m.sync_media()
        self.assertFalse(media.par.play.val)
        self.assertFalse(self.comp.par.Play.val)

    def test_media_changed_on_itself_shows_here(self):
        media = Op('/project1/song', 'audiofilein',
                   [Par('play', 'Toggle', True), Par('speed', 'Float', 0.5)])
        media.family = 'CHOP'
        self.comp.par._p['Media'].val = media
        self.comp.par.Clock = 'media'
        self.m.sync_media()                               # first contact: its state taken
        self.assertEqual((self.comp.par.Play.val, self.comp.par.Speed.val), (True, 0.5))
        media.par.play.val = False                        # paused on the operator
        media.par.speed.val = 2.0
        self.m.sync_media()
        self.assertEqual((self.comp.par.Play.val, self.comp.par.Speed.val), (False, 2.0))
        self.m.set_speed(1.0)                             # and back from here
        self.m.sync_media()
        self.assertEqual(media.par.speed.val, 1.0)

    def test_media_expression_is_not_overridden(self):
        media = Op('/project1/song', 'audiofilein',
                   [Par('play', 'Toggle', False), Par('speed', 'Float', 0.5)])
        media.family = 'CHOP'
        media.par.speed.mode = 'ParMode.EXPRESSION'
        self.comp.par._p['Media'].val = media
        self.comp.par.Clock = 'media'
        self.m.sync_media()
        self.m.set_speed(3.0)
        self.m.sync_media()
        self.assertEqual(media.par.speed.val, 0.5)        # driven elsewhere: left alone
        media.par.speed.val = 0.25                        # its expression moves it
        self.m.sync_media()
        self.assertEqual(self.comp.par.Speed.val, 0.25)

    def test_bound_parameter_stays_bound(self):
        class Mode:
            CONSTANT, EXPRESSION, BIND = 'c', 'e', 'b'
        tm.ParMode = Mode
        try:
            master = Par('const0value', 'Float', 0.0)
            slider = Par('value0', 'Float', 0.0)
            slider.mode, slider.bindMaster, master.mode = Mode.BIND, master, Mode.CONSTANT
            t = core.Target(None, slider, core.NUMBER, 0.5)
            self.assertFalse(tm.write_value(core, t, 0.5))           # nothing taken over
            self.assertEqual((slider.mode, master.val), (Mode.BIND, 0.5))
            driven = Par('opacity', 'Float', 0.0)
            driven.mode = Mode.EXPRESSION
            t = core.Target(None, driven, core.NUMBER, 0.25)
            self.assertTrue(tm.write_value(core, t, 0.25))           # an expression: taken
            self.assertEqual((driven.mode, driven.val), (Mode.CONSTANT, 0.25))
        finally:
            del tm.ParMode

    def test_two_way_sync(self):
        P = type(self.comp.par.Clock)
        a, b, agreed = P('a', 'Float', 1.0), P('b', 'Float', 2.0), {}
        self.assertEqual(core.sync_two_way(agreed, 'x', a, b), 2.0)   # theirs first
        self.assertEqual(a.val, 2.0)
        a.val = 3.0
        core.sync_two_way(agreed, 'x', a, b)
        self.assertEqual(b.val, 3.0)
        a.val, b.val = 4.0, 5.0                                         # both: theirs
        core.sync_two_way(agreed, 'x', a, b)
        self.assertEqual((a.val, b.val), (5.0, 5.0))
        c, d = P('c', 'Float', 1.0), P('d', 'Float', 2.0)
        self.assertEqual(core.sync_two_way({}, 'x', c, d, first='mine'), 1.0)
        self.assertEqual(d.val, 1.0)

    def test_position(self):
        self.comp.par._p['Position'] = Par('Position', 'Float', 0.0, owner=self.comp)
        self.m.start()
        self.run.until(2.5)
        self.assertAlmostEqual(self.comp.par.Position.val, self.m.t / 10.0, places=4)
        self.assertAlmostEqual(status(self.comp)['position'], self.m.t / 10.0, places=4)
        self.comp.par.Position.val = 0.8                  # from outside: a seek
        self.run.frames(1)
        self.assertGreaterEqual(self.m.t, 8.0)
        self.assertLess(self.m.t, 8.1)

    def test_stop_resets(self):
        self.m.start()
        self.run.frames(30)
        self.m.stop()
        self.assertFalse(self.comp.par.Play.val)
        self.assertEqual(self.m.t, 0.0)

    def test_not_playing_holds_state_at_0(self):
        self.run.frames(10)
        self.assertEqual(self.m.t, 0)
        self.assertEqual(self.w['level'].par.opacity.val, 0.5)
        self.assertEqual(self.w['movie'].par.cuepulse.pulses, 0)   # nothing crossed

    def test_start_plays_and_fires_in_order(self):
        self.m.start()
        self.run.until(3.5)
        self.assertEqual(self.w['movie'].par.cuepulse.pulses, 1)
        self.assertEqual(self.w['switch'].par.index.val, 1)
        self.assertEqual(self.comp.op('callbacks').events,
                         ['level/opacity/0.5', 'movie/cuepulse', 'switch/index/b', '#mystery'])
        self.run.until(5)
        self.assertAlmostEqual(self.w['level'].par.opacity.val, 0.25, places=1)
        self.assertEqual(status(self.comp)['playing'], 1.0)

    def test_stops_at_the_end(self):
        self.m.start()
        self.run.frames(600)
        self.assertEqual(self.m.t, 10)
        self.assertFalse(self.comp.par.Play.val)
        s = status(self.comp)
        self.assertEqual((s['index'], s['progress'], s['playing']), (4.0, 1.0, 0.0))   # #mystery (3) skipped
        self.assertEqual(self.w['level'].par.opacity.val, 0.0)

    def test_status_and_current(self):
        self.m.start()
        self.run.until(2.5)
        s = status(self.comp)
        self.assertEqual((s['index'], s['value']), (2.0, 1.0))
        self.assertAlmostEqual(s['progress'], 0.25, places=1)   # 2 -> 4 (next ok event)
        cur = self.comp.op('current').data
        self.assertEqual(cur[1][:3], ['2', 'switch/index/b', ''])
        live = dict(zip(cur[0], cur[1]))
        self.assertEqual((live['at'], live['value']), ('2.000', '1'))
        self.assertAlmostEqual(float(live['time']), self.m.t, places=3)
        self.assertAlmostEqual(float(live['elapsed']), self.m.t - 2, places=3)

    def test_current_value_live_while_easing(self):
        self.m.start()
        self.run.until(5)                   # 4 -> 6: level 0.5 -> 0, linear
        live = dict(zip(*self.comp.op('current').data))
        self.assertEqual(live['event'], 'level/opacity/0')
        self.assertAlmostEqual(float(live['value']), 0.25, places=1)
        self.run.until(5.5)
        live = dict(zip(*self.comp.op('current').data))
        self.assertAlmostEqual(float(live['value']), 0.125, places=1)

    def test_current_menu_value_as_text_and_before_first_event(self):
        comp, w, m = scene([('1', 'comp/operand/multiply')])
        run = Run(m)
        run.frames(1)
        live = dict(zip(*comp.op('current').data))
        self.assertEqual((live['index'], live['event'], live['value']), ('-1', '', ''))
        m.t = 1.5
        run.frames(1)
        live = dict(zip(*comp.op('current').data))
        self.assertEqual((live['value'], live['elapsed']), ('multiply', '0.500'))

    def test_events_at_the_same_time_run_together(self):
        comp, w, m = scene([('1', 'level/opacity/0.5'), ('1', 'comp/operand/add'),
                            ('1', 'movie/cuepulse'), ('3', 'level/opacity/0')])
        run = Run(m)
        m.start()
        run.until(1.5)
        self.assertEqual(w['level'].par.opacity.val, 0.5)
        self.assertEqual(w['comp'].par.operand.val, 'add')
        self.assertEqual(w['movie'].par.cuepulse.pulses, 1)
        self.assertEqual(status(comp)['count'], 2 + 1)
        cur = comp.op('current').data
        self.assertEqual([r[0] for r in cur[1:]], ['0', '1', '2'])
        live = [dict(zip(cur[0], r)) for r in cur[1:]]
        self.assertEqual([d['value'] for d in live], ['0.5', 'add', 'pulse'])
        self.assertTrue(all(d['elapsed'] == live[0]['elapsed'] for d in live))
        run.until(3.5)
        cur = comp.op('current').data
        self.assertEqual((len(cur), cur[1][0], status(comp)['count']), (2, '3', 1))

    def test_states_list_every_driven_parameter_once(self):
        comp, w, m = scene([('time', 'event', 'ease', 'duration'),
                            ('0', 'level/opacity/0.5'), ('1', 'movie/cuepulse'),
                            ('2', 'comp/operand/add'), ('3', 'level/opacity/0', 'linear', '2'),
                            ('4', 'nowhere/opacity/1')])
        run = Run(m)
        run.frames(1)
        st = comp.op('states').data
        self.assertEqual(st[0], list(tm.STATES_HEADER))
        self.assertEqual([r[:3] for r in st[1:]],
                         [['level/opacity', '0.5', '0.5'],
                          ['movie/cuepulse', 'pulse', 'pulse'],
                          ['comp/operand', 'over', '0 <over>']])   # broken row left out
        self.assertEqual([r[3] for r in st[1:]],
                         ['0 level/opacity/0.5 · 3 level/opacity/0', '1 movie/cuepulse',
                          '2 comp/operand/add'])

        def value(path):
            return {r[0]: r[1] for r in comp.op('states').data[1:]}[path]
        m.start()
        run.until(2.5)
        self.assertEqual(value('comp/operand'), 'add')
        run.until(4)
        self.assertAlmostEqual(float(value('level/opacity')), 0.25, places=1)  # read back, mid-ease
        w['comp'].par.operand.val = 'multiply'                    # changed by someone else
        run.frames(1)
        self.assertEqual(value('comp/operand'), 'multiply')

    def test_states_show_switch_inputs_by_name(self):
        comp, w, m = scene([('time', 'event', 'ease', 'duration'),
                            ('0', 'switch/index/a'), ('1', 'switch/index/b', 'linear', '2')])
        w['switch'].par.index.style = 'Float'                     # a Switch TOP blends
        run = Run(m)
        run.frames(1)
        self.assertEqual(comp.op('states').data[1][:3], ['switch/index', '0', '0 <a>'])
        m.start()
        run.until(2)                                              # halfway a -> b
        path, plain, shown, _ = comp.op('states').data[1]
        self.assertTrue(shown.startswith('a <0.') and shown.endswith('> b'), shown)
        run.until(3.5)
        self.assertEqual(comp.op('states').data[1][1:3], ['1', '1 <b>'])

    def test_states_from_an_older_build_are_widened(self):
        comp, w, m = scene([('0', 'level/opacity/0.5')])
        comp.op('states').data = [['path', 'value'], ['level/opacity', '0.5']]
        Run(m).frames(1)
        self.assertEqual(comp.op('states').data,
                         [list(tm.STATES_HEADER),
                          ['level/opacity', '0.5', '0.5', '0 level/opacity/0.5']])

    def test_states_events_by_id_and_written_on_reload_only(self):
        comp, w, m = scene([('0', '#fade'), ('2', 'level/opacity/1'), ('4', '#fade')])
        comp.op('mapping').data = [['fade', 'level/opacity/0 | comp/operand/add']]
        run = Run(m)
        run.frames(1)
        st = {r[0]: r[3] for r in comp.op('states').data[1:]}
        self.assertEqual(st, {'level/opacity': '0 #fade-001 · 1 level/opacity/1 · 2 #fade-001',
                              'comp/operand': '0 #fade-002 · 2 #fade-002'})
        table = comp.op('states')
        table.writes = 0
        m.start()
        run.until(3)
        self.assertLessEqual(table.writes, 4)          # values only, when they change

    def test_states_follow_a_reload(self):
        comp, w, m = scene([('0', 'level/opacity/0.5')])
        run = Run(m)
        run.frames(1)
        comp.op('cues').data.append(['1', 'switch/index/b'])
        run.frames(1)
        self.assertEqual([r[0] for r in comp.op('states').data[1:]],
                         ['level/opacity', 'switch/index'])

    def test_state_path(self):
        level = Op('level', 'level', [Par('opacity', 'Float', 1.0)])
        speed = Op('c', 'base', [Par('Speed', 'Float', 1.0)])
        row = core.Row(core.Cue(0, '0', 'x'))
        for address, target, path in (('level/opacity/0.5', level.par.opacity, 'level/opacity'),
                                      ('a/b/level/opacity/1', level.par.opacity,
                                       'a/b/level/opacity'),
                                      ('c/speed/2', speed.par.Speed, 'c/speed'),
                                      ('movie/cuepulse', Par('cuepulse', 'Pulse'),
                                       'movie/cuepulse')):
            row.address, row.target = address, core.Target(None, target, core.NUMBER)
            self.assertEqual(tm.state_path(row), path)

    def test_next_jumps_and_fires_that_event(self):
        self.m.next()                       # from 0 to 1: the pulse
        self.run.frames(2)
        self.assertEqual(self.m.t, 1)
        self.assertEqual(self.w['movie'].par.cuepulse.pulses, 1)
        self.m.next()                       # to 2
        self.run.frames(2)
        self.assertEqual(self.w['switch'].par.index.val, 1)
        self.assertEqual(self.w['movie'].par.cuepulse.pulses, 1)

    def test_a_jump_sets_state_but_fires_nothing(self):
        self.m.t = 3.5
        self.run.frames(2)
        self.assertEqual(self.w['switch'].par.index.val, 1)          # state follows
        self.assertEqual(self.w['movie'].par.cuepulse.pulses, 0)     # edges do not

    def test_writes_only_on_change(self):
        lvl = self.w['level'].par.opacity
        n = lvl.writes
        self.run.frames(20)
        self.assertEqual(lvl.writes, n)

    def test_loop_wraps_and_refires_zero(self):
        self.comp.par.Loop.val = True
        self.m.start()
        self.run.frames(560)                # past 10 s
        self.assertTrue(self.comp.par.Play.val)
        self.assertLess(self.m.t, 2)
        self.assertEqual(self.comp.op('callbacks').events.count('level/opacity/0.5'), 2)


class Baseline(unittest.TestCase):

    def test_targets_hold_their_value_until_their_first_event(self):
        comp, w, m = scene([('5', 'comp/operand/multiply'), ('6', 'level/opacity/0.2')])
        w['level'].par.opacity.val = 0.8
        run = Run(m)
        run.frames(1)
        m.t = 5.5
        run.frames(1)
        self.assertEqual(w['comp'].par.operand.val, 'multiply')
        self.assertEqual(w['level'].par.opacity.val, 0.8)
        m.t = 6.5
        run.frames(1)
        self.assertEqual(w['level'].par.opacity.val, 0.2)
        m.t = 1
        run.frames(1)
        self.assertEqual((w['comp'].par.operand.val, w['level'].par.opacity.val),
                         ('over', 0.8))

    def test_reload_keeps_the_baseline_capture_retakes_it(self):
        comp, w, m = scene([('5', 'level/opacity/0.2')])
        w['level'].par.opacity.val = 0.8
        run = Run(m)
        run.frames(1)
        m.t = 6
        run.frames(1)
        comp.op('cues').data.append(['7', 'level/opacity/0.3'])     # table edited
        run.frames(1)
        m.t = 0
        run.frames(1)
        self.assertEqual(w['level'].par.opacity.val, 0.8)
        w['level'].par.opacity.val = 0.4
        m.capture()
        run.frames(1)
        self.assertEqual(m.timeline.baseline[('level', 'opacity')], 0.4)


class Mapping(unittest.TestCase):

    def test_panel_and_dat(self):
        comp, w, m = scene([('0', '#drums'), ('1', '#loud')])
        comp.op('mapping').data = [['drums', 'switch/index/a'], ['loud', 'level/opacity/9']]
        comp.par.Map0id.val, comp.par.Map0address.val = 'drums', 'switch/index/b'
        Run(m).frames(1)
        self.assertEqual([r.address for r in m.rows], ['switch/index/b', 'level/opacity/9'])

    def test_set_mapping_on_a_sequence(self):
        comp, w, m = scene([('0', '#drums')])

        class Block:
            def __init__(self, i):
                self.par = {'id': Par(f'Map{i}id', 'Str', ''),
                            'address': Par(f'Map{i}address', 'Str', '')}

        class Seq:
            def __init__(self):
                self.blocks = [Block(0)]

            @property
            def numBlocks(self):
                return len(self.blocks)

            @numBlocks.setter
            def numBlocks(self, n):
                self.blocks = [Block(i) for i in range(n)]

        comp.seq = type('Seqs', (), {})()
        comp.seq.Map = Seq()
        tm.set_mapping(comp, [('drums', 'switch/index/b'), ('x', 'level/opacity/0')])
        Run(m).frames(1)
        self.assertEqual(m.panel_mapping(), [('drums', 'switch/index/b'),
                                             ('x', 'level/opacity/0')])
        self.assertEqual(m.rows[0].address, 'switch/index/b')

    def test_set_mapping_fallback_pairs(self):
        comp, w, m = scene([('0', 'drums')])
        tm.set_mapping(comp, [('drums', 'switch/index/b')])
        self.assertEqual(comp.par.Map0address.val, 'switch/index/b')
        with self.assertRaises(RuntimeError):
            tm.set_mapping(comp, [('a', 'x/y/1'), ('b', 'x/y/2')])

    def test_duration_change_moves_relative_rows(self):
        comp, w, m = scene([('50%', 'level/opacity/0')])
        run = Run(m)
        run.frames(1)
        self.assertEqual(m.rows[0].time, 5)
        comp.par.Duration.val = 20
        run.frames(1)
        self.assertEqual(m.rows[0].time, 10)


class Demo(unittest.TestCase):

    def test_plan(self):
        self.assertEqual(tm.demo_plan(None, {'demo_cues'}), ('demo_cues', True))
        self.assertEqual(tm.demo_plan('demo_cues', {'demo_cues'}), ('demo_cues', True))
        self.assertEqual(tm.demo_plan('my_cues', {'my_cues'}), ('demo_cues', False))
        self.assertEqual(tm.demo_plan('my_cues', {'demo_cues', 'demo_cues1'}),
                         ('demo_cues2', False))

    def test_merge_mapping_keeps_other_ids(self):
        comp, _, m = scene(CUES)
        for i in range(1, 4):
            for k in ('id', 'address'):
                p = Par(f'Map{i}{k}', 'Str', '', owner=comp)
                comp.par._p[p.name] = p
                comp.customPars.append(p)
        tm.set_mapping(comp, [('mine', 'level/opacity/1'), ('drums', 'old/address')])
        tm._merge_mapping(comp, [('drums', 'demo_switch/index/drums')])
        pairs = [(a.val, b.val) for a, b in tm.map_blocks(comp)]
        self.assertIn(('mine', 'level/opacity/1'), pairs)
        self.assertIn(('drums', 'demo_switch/index/drums'), pairs)
        self.assertNotIn(('drums', 'old/address'), pairs)

    def _world(self, fed_by=None):
        from unittest import mock
        names = {}

        def create(optype, name):
            o = mock.MagicMock(name=name)
            o.name, o.path, o.inputs = name, f'/project1/{name}', []
            names[name] = o
            return o
        dest = mock.MagicMock()
        dest.op.side_effect = lambda n: names.get(n)
        dest.create.side_effect = create
        dest.children = property(lambda s: list(names.values()))
        type(dest).children = mock.PropertyMock(side_effect=lambda: list(names.values()))
        comp = mock.MagicMock()
        comp.path, comp.nodeX, comp.nodeY = '/project1/trigger_machine', 850, 250
        comp.parent.return_value = dest
        conn = mock.MagicMock()
        if fed_by is not None:
            src = create(None, fed_by)
            conn.connections = [mock.MagicMock(owner=src)]
        else:
            conn.connections = []
        comp.inputConnectors = [conn]
        for t in ('switchTOP', 'constantTOP', 'levelTOP', 'noiseTOP', 'compositeTOP',
                  'audiofileinCHOP', 'audiodeviceoutCHOP', 'tableDAT'):
            setattr(tm, t, t)
        return comp, conn, names

    def test_make_demo_connects_when_free(self):
        from unittest import mock
        comp, conn, names = self._world()
        with mock.patch.object(tm, '_merge_mapping') as merge, \
                mock.patch.object(tm, 'get') as get:
            cues = tm.make_demo(comp)
        self.assertEqual(cues.name, 'demo_cues')
        conn.connect.assert_called_once_with(cues)
        merge.assert_called_once()
        get.return_value._point_media.assert_called_once_with(names['demo_audio'])

    def test_make_demo_beside_when_fed(self):
        from unittest import mock
        comp, conn, names = self._world(fed_by='my_cues')
        with mock.patch.object(tm, '_merge_mapping') as merge, \
                mock.patch.object(tm, 'get') as get:
            cues = tm.make_demo(comp)
        self.assertEqual(cues.name, 'demo_cues')
        conn.connect.assert_not_called()
        merge.assert_not_called()
        get.return_value._point_media.assert_not_called()
        self.assertEqual((cues.nodeX, cues.nodeY), (600, 450))     # beside the machine


if __name__ == '__main__':
    unittest.main()
