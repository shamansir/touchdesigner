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
        self.assertIn('1', dark)                          # the value: a Switch index is a number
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


if __name__ == '__main__':
    unittest.main()
