"""Build the cue components. Stage 2: the Trigger Machine (the Anchor Editor
comes in stage 3). Design: SPEC.md.

From the Textport, with this file in a Text DAT (or `mod` of a file-synced one):

    b = mod('/project1/build_cues')
    b.build_trigger(op('/project1'))               # -> /project1/trigger_machine
    b.build_demo(op('/project1'))                  # a small scene to try it on
    b.build_trigger(op('/project1'), tox=True)     # also save components/cues/trigger_machine.tox

Running build_trigger on an existing Trigger Machine upgrades it in place: its
parameter values, wiring and `callbacks` DAT are kept, the embedded code and the
generated parts are rewritten.
"""

import hashlib
import os
import re
import time

HERE = 'assets/scripts/cues'
TOX_ROOT = 'components/cues'

# Shown on the Version page. Bump on every change to this file,
# cues_core.py or trigger_machine.py; the Code hash changes by itself.
VERSION = '0.3.0'

CLOCKS = (('internal', 'Internal'), ('media', 'Media'), ('chop', 'CHOP'))
COLOR = (0.55, 0.45, 0.85)
TAG = 'cues'
PAGE_ORDER = ('Trigger', 'Mapping', 'Version')


def _source_path(rel):
    try:
        return os.path.join(project.folder, HERE, rel)
    except NameError:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel)


def _read(rel):
    try:
        with open(_source_path(rel)) as f:
            return f.read()
    except OSError:
        print(f'  !! cannot read {_source_path(rel)}')
        return ''


def code_hash():
    """Short hash of the two embedded modules."""
    h = hashlib.sha1()
    for rel in ('cues_core.py', 'trigger_machine.py'):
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


def sort_pages(comp):
    have = [pg.name for pg in comp.customPages]
    try:
        comp.sortCustomPages(*([n for n in PAGE_ORDER if n in have]
                               + [n for n in have if n not in PAGE_ORDER]))
    except Exception as e:
        print(f'  !! {comp.path}: could not sort pages ({e})')


def stamp_version(comp):
    page = get_page(comp, 'Version')
    have = custom_names(comp)
    values = {'Version': VERSION, 'Code': code_hash(),
              'Built': time.strftime('%Y-%m-%d %H:%M')}
    for name, value in values.items():
        if name not in have:
            page.appendStr(name, label=name.lower())
        p = comp.par[name]
        p.readOnly = False
        p.val = value
        p.readOnly = True


# --- the panel --------------------------------------------------------------------------

def _trigger_page(comp):
    page = get_page(comp, 'Trigger')
    have = custom_names(comp)

    def add(name, make, default=None, help_=None, **attrs):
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

    if 'Clock' not in have:
        m = page.appendMenu('Clock', label='clock')[0]
        m.menuNames, m.menuLabels = [n for n, _ in CLOCKS], [l for _, l in CLOCKS]
        m.default = m.val = CLOCKS[0][0]
    add('Media', lambda n: page.appendOP(n, label='media'),
        help_='Audio File In CHOP or Movie File In TOP: the clock when Clock is Media, '
              'and the duration when Duration is 0')
    add('Start', lambda n: page.appendPulse(n, label='Start'),
        help_='From 0: Internal restarts and plays, Media cues to 0 and plays')
    add('Next', lambda n: page.appendPulse(n, label='Next'),
        help_='Jump to the next event and fire it')
    add('Play', lambda n: page.appendToggle(n, label='play'), False,
        help_='Internal clock running')
    add('Speed', lambda n: page.appendFloat(n, label='speed'), 1.0, normMin=0, normMax=4)
    add('Loop', lambda n: page.appendToggle(n, label='loop'), False)
    add('Duration', lambda n: page.appendFloat(n, label='duration (0 = auto)'), 0.0,
        normMin=0, normMax=600, help_='Seconds. 0: the media length, else 60')
    add('Jump', lambda n: page.appendFloat(n, label='jump threshold'), 0.5,
        normMin=0, normMax=2,
        help_='Seconds. A clock step longer than this is a jump: state follows, '
              'pulses and callbacks do not fire')
    add('Callbacks', lambda n: page.appendDAT(n, label='callbacks'),
        help_='A DAT with onEvent / onLoad; empty: the `callbacks` DAT inside')
    add('Reload', lambda n: page.appendPulse(n, label='Reload'))
    add('Capture', lambda n: page.appendPulse(n, label='Capture Baseline'),
        help_="Take every target's present value as its value before its first event")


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
    pexec.par.pars = 'Start Next Reload Capture Clock'
    pexec.par.onpulse = pexec.par.valuechange = True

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

    for i, (optype, name, src) in enumerate(((outCHOP, 'out_status', status),
                                             (outDAT, 'out_resolved', resolved),
                                             (outDAT, 'out_current', current))):
        o = ensure_op(comp, optype, name, 250, 200 - 150 * i)
        set_order(o, i)
        wire(src, o)


def ensure_trigger(comp):
    """Give `comp` everything a Trigger Machine has. Idempotent."""
    ns = {}
    exec(compile(_read('trigger_machine.py'), 'trigger_machine.py', 'exec'), ns)
    _trigger_page(comp)
    _mapping_page(comp)
    _network(comp, ns['STATUS_CHANNELS'])
    comp.par.opviewer = './resolved'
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
    """Re-run ensure_trigger on every Trigger Machine under dest."""
    found = dest.findChildren(tags=[f'{TAG}:trigger'], maxDepth=depth)
    for c in found:
        ensure_trigger(c)
        print(f'  upgraded {c.path}')
    return found


def export_tox(comp, root=None):
    folder = os.path.join(root or project.folder, TOX_ROOT)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f'{comp.name}.tox')
    comp.save(path)
    print(f'  saved {path}')
    return path


# --- a scene to try it on ------------------------------------------------------------------

DEMO_CUES = [
    ('time', 'event', 'ease', 'duration'),
    ('0', '#intro', '', ''),
    ('1', 'demo_level/opacity/0.3', 'easeInOutCubic', '1.5'),
    ('3', '#drums', '', ''),
    ('25%', 'demo_level/opacity/1', 'easeOutBack', '1'),
    ('6', '#bass', 'linear', '2'),
    ('9', 'demo_comp/operand/add', '', ''),
    ('11', '#outro', '', ''),
    ('12', 'demo_switch/index/intro', 'easeInOutSine', ''),   # until 14
    ('14', 'demo_comp/operand/over', '', ''),
]
DEMO_MAP = [('intro', 'demo_switch/index/intro'), ('drums', 'demo_switch/index/drums'),
            ('bass', 'demo_switch/index/bass')]
DEMO_COLORS = {'intro': (0.9, 0.3, 0.2), 'drums': (0.2, 0.8, 0.4), 'bass': (0.3, 0.4, 0.95)}


def build_demo(dest, x=0, y=-600):
    """Three colours switched, levelled and composited by a Trigger Machine on
    its internal clock: 16 s, looping. `#outro` is deliberately not mapped --
    it shows up as `unknown id` and still reaches onEvent. Press Start."""
    def make(optype, name, dx, dy):
        o = dest.op(name) or dest.create(optype, name)
        o.nodeX, o.nodeY = x + dx, y + dy
        return o

    sw = make(switchTOP, 'demo_switch', 200, 0)
    sw.par.blend = True
    for i, (name, rgb) in enumerate(DEMO_COLORS.items()):
        c = make(constantTOP, name, 0, 150 - 150 * i)
        c.par.colorr, c.par.colorg, c.par.colorb = rgb
        append_input(sw, c)
    level = make(levelTOP, 'demo_level', 400, 0)
    wire(sw, level)
    noise = make(noiseTOP, 'demo_noise', 400, -200)
    comp = make(compositeTOP, 'demo_comp', 600, 0)
    append_input(comp, level)
    append_input(comp, noise)

    cues = make(tableDAT, 'demo_cues', 600, 400)
    cues.clear()
    for r in DEMO_CUES:
        cues.appendRow(list(r))

    tm = build_trigger(dest)
    tm.nodeX, tm.nodeY = x + 850, y + 250
    wire(cues, tm)
    tm.op('machine').module.set_mapping(tm, DEMO_MAP)
    tm.par.Duration = 16
    tm.par.Loop = True
    tm.par.Clock = 'internal'
    tm.op('machine').module.get(tm).reload(force=True)
    print('demo: press Start on', tm.path, '-- the viewer shows how every row resolved')
    return tm
