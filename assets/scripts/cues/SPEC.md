# Cues: Trigger Machine and Anchor Editor

Two TouchDesigner components sharing one cue table:

- **Anchor Editor** — a timeline (with the media's spectrum/waveform when it can
  render one) where anchors are added, moved and named; writes the cue table.
- **Trigger Machine** — follows a clock and drives operator parameters from the
  cue table: Switch inputs by name, menu entries by name, numbers with easing,
  pulses, callbacks.

Code: `assets/scripts/cues/`. Exported components: `components/cues/`.

## Stages

1. **Core** (this folder, TD-free, tested): time parsing, address resolution,
   state at time, easing, status values. `cues_core.py`, `tests/`.
2. **Trigger Machine** component: clock, outputs, callbacks, Start / Next.
3. **Anchor Editor**: timeline + anchors first, then the media overview, then
   tap mode and seeking.

## Cue table

| time | event | ease | duration |
|---|---|---|---|
| 0 | #intro | | |
| 12.48 | switch1/index/drums | | |
| 1:30 | comp1/operand/multiply | | |
| 75% | level1/opacity/0 | easeInOutCubic | 2 |
| 80% | #fade | linear | |
| + | level1/opacity/1 | | |
| | __ a comment | | |
| | _outro | | |
| 1:50 | #outro | | |

A header row (naming `time` and `event`, any order) is optional; without one
the columns are in this order. Usually a Table DAT synced to a `.tsv` file
(Sync to File is two-way), one per media file.

Rows that are not events — all keep their index, so the events' indexes never
shift:
- **comment**: the event starts with `__` (or, older, the time starts with `#`).
- **label**: the event starts with `_` — `_outro` labels the next event row
  (several labels in a row are joined with ` · `). The tracker shows it as a
  small chip (font 9, the step's colour, dark text) on the right of that step's
  event cell, centred on the gap above it — over the grid, which does not move.
  The Anchor Editor skips both.

**time**
- `12.48` or `12.48s` — absolute seconds; stays put when the duration changes,
  even past the end.
- `1:30`, `1:02:03.5` — the same, as `m:ss` / `h:mm:ss`.
- `75%` — relative to the duration; moves proportionally when it changes.
- `+` — the same time as the nearest row above that has one, whatever that row
  is (an event, a comment, a label), so a time isn't repeated for events that
  run together. Nothing above: `bad time`. In the Anchor Editor such an anchor
  sits on that time; dragging it writes its own time in place of the `+`.

**event** — `#id`, looked up in the mapping; anything else is an address. A
bare word that happens to be a mapped id gets `bad address` with the hint
`ids start with #: #word`.

**ease** — optional easing name (below); blank means jump. **duration** — the
ease length, in seconds or `%` of the duration. Blank: the ease runs until the
next event (of any target — where `progress` restarts), or for the last event
until the duration; note `ease to next` / `ease to end`. An event at or past
the duration with no ease length jumps.

## Mapping

`id | address`, from a second DAT input and/or the Mapping page of the Trigger
Machine (a sequence parameter). Ids there may be written with or without the
`#`; rows without an address are ignored (so they can be notes). The panel wins over the DAT for the same ID, so a
shared `.tsv` can be overridden per instance.

**Several paths for one id**: give the id on several rows (or blocks), or
write `a | b` in one address cell. An event `#drums` then becomes one row per
path — `#drums-001`, `#drums-002`, … (`part` 1, 2, … in `resolved`; `row.name`,
`row.part` in callbacks) — all at its time and its cue index, so they run and
highlight together. Each path resolves on its own (its own value, status,
note; the ease applies to each); one that fails doesn't stop the others. The
panel's paths for an id replace the table's.

## Addresses

`<op>/<par>/<value>` — set a parameter. `<op>/<par>` — fire a pulse parameter.

Parsed from the right, so the op part may itself be a path:
`sketch/switch1/index/drums` is op `sketch/switch1`. Op paths are relative to the
Trigger Machine's parent. The three-part reading is tried first; if it does not
resolve, the pulse reading is tried. A parameter name matches exactly, else
capitalized (`frequency` finds a custom `Frequency`). A value cannot contain `/`
(it would read as part of the op path) — map such cases through a callback.

The value is read by what the parameter is:

| parameter | value | eases |
|---|---|---|
| `index` of a Switch (CHOP/TOP/SOP/DAT/…) | name of an input operator, or a number | yes — a Switch TOP with Blend on crossfades; a Switch CHOP's index is an integer, so it steps |
| menu (Composite `operand`, …) | menu name or label (case-insensitive), or a number (index) | no, jumps |
| toggle | `on`/`off`, `true`/`false`, `1`/`0` | no |
| number | a number | yes |
| string | the text as written | no |
| pulse | — (two-part address) | — |

## Semantics: state, not edges

Every target parameter's value is a function of time: the latest event for that
target at or before `t`, eased from the value before it when the row has an ease.
Seeking, looping and scrubbing are always correct. Before a target's first event
it holds its **baseline** — its value when the table was loaded.

Events at the same time run together, as one step: all of them fire, each
target gets its value, and all of them are current (the `current` DAT has a row
for each, the tracker highlights each, the `count` channel says how many). For
the same target, the later table row wins. The status channels that speak of
one event (`index`, `value`, `progress`, `ease`) follow the last of them in
table order.

A parameter is written only when its value changes, so it can be tweaked by
hand between events. One driven by an expression or export is switched to
constant on its first write (with a note in the Textport). A bound one stays
bound: its bind master is written, so both move (a slider bound to a
Constant CHOP moves the CHOP too). The baseline is
taken when the table first names a target and kept on the COMP across reloads
and saves; **Capture Baseline** retakes it from the present values.

Only **pulses and callbacks** are edges: they fire when the clock crosses their
time moving forward by at most the **Jump threshold** (0.5 s by default — more
than any frame, less than a seek); longer moves are jumps and don't fire them.
Start and Next fire the events at the time they land on.

Callbacks (`onEvent`) see every row with a valid time, not only ok ones — an
unknown id reaches them, so what the table can't say can be done in code.

## Status

Every row gets a status; only `ok` rows take part, all are listed:

`ok`, `bad time`, `unknown id`, `bad address`, `no such op`, `no such par`,
`bad value`, `bad ease`, `bad ease duration`.

and notes for things that work but differently than asked, or that could be
meant otherwise: `ease ignored` (easing a menu, toggle or string), `ease to
next`, `ease to end`, `ids start with #: …`.

## Status CHOP (Trigger Machine)

| channel | meaning |
|---|---|
| `index` | the current event's place in the cue table below the header, from 0; −1 before the first. Rows that don't resolve keep their index but are skipped (it jumps over them), so fixing one never renumbers the rest. Blank and comment rows keep theirs too |
| `value` | the current event's target value now (eased); menu → index, toggle → 0/1, pulse → 1, string → 0 |
| `progress` | 0→1 from the current event to the next later event, or to the duration for the last one; 1 at once if the event is at or past the duration; before the first event, 0→1 from 0 to it |
| `ease` | 0→1 through the current event's ease; 1 when it has none |
| `time`, `duration` | the clock and the duration in effect, seconds |

The current events as text go to the DAT `current` (CHOPs hold no text), one
row per event running now (several when they share a time, in table order)
under a header:

| column | |
|---|---|
| `index` `event` `id` `address` `at` | the event; `at` is its time, seconds. Rewritten when the step changes (one row, `index` −1, the rest blank, before the first) |
| `time` | the clock now, seconds from 0 — live |
| `elapsed` | seconds since the current event — live |
| `value` | its target's value now, easing applied — live: a menu's name (`add`), `on`/`off`, the string, a number (up to 4 decimals; a Switch index too, fractional while it eases), `pulse` |

The live cells are written every frame, only those that changed. `index` is the
same number in the CHOP, `resolved` and `current`.

Every parameter the cue table drives goes to the DAT `states`, once each (in
the order the table first names it), under a header `path` `value` `shown` `events`:

| column | |
|---|---|
| `path` | the address without its value part, as written — `level/opacity` for `level/opacity/0.5`; a pulse as it is (`movie/cuepulse`); an `#id`: its mapped address(es) |
| `value` | the parameter's value now, read back after this frame's writes (a bound one: its master's), as in `current` — `pulse` for a pulse |
| `shown` | the same value as the tracker's value cell shows it: a Switch index with its input's name `2 <drums>`, between two while it eases `intro <1.33> drums`; a menu `3 <add>`; others as `value` |
| `events` | the events that set it, in table order, each as its index and the event as shown, joined by ` · ` — `0 level/opacity/0.5 · 3 #fade-002` |

It shows what is really there at any moment — what the cues leave behind, and
what to reset before a show. Rows that don't resolve are not in it (see
`resolved`). `path` and `events` are written when the table reloads (cue
table, mapping or Mapping page changed), `value` and `shown` every frame —
only the cells that changed.

## Duration

Always known: the Duration parameter, else the media length, else 60 s.

## Clock (Trigger Machine)

**Media** (Audio File In CHOP / Movie File In TOP), **CHOP** (a `seconds`
channel), or **Internal** (own clock with Speed). Pulses on the panel:

| | Internal | Media | CHOP |
|---|---|---|---|
| **Start** | time = 0, run | cue the media to 0 and play | — |
| **Next** | jump to the next event's time | cue the media there | — |

Media cueing: `cuepoint` in the media's own `cuepointunit` (left as set:
seconds as is, fraction / the length, samples or frames × the rate), then
`cuepulse`, `play` (checked in saved files and TD's parameter help). TD only cues in **Sequential**
Play Mode; the machine warns otherwise. The position is read through an Info
CHOP: Movie File In `index / sample_rate`, Audio File In `sample / sample_rate`
(the length likewise from `length` / `file_length`). CHOP clock: a `seconds`
channel, else the first one.

Internal clock: Play, Speed, Loop. At the end it stops (Play off) or, with
Loop, wraps and fires what is at 0 again.

**Play** and **Speed** drive both Internal and Media: the tracker's buttons
set them (so the parameters always show the state). With a Media clock they
are shared with the media's `play` / `speed` both ways — a change on either
side is copied to the other, so playing, pausing or changing the speed on the
operator itself shows here too. When the machine first sees a media operator
(on load, or Media changed by hand) it takes the operator's state; Audio from
Anchor Editor and Create Demo Scene give the operator the machine's state
first instead, so pointing at it starts or stops nothing. A side driven by an
expression, export or bind is read, never written. Its position — a Cue
pulsed on the operator, too — is the clock. When Media changes, the media left
behind is stopped. **Stop**: Play off, back to 0.

**Audio from Anchor Editor** (pulse): the Anchor Editor whose Machine is this one
gives its Audio File In, which becomes Media as it is (no copy); or its audio file to the `audio` Audio File In inside (heard through
`audio_out`; bypassed until then); Media becomes the path to it from the parent (`trigger_machine/audio` — a COMP's own parameters resolve from its parent), Clock Media,
Duration the audio length — a value of its own, so it can be changed after.

## Trigger Machine component

Built by `build_cues.py` (`build_trigger`, `build_demo`, `upgrade`, `export_tox`).

| | |
|---|---|
| inputs | 0 cue table DAT · 1 mapping DAT · 2 clock CHOP |
| outputs | 0 status CHOP · 1 `resolved` DAT (every row — one per path for an id with several: time in seconds, event as shown, id, address, status, note, ease, part) · 2 `current` DAT · 3 `states` DAT (every driven parameter and its value now) |
| Trigger page | Clock, Media (a path is read from the COMP's parent), Audio from Anchor Editor, Jump threshold, **Create Demo Scene**, Callbacks, Reload, Capture Baseline |
| Create Demo Scene | `make_demo`: colours → `demo_switch` → `demo_level` → `demo_comp`, `demo_audio` (TD's sample music) → `demo_out`, and a `demo_cues` table, beside the machine. Input 0 free (or fed by `demo_cues`): connected, demo ids merged into the Mapping (others kept), Media / Clock / Duration set. Input 0 fed by anything else: the table is made beside the machine (`demo_cues1`… if taken), nothing connected or changed, the Textport says how to use it. `build_demo` = this + an Anchor Editor |
| Play Controls page | Start, Stop, Next, Play, Speed, Loop, **Fix** / **Till** (the section, as cue indexes; −1: none), Duration (0 = auto), **Position** (0–1: written every frame while it is a plain value; set by hand, expression or export, it seeks). Older builds: these are made again here, values and expressions kept |
| Mapping page | `Map` sequence of id / address (8 fixed pairs where sequences can't be made) |
| Tracker page | Flow (vertical / horizontal); **Show Values**: Only Current · Past, Current · Current, Future · All — a past step shows what it held when the next later step took over (dimmed), a future one what it will set (`from → to` when it eases); **Expand Event IDs**: Don't · When Current · Past, Current · Current, Future · Always — an `#id` shown as its address; width, height, Font (monospaced) |
| viewer | the `ui` panel showing the **tracker view** (`tracker_view.py`): one step per timed row in time order — index, time, event, and a value cell. Current step (every step at that time — they run together): filled with the anchor colour (the editor's hue), its time counting up, its value now — a Switch `2 <drums>`, between inputs `intro <1.33> drums`, a menu `3 <add>`; passed steps dimmed; ahead: dark with the anchor colour as border; not ok: red border (red is never an anchor hue); an ease: a plot of its curve. Scrolls to keep the current step a third in. Cells are a numpy image redrawn when the step, rows or size change; text is one Text TOP per colour (text placed by its baseline; Menlo 14 ≈ 10.6 px a character, text cut with `~` to its cell) |
| viewer: clicks | Play/Pause, Stop (to 0), Restart (Start), speed − / x (back to 1) / + — Speed for Internal, the media's speed for Media. A step: jump there and play on, firing what is at it. Shift+click (Shift from the `keys` Keyboard In DAT) or right-click: select it in the Anchor Editor(s) whose Machine is this one. The viewer must be active (or use View…) |
| viewer: steps | Footer: STEP, ◀ / ▶ and the current step's index (several: `2 \| 5`, the steps at the same time). ◀ / ▶: the step before / after the playhead (◀ while playing on from a step: that step's start first). Click the index to type one (digits, Backspace, Enter to go, Esc or a click elsewhere to cancel); no such step: the next index above, past the last: the last. Going to a step moves the playhead there — playing: plays on from it, firing what is at it; paused: stays paused — and scrolls it (its group) to the top, held while the playhead stays in view. The wheel scrolls 3 steps a notch, until the next step starts; then the view follows the current step again (a third in) |
| viewer: section | Footer, after the step selector: **FIX** — the step at the playhead becomes the start of the section (the Fix parameter); lit and showing its index while set; again on that step: unfixed. **TILL** ◀ / index / ▶ — the section runs up to the end of this step (where the next later step starts; the last: the duration). ◀ from none takes the last step, never before Fix; ▶ past the last: none. Click the index to type one (Enter on nothing: none). The steps in the section have a yellow bar beside them. With a section: Start and Stop go to its start; at its end playback loops to the start (Loop) or pauses — Play again there starts it over. Stepping (◀ / ▶, a typed step, a click on a row) only moves the playhead, once: the section stays, and from past its end playback runs on to the duration and then loops back to the section's start. Media clock: the end is watched every frame and the media cued back (a frame's overshoot); a section running to the file's end loops 0.05 s before it |
| Version page | Version, Code (hash of the two embedded modules), Built |
| for the editor | `seek(comp, t)` (a jump: nothing fires), `toggle_play(comp)` in the `machine` module |
| inside | `core` (cues_core.py), `machine` (trigger_machine.py), `callbacks` (yours, never overwritten), `frame` Execute DAT, `par_exec`, `media_info`, `status`, `resolved`, `current`, `states` |

The table is reloaded whenever the cue or mapping text, the Mapping page or the
duration changes. The status CHOP also has `fired` (rows crossed this frame),
`playing`, `position` (0–1) and `count` (how many events are current: they
share a time; 0 before the first).

## Anchor Editor

A Container COMP; its panel is the editor. Top to bottom: **ruler**, **waveform
with the anchors**, **chips** (one button per anchor, in time order). Built by
`build_cues.py` (`build_editor`, also in `build_demo`); code `anchor_editor.py`.

- **Machine**: a Trigger Machine (or any CHOP with `time` and `duration`) —
  playhead, duration and statuses come from it by reference, not by wire;
  seeking and Play go to it.
- **Duration**: its own Duration parameter when set; else the Machine's, when
  that is real (its Duration or Media set, not its 60 s fallback); else the
  audio length; else 60 s.
- **Cues**: the Table DAT it edits; empty: whatever feeds the Machine's input 0.
  Must be a Table DAT without inputs. **File** + Load / Save (or Autosave) for a
  `.tsv`; a table with Sync to File needs neither.
- **Audio File** or **Audio File In** (a CHOP) — whichever was set last; setting
  one clears the other. The operator's file is used for the waveform.
- **Play Controls** page, as on the Trigger Machine (Start, Stop, Next, Play,
  Speed, Loop, Duration, Position). With a Machine: Play / Speed / Loop are
  shared — a change on either side is copied to the other (at first the
  Machine's are taken) — and Start / Stop / Next / seeking go to it. Without:
  the Audio File In is played (cued in its own Cue Point Unit; play / speed
  shared both ways, its own state taken when first seen; position from the
  `media_info` Info CHOP, so a Cue on it moves the playhead); without that either, a silent clock runs over the
  waveform. Next goes to the next anchor. Duration is this view's.
- **Audio**: for the waveform; empty: the Machine's Media operator's file,
  else TD's sample music (`Samples/Audio/JeremyCaulfield…mp3`, 70 s — also
  the clock of `build_demo`).
  `.wav` is read directly (8/16/24/32-bit PCM); anything else through `ffmpeg`
  (Ffmpeg parameter, else PATH, `/opt/homebrew/bin`, `/usr/local/bin`), decoded
  to 8 kHz mono in the background. Without either it is a timeline without a
  waveform. Drawn as peak (dark) and RMS (light) per pixel column.

| where | action |
|---|---|
| ruler | click / drag: seek (resumes following) |
| anchor | click: select · drag: move · double-click: select and open the parameters (Anchor page) · right-click: delete |
| background | drag: scroll · click: deselect · double-click: add an anchor there |
| chip | click: select and centre it · double-click: open the parameters · right-click: delete |
| wheel | zoom around the mouse |

Keys, only while the mouse is over the editor (the Keyboard In DAT hears the
whole TD window — in a network pane keys also reach the network editor, so use
the floating viewer, right-click › View…):

| key | |
|---|---|
| ← → | move the selected anchor 0.1 s; with Shift 0.01 s. Nothing selected: seek ±1 s / 0.1 s |
| ↑ ↓, Tab | previous / next anchor in time (from the playhead when none is selected) |
| Delete, Backspace | delete the selected anchor |
| Ctrl/Cmd+Z | undo (a run of nudges is one step); Ctrl/Cmd+S save |
| T, Enter | add an anchor at the playhead (tap) |
| Space | play / pause the Machine |
| F | follow the playhead again, centred · 0, Home: fit all · + − zoom · Esc deselect |

- Anchors keep their kind when moved: a `%` stays a `%` of the duration, `1:30`
  stays a clock, `12.5s` keeps its `s`. Times are written to the millisecond.
- **Delete blanks the row** rather than removing it, so the others keep their
  index.
- Hue per anchor from its index (golden-ratio steps, orange to magenta -- no red,
  which marks errors: neighbours differ, an
  anchor keeps its colour). Anchors past the duration are grey, beyond a red end
  line; rows the Machine could not resolve are dashed with `!`; an ease shows as
  a band along the bottom.
- **Follow** (on by default): while playing, the view pages so the playhead
  stays in it. Scrolling, zooming or picking a chip pauses it until the playhead
  comes into view again, or F / a ruler click.
- The **Anchor** page shows the selected row (time, event, ease, ease
  duration); editing a field writes the table.
- Redrawn only when something visible changed (a numpy image in a Script TOP,
  labels through a Text TOP's Specification DAT, combined by an Over TOP as the
  panel's background).

## Easing

`linear`, and `easeIn` / `easeOut` / `easeInOut` + `Quad`, `Cubic`, `Quart`,
`Quint`, `Sine`, `Expo`, `Circ`, `Back` — e.g. `easeInOutCubic`. Case-insensitive.
