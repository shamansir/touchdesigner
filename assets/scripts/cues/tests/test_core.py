"""cues_core against a minimal TD mock.

    python3 -m unittest discover assets/scripts/cues/tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import cues_core as c  # noqa: E402


# --- a minimal TD -------------------------------------------------------------------

class Par:
    def __init__(self, name, style, val=0, menu=()):
        self.name, self.style, self._val = name, style, val
        self.menuNames = [n for n, _ in menu]
        self.menuLabels = [l for _, l in menu]

    isPulse = property(lambda s: s.style == 'Pulse')
    isMenu = property(lambda s: s.style in ('Menu', 'StrMenu'))
    isToggle = property(lambda s: s.style == 'Toggle')
    isNumber = property(lambda s: s.style in ('Float', 'Int'))
    isInt = property(lambda s: s.style == 'Int')
    isString = property(lambda s: s.style in ('Str', 'StrMenu'))

    def eval(self):
        return self._val


class Pars:
    def __init__(self, pars):
        self._p = {p.name: p for p in pars}

    def __getitem__(self, name):
        return self._p.get(name)


class Op:
    def __init__(self, path, type_, pars=(), inputs=()):
        self.path, self.type, self.inputs = path, type_, list(inputs)
        self.name = path.rsplit('/', 1)[-1]
        self.par = Pars(pars)


class Root:
    def __init__(self, *ops):
        self._ops = {o.path: o for o in ops}

    def op(self, path):
        return self._ops.get(path)


OPERANDS = [('over', 'Over'), ('add', 'Add'), ('multiply', 'Multiply')]


def world():
    intro, drums, bass = (Op(n, 'null') for n in ('intro', 'drums', 'bass'))
    return Root(
        intro, drums, bass,
        Op('switch1', 'switch', [Par('index', 'Int'), Par('blend', 'Toggle')],
           inputs=[intro, drums, bass]),
        Op('sketch/switch2', 'switch', [Par('index', 'Int')], inputs=[intro, drums]),
        Op('comp1', 'composite', [Par('operand', 'Menu', menu=OPERANDS)]),
        Op('level1', 'level', [Par('opacity', 'Float', 1.0)]),
        Op('movie1', 'moviefilein', [Par('cuepulse', 'Pulse'), Par('play', 'Toggle'),
                                     Par('file', 'Str')]),
        Op('hydra_osc1', 'base', [Par('Frequency', 'Float', 60)]),
    )


def table(*rows):
    return [list(r) for r in rows]


def build(rows, mapping=None, duration=60, baseline=None):
    cues = c.read_cues(rows)
    resolved = c.resolve(cues, mapping or {}, world(), duration)
    return resolved, c.Timeline(resolved, duration, baseline)


# --- tests ---------------------------------------------------------------------------

class Time(unittest.TestCase):

    def test_absolute_forms(self):
        self.assertEqual(c.parse_time('12.48'), (12.48, False))
        self.assertEqual(c.parse_time('12.48s'), (12.48, False))
        self.assertEqual(c.parse_time('1:30'), (90.0, False))
        self.assertEqual(c.parse_time('1:02:03.5'), (3723.5, False))

    def test_relative(self):
        self.assertEqual(c.parse_time('75%'), (0.75, True))
        self.assertAlmostEqual(c.to_seconds(c.parse_time('33.3%'), 60), 19.98)

    def test_bad(self):
        for s in ('', 'abc', '-1', '5%%', 'nan'):
            with self.assertRaises(ValueError, msg=s):
                c.parse_time(s)

    def test_relative_follows_duration_absolute_stays(self):
        rows = table(('50%', 'level1/opacity/0'), ('90', 'level1/opacity/1'))
        for d in (60, 120):
            resolved, _ = build(rows, duration=d)
            self.assertEqual([r.time for r in resolved], [d / 2, 90.0])

    def test_effective_duration(self):
        self.assertEqual(c.effective_duration(10, 20), 10.0)
        self.assertEqual(c.effective_duration(0, 20), 20.0)
        self.assertEqual(c.effective_duration(None, None), c.DEFAULT_DURATION)


class Tables(unittest.TestCase):

    def test_header_optional_and_reordered(self):
        a = c.read_cues(table(('1', 'x'), ('2', 'y')))
        self.assertEqual((a[0].time, a[0].event, a[0].index), ('1', 'x', 0))
        h = c.read_cues(table(('time', 'ease', 'event'), ('1', '', 'x')))
        self.assertEqual((h[0].time, h[0].event, h[0].index), ('1', 'x', 0))

    def test_comment_and_label_rows(self):
        cues = c.read_cues(table(('time', 'event'),
                                 ('', '__ a comment'),
                                 ('', '_intro'),
                                 ('1', 'level1/opacity/0.5'),
                                 ('2', '__ timed comment'),
                                 ('', '_verse'), ('', '_ part 2'),
                                 ('3', 'comp1/operand/add'),
                                 ('4', 'level1/opacity/1'),
                                 ('', '_left over')))
        self.assertEqual([q.index for q in cues], [2, 6, 7])          # indexes kept
        self.assertEqual([q.label for q in cues], ['intro', 'verse · part 2', ''])

    def test_plus_takes_the_time_above(self):
        cues = c.read_cues(table(('time', 'event'),
                                 ('+', 'level1/opacity/0'),           # nothing above: bad
                                 ('0:36', 'level1/opacity/0.5'),
                                 ('+', 'comp1/operand/add'),
                                 ('+', 'movie1/cuepulse'),
                                 ('25%', '__ a comment with a time'),
                                 ('+', 'level1/opacity/1'),
                                 ('50%', '_a label with a time'),
                                 ('', '_another'),
                                 ('+', 'comp1/operand/over')))
        self.assertEqual([q.time for q in cues], ['+', '0:36', '0:36', '0:36', '25%', '50%'])
        self.assertEqual([q.follows for q in cues], [True, False, True, True, True, True])
        rows, tl = build(table(*[(q.time, q.event) for q in cues]), duration=100)
        self.assertEqual(rows[0].status, c.BAD_TIME)
        self.assertEqual([e.cue.index for e in tl.current_group(36)], [1, 2, 3])

    def test_an_id_with_several_paths(self):
        m = c.read_mapping(table(('id', 'address'), ('drums', 'level1/opacity/1'),
                                 ('drums', 'comp1/operand/add'),
                                 ('fx', 'level1/opacity/0 | movie1/cuepulse')))
        self.assertEqual(m['drums'], ['level1/opacity/1', 'comp1/operand/add'])
        self.assertEqual(m['fx'], ['level1/opacity/0', 'movie1/cuepulse'])
        rows, tl = build(table(('2', '#drums', 'linear', '1'), ('5', '#fx'),
                               ('6', '#solo')),
                         dict(m, solo=['level1/nope/1', 'switch1/index/drums'][:1]))
        self.assertEqual([(r.cue.index, r.part, r.name) for r in rows],
                         [(0, 1, '#drums-001'), (0, 2, '#drums-002'),
                          (1, 1, '#fx-001'), (1, 2, '#fx-002'), (2, 0, '#solo')])
        self.assertEqual(rows[0].ease_name, 'linear')
        self.assertEqual(rows[1].note, c.EASE_IGNORED)                # a menu: per path
        self.assertEqual(rows[4].status, c.NO_PAR)                    # one path, broken
        self.assertEqual(len(tl.current_group(2.5)), 2)               # both run together
        self.assertAlmostEqual(tl.value_at(('level1', 'opacity'), 2.5), 1.0)

    def test_panel_paths_replace_the_tables(self):
        m = c.read_mapping(table(('a', 'x/y/1'), ('a', 'x/y/2')), [('#a', 'x/y/9'), ('a', 'x/y/8')])
        self.assertEqual(m['a'], ['x/y/9', 'x/y/8'])

    def test_blank_and_comment_rows_skipped(self):
        cues = c.read_cues(table(('1', 'x'), ('', ''), ('# note', ''), ('2', 'y')))
        self.assertEqual([q.index for q in cues], [0, 3])

    def test_mapping_panel_wins(self):
        m = c.read_mapping(table(('id', 'address'), ('a', 'x/y/1'), ('b', 'x/y/2')),
                           [('a', 'x/y/9')])
        self.assertEqual(m, {'a': ['x/y/9'], 'b': ['x/y/2']})


class Addresses(unittest.TestCase):

    def status(self, address):
        return c.resolve_address(address, world())

    def test_switch_by_input_name_and_number(self):
        for text, idx in (('drums', 1), ('BASS', 2), ('0', 0)):
            st, t = self.status(f'switch1/index/{text}')
            self.assertEqual((st, t.kind, t.value), (c.OK, c.SWITCH, idx), text)

    def test_op_path_parsed_from_the_right(self):
        st, t = self.status('sketch/switch2/index/drums')
        self.assertEqual((st, t.op.path, t.value), (c.OK, 'sketch/switch2', 1))

    def test_menu_by_name_label_or_index(self):
        for text in ('multiply', 'Multiply', '2'):
            st, t = self.status(f'comp1/operand/{text}')
            self.assertEqual((st, t.kind, t.value, t.label), (c.OK, c.MENU, 2, 'multiply'))

    def test_number_toggle_string_pulse(self):
        self.assertEqual(self.status('level1/opacity/0.5')[1].value, 0.5)
        self.assertEqual(self.status('movie1/play/on')[1].value, 1)
        self.assertEqual(self.status('movie1/file/clip.mov')[1].value, 'clip.mov')
        # a value with '/' reads as part of the op path -- not supported
        self.assertEqual(self.status('movie1/file/a/b.mov')[0], c.NO_OP)
        st, t = self.status('movie1/cuepulse')
        self.assertEqual((st, t.kind), (c.OK, c.PULSE))

    def test_custom_parameter_capitalized(self):
        st, t = self.status('hydra_osc1/frequency/30')
        self.assertEqual((st, t.par.name, t.value), (c.OK, 'Frequency', 30.0))

    def test_failures_report_the_deepest(self):
        self.assertEqual(self.status('nope/index/1')[0], c.NO_OP)
        self.assertEqual(self.status('switch1/nope/1')[0], c.NO_PAR)
        self.assertEqual(self.status('switch1/index/nope')[0], c.BAD_VALUE)
        self.assertEqual(self.status('comp1/operand/nope')[0], c.BAD_VALUE)
        self.assertEqual(self.status('level1/opacity')[0], c.BAD_VALUE)   # needs a value
        self.assertEqual(self.status('movie1/cuepulse/1')[0], c.BAD_VALUE)
        self.assertEqual(self.status('justaname')[0], c.BAD_ADDRESS)


class Resolve(unittest.TestCase):

    def test_every_row_kept_with_status(self):
        rows = table(('x', 'level1/opacity/1'), ('1', '#ghost'), ('2', '#intro'),
                     ('3', 'nope/index/1'), ('4', 'level1/opacity/0', 'wobbly', '1'),
                     ('5', 'level1/opacity/0', 'easeInCubic', 'soon'),
                     ('6', 'comp1/operand/add', 'easeInCubic', '1'),
                     ('7', 'switch1/index/drums'))
        resolved, tl = build(rows, mapping={'intro': 'switch1/index/intro'})
        self.assertEqual([r.status for r in resolved],
                         [c.BAD_TIME, c.UNKNOWN_ID, c.OK, c.NO_OP, c.BAD_EASE,
                          c.BAD_EASE_DURATION, c.OK, c.OK])
        self.assertEqual(resolved[6].note, c.EASE_IGNORED)
        self.assertEqual(resolved[2].id, 'intro')
        self.assertEqual(len(tl.events), 3)

    def test_ids_need_their_hash(self):
        m = {'intro': 'switch1/index/intro'}
        resolved, _ = build(table(('0', 'intro'), ('1', '#intro'), ('2', 'loose')), mapping=m)
        self.assertEqual([r.status for r in resolved], [c.BAD_ADDRESS, c.OK, c.BAD_ADDRESS])
        self.assertEqual(resolved[0].note, 'ids start with #: #intro')   # a hint
        self.assertEqual(resolved[2].note, '')

    def test_mapping_ids_with_or_without_hash(self):
        m = c.read_mapping(table(('#a', 'x/y/1'), ('b', 'x/y/2'), ('# a note', '')),
                           [('#c', 'x/y/3')])
        self.assertEqual(m, {'a': ['x/y/1'], 'b': ['x/y/2'], 'c': ['x/y/3']})

    def test_hash_event_first_column_is_not_a_comment(self):
        cues = c.read_cues(table(('event', 'time'), ('#intro', '0'), ('x/y/1', '# off')))
        self.assertEqual([q.event for q in cues], ['#intro'])


class State(unittest.TestCase):

    def test_latest_event_wins_and_seeking_is_free(self):
        rows = table(('10', 'switch1/index/drums'), ('20', 'switch1/index/bass'),
                     ('5', 'switch1/index/intro'))           # out of order on purpose
        _, tl = build(rows, baseline={('switch1', 'index'): 0})
        key = ('switch1', 'index')
        for t, v in ((0, 0), (5, 0), (9.9, 0), (10, 1), (15, 1), (25, 2), (12, 1)):
            self.assertEqual(tl.value_at(key, t), v, t)

    def test_baseline_before_first_event_or_untouched(self):
        rows = table(('10', 'level1/opacity/0'))
        _, tl = build(rows, baseline={('level1', 'opacity'): 0.7})
        self.assertEqual(tl.state_at(5), {('level1', 'opacity'): 0.7})
        _, tl = build(rows)
        self.assertEqual(tl.state_at(5), {('level1', 'opacity'): None})

    def test_same_time_later_row_wins(self):
        rows = table(('10', 'level1/opacity/0.2'), ('10', 'level1/opacity/0.8'))
        _, tl = build(rows)
        self.assertEqual(tl.value_at(('level1', 'opacity'), 10), 0.8)

    def test_ease_from_previous_value(self):
        rows = table(('0', 'level1/opacity/0'), ('10', 'level1/opacity/1', 'linear', '2'))
        _, tl = build(rows)
        key = ('level1', 'opacity')
        for t, v in ((9, 0), (10, 0), (11, 0.5), (12, 1), (30, 1)):
            self.assertAlmostEqual(tl.value_at(key, t), v, msg=t)

    def test_ease_from_baseline_and_relative_length(self):
        rows = table(('10', 'level1/opacity/0', 'easeInOutQuad', '10%'))   # 6 s
        _, tl = build(rows, baseline={('level1', 'opacity'): 1.0})
        self.assertAlmostEqual(tl.value_at(('level1', 'opacity'), 13), 0.5)

    def test_ease_interrupting_an_ease_starts_where_it_is(self):
        rows = table(('0', 'level1/opacity/0'),
                     ('10', 'level1/opacity/1', 'linear', '4'),
                     ('12', 'level1/opacity/0', 'linear', '2'))
        _, tl = build(rows)
        key = ('level1', 'opacity')
        self.assertAlmostEqual(tl.value_at(key, 12), 0.5)     # was half way up
        self.assertAlmostEqual(tl.value_at(key, 13), 0.25)
        self.assertAlmostEqual(tl.value_at(key, 14), 0.0)

    def test_ease_without_duration_runs_to_the_next_event(self):
        key = ('level1', 'opacity')
        rows = table(('10', 'level1/opacity/0', 'linear', ''),
                     ('14', 'switch1/index/drums'),            # any target ends it
                     ('20', 'level1/opacity/1', 'linear'))      # last: to the end
        resolved, tl = build(rows, duration=30, baseline={key: 1.0})
        self.assertEqual([r.ease_len for r in resolved], [4, 0.0, 10])
        self.assertEqual([r.note for r in resolved], [c.EASE_TO_NEXT, '', c.EASE_TO_END])
        self.assertAlmostEqual(tl.value_at(key, 12), 0.5)
        self.assertAlmostEqual(tl.value_at(key, 25), 0.5)
        self.assertAlmostEqual(tl.status_at(12)['ease'], 0.5)

    def test_ease_without_duration_at_the_end_jumps(self):
        key = ('level1', 'opacity')
        _, tl = build(table(('60', 'level1/opacity/0', 'linear')), baseline={key: 1.0})
        self.assertEqual(tl.value_at(key, 60), 0)

    def test_switch_eases_fractionally(self):
        rows = table(('0', 'switch1/index/intro'),
                     ('10', 'switch1/index/bass', 'linear', '4'))
        _, tl = build(rows)
        self.assertAlmostEqual(tl.value_at(('switch1', 'index'), 11), 0.5)

    def test_menu_jumps_even_with_ease(self):
        rows = table(('0', 'comp1/operand/over'),
                     ('10', 'comp1/operand/multiply', 'linear', '4'))
        _, tl = build(rows)
        self.assertEqual(tl.value_at(('comp1', 'operand'), 10), 2)


class Status(unittest.TestCase):

    def setUp(self):
        rows = table(('10', 'level1/opacity/0.5'), ('20', 'comp1/operand/add'),
                     ('20', 'movie1/cuepulse'), ('40', 'level1/opacity/1', 'linear', '10'))
        _, self.tl = build(rows, duration=60)

    def test_before_first_event(self):
        s = self.tl.status_at(5)
        self.assertEqual((s['index'], s['progress'], s['ease']), (-1, 0.5, 1.0))

    def test_progress_to_next_later_event(self):
        s = self.tl.status_at(15)
        self.assertEqual((s['index'], s['value'], s['progress']), (0, 0.5, 0.5))
        s = self.tl.status_at(30)                # two events at 20: the later row
        self.assertEqual((s['index'], s['progress']), (2, 0.5))
        self.assertEqual(s['current'].target.kind, c.PULSE)
        self.assertEqual(s['value'], 1.0)

    def test_events_at_the_same_time_are_one_group(self):
        self.assertEqual(self.tl.current_group(5), [])
        self.assertEqual([e.cue.index for e in self.tl.current_group(15)], [0])
        s = self.tl.status_at(30)
        self.assertEqual([e.cue.index for e in s['group']], [1, 2])
        self.assertEqual(s['count'], 2)
        self.assertEqual(self.tl.raw_at(s['group'][0], 30), 1)       # add: menu index
        self.assertEqual([e.cue.index for e in self.tl.current_group(45)], [3])

    def test_last_event_runs_to_duration_with_ease(self):
        s = self.tl.status_at(45)
        self.assertEqual(s['index'], 3)
        self.assertAlmostEqual(s['progress'], 0.25)
        self.assertAlmostEqual(s['ease'], 0.5)
        self.assertAlmostEqual(s['value'], 0.75)

    def test_last_event_at_or_past_duration_is_done(self):
        _, tl = build(table(('60', 'level1/opacity/1')), duration=60)
        self.assertEqual(tl.status_at(60)['progress'], 1.0)
        _, tl = build(table(('90', 'level1/opacity/1')), duration=60)
        self.assertEqual(tl.status_at(95)['progress'], 1.0)

    def test_index_is_the_table_place_and_skips_what_does_not_resolve(self):
        head = ('time', 'event')
        broken = table(head, ('0', 'level1/opacity/0'), ('# a note', ''), ('2', '#nope'),
                       ('3', 'level1/opacity/1'))
        _, tl = build(broken)
        self.assertEqual([tl.status_at(t)['index'] for t in (1, 2.5, 3.5)], [0, 0, 3])
        fixed = [list(r) for r in broken]
        fixed[3][1] = 'switch1/index/bass'
        _, tl = build(fixed)
        self.assertEqual([tl.status_at(t)['index'] for t in (1, 2.5, 3.5)], [0, 2, 3])

    def test_no_events(self):
        _, tl = build([], duration=60)
        self.assertEqual(tl.status_at(15)['progress'], 0.25)


class Firing(unittest.TestCase):

    def setUp(self):
        rows = table(('0', 'movie1/cuepulse'), ('10', 'level1/opacity/0'),
                     ('10.02', 'movie1/cuepulse'), ('30', 'level1/opacity/1'))
        _, self.tl = build(rows)

    def test_forward_step_fires_what_it_crossed(self):
        fired = self.tl.crossed(9.99, 10.03, max_step=0.05)
        self.assertEqual([e.time for e in fired], [10, 10.02])

    def test_backward_and_jumps_fire_nothing(self):
        self.assertEqual(self.tl.crossed(20, 5), [])
        self.assertEqual(self.tl.crossed(5, 25, max_step=0.05), [])

    def test_start_fires_events_at_zero(self):
        self.assertEqual([e.time for e in self.tl.at(0)], [0])

    def test_timed_includes_rows_that_did_not_resolve(self):
        rows = table(('5', '#mystery'), ('6', 'level1/opacity/0'), ('x', '#other'))
        _, tl = build(rows)
        self.assertEqual([r.cue.event for r in tl.crossed(4.99, 6.01)], ['level1/opacity/0'])
        both = tl.crossed(4.99, 6.01, timed=True)
        self.assertEqual([(r.cue.event, r.status) for r in both],
                         [('#mystery', c.UNKNOWN_ID), ('level1/opacity/0', c.OK)])
        self.assertEqual([r.cue.event for r in tl.at(5, timed=True)], ['#mystery'])

    def test_next_time(self):
        self.assertEqual(self.tl.next_time(0), 10)
        self.assertEqual(self.tl.next_time(10), 10.02)
        self.assertIsNone(self.tl.next_time(30))


class Easing(unittest.TestCase):

    def test_all_curves_start_at_0_end_at_1(self):
        for name, f in c.EASING.items():
            self.assertAlmostEqual(f(0.0), 0.0, msg=name)
            self.assertAlmostEqual(f(1.0), 1.0, msg=name)

    def test_names_case_insensitive(self):
        self.assertIs(c.easing('easeInOutCubic'), c.easing('EASEINOUTCUBIC'))
        self.assertIsNone(c.easing('wobbly'))

    def test_in_out_symmetric(self):
        f = c.easing('easeInOutSine')
        self.assertAlmostEqual(f(0.5), 0.5)
        self.assertAlmostEqual(f(0.25) + f(0.75), 1.0)


if __name__ == '__main__':
    unittest.main()
