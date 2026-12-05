"""tracker_view, on rows resolved by a mock Trigger Machine.

    python3 -m unittest discover assets/scripts/cues/tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cues_core as core  # noqa: E402
import tracker_view as tv  # noqa: E402
import trigger_machine as tm  # noqa: E402
from test_machine import CUES, Run, Table, scene  # noqa: E402


class Module:
    module = tv


def machine():
    comp, world, m = scene(CUES)
    comp._children['tracker_view'] = Module()
    for name in tm.TRACKER_TEXT:
        comp._children[f'tracker_{name}'] = Table(f'tracker_{name}')
    return comp, m


def texts(comp, name):
    return [r[2] for r in comp.op(f'tracker_{name}').data[1:]]


class TestTracker(unittest.TestCase):

    def test_steps_in_time_order(self):
        comp, m = machine()
        m.tick(0.0)
        items = tv.steps(core, m.rows)
        self.assertEqual([s.index for s in items], [0, 1, 2, 3, 4])
        self.assertIsNotNone(items[4].ease)               # linear
        self.assertFalse(items[3].ok)                     # #mystery

    def test_clock(self):
        self.assertEqual(tv.clock(62.5), '1:02.500')
        self.assertEqual(tv.clock(None), '-:--.---')

    def test_layout_scrolls_to_keep_current(self):
        lay = tv.Layout(100, 50, 'vertical', 960, 540)
        self.assertLess(lay.first, 50)
        self.assertLess(50, lay.first + lay.visible)
        lay = tv.Layout(100, 50, 'horizontal', 960, 540)
        self.assertTrue(lay.first <= 50 < lay.first + lay.visible)
        self.assertEqual(tv.Layout(3, 2, 'vertical', 960, 540).first, 0)

    def test_labels_follow_the_clock(self):
        comp, m = machine()
        m.start()
        run = Run(m)
        run.until(2.5)
        img = m.tracker.image
        self.assertEqual(img.shape, (540, 960, 4))
        dark = texts(comp, 'dark')                        # the current step: switch at 2
        self.assertIn('2', dark)
        self.assertIn('switch/index/b', dark)
        self.assertTrue(any(t.startswith('0:02.') and t != '0:02.000' for t in dark))
        self.assertIn('1 <b>', dark)                      # the value: index <input name>
        self.assertIn('0', texts(comp, 'dim'))            # passed steps are dim
        self.assertIn('4', texts(comp, 'bright'))         # ahead: bright
        self.assertIn('0:04.000', texts(comp, 'bright'))

    def test_image_only_when_the_step_changes(self):
        comp, m = machine()
        m.start()
        run = Run(m)
        run.frames(2)
        scene_ = m.tracker.scene
        run.frames(5)                                     # still the first step
        self.assertEqual(m.tracker.scene, scene_)
        run.until(1.1)
        self.assertNotEqual(m.tracker.scene, scene_)

    def test_horizontal(self):
        comp, m = machine()
        comp.par._p['Flow'] = type(comp.par.Clock)('Flow', 'Menu', 'horizontal',
                                                  menu=('vertical', 'horizontal'))
        m.tick(0.0)
        self.assertEqual(m.tracker.scene[0][2], 'horizontal')


    def test_steps_at_the_same_time_are_all_current(self):
        comp, world, m = scene([('1', 'level/opacity/0.5'), ('1', 'comp/operand/add'),
                                ('3', 'level/opacity/0'), ('0', 'level/opacity/1')])
        comp._children['tracker_view'] = Module()
        for name in tm.TRACKER_TEXT:
            comp._children[f'tracker_{name}'] = Table(f'tracker_{name}')
        m.start()
        Run(m).until(1.5)
        self.assertEqual(m.tracker.scene[2], frozenset({1, 2}))     # steps in time order
        dark = texts(comp, 'dark')
        self.assertIn('level/opacity/0.5', dark)
        self.assertIn('comp/operand/add', dark)
        self.assertIn('0.5', dark)
        self.assertIn('1 <add>', dark)
        self.assertEqual(sum(t.startswith('0:01.') and t != '0:01.000' for t in dark), 2)
        self.assertIn('level/opacity/1', texts(comp, 'dim'))       # 0: passed
        self.assertIn('level/opacity/0', texts(comp, 'bright'))    # 3: ahead
        items = m.tracker.items
        self.assertEqual([tv._when(items, k, {1, 2}) for k in range(4)],
                         ['past', 'current', 'current', 'future'])

    def test_display_long(self):
        comp, world, m = scene(CUES)
        m.tick(0.0)
        sw = next(r for r in m.rows if r.cue.event == 'switch/index/b').target
        self.assertEqual(core.display_long(sw, 1.0), '1 <b>')
        self.assertEqual(core.display_long(sw, 0.25), 'a <0.25> b')
        menu = core.Target(world['comp'], world['comp'].par.operand, core.MENU, 1)
        self.assertEqual(core.display_long(menu, 1), '1 <add>')

    def test_text_fits_its_cell(self):
        lay = tv.Layout(5, 0, 'horizontal', 960, 540)
        items = [type('S', (), {'index': i, 'time': i, 'event': 'x' * 80, 'ok': True,
                                'ease': None})() for i in range(5)]
        for cls, items_ in tv.labels(lay, items, 0, 0.0, 'v', 'T', 10, 1.0).items():
            for x, y, text in items_:
                cells = [c for cs in lay.cells for c in cs.values()
                         if c[0] <= x + 1 and c[1] <= y - tv.BASELINE <= c[3]]
                if cells:
                    self.assertLessEqual(x + tv.text_w(text), cells[-1][2] + 1, text)


class TestOptions(unittest.TestCase):
    ROWS = [('time', 'event', 'ease', 'duration'),
            ('0', 'level/opacity/0.5'),
            ('2', '#sw'),
            ('4', 'level/opacity/0', 'linear', '2'),
            ('6', 'level/opacity/1')]

    def run_to(self, t, **pars):
        comp, world, m = scene(self.ROWS, Map0id='sw', Map0address='switch/index/b')
        comp._children['tracker_view'] = Module()
        for name in tm.TRACKER_TEXT:
            comp._children[f'tracker_{name}'] = Table(f'tracker_{name}')
        for k, v in pars.items():
            comp.par._p[k] = type(comp.par.Clock)(k, 'Menu', v)
        m.start()
        Run(m).until(t)
        return comp, m

    def all_text(self, comp):
        return [t for n in tm.TRACKER_TEXT for t in texts(comp, n)]

    def test_shows(self):
        self.assertTrue(tv.shows('current', 'current'))
        self.assertFalse(tv.shows('current', 'past'))
        self.assertTrue(tv.shows('past', 'past'))
        self.assertFalse(tv.shows('past', 'future'))
        self.assertTrue(tv.shows('all', 'future'))
        self.assertFalse(tv.shows('never', 'current'))
        self.assertTrue(tv.shows('always', 'past'))

    def test_only_current_by_default(self):
        comp, m = self.run_to(3.0)
        self.assertEqual(texts(comp, 'dark')[-1], '1 <b>')        # current: #sw
        self.assertNotIn('0.5', self.all_text(comp))
        self.assertIn('#sw', texts(comp, 'dark'))

    def test_past_values_fixed(self):
        comp, m = self.run_to(5.0, Showvalues='past')
        self.assertIn('0.5', texts(comp, 'dim'))                  # step 0, as it ended
        self.assertIn('1 <b>', texts(comp, 'dim'))
        self.assertNotIn('1', texts(comp, 'bright'))              # no future values

    def test_future_values(self):
        comp, m = self.run_to(1.0, Showvalues='future')
        bright = texts(comp, 'bright')
        self.assertIn('1 <b>', bright)
        self.assertIn('0.5 → 0', bright)                          # an ease: from -> to
        self.assertIn('1', bright)

    def test_expand_when_current(self):
        comp, m = self.run_to(3.0, Expandids='current')
        self.assertIn('switch/index/b', texts(comp, 'dark'))
        comp, m = self.run_to(5.0, Expandids='current')
        self.assertIn('#sw', texts(comp, 'dim'))                  # past again: the id

    def test_expand_future_and_always(self):
        comp, m = self.run_to(1.0, Expandids='future')
        self.assertIn('switch/index/b', texts(comp, 'bright'))
        comp, m = self.run_to(5.0, Expandids='future')
        self.assertIn('#sw', texts(comp, 'dim'))
        comp, m = self.run_to(5.0, Expandids='always')
        self.assertIn('switch/index/b', texts(comp, 'dim'))


class TestClicks(unittest.TestCase):

    def setUp(self):
        self.comp, self.m = machine()
        self.m.tick(0.0)
        self.lay = self.m.tracker.layout

    def centre(self, rect):
        return (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2

    def test_click_step_jumps_and_plays(self):
        x, y = self.centre(self.lay.cells[2]['event'])      # the step at 2 s
        self.m.click(x, y)
        self.assertTrue(self.comp.par.Play.val)
        Run(self.m).frames(1)
        self.assertGreaterEqual(self.m.t, 2.0)
        self.assertEqual(self.m.comp.op('status').par.const0value.val, 2)

    def test_buttons(self):
        m, b = self.m, self.lay.buttons
        m.click(*self.centre(b['play']))
        self.assertTrue(self.comp.par.Play.val)
        m.click(*self.centre(b['faster']))
        self.assertEqual(self.comp.par.Speed.val, 1.25)
        m.click(*self.centre(b['slower']))
        m.click(*self.centre(b['slower']))
        self.assertEqual(self.comp.par.Speed.val, 0.75)
        m.click(*self.centre(b['speed']))
        self.assertEqual(self.comp.par.Speed.val, 1.0)
        m.t = 3.0
        m.click(*self.centre(b['stop']))
        self.assertFalse(self.comp.par.Play.val)
        self.assertEqual(m.t, 0.0)

    def test_shift_tracked(self):
        self.m.on_key(('shift', '', False, False, False, False, False, False,
                       True, True, False, True, 0))
        self.assertTrue(self.m.shift)
        self.m.on_key(('shift', '', False, False, False, False, False, False,
                       False, False, False, False, 0))
        self.assertFalse(self.m.shift)


class TestStepSelector(unittest.TestCase):

    def setUp(self):
        self.comp, self.m = machine()
        self.run = Run(self.m)
        self.run.frames(1)

    def press(self, name):
        r = self.m.tracker.layout.buttons[name]
        self.m.click((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
        self.run.frames(1)

    def keys(self, *names):
        for n in names:
            self.m.on_key((n, n if len(n) == 1 else '', False, False, False, False, False,
                           False, False, False, False, True, 0))
        self.run.frames(1)

    def test_footer_shows_the_current_ids(self):
        acc = texts(self.comp, 'accent')
        self.assertIn('STEP', acc)
        self.assertIn('0', acc)

    def test_next_and_prev_keep_paused(self):
        self.press('next')
        self.assertEqual((self.m.t, self.comp.par.Play.val), (1.0, False))
        self.press('next')
        self.press('next')                                # #mystery at 3: no event there
        self.assertEqual(self.m.t, 3.0)
        self.assertIn('2', texts(self.comp, 'accent'))    # still step 2 running
        self.press('prev')
        self.assertEqual(self.m.t, 2.0)
        self.press('prev'); self.press('prev'); self.press('prev')
        self.assertEqual(self.m.t, 0.0)                   # stays at the first

    def test_next_while_playing_plays_on_and_fires(self):
        self.m.start()
        self.run.frames(2)
        self.press('next')                                # the pulse at 1
        self.assertTrue(self.comp.par.Play.val)
        self.run.frames(1)
        self.assertEqual(self.m.comp.op('status').par.const0value.val, 1)

    def test_prev_while_playing_goes_to_the_steps_start(self):
        self.m.start()
        self.run.until(2.5)
        self.press('prev')
        self.run.frames(1)
        self.assertLess(self.m.t, 2.1)

    def test_type_an_index(self):
        self.press('step')
        self.assertEqual(self.m.tracker.editing, '')
        self.keys('4')
        self.assertIn('4_', texts(self.comp, 'bright'))
        self.keys('enter')
        self.assertIsNone(self.m.tracker.editing)
        self.assertEqual(self.m.t, 4.0)
        self.press('step')
        self.keys('9', '9', 'enter')                      # past the last: the last
        self.assertEqual(self.m.t, 4.0)
        self.press('step')
        self.keys('2', 'escape')
        self.assertEqual(self.m.t, 4.0)
        self.press('step')
        self.keys('1', 'backspace', '2', 'enter')
        self.assertEqual(self.m.t, 2.0)

    def test_click_elsewhere_ends_typing(self):
        self.press('step')
        self.press('faster')
        self.assertIsNone(self.m.tracker.editing)

    def test_key_event_forms(self):
        from collections import namedtuple
        Info = namedtuple('Info', 'key webCode character shift state')
        self.assertEqual(tv.key_event((Info('1', 'Digit1', '1', False, True),)),
                         ('1', False, True))
        self.assertEqual(tv.key_event((Info('Numpad7', 'Numpad7', '', False, True),))[0], '7')
        self.assertEqual(tv.key_event((Info('Return', 'Enter', '', False, True),))[0], 'enter')
        self.assertEqual(tv.key_event(('esc', '', 0, 0, 0, 0, 0, 0, 1, 0, 0, 1))[1:],
                         (True, True))


class TestTableSyntax(unittest.TestCase):
    ROWS = [('time', 'event'),
            ('__', '__ a comment: no step'),
            ('0', 'level/opacity/0.5'),
            ('', '_drop'),
            ('2', 'switch/index/b'),
            ('+', 'comp/operand/add'),
            ('4', '#both')]

    def make(self, rows, **pars):
        comp, world, m = scene(rows, **pars)
        comp._children['tracker_view'] = Module()
        for name in tm.TRACKER_TEXT:
            comp._children[f'tracker_{name}'] = Table(f'tracker_{name}')
        Run(m).frames(1)
        return comp, m

    def test_labels_over_the_grid(self):
        comp, m = self.make(self.ROWS, Map0id='both', Map0address='level/opacity/1')
        plain, m0 = self.make([r for r in self.ROWS if not r[1].startswith('_')],
                              Map0id='both', Map0address='level/opacity/1')
        self.assertEqual(m.tracker.layout.cells, m0.tracker.layout.cells)   # no shift
        self.assertEqual([s.index for s in m.tracker.items], [1, 3, 4, 5])
        self.assertEqual(texts(comp, 'label'), ['drop'])
        x, y, _ = comp.op('tracker_label').data[1]
        cell = m.tracker.layout.cells[1]['event']                  # step 3, under the label
        y = 540 - float(y)                                         # back to top-down
        self.assertTrue(cell[0] < float(x) < cell[2])
        self.assertTrue(cell[1] - tv.GAP - 8 < y < cell[1] + 8)    # on the gap above it

    def test_plus_runs_with_the_step_above(self):
        comp, m = self.make(self.ROWS, Map0id='both', Map0address='level/opacity/1')
        m.start()
        Run(m).until(2.5)
        self.assertEqual(m.tracker.current, frozenset({1, 2}))
        self.assertIn('comp/operand/add', texts(comp, 'dark'))

    def test_several_paths_show_as_numbered_ids(self):
        comp, m = self.make(self.ROWS, Map0id='both',
                            Map0address='level/opacity/1 | comp/operand/multiply')
        names = [s.event for s in m.tracker.items]
        self.assertEqual(names[-2:], ['#both-001', '#both-002'])
        self.assertEqual([s.index for s in m.tracker.items][-2:], [5, 5])


class TestSection(unittest.TestCase):
    """CUES: 0 level, 1 pulse, 2 switch, 3 #mystery (no event), 4 level eased; 10 s."""

    def setUp(self):
        self.comp, self.m = machine()
        self.run = Run(self.m)
        self.run.frames(1)
        self.par = self.comp.par

    def press(self, name):
        r = self.m.tracker.layout.buttons[name]
        self.m.click((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
        self.run.frames(1)

    def keys(self, *names):
        for n in names:
            self.m.on_key((n, n if len(n) == 1 else '', False, False, False, False, False,
                           False, False, False, False, True, 0))
        self.run.frames(1)

    def test_section_times(self):
        self.assertEqual(self.m.section(), (0.0, 10.0))
        self.par.Fixstep, self.par.Tillstep = 1, 2
        self.assertEqual(self.m.section(), (1.0, 3.0))    # to where the next step starts
        self.par.Tillstep = 4
        self.assertEqual(self.m.section(), (1.0, 10.0))   # the last: to the end
        self.par.Fixstep, self.par.Tillstep = 2, 1
        self.assertEqual(self.m.section(), (2.0, 10.0))   # Till before Fix: ignored

    def test_loops_in_the_section(self):
        self.par.Fixstep, self.par.Tillstep, self.par.Loop = 1, 2, True
        movie = self.m.comp.parent().op('movie')
        self.m.start()
        self.assertEqual(self.m.t, 1.0)
        self.run.frames(2)
        pulses = movie.par.cuepulse.pulses
        self.run.frames(120)                              # 2.4 s: once round
        self.assertTrue(1.0 <= self.m.t < 3.0)
        self.assertEqual(movie.par.cuepulse.pulses, pulses + 1)   # the start fired again

    def test_pauses_at_the_end_and_plays_from_the_start(self):
        self.par.Fixstep, self.par.Tillstep = 1, 2
        self.m.start()
        self.run.frames(150)
        self.assertEqual((self.m.t, self.par.Play.val), (3.0, False))
        self.m.toggle_play()
        self.run.frames(1)
        self.assertLess(self.m.t, 1.1)

    def test_stepping_does_not_move_the_section(self):
        self.par.Fixstep, self.par.Tillstep, self.par.Loop = 1, 2, True
        self.m.start()
        self.run.frames(2)
        self.m.go_step(4)                                 # past Till: plays on to the end
        self.run.frames(10)
        self.assertGreater(self.m.t, 4.0)
        self.assertEqual((self.par.Fixstep.val, self.par.Tillstep.val), (1, 2))
        self.run.until(9.99)
        self.run.frames(3)
        self.assertTrue(1.0 <= self.m.t < 3.0)            # the end: back to Fix

    def test_start_and_stop_go_to_fix(self):
        self.par.Fixstep = 2
        self.m.start()
        self.assertEqual(self.m.t, 2.0)
        self.run.frames(5)
        self.m.stop()
        self.assertEqual(self.m.t, 2.0)

    def test_fix_button(self):
        self.m.seek(2.5)
        self.run.frames(1)
        self.press('fix')
        self.assertEqual(self.par.Fixstep.val, 2)
        self.assertIn('FIX 2', texts(self.comp, 'dark'))
        self.press('fix')
        self.assertEqual(self.par.Fixstep.val, -1)
        self.m.seek(3.2)                                  # at #mystery: a step, no event
        self.run.frames(1)
        self.press('fix')
        self.assertEqual(self.par.Fixstep.val, 3)

    def test_fix_after_till_drops_till(self):
        self.par.Tillstep = 1
        self.m.seek(2.0)
        self.run.frames(1)
        self.press('fix')
        self.assertEqual((self.par.Fixstep.val, self.par.Tillstep.val), (2, -1))

    def test_till_buttons(self):
        got = []
        for _ in range(3):
            self.press('tprev')
            got.append(self.par.Tillstep.val)
        self.assertEqual(got, [4, 3, 2])
        self.par.Fixstep = 2
        self.run.frames(1)
        self.press('tprev')
        self.assertEqual(self.par.Tillstep.val, 2)        # not before Fix
        self.press('tnext'); self.press('tnext')
        self.assertEqual(self.par.Tillstep.val, 4)
        self.press('tnext')
        self.assertEqual(self.par.Tillstep.val, -1)       # past the last: to the end
        self.assertIn('TILL', texts(self.comp, 'accent'))

    def test_type_till(self):
        self.press('till')
        self.keys('9', '9', 'enter')
        self.assertEqual(self.par.Tillstep.val, 4)        # past the last: the last
        self.press('till')
        self.keys('2', 'enter')
        self.assertEqual(self.par.Tillstep.val, 2)
        self.press('till')
        self.keys('enter')
        self.assertEqual(self.par.Tillstep.val, -1)       # nothing: to the end
        self.assertEqual(self.m.t, 0.0)                   # the playhead stays


class TestScroll(unittest.TestCase):
    ROWS = [('time', 'event')] + [(str(i), f'level/opacity/{i / 100}') for i in range(60)]

    def setUp(self):
        self.comp, world, self.m = scene(self.ROWS)
        self.comp._children['tracker_view'] = Module()
        for name in tm.TRACKER_TEXT:
            self.comp._children[f'tracker_{name}'] = Table(f'tracker_{name}')
        self.comp.par.Duration = 100
        self.run = Run(self.m)
        self.run.frames(1)

    def test_selected_step_goes_to_the_top_and_stays_while_paused(self):
        self.m.go_step(30)
        self.run.frames(3)
        lay = self.m.tracker.layout
        self.assertEqual(lay.first, 30)
        self.assertEqual(self.m.t, 30.0)

    def test_pin_released_once_playing_past_the_view(self):
        self.m.go_step(30)
        self.run.frames(2)
        visible = self.m.tracker.layout.visible
        self.m.toggle_play()
        self.run.until(30 + visible - 0.5)
        self.assertEqual(self.m.tracker.layout.first, 30)            # still in view
        self.run.until(30 + visible + 0.5)
        self.assertIsNone(self.m.tracker.pin)
        first = self.m.tracker.layout.first
        self.assertTrue(first < 30 + visible < first + visible)      # followed again

    def test_wheel_scrolls_until_the_next_step(self):
        self.m.go_step(10)
        self.run.frames(2)
        self.m.tracker.scroll_by(3)
        self.run.frames(1)
        self.assertEqual(self.m.tracker.layout.first, 13)
        self.m.toggle_play()
        self.run.until(11.1)                              # the next step: follow again
        self.assertIsNone(self.m.tracker.pin)


if __name__ == '__main__':
    unittest.main()
