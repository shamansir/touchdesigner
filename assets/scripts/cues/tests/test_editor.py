"""anchor_editor against a mock Anchor Editor COMP.

    python3 -m unittest discover assets/scripts/cues/tests
"""

import collections
import os
import sys
import tempfile
import unittest
import wave

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anchor_editor as ae  # noqa: E402
import cues_core as core  # noqa: E402
from test_machine import Op, Par, Table  # noqa: E402


class ETable(Table):
    inputs = ()

    @property
    def numCols(self):
        return max((len(r) for r in self.data), default=0)

    def appendCol(self, vals):
        for i, r in enumerate(self.data):
            r.append(str(vals[i]) if i < len(vals) else '')

    def __setitem__(self, rc, v):
        r, c = rc
        while len(self.data[r]) <= c:
            self.data[r].append('')
        self.data[r][c] = str(v)

    def __getitem__(self, rc):
        r, c = rc
        row = self.data[r]
        return type('C', (), {'val': row[c] if c < len(row) else ''})()


class Panel:
    def __init__(self):
        self.u = self.v = 0.5
        self.lselect = self.rselect = self.wheel = 0
        self.inside = 1


class Chan:
    def __init__(self, v):
        self.v = v

    def eval(self):
        return self.v


class Status(Op):
    def __init__(self, **chans):
        super().__init__('/m/status')
        self.chans = chans

    def __getitem__(self, name):
        return Chan(self.chans[name]) if name in self.chans else None


class MachineModule:
    def __init__(self, status):
        self.status, self.seeks, self.toggles = status, [], 0
        self.module = self

    def seek(self, comp, t):
        self.seeks.append(t)
        self.status.chans['time'] = t

    def toggle_play(self, comp):
        self.toggles += 1


class Machine(Op):
    isCOMP = True

    def __init__(self, status):
        super().__init__('/project1/trigger_machine', 'base',
                         [Par('Media', 'OP', None),
                          Par('Duration', 'Float', status.chans.get('duration', 0))])
        self.kids = {'status': status, 'machine': MachineModule(status)}
        self.inputs = []

    def op(self, name):
        return self.kids.get(name)


class Script:
    def __init__(self):
        self.arrays = []

    def copyNumpyArray(self, a):
        self.arrays.append(a)

    def cook(self, force=False):
        pass


class EditorComp(Op):
    isCOMP = True

    def __init__(self, table, machine=None):
        pars = [Par('w', 'Int', 400), Par('h', 'Int', 200), Par('Machine', 'OP', machine),
                Par('Cues', 'DAT', table), Par('Audio', 'File', ''),
                Par('Duration', 'Float', 0.0), Par('Follow', 'Toggle', True),
                Par('File', 'File', ''), Par('Autosave', 'Toggle', False),
                Par('Ffmpeg', 'File', ''), Par('Logkeys', 'Toggle', False),
                Par('Selected', 'Str', ''), Par('Atime', 'Str', ''), Par('Aevent', 'Str', ''),
                Par('Aease', 'Str', ''), Par('Aduration', 'Str', ''),
                Par('Audioop', 'CHOP', None), Par('Play', 'Toggle', False),
                Par('Speed', 'Float', 1.0), Par('Loop', 'Toggle', False),
                Par('Position', 'Float', 0.0)]
        super().__init__('/project1/anchor_editor', 'container', pars)
        self.panel = Panel()
        self.kids = {'labels': ETable('/e/labels'), 'canvas': Script()}

    def op(self, name):
        return self.kids.get(name)


ROWS = [('time', 'event', 'ease', 'duration'),
        ('0', '#intro', '', ''),
        ('2.5', 'a/b/1', 'linear', '1'),
        ('# note', '', '', ''),
        ('50%', '#drums', '', ''),
        ('oops', '#bad', '', '')]


def make(rows=ROWS, duration=10.0, t=0.0, playing=False, machine=True):
    status = Status(time=t, duration=duration, playing=1.0 if playing else 0.0)
    machine = Machine(status) if machine else None
    table = ETable('/project1/cues', rows)
    comp = EditorComp(table, machine)
    if machine is None:
        comp.par.Duration.val = duration
    ed = ae.Editor(comp, core)
    ed.tick(0.0)
    return ed, comp, table, machine


def click(ed, comp, x, y, now, button='lselect'):
    w, h = ed.size
    comp.panel.u, comp.panel.v = x / w, 1 - y / h
    setattr(comp.panel, button, 1)
    ed.tick(now)
    setattr(comp.panel, button, 0)
    ed.tick(now + 0.01)


# --- pure parts ----------------------------------------------------------------------

class TestFormat(unittest.TestCase):

    def test_kinds_kept(self):
        self.assertEqual(ae.format_time(12.3456, '12'), '12.346')
        self.assertEqual(ae.format_time(12.5, '3s'), '12.5s')
        self.assertEqual(ae.format_time(90.25, '1:00'), '1:30.25')
        self.assertEqual(ae.format_time(65, '0:10'), '1:05')
        self.assertEqual(ae.format_time(3725.5, '1:00:00'), '1:02:05.5')
        self.assertEqual(ae.format_time(7.5, '50%', 10), '75%')
        self.assertEqual(ae.format_time(-1, '3'), '0')

    def test_round_trip(self):
        for like in ('1', '1s', '0:01', '0:00:01'):
            text = ae.format_time(83.217, like)
            self.assertAlmostEqual(core.parse_time(text)[0], 83.217, places=6)

    def test_clock_label(self):
        self.assertEqual(ae.clock_label(75, 5), '1:15')
        self.assertEqual(ae.clock_label(75.2, 0.2), '1:15.2')
        self.assertEqual(ae.clock_label(3700, 60), '1:01:40')


class TestKeys(unittest.TestCase):

    def test_positional(self):
        k = ae.key_info(('left', '', False, False, False, False, False, False,
                         True, True, False, True, 0))
        self.assertEqual((k.name, k.shift, k.down), ('left', True, True))

    def test_named_tuple(self):
        Info = collections.namedtuple('Info', 'key webCode character shift ctrl cmd alt state')
        k = ae.key_info((Info('', 'ArrowRight', '', False, False, True, False, True),))
        self.assertEqual((k.name, k.ctrl), ('right', True))
        k = ae.key_info((Info(' ', 'Space', ' ', False, False, False, False, True),))
        self.assertEqual(k.name, 'space')


class TestAnchors(unittest.TestCase):

    def test_read(self):
        anchors, cols, header = ae.read_anchors(core, [list(r) for r in ROWS], 10.0)
        self.assertEqual(header, 1)
        self.assertEqual([a.index for a in anchors], [0, 1, 3, 4])
        self.assertEqual([a.row for a in anchors], [1, 2, 4, 5])
        self.assertEqual([a.seconds for a in anchors], [0.0, 2.5, 5.0, None])
        self.assertTrue(anchors[2].relative)

    def test_comments_labels_and_plus(self):
        rows = [['time', 'event'], ['', '__ note'], ['', '_intro'], ['2', 'a/b/1'],
                ['+', 'c/d/2'], ['5', '__ timed note'], ['+', 'e/f/3']]
        anchors, _, _ = ae.read_anchors(core, rows, 10.0)
        self.assertEqual([(a.index, a.seconds) for a in anchors], [(2, 2.0), (3, 2.0), (5, 5.0)])
        self.assertEqual([a.row for a in anchors], [3, 4, 6])

    def test_hues_differ(self):
        hues = [ae.hue_of(i) for i in range(8)]
        gaps = [abs(a - b) for i, a in enumerate(hues) for b in hues[i + 1:]]
        self.assertGreater(min(gaps), 0.05)

    def test_no_red_hues(self):                           # red marks rows that don't resolve
        for i in range(200):
            self.assertTrue(0.07 < ae.hue_of(i) < 0.93, i)


class TestView(unittest.TestCase):

    def test_zoom_keeps_point(self):
        v = ae.View(0, 100, 1000)
        before = v.x2t(250)
        v.zoom(0.5, 250, 100)
        self.assertAlmostEqual(v.x2t(250), before)
        self.assertAlmostEqual(v.span, 50)

    def test_zoom_limits(self):
        v = ae.View(0, 1, 1000)
        for _ in range(50):
            v.zoom(0.5, 500, 100)
        self.assertAlmostEqual(v.span, ae.MIN_SPAN)


class TestPeaks(unittest.TestCase):

    def test_peaks(self):
        rate = 1000
        s = np.zeros(rate * 2, np.float32)
        s[rate:] = 0.5                      # loud second half
        p = ae.peaks_from_samples(s, rate)
        self.assertEqual(len(p.peak), 2 * ae.PEAK_RATE)
        self.assertAlmostEqual(p.length, 2.0)
        pk, rm = p.columns(0.0, 0.5, 4)     # 4 columns of 0.5 s
        self.assertEqual(list(pk), [0, 0, 1, 1])
        pk, _ = p.columns(-1.0, 1.0, 5)     # before the start and after the end: 0
        self.assertEqual(list(pk), [0, 0, 1, 0, 0])

    def test_wav(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, 'x.wav')
        with wave.open(path, 'wb') as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes((np.ones(16000, '<i2') * 16384).tobytes())
        data, rate = ae.read_wav(path)
        self.assertEqual((len(data), rate), (8000, 8000))
        self.assertAlmostEqual(float(data[0]), 0.5)


# --- the editor ------------------------------------------------------------------------

class TestEditor(unittest.TestCase):

    def test_renders(self):
        ed, comp, _, _ = make()
        self.assertEqual(ed.image.shape, (200, 400, 4))
        texts = [r[2] for r in comp.op('labels').data[1:]]
        self.assertIn('0 #intro', texts)
        self.assertEqual(len(ed.chip_rects), 3)          # the bad time has no chip
        script = comp.op('canvas')
        ed.cook(script)
        self.assertEqual(script.arrays[-1].shape, (200, 400, 4))

    def test_render_only_on_change(self):
        ed, comp, _, _ = make()
        scene = ed.scene
        self.assertFalse(ed.render_if_changed())
        self.assertIs(ed.scene, scene)

    def test_drag_keeps_kind(self):
        ed, comp, table, _ = make()
        x = ed.view.t2x(5.0)                              # the 50% anchor
        w, h = ed.size
        comp.panel.u, comp.panel.v = x / w, 0.5
        comp.panel.lselect = 1
        ed.tick(1.0)
        comp.panel.u = (x + 20) / w
        ed.tick(1.1)
        comp.panel.lselect = 0
        ed.tick(1.2)
        moved = 5.0 + 20 * ed.view.spp
        self.assertTrue(table.data[4][0].endswith('%'))
        self.assertAlmostEqual(core.parse_time(table.data[4][0])[0] * 10, moved, places=2)
        ed.undo()
        self.assertEqual(table.data[4][0], '50%')

    def test_click_selects_and_pars(self):
        ed, comp, _, _ = make()
        click(ed, comp, ed.view.t2x(2.5), 100, 1.0)
        self.assertEqual(ed.selected, 2)
        self.assertEqual(comp.par.Aevent.val, 'a/b/1')
        self.assertEqual(comp.par.Selected.val, '1: a/b/1')

    def test_par_edit_writes(self):
        ed, comp, table, _ = make()
        ed.select(2)
        ed.tick(1.0)
        comp.par.Aevent.val = '#bass'
        ed.on_par(comp.par.Aevent)
        self.assertEqual(table.data[2][1], '#bass')
        ed.on_par(comp.par.Aevent)                        # unchanged: no extra undo step
        self.assertEqual(len(ed.undo_stack), 1)

    def test_double_click_adds(self):
        ed, comp, table, _ = make()
        x = ed.view.t2x(7.0)
        click(ed, comp, x, 100, 1.0)
        click(ed, comp, x, 100, 1.2)
        self.assertEqual(len(table.data), len(ROWS) + 1)
        self.assertAlmostEqual(float(table.data[-1][0]), 7.0, places=1)
        self.assertEqual(ed.selected, len(ROWS))

    def test_right_click_blanks(self):
        ed, comp, table, _ = make()
        click(ed, comp, ed.view.t2x(2.5), 100, 1.0, 'rselect')
        self.assertEqual(table.data[2], ['', '', '', ''])
        self.assertEqual([a.index for a in ed.anchors], [0, 3, 4])   # the rest keep theirs

    def test_nudge_keys(self):
        ed, comp, table, _ = make()
        ed.select(2)
        ed.now = 1.0
        ed.on_key(ae.Key('right'))
        ed.on_key(ae.Key('right'))
        ed.on_key(ae.Key('left', shift=True))
        self.assertEqual(table.data[2][0], '2.69')
        self.assertEqual(len(ed.undo_stack), 1)           # one step for the run of nudges
        ed.on_key(ae.Key('z', ctrl=True))
        self.assertEqual(table.data[2][0], '2.5')

    def test_keys_need_the_mouse_inside(self):
        ed, comp, table, _ = make()
        ed.select(2)
        comp.panel.inside = 0
        ed.on_key(ae.Key('right'))
        self.assertEqual(table.data[2][0], '2.5')

    def test_up_down_select(self):
        ed, comp, _, _ = make()
        ed.on_key(ae.Key('down'))
        self.assertEqual(ed.selected, 2)                  # the first after the playhead at 0
        ed.on_key(ae.Key('down'))
        self.assertEqual(ed.selected, 4)
        ed.on_key(ae.Key('up'))
        self.assertEqual(ed.selected, 2)

    def test_ruler_seeks(self):
        ed, comp, _, machine = make()
        click(ed, comp, ed.view.t2x(4.0), 5, 1.0)
        self.assertAlmostEqual(machine.kids['machine'].seeks[-1], 4.0, places=1)

    def test_chip_selects_and_scrolls(self):
        ed, comp, _, _ = make()
        ed.view.zoom(0.1, 0, ed.end())                    # zoomed in at the start
        ed.tick(0.5)
        x0, x1, row = ed.chip_rects[2]
        click(ed, comp, (x0 + x1) / 2, ed.size[1] - 5, 1.0)
        self.assertEqual(ed.selected, row)
        self.assertTrue(ed.view.visible(5.0))

    def test_follow_pages(self):
        ed, comp, _, machine = make(duration=100.0, playing=True)
        ed.view.zoom(0.1, 0, ed.end())
        span = ed.view.span
        machine.kids['status'].chans['time'] = ed.view.t0 + span * 0.95
        ed.tick(1.0)
        self.assertTrue(ed.view.visible(machine.kids['status'].chans['time']))
        self.assertAlmostEqual(ed.view.t0, machine.kids['status'].chans['time'] - span * 0.1)

    def test_manual_scroll_pauses_follow(self):
        ed, comp, _, machine = make(duration=100.0, playing=True)
        ed.view.zoom(0.1, 0, ed.end())
        ed.view.t0 = 50
        ed.pause_follow()
        machine.kids['status'].chans['time'] = 20
        ed.tick(1.0)
        self.assertEqual(ed.view.t0, 50)                  # left where it was put
        machine.kids['status'].chans['time'] = 51          # the playhead comes into view
        ed.tick(1.1)
        self.assertFalse(ed.follow_paused)

    def test_add_to_empty_table(self):
        ed, comp, table, _ = make(rows=[])
        ed.add(3.0)
        self.assertEqual(table.data, [list(core.CUE_COLUMNS), ['3', '', '', '']])

    def test_duration_order(self):
        ed, comp, _, machine = make(duration=60.0)
        machine.par._p['Duration'].val = 0               # 60 is then the machine's fallback
        ed.peaks = ae.Peaks(np.zeros(10, np.float32), np.zeros(10, np.float32), 100, 607.0)
        self.assertEqual(ed.pick_duration(60.0), 607.0)  # the audio beats it
        machine.par._p['Media'].val = 'audio1'
        self.assertEqual(ed.pick_duration(60.0), 60.0)   # a machine with media is real
        comp.par.Duration.val = 189
        self.assertEqual(ed.pick_duration(60.0), 189.0)  # own Duration beats all

    def test_select_cue_and_seconds(self):
        ed, comp, _, _ = make()
        comp.par._p['Aseconds'] = Par('Aseconds', 'Str', '')
        ae._editors[comp.id] = ed
        ae.select_cue(comp, 3)                            # the 50% row
        self.assertEqual(ed.selected, 4)
        ed.tick(1.0)
        self.assertEqual(comp.par.Aseconds.val, '5.000 s  (50% of 10 s)')

    def test_save_and_load(self):
        ed, comp, table, _ = make()
        path = os.path.join(tempfile.mkdtemp(), 'cues.tsv')
        comp.par.File.val = path
        ed.save(quiet=True)
        table.data[1][1] = '#changed'
        ed.load_file()
        self.assertEqual(table.data[1][1], '#intro')



class AudioIn(Op):
    family = 'CHOP'

    def __init__(self):
        super().__init__('/project1/song', 'audiofilein',
                         [Par('file', 'File', '/music/song.wav'), Par('play', 'Toggle', False),
                          Par('speed', 'Float', 1.0), Par('cuepoint', 'Float', 0.0),
                          Par('cuepulse', 'Pulse'),
                          Par('cuepointunit', 'Menu', 'samples', menu=('samples', 'seconds')),
                          Par('playmode', 'Menu', 'sequential', menu=('locked', 'sequential'))])


class Info:
    def __init__(self, **chans):
        self.chans = chans

    def __getitem__(self, name):
        return Chan(self.chans[name]) if name in self.chans else None


class TestPlayback(unittest.TestCase):

    def frames(self, ed, n, start=1.0, dt=0.1):
        for i in range(n):
            ed.tick(start + i * dt)

    def test_silent_clock(self):
        ed, comp, _, _ = make(machine=False)
        self.assertEqual(ed.source(), 'internal')
        ed.start()
        self.frames(ed, 10, start=0.1)                     # 10 frames of 0.1 s
        self.assertAlmostEqual(ed.playhead, 1.0)
        self.assertAlmostEqual(comp.par.Position.val, 0.1)
        ed.next()                                          # the next anchor: 2.5
        ed.tick(1.0)
        self.assertAlmostEqual(ed.t, 2.5)
        ed.stop()
        self.assertFalse(comp.par.Play.val)
        self.assertEqual(ed.t, 0.0)

    def test_position_in_seeks(self):
        ed, comp, _, _ = make(machine=False)
        ed.tick(1.0)
        comp.par.Position.val = 0.5
        ed.tick(1.1)
        self.assertAlmostEqual(ed.playhead, 5.0)

    def test_audio_op_plays(self):
        ed, comp, _, _ = make(machine=False)
        song = AudioIn()
        comp.par.Audioop.val = song
        comp.kids['media_info'] = Info(sample=44100.0, sample_rate=44100.0)
        self.assertEqual(ed.source(), 'media')
        self.assertEqual(ed.audio_path(), '/music/song.wav')
        ed.tick(0.98)                                     # connected: a frame
        ed.start()
        ed.tick(1.0)
        self.assertTrue(song.par.play.val)
        self.assertEqual(song.par.cuepulse.pulses, 1)
        self.assertEqual(song.par.cuepointunit.val, 'samples')     # its own unit, kept
        ed.seek(2.0)
        self.assertEqual(song.par.cuepoint.val, 2.0 * 44100)
        self.assertAlmostEqual(ed.playhead, 1.0)

    def test_file_or_operator(self):
        ed, comp, _, _ = make(machine=False)
        comp.par.Audio.val = '/music/a.wav'
        comp.par.Audioop.val = AudioIn()
        ed.on_par(comp.par.Audioop)
        self.assertEqual(comp.par.Audio.val, '')
        comp.par.Audio.val = '/music/b.wav'
        ed.on_par(comp.par.Audio)
        self.assertEqual(comp.par.Audioop.val, '')

    def test_controls_shared_with_machine(self):
        ed, comp, _, machine = make()
        for p in (Par('Play', 'Toggle', True), Par('Speed', 'Float', 2.0),
                  Par('Loop', 'Toggle', False)):
            machine.par._p[p.name] = p
        ed.tick(1.0)                                       # first: the machine's
        self.assertEqual((comp.par.Play.val, comp.par.Speed.val), (True, 2.0))
        comp.par.Speed.val = 0.5                           # the editor's change goes over
        ed.tick(1.1)
        self.assertEqual(machine.par.Speed.val, 0.5)
        machine.par.Play.val = False                       # the machine's comes back
        ed.tick(1.2)
        self.assertFalse(comp.par.Play.val)


if __name__ == '__main__':
    unittest.main()
