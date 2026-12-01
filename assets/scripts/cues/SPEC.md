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

A header row (naming `time` and `event`, any order) is optional; without one
the columns are in this order. A row whose time starts with `#` is a comment. Usually a
Table DAT synced to a `.tsv` file (Sync to File is two-way), one per media file.

**time**
- `12.48` or `12.48s` — absolute seconds; stays put when the duration changes,
  even past the end.
- `1:30`, `1:02:03.5` — the same, as `m:ss` / `h:mm:ss`.
- `75%` — relative to the duration; moves proportionally when it changes.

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

Events at the same time for the same target: the later table row wins.

A parameter is written only when its value changes, so it can be tweaked by
hand between events. One driven by an expression or export is switched to
constant on its first write (with a note in the Textport). The baseline is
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

The current event as text goes to the DAT `current` (CHOPs hold no text), one
row under a header:

| column | |
|---|---|
| `index` `event` `id` `address` `at` | the current event; `at` is its time, seconds. Rewritten when the event changes (`index` −1, the rest blank, before the first) |
| `time` | the clock now, seconds from 0 — live |
| `elapsed` | seconds since the current event — live |
| `value` | its target's value now, easing applied — live: a menu's name (`add`), `on`/`off`, the string, a number (up to 4 decimals; a Switch index too, fractional while it eases), `pulse` |

The live cells are written every frame, only those that changed. `index` is the
same number in the CHOP, `resolved` and `current`.

## Duration

Always known: the Duration parameter, else the media length, else 60 s.

## Clock (Trigger Machine)

**Media** (Audio File In CHOP / Movie File In TOP), **CHOP** (a `seconds`
channel), or **Internal** (own clock with Speed). Pulses on the panel:

| | Internal | Media | CHOP |
|---|---|---|---|
| **Start** | time = 0, run | cue the media to 0 and play | — |
| **Next** | jump to the next event's time | cue the media there | — |

Media cueing: `cuepointunit` → Seconds, `cuepoint`, `cuepulse`, `play`
(checked in saved files and TD's parameter help). TD only cues in **Sequential**
Play Mode; the machine warns otherwise. The position is read through an Info
CHOP: Movie File In `index / sample_rate`, Audio File In `sample / sample_rate`
(the length likewise from `length` / `file_length`). CHOP clock: a `seconds`
channel, else the first one.

Internal clock: Play, Speed, Loop. At the end it stops (Play off) or, with
Loop, wraps and fires what is at 0 again.

## Trigger Machine component

Built by `build_cues.py` (`build_trigger`, `build_demo`, `upgrade`, `export_tox`).

| | |
|---|---|
| inputs | 0 cue table DAT · 1 mapping DAT · 2 clock CHOP |
| outputs | 0 status CHOP · 1 `resolved` DAT (every row: time in seconds, id, address, status, note, ease) · 2 `current` DAT |
| Trigger page | Clock, Media, Start, Next, Play, Speed, Loop, Duration (0 = auto), Jump threshold, Callbacks, Reload, Capture Baseline |
| Mapping page | `Map` sequence of id / address (8 fixed pairs where sequences can't be made) |
| Version page | Version, Code (hash of the two embedded modules), Built |
| inside | `core` (cues_core.py), `machine` (trigger_machine.py), `callbacks` (yours, never overwritten), `frame` Execute DAT, `par_exec`, `media_info`, `status`, `resolved`, `current` |

The table is reloaded whenever the cue or mapping text, the Mapping page or the
duration changes. The status CHOP also has `fired` (rows crossed this frame)
and `playing`.

## Anchor Editor

- Works with only a duration: ruler and grid, all editing; the media overview is
  a background layer when it can be rendered (formats: whatever Audio File In
  reads — approach to be decided before stage 3).
- Anchors keep their kind: a `%` anchor stays relative when dragged; convert via
  modifier or context menu. Absolute anchors past the end are shown greyed after
  an end marker.
- click: add · drag: move · double-click: edit event · right-click: delete ·
  tap mode: a key drops an anchor at the playhead.
- **File** parameter: loads/saves the `.tsv`.
- **Machine** parameter: a Trigger Machine (or any CHOP with `time` and
  `duration`) — playhead and duration come from it by reference, not by wire.
  Its own Duration parameter applies when none is set.

## Easing

`linear`, and `easeIn` / `easeOut` / `easeInOut` + `Quad`, `Cubic`, `Quart`,
`Quint`, `Sine`, `Expo`, `Circ`, `Back` — e.g. `easeInOutCubic`. Case-insensitive.
