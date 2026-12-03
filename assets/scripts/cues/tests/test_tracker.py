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


if __name__ == '__main__':
    unittest.main()
