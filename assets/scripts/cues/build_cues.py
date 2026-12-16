"""Build the cue components: the Trigger Machine and the Anchor Editor.
Design: SPEC.md.

From the Textport, with this file in a Text DAT (or `mod` of a file-synced one):

    b = mod('/project1/build_cues')
    b.build_trigger(op('/project1'))               # -> /project1/trigger_machine
    b.build_demo(op('/project1'))                  # a small scene to try it on
    b.build_trigger(op('/project1'), tox=True)     # also save components/cues/trigger_machine.tox
    b.build_editor(op('/project1'), machine=op('/project1/trigger_machine'))

Running build_trigger / build_editor on an existing component upgrades it in
place: its parameter values, wiring and `callbacks` DAT are kept, the embedded
code and the generated parts are rewritten.
"""

import hashlib
import os
import re
import time

HERE = 'assets/scripts/cues'
TOX_ROOT = 'components/cues'

# Shown on the Version page. Bump on every change to this file,
# cues_core.py, trigger_machine.py, tracker_view.py or anchor_editor.py; the Code hash changes by itself.
VERSION = '0.16.0'

CLOCKS = (('internal', 'Internal'), ('media', 'Media'), ('chop', 'CHOP'))
COLOR = (0.55, 0.45, 0.85)
TAG = 'cues'
PAGE_ORDER = ('Trigger', 'Play Controls', 'Mapping', 'Tracker', 'Version')


SOURCE = None   # the folder of the .py files; None: found by _source_dir()


def _source_dir():
    """Where cues_core.py and the rest are: SOURCE if set, else next to the
    file this DAT is synced to (any project, anywhere), else
    <project folder>/assets/scripts/cues, else next to this file."""
    if SOURCE:
        return SOURCE
    found = []
    try:
        f = me.par.file.eval()                          # noqa: F821 -- TD: this DAT
        if f:
            if not os.path.isabs(f):
                f = os.path.join(project.folder, f)     # noqa: F821
            found.append(os.path.dirname(f))
    except Exception:
        pass
    try:
        found.append(os.path.join(project.folder, HERE))  # noqa: F821
    except NameError:
        pass
    found.append(os.path.dirname(os.path.abspath(__file__)))
    for d in found:
        if os.path.isfile(os.path.join(d, 'cues_core.py')):
            return d
    return found[0]


def _source_path(rel):
    return os.path.join(_source_dir(), rel)


def _read(rel):
    try:
        with open(_source_path(rel)) as f:
            return f.read()
    except OSError:
        print(f'  !! cannot read {_source_path(rel)}')
        return ''


TRIGGER_CODE = ('cues_core.py', 'trigger_machine.py', 'tracker_view.py')
EDITOR_CODE = ('cues_core.py', 'anchor_editor.py')


def code_hash(rels=TRIGGER_CODE):
    """Short hash of the embedded modules."""
    h = hashlib.sha1()
    for rel in rels:
        h.update(_read(rel).encode())
    return h.hexdigest()[:8]


def _callbacks_template():
    ns = {}
    exec(compile(_read('trigger_machine.py'), 'trigger_machine.py', 'exec'), ns)
    return ns['CALLBACKS_TEMPLATE']


# --- small TD helpers (as in build_hydra) ------------------------------------------

def custom_names(comp):
    return {p.name for p in comp.customPars}


def get_page(comp, name):
    return next((pg for pg in comp.customPages if pg.name == name), None) \
        or comp.appendCustomPage(name)


def ensure_op(comp, optype, name, x, y):
    o = comp.op(name)
    if not o:
        o = comp.create(optype, name)
        o.nodeX, o.nodeY = x, y
    return o


def set_order(o, index):
    if 'connectorder' in {p.name for p in o.pars()}:
        o.par.connectorder = index


def wire(src, dst):
    c = dst.inputConnectors[0]
    if not c.connections:
        c.connect(src)


def append_input(dst, src):
    """Connect src to the next free input of a multi-input op (TD shows one
    spare connector past the last wired one). Skipped if already wired."""
    if src in dst.inputs:
        return
    dst.inputConnectors[len(dst.inputConnectors) - 1].connect(src)


def sort_pages(comp, order=PAGE_ORDER):
    have = [pg.name for pg in comp.customPages]
    try:
        comp.sortCustomPages(*([n for n in order if n in have]
                               + [n for n in have if n not in order]))
    except Exception as e:
        print(f'  !! {comp.path}: could not sort pages ({e})')


def stamp_version(comp, rels=TRIGGER_CODE):
    page = get_page(comp, 'Version')
    have = custom_names(comp)
    values = {'Version': VERSION, 'Code': code_hash(rels),
              'Built': time.strftime('%Y-%m-%d %H:%M')}
    for name, value in values.items():
        if name not in have:
            page.appendStr(name, label=name.lower())
        p = comp.par[name]
        p.readOnly = False
        p.val = value
        p.readOnly = True


# --- the panel --------------------------------------------------------------------------

PLAY_PAGE = 'Play Controls'


def _trigger_specs():
    """[(page, name, make(page, name), default, help, attrs)] -- the order on each page."""
    def pulse(label):
        return lambda pg, n: pg.appendPulse(n, label=label)

    def toggle(label):
        return lambda pg, n: pg.appendToggle(n, label=label)

    def flt(label):
        return lambda pg, n: pg.appendFloat(n, label=label)

    def clock(pg, n):
        m = pg.appendMenu(n, label='clock')
        m[0].menuNames, m[0].menuLabels = [a for a, _ in CLOCKS], [b for _, b in CLOCKS]
        return m

    T = 'Trigger'
    return [
        (T, 'Clock', clock, CLOCKS[0][0], None, {}),
        (T, 'Media', lambda pg, n: pg.appendOP(n, label='media'), None,
         'Audio File In CHOP or Movie File In TOP: the clock when Clock is Media, '
         'and the duration when Duration is 0. A path is read from the parent of this '
         'COMP (a sibling: its name)', {}),
        (T, 'Takeaudio', pulse('Audio from Anchor Editor'), None,
         "Play the Anchor Editor's audio here (the `audio` operator inside): Media, "
         'Clock and Duration are set from it -- Duration can be changed after', {}),
        (T, 'Jump', flt('jump threshold'), 0.5,
         'Seconds. The clock moving forward by at most this in one frame is playback: '
         'the pulses and callbacks it passes fire. A longer move is a jump (seek, Next, '
         'a hitch): the state follows, nothing it skips fires', {'normMin': 0, 'normMax': 2}),
        (T, 'Makedemo', pulse('Create Demo Scene'), None,
         'A demo scene next to this machine: three colours switched, levelled and '
         "composited by `demo_cues`, on TD's sample music. Connected only when input 0 "
         'is free (or already demo_cues); else created beside it, nothing changed here', {}),
        (T, 'Callbacks', lambda pg, n: pg.appendDAT(n, label='callbacks'), None,
         'A DAT with onEvent / onLoad; empty: the `callbacks` DAT inside', {}),
        (T, 'Reload', pulse('Reload'), None, None, {}),
        (T, 'Capture', pulse('Capture Baseline'), None,
         "Take every target's present value as its value before its first event", {}),
    ]


def _play_specs(editor=False):
    """The Play Controls page -- the same on the Trigger Machine and the
    Anchor Editor."""
    P = PLAY_PAGE

    def pulse(label):
        return lambda pg, n: pg.appendPulse(n, label=label)

    def toggle(label):
        return lambda pg, n: pg.appendToggle(n, label=label)

    def flt(label):
        return lambda pg, n: pg.appendFloat(n, label=label)

    def integer(label):
        return lambda pg, n: pg.appendInt(n, label=label)

    via = (' -- with a Machine, the Machine does it' if editor else '')
    section = [] if editor else [
        (P, 'Fixstep', integer('fix (start step)'), -1,
         'The section played: from this step (cue index; -1: from 0). Start, Stop and Loop '
         'go back here. The tracker\'s FIX sets it', {'normMin': -1, 'normMax': 50}),
        (P, 'Tillstep', integer('till (end step)'), -1,
         'The section played: up to the end of this step (cue index; -1: to the end). '
         'There it loops (Loop) or pauses. The tracker\'s TILL sets it',
         {'normMin': -1, 'normMax': 50}),
    ]
    return [
        (P, 'Start', pulse('Start'), None, 'From 0 (or the Fix step), playing' + via, {}),
        (P, 'Stop', pulse('Stop'), None, 'Stop playing and go back to 0 (or the Fix step)' + via, {}),
        (P, 'Next', pulse('Next'), None, 'Jump to the next event' + via, {}),
        (P, 'Play', toggle('play'), False,
         ('Shared with the Machine; without one the audio operator plays, or a silent clock '
          'runs' if editor else 'Playing: the internal clock runs; with Media, the media plays'),
         {}),
        (P, 'Speed', flt('speed'), 1.0,
         'Shared with the Machine' if editor else 'Of the internal clock, or of the media',
         {'normMin': 0, 'normMax': 4}),
        (P, 'Loop', toggle('loop'), False,
         'Shared with the Machine' if editor else
         'Start over at the end (of the section, with Fix / Till)', {}),
    ] + section + [
        (P, 'Duration', flt('duration (0 = auto)'), 0.0,
         ('Of this view: 0 -- the Machine\'s, else the audio length, else 60' if editor
          else 'Seconds. 0: the media length, else 60'), {'normMin': 0, 'normMax': 600}),
        (P, 'Position', flt('position (0-1)'), 0.0,
         'Where playback is, 0..1 of the duration -- written every frame; set it (by hand, '
         'an expression, an export) to seek', {'normMin': 0, 'normMax': 1}),
    ]


def _capture(p):
    """What to put back on a recreated parameter: its expression, bind or value."""
    mode = str(getattr(p, 'mode', ''))
    out = {'mode': mode}
    for k in ('expr', 'bindExpr', 'val'):
        try:
            out[k] = getattr(p, k)
        except Exception:
            pass
    return out


def _restore(p, saved):
    mode = saved.get('mode', '')
    try:
        if 'EXPR' in mode and saved.get('expr'):
            p.expr = saved['expr']
        elif 'BIND' in mode and saved.get('bindExpr'):
            p.bindExpr = saved['bindExpr']
        elif 'val' in saved and not p.isPulse:
            p.val = saved['val']
    except Exception as e:
        print(f'  !! {p.owner.path}: could not restore {p.name} ({e})')


def _trigger_page(comp):
    _ensure_specs(comp, _trigger_specs() + _play_specs())
    comp.par.Takeaudio.label = 'Audio from Anchor Editor'


def _ensure_specs(comp, specs):
    """Parameters by spec, in order on their pages. One found on another page
    (an older build) is made again on its page, its value / expression kept."""
    moved = {}
    for page_name, name, *_ in specs:
        p = comp.par[name]
        if p is not None and p.page.name != page_name:
            moved[name] = _capture(p)
            p.destroy()
    if moved:
        print(f'  {comp.path}: moved {sorted(moved)} to their pages')
    have = custom_names(comp)
    for page_name, name, make, default, help_, attrs in specs:
        page = get_page(comp, page_name)
        if name in have:
            continue
        p = make(page, name)[0]
        for k, v in attrs.items():
            setattr(p, k, v)
        if default is not None:
            p.default = p.val = default
        if help_:
            try:
                p.help = help_
            except Exception:
                pass
        if name in moved:
            _restore(p, moved[name])
    # labels and help of what already existed (a rename reaches old builds too)
    for page_name, name, make, default, help_, attrs in specs:
        p = comp.par[name]
        if p is not None and help_:
            try:
                p.help = help_
            except Exception:
                pass


MAP_BLOCK = (('id', 'id'), ('address', 'address'))
MAP_FALLBACK = 8


def _mapping_pairs(comp):
    """(id, address) values on the Mapping page, whatever its parameters are
    called -- also the 0.1.0 ones, Map<n>map0id / Map<n>map0address."""
    blocks = {}
    for p in comp.customPars:
        m = re.match(r'^Map(\d+)(?:map\d+)?(id|address)$', p.name)
        if m:
            blocks.setdefault(int(m.group(1)), {})[m.group(2)] = str(p.eval())
    return [(b.get('id', ''), b.get('address', '')) for _, b in sorted(blocks.items())]


def _clear_mapping(comp):
    """Remove the Mapping page and every parameter that was on it, whatever its
    name -- also a stray `Id` / `Address` left by a failed sequence. The page
    goes as a whole first; then anything still there, blocks before headers."""
    for pg in list(comp.customPages):
        if pg.name == 'Mapping':
            try:
                pg.destroy()
            except Exception as e:
                print(f'  !! {comp.path}: could not remove the Mapping page ({e})')
    left = [p.name for p in comp.customPars
            if p.name.startswith('Map') or p.name in ('Id', 'Address')]
    for name in [n for n in left if n != 'Map'] + [n for n in left if n == 'Map']:
        p = comp.par[name]
        if p is not None:
            try:
                p.destroy()
            except Exception as e:
                print(f'  !! {comp.path}: could not remove {name} ({e})')


def _map_names(comp):
    return [p.name for p in comp.customPars
            if p.name.startswith('Map') or p.name in ('Id', 'Address')]


def _mapping_page(comp):
    """A sequence of (id, address) blocks, Map<n>id / Map<n>address; a fixed
    set of pairs with the same names if this TD cannot make custom sequences.

    TD names a sequence's parameters itself, '<sequence><n>' + the given name
    lowercased. Checked in TD on a fresh page: the header, then `Id` and
    `Address`, then blockSize = 2 gives Map0id / Map0address. So anything else
    -- 0.1.0's Map0map0id, the fixed pairs of a failed attempt, a stray Id --
    means: drop the page and make it again exactly so, values kept."""
    have = custom_names(comp)
    if {'Map', 'Map0id', 'Map0address'} <= have and not {'Id', 'Address'} & have:
        return                              # a proper sequence already
    keep = [pr for pr in _mapping_pairs(comp) if any(pr)]
    if _map_names(comp):
        print(f'  {comp.path}: rebuilding the Mapping page ({len(keep)} pair(s) kept)')
    _clear_mapping(comp)

    steps = [('before', _map_names(comp))]
    try:
        page = comp.appendCustomPage('Mapping')
        head = page.appendSequence('Map', label='mapping')[0]
        steps.append(('header', _map_names(comp)))
        for suffix, label in MAP_BLOCK:
            page.appendStr(suffix.capitalize(), label=label)
        steps.append(('block', _map_names(comp)))
        head.sequence.blockSize = len(MAP_BLOCK)
        steps.append(('blockSize', _map_names(comp)))
        head.sequence.numBlocks = max(4, len(keep))
        steps.append(('numBlocks', _map_names(comp)))
        if 'Map0id' not in custom_names(comp):
            raise RuntimeError('the block parameters are not named Map0id / Map0address')
    except Exception as e:
        print(f'  !! {comp.path}: no sequence parameters ({e}) -- {MAP_FALLBACK} fixed pairs.'
              ' Parameter names after each step:')
        for step, names in steps:
            print(f'       {step}: {names}')
        _clear_mapping(comp)
        page = comp.appendCustomPage('Mapping')
        for i in range(max(MAP_FALLBACK, len(keep))):
            for suffix, label in MAP_BLOCK:
                page.appendStr(f'Map{i}{suffix}', label=f'{label} {i}')
    for i, (k, v) in enumerate(keep):
        comp.par[f'Map{i}id'].val, comp.par[f'Map{i}address'].val = k, v


# --- the network -------------------------------------------------------------------------

def _shim(kind, callbacks):
    lines = [f'# {kind} callbacks -- GENERATED by build_cues, do not edit.',
             '# The code is in the `machine` DAT (trigger_machine.py).', '']
    for sig, call in callbacks:
        lines += [f'def {sig}:', f"    op('machine').module.{call}", '    return', '']
    return '\n'.join(lines)


FRAME_EXEC = _shim('Execute', [('onFrameStart(frame)', 'tick(parent(), absTime.seconds)')])
PAR_EXEC = _shim('Parameter Execute', [('onPulse(par)', 'on_par(par)'),
                                       ('onValueChange(par, prev)', 'on_par(par)')])


def _network(comp, status_channels):
    # inputs: cue table, mapping table, clock CHOP
    for i, (optype, name) in enumerate(((inDAT, 'cues'), (inDAT, 'mapping'),
                                        (inCHOP, 'clock'))):
        set_order(ensure_op(comp, optype, name, -600, 200 - 150 * i), i)

    # code
    ensure_op(comp, textDAT, 'core', -200, -400).text = _read('cues_core.py')
    ensure_op(comp, textDAT, 'machine', 0, -400).text = _read('trigger_machine.py')
    cb = comp.op('callbacks')
    if not cb:
        ensure_op(comp, textDAT, 'callbacks', 200, -400).text = _callbacks_template()

    frame = ensure_op(comp, executeDAT, 'frame', 400, -400)
    frame.text = FRAME_EXEC
    frame.par.framestart = True
    pexec = ensure_op(comp, parameterexecuteDAT, 'par_exec', 600, -400)
    pexec.text = PAR_EXEC
    pexec.par.op = '..'
    pexec.par.pars = 'Start Next Stop Reload Capture Clock Takeaudio Makedemo'
    pexec.par.onpulse = pexec.par.valuechange = True

    # audio of its own, for Audio from Editor
    audio = ensure_op(comp, audiofileinCHOP, 'audio', -600, -550)
    _set(audio, 'play', False)
    if not str(audio.par.file.eval()).strip():
        audio.bypass = True                 # silent and error-free until it has a file
    wire(audio, ensure_op(comp, audiodeviceoutCHOP, 'audio_out', -400, -550))

    # reading the media
    info = ensure_op(comp, infoCHOP, 'media_info', -600, -250)
    info.par.op.expr = "parent().par.Media.eval() or ''"

    # outputs
    status = ensure_op(comp, constantCHOP, 'status', 0, 200)
    try:
        status.seq.const.numBlocks = len(status_channels)
    except Exception as e:
        print(f'  !! {status.path}: could not size the channel sequence ({e})')
    for i, name in enumerate(status_channels):
        status.par[f'const{i}name'].val = name
    resolved = ensure_op(comp, tableDAT, 'resolved', 0, 50)
    current = ensure_op(comp, tableDAT, 'current', 0, -100)
    states = ensure_op(comp, tableDAT, 'states', 0, -250)

    for i, (optype, name, src) in enumerate(((outCHOP, 'out_status', status),
                                             (outDAT, 'out_resolved', resolved),
                                             (outDAT, 'out_current', current),
                                             (outDAT, 'out_states', states))):
        o = ensure_op(comp, optype, name, 250, 200 - 150 * i)
        set_order(o, i)
        wire(src, o)


FLOWS = (('vertical', 'Vertical'), ('horizontal', 'Horizontal'))
SHOW_VALUES = (('current', 'Only Current'), ('past', 'Past, Current'),
               ('future', 'Current, Future'), ('all', 'All'))          # = tracker_view.SHOW
EXPAND_IDS = (('never', "Don't Expand"), ('current', 'Expand When Current'),
              ('past', 'Past, Current'), ('future', 'Current, Future'),
              ('always', 'Always Expand'))                              # = tracker_view.EXPAND
TRACKER_COLORS = {'bright': (0.9, 0.97, 1.0), 'dim': (0.36, 0.45, 0.5),
                  'dark': (0.03, 0.05, 0.06), 'accent': (1.0, 0.84, 0.12),
                  'label': (0.03, 0.05, 0.06)}   # = tracker_view
TRACKER_FONT = {'label': 9}        # = tracker_view.LABEL_FONT; the rest 14
TRACKER_CANVAS = '''\
# Script TOP callbacks -- GENERATED by build_cues, do not edit.
# The tracker picture is drawn by `tracker_view`, fed by `machine`; this copies it.

def onSetupParameters(scriptOp):
    return

def onCook(scriptOp):
    op('machine').module.cook_tracker(parent(), scriptOp)
    return
'''


TRACKER_KEYS = '''\
# Keyboard In callbacks -- GENERATED by build_cues, do not edit.
# Only tracks Shift, for Shift+click on the tracker.

def onKey(dat, *args):
    op('machine').module.on_key(parent(), args)
    return
'''


def _tracker_page(comp):
    page = get_page(comp, 'Tracker')
    have = custom_names(comp)
    add = _adder(page, have)
    if 'Flow' not in have:
        m = page.appendMenu('Flow', label='flow')[0]
        m.menuNames, m.menuLabels = [n for n, _ in FLOWS], [l for _, l in FLOWS]
        m.default = m.val = FLOWS[0][0]
    for name, label, entries in (('Showvalues', 'show values', SHOW_VALUES),
                                 ('Expandids', 'expand event ids', EXPAND_IDS)):
        if name not in have:
            m = page.appendMenu(name, label=label)[0]
            m.menuNames, m.menuLabels = [n for n, _ in entries], [l for _, l in entries]
            m.default = m.val = entries[0][0]
    add('Viewerw', lambda n: page.appendInt(n, label='width'), 960, normMin=320, normMax=1920)
    add('Viewerh', lambda n: page.appendInt(n, label='height'), 540, normMin=200, normMax=1080)
    add('Font', lambda n: page.appendStr(n, label='font'), 'Menlo',
        help_='A monospaced font; the layout assumes about 0.6 em per character')


def _tracker_network(comp, colors, size):
    """tracker (Script TOP, the cells) under one Text TOP per text colour,
    chained by Over TOPs into tracker_out -- the viewer."""
    ensure_op(comp, textDAT, 'tracker_view', 200, -550).text = _read('tracker_view.py')
    canvas = ensure_op(comp, scriptTOP, 'tracker', 600, 400)
    _callbacks_dat(comp, canvas, 'tracker_callbacks', TRACKER_CANVAS, 600, 250)
    below = canvas
    for i, name in enumerate(colors):
        spec = ensure_op(comp, tableDAT, f'tracker_{name}', 600 + 200 * i, 750)
        text = ensure_op(comp, textTOP, f'tracker_{name}_top', 600 + 200 * i, 600)
        _set(text, 'specdat', spec.name)
        _set(text, 'text', '')
        _set(text, 'outputresolution', 'custom')
        _set(text, 'resolutionw', size[0])
        _set(text, 'resolutionh', size[1])
        _set(text, 'fontsizex', TRACKER_FONT.get(name, 14))
        _set(text, 'alignx', 'left')
        _set(text, 'aligny', 'center')
        _set(text, 'bgalpha', 0)
        r, g, b = TRACKER_COLORS[name]
        _set(text, 'fontcolorr', r)
        _set(text, 'fontcolorg', g)
        _set(text, 'fontcolorb', b)
        if text.par['font'] is not None:
            text.par.font.expr = 'parent().par.Font.eval()'
        name_over = 'tracker_out' if i == len(colors) - 1 else f'tracker_over{i}'
        over = ensure_op(comp, overTOP, name_over, 800 + 200 * i, 400)
        for k, src in enumerate((text, below)):          # input 0 goes over input 1
            c = over.inputConnectors[k]
            have = [x.owner for x in c.connections]
            if have != [src]:                             # an older chain: rewired
                if have:
                    c.disconnect()
                c.connect(src)
        below = over

    # the viewer: a panel showing the picture, so it can be clicked
    ui = ensure_op(comp, containerCOMP, 'ui', 1600, 400)
    _set(ui, 'top', below.name)             # resolved from ui's parent: this COMP
    ui.par.w, ui.par.h = size
    keys = ensure_op(comp, keyboardinDAT, 'keys', 1600, 200)
    _callbacks_dat(comp, keys, 'keys_callbacks', TRACKER_KEYS, 1600, 50)


def ensure_trigger(comp):
    """Give `comp` everything a Trigger Machine has. Idempotent."""
    ns = {}
    exec(compile(_read('trigger_machine.py'), 'trigger_machine.py', 'exec'), ns)
    _trigger_page(comp)
    _mapping_page(comp)
    _tracker_page(comp)
    _network(comp, ns['STATUS_CHANNELS'])
    _tracker_network(comp, ns['TRACKER_TEXT'], ns['TRACKER_SIZE'])
    comp.par.opviewer = './ui'              # a COMP's own parameters resolve from its parent
    comp.color = COLOR
    comp.tags = {t for t in comp.tags if not t.startswith(TAG + ':')} \
        | {TAG, f'{TAG}:trigger'}
    stamp_version(comp)
    sort_pages(comp)
    # a fresh module -> a fresh Machine; load the table now, not next frame
    comp.op('machine').module.get(comp).reload(force=True)
    return comp


def build_trigger(dest, name='trigger_machine', tox=False):
    comp = dest.op(name) or dest.create(baseCOMP, name)
    ensure_trigger(comp)
    print(f'{comp.path}: Trigger Machine {VERSION} ({code_hash()})')
    if tox:
        export_tox(comp)
    return comp


def upgrade(dest, depth=8):
    """Re-run the builder on every Trigger Machine and Anchor Editor under dest."""
    found = []
    for tag, ensure in ((f'{TAG}:trigger', ensure_trigger), (f'{TAG}:editor', ensure_editor)):
        for c in dest.findChildren(tags=[tag], maxDepth=depth):
            ensure(c)
            print(f'  upgraded {c.path}')
            found.append(c)
    return found


def export_tox(comp, root=None):
    folder = os.path.join(root or project.folder, TOX_ROOT)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f'{comp.name}.tox')
    comp.save(path)
    print(f'  saved {path}')
    return path


# --- the Anchor Editor ---------------------------------------------------------------------

EDITOR_COLOR = (0.3, 0.6, 0.85)
EDITOR_PAGES = ('Editor', 'Play Controls', 'Anchor', 'Version')
EDITOR_SIZE = (1280, 320)


def _adder(page, have, order=None):
    """add(name, make, ...) makes a parameter the page lacks; `order`, when
    given, collects every name asked for, in order (see _keep_order)."""
    def add(name, make, default=None, help_=None, **attrs):
        if order is not None:
            order.append(name)
        if name in have:
            return
        p = make(name)[0]
        for k, v in attrs.items():
            setattr(p, k, v)
        if default is not None:
            p.default = p.val = default
        if help_:
            try:
                p.help = help_
            except Exception:
                pass
    return add


def _keep_order(comp, page_name, want, rebuild):
    """Parameters of an older build sit where they were added -- at the end.
    From the first one out of the order `want`, they are made again (by
    `rebuild`, which adds what is missing in order), values and expressions kept."""
    page = get_page(comp, page_name)
    have = [p.name for p in page.pars if p.name in want]
    target = [n for n in want if n in have]
    k = next((i for i, (a, b) in enumerate(zip(have, target)) if a != b), None)
    if k is None:
        return
    redo = target[k:]
    saved = {n: _capture(comp.par[n]) for n in redo}
    for n in redo:
        comp.par[n].destroy()
    rebuild(comp)
    for n, s in saved.items():
        if comp.par[n] is not None:
            _restore(comp.par[n], s)
    print(f'  {comp.path}: {page_name} page put in order ({", ".join(redo)})')


def _editor_pages(comp):
    order = []
    _editor_page_pars(comp, order)
    _keep_order(comp, 'Editor', order, lambda c: _editor_page_pars(c, []))


def _editor_page_pars(comp, order):
    have = custom_names(comp)
    page = get_page(comp, 'Editor')
    add = _adder(page, have, order)
    add('Machine', lambda n: page.appendOP(n, label='machine'),
        help_='A Trigger Machine (playhead, duration, seeking, statuses), or any CHOP '
              'with time and duration channels')
    add('Cues', lambda n: page.appendDAT(n, label='cue table'),
        help_="The Table DAT to edit; empty: whatever feeds the Machine's first input")
    add('Audio', lambda n: page.appendFile(n, label='audio file'),
        help_="For the waveform; empty: the file of the Machine's Media operator. "
              'Setting it clears Audio File In')
    add('Audioop', lambda n: page.appendCHOP(n, label='audio file in'),
        help_='An Audio File In CHOP: its file for the waveform, and -- without a Machine -- '
              'what Play Controls play. Setting it clears Audio File')
    add('Follow', lambda n: page.appendToggle(n, label='follow playhead'), True,
        help_='Scroll with the playhead while playing. Scrolling or zooming by hand '
              'pauses it until the playhead comes into view again (or F)')
    add('Fit', lambda n: page.appendPulse(n, label='Fit All'))
    add('Undo', lambda n: page.appendPulse(n, label='Undo'))
    add('File', lambda n: page.appendFile(n, label='file (.tsv)'))
    add('Load', lambda n: page.appendPulse(n, label='Load'),
        help_='Replace the cue table with the file')
    add('Save', lambda n: page.appendPulse(n, label='Save'))
    add('Autosave', lambda n: page.appendToggle(n, label='save after each edit'), False)
    add('Ffmpeg', lambda n: page.appendFile(n, label='ffmpeg path (optional)'),
        help_='Path to ffmpeg, for the waveform of non-wav audio; empty: looked for')
    comp.par.Ffmpeg.label = 'ffmpeg path (optional)'      # also on older builds
    add('Reloadaudio', lambda n: page.appendPulse(n, label='Reload Audio'))
    add('Logkeys', lambda n: page.appendToggle(n, label='log keys'), False,
        help_='Print every key the editor gets, with whether the mouse is inside')

    page = get_page(comp, 'Anchor')
    add = _adder(page, have)
    add('Selected', lambda n: page.appendStr(n, label='selected'), readOnly=True)
    add('Atime', lambda n: page.appendStr(n, label='time'))
    add('Aseconds', lambda n: page.appendStr(n, label='= seconds'), readOnly=True,
        help_='The time in seconds -- for a % time, of the duration in effect')
    add('Aevent', lambda n: page.appendStr(n, label='event'))
    add('Aease', lambda n: page.appendStr(n, label='ease'))
    add('Aduration', lambda n: page.appendStr(n, label='ease duration'))
    add('Add', lambda n: page.appendPulse(n, label='Add at Playhead'))
    add('Delete', lambda n: page.appendPulse(n, label='Delete Selected'))


EDITOR_FRAME = '''\
# Execute callbacks -- GENERATED by build_cues, do not edit.
# The code is in the `editor` DAT (anchor_editor.py).

def onFrameStart(frame):
    op('editor').module.tick(parent(), absTime.seconds)
    return
'''
EDITOR_PAR = '''\
# Parameter Execute callbacks -- GENERATED by build_cues, do not edit.

def onPulse(par):
    op('editor').module.on_par(par)
    return

def onValueChange(par, prev):
    op('editor').module.on_par(par)
    return
'''
EDITOR_KEYS = '''\
# Keyboard In callbacks -- GENERATED by build_cues, do not edit.
# Keys act only while the mouse is over the editor.

def onKey(dat, *args):
    op('editor').module.on_key(parent(), args)
    return
'''
EDITOR_CANVAS = '''\
# Script TOP callbacks -- GENERATED by build_cues, do not edit.
# The picture is drawn in the `editor` DAT; this copies it.

def onSetupParameters(scriptOp):
    return

def onCook(scriptOp):
    op('editor').module.cook(parent(), scriptOp)
    return
'''


def _set(o, name, value):
    p = o.par[name]
    if p is None:
        print(f'  !! {o.path}: no parameter {name}')
        return
    try:
        p.val = value
    except Exception as e:
        print(f'  !! {o.path}: {name} = {value!r} failed ({e})')


def _menu(o, name, needle):
    """Pick the menu entry of `name` whose name contains `needle`."""
    p = o.par[name]
    if p is None:
        print(f'  !! {o.path}: no parameter {name}')
        return
    for i, n in enumerate(p.menuNames):
        if needle in n.lower():
            p.menuIndex = i
            return
    print(f'  !! {o.path}: {name} has no entry like {needle!r} ({list(p.menuNames)})')


def _callbacks_dat(comp, owner, name, text, x, y):
    """The callbacks DAT of `owner` -- the one TD made with it, or ours."""
    d = comp.op(name) or ensure_op(comp, textDAT, name, x, y)
    d.text = text
    _set(owner, 'callbacks', d.name)
    return d


def _editor_network(comp):
    ensure_op(comp, textDAT, 'core', -400, -400).text = _read('cues_core.py')
    ensure_op(comp, textDAT, 'editor', -200, -400).text = _read('anchor_editor.py')

    frame = ensure_op(comp, executeDAT, 'frame', 0, -400)
    frame.text = EDITOR_FRAME
    frame.par.framestart = True
    pexec = ensure_op(comp, parameterexecuteDAT, 'par_exec', 200, -400)
    pexec.text = EDITOR_PAR
    pexec.par.op = '..'
    pexec.par.pars = ('Atime Aevent Aease Aduration Fit Undo Add Delete Load Save Reloadaudio '
                      'Start Stop Next Audio Audioop')
    pexec.par.onpulse = pexec.par.valuechange = True

    info = ensure_op(comp, infoCHOP, 'media_info', 600, -400)      # the audio operator's position
    info.par.op.expr = "parent().par.Audioop.eval() or ''"

    keys = ensure_op(comp, keyboardinDAT, 'keys', 400, -400)
    _callbacks_dat(comp, keys, 'keys_callbacks', EDITOR_KEYS, 400, -550)

    canvas = ensure_op(comp, scriptTOP, 'canvas', -200, 0)
    _callbacks_dat(comp, canvas, 'canvas_callbacks', EDITOR_CANVAS, -200, -200)
    labels = ensure_op(comp, tableDAT, 'labels', -200, 200)
    text = ensure_op(comp, textTOP, 'labels_top', 0, 200)
    _set(text, 'specdat', labels.name)
    _set(text, 'text', '')
    _set(text, 'outputresolution', 'custom')
    _set(text, 'fontsizex', 11)
    _set(text, 'alignx', 'left')
    _set(text, 'aligny', 'center')
    _set(text, 'bgalpha', 0)
    view = ensure_op(comp, overTOP, 'view', 200, 100)
    for i, src in enumerate((text, canvas)):    # input 0 goes over input 1
        c = view.inputConnectors[i]
        if not c.connections:
            c.connect(src)
    _set(comp, 'top', './' + view.name)      # a COMP's own parameters resolve from its parent


def ensure_editor(comp):
    """Give `comp` (a Container COMP) everything an Anchor Editor has. Idempotent."""
    _editor_pages(comp)
    fresh = comp.op('editor') is None
    _ensure_specs(comp, _play_specs(editor=True))
    _editor_network(comp)
    if fresh:
        comp.par.w, comp.par.h = EDITOR_SIZE
    comp.color = EDITOR_COLOR
    comp.viewer = True
    comp.tags = {t for t in comp.tags if not t.startswith(TAG + ':')} \
        | {TAG, f'{TAG}:editor'}
    stamp_version(comp, EDITOR_CODE)
    sort_pages(comp, EDITOR_PAGES)
    return comp


def build_editor(dest, machine=None, cues=None, name='anchor_editor', tox=False):
    """An Anchor Editor in `dest`, following `machine` and editing `cues`
    (default: whatever feeds the machine). Open its viewer to use it:
    right-click > View... gives a window of its own, where the keys work best."""
    comp = dest.op(name) or dest.create(containerCOMP, name)
    ensure_editor(comp)
    if machine is not None:
        comp.par.Machine = machine.path
    if cues is not None:
        comp.par.Cues = cues.path
    print(f'{comp.path}: Anchor Editor {VERSION} ({code_hash(EDITOR_CODE)})')
    if tox:
        export_tox(comp)
    return comp


# --- a scene to try it on ------------------------------------------------------------------

def build_demo(dest, x=0, y=-600):
    """Three colours switched, levelled and composited by a Trigger Machine
    following TD's sample music (70 s) as its media clock, and an Anchor Editor
    on the same cues. The scene itself is the machine's Create Demo Scene
    (trigger_machine.make_demo). Press Start."""
    tm = build_trigger(dest)
    if tm.nodeX == 0 and tm.nodeY == 0:
        tm.nodeX, tm.nodeY = x + 850, y + 250
    cues = tm.op('machine').module.make_demo(tm)
    ed = build_editor(dest, machine=tm, cues=cues)
    ed.nodeX, ed.nodeY = tm.nodeX + 250, tm.nodeY
    print('demo: press Start on', tm.path, '-- or open', ed.path,
          '(right-click > View...) to edit the anchors')
    return tm
