# buildprint

Builds ready-to-print [OrcaSlicer](https://www.orcaslicer.com/) projects (`.3mf`) from OpenSCAD designs and a small text file, so that the settings a print needs are version-controlled along with the design.

| File | Says | Commit it |
|---|---|---|
| `print.yaml` | what the design needs: walls, infill, layout, materials | yes |
| `local.yaml` (optional) | your choices for this print: filament, printer, changes | no |
| your config | what you own: printers, filaments, and their OrcaSlicer presets, by name | no, it stays on your computer |

Anyone with their own config can build the same design with their own printer and filament presets. The `.3mf` is a build output, named after the folder of its `print.yaml`. Changes made to it in OrcaSlicer are lost at the next build.

## Use

```
buildprint                          # the print in this folder, or all those below it
buildprint clamp sign               # these folders
buildprint -f grey-pla              # with another filament from your config
buildprint -p other                 # for another printer; writes <folder>.other.3mf
buildprint -s wall_loops=6          # try something, for this build only
buildprint -s clamp.wall_loops=6    # for one object
buildprint --write-scad             # put buildprint.scad, with the tags for designs, in this folder
```

It prints every setting it changes and what your preset has, then has OrcaSlicer slice the result to check it. `--no-check` skips that. It never replaces a `.3mf` that it didn't make, unless you add `--force`.

## Install

You need OrcaSlicer, [uv](https://docs.astral.sh/uv/), and [NeoSCAD](https://neoscad.org/) or OpenSCAD.

To pin a version in a design's repository, give it a `pyproject.toml` like this one, and run `uv run buildprint` there:

```toml
[project]
name = "my-design"
version = "0"
requires-python = ">=3.11"
dependencies = ["buildprint"]

[tool.uv]
package = false

[tool.uv.sources]
buildprint = { path = "../buildprint", editable = true }
# or, from a git repository:
# buildprint = { git = "https://github.com/you/buildprint", tag = "v0.2.0" }
```

Add `local.yaml` and `*.3mf` to the repository's `.gitignore`.

## Your config

`%APPDATA%\buildprint\config.yaml` on Windows, `~/.config/buildprint/config.yaml` elsewhere. `--config` or the `BUILDPRINT_CONFIG` environment variable point to another file.

```yaml
default_printer: ad5m

filaments:                              # what you have, for all your printers
  black-petg:
    material: PETG
    color: "#000000"                    # optional
    presets: ["My PETG @AD5M 0.4", "My PETG @Big 0.6"]
  grey-pla: {material: PLA, color: grey, presets: ["My PLA"]}

default_filaments: {PETG: black-petg}   # needed for a material you have several of

printers:
  ad5m:                                 # another nozzle size is another printer, as in OrcaSlicer
    preset: "My AD5M 0.4"
    plate: Textured PEI Plate
    plates: {PLA: High Temp Plate}      # optional: another plate for a material
    processes: {PETG: "0.20mm My PETG", PLA: "0.20mm My PLA"}
    multi_filament: false               # true if it can change filaments during a print

# Only if they aren't found by themselves:
# orca: {executable: ..., data_dir: ...}
# scad: {executable: ...}
```

Presets must be ones you saved yourself. OrcaSlicer's command line doesn't load its built-in presets properly (it gives factory defaults, without an error), so save a copy of a built-in one first.

**Which filament preset.** Of a filament's presets, the build uses the one that OrcaSlicer considers compatible with the printer. If several are, it stops, and you name one in `local.yaml`. A preset without a restriction counts as compatible with every printer, tuned for it or not. A restriction that comes from a built-in preset can't be read. Such a preset is considered too, with a remark in the output.

## print.yaml

```yaml
nozzle: [0.4, 0.6]                # sizes the design works with
material: [PETG, PLA]             # the first is the default

include: [../clamp]               # that print's objects, with their settings

objects:
  tensioner:
    source: tensioner.scad        # or an .stl; relative to this file
    settings:                     # by OrcaSlicer's internal names
      - wall_loops: {min: 4}
        sparse_infill_density: 30%
      - when: {material: PLA}
        wall_loops: 5
      - when: {material: PLA, nozzle: 0.6}
        wall_loops: 3
    defines:                      # variables to set, as with openscad -D
      - when: {nozzle: 0.6}
        clearance: 0.3
    count: 1                      # how many, when arranged automatically

plate_settings: {skirt_loops: 2}  # what OrcaSlicer can't set per object

layouts:                          # leave out to arrange automatically
  - bed: [220, 220]
    plates:                       # or just 'place', for one plate
      - name: tensioner
        place: [{object: tensioner, at: [0, 53], rotate: 45}]
      - print_sequence: by object
        place: [{object: clamp, at: [0, 0]}]

tested_with: {orca: 2.5.5, scad: 0.7.1}   # optional: warns about other versions
```

There are complete ones in [examples](examples).

**Settings.** `settings` and `defines` are lists. Each entry applies if its `when` matches, or always if it has none, and later ones win. Everything in a `when` has to match; a list in it means any of those. A single entry can be written without the list: `settings: {wall_loops: 4}`. `{min: 4}` only raises a value, and `null` goes back to the preset's.

Leave out what doesn't matter for the design, and state what does, *even if your own preset already has that value*: someone else's may not. Printer and filament settings aren't allowed here, since they belong in your presets.

**Include.** This brings in the objects of another print, but not its layouts, `plate_settings` or `local.yaml`. An object with the same name here adds to the included one, and `null` instead of an object drops it. The included print has to support every nozzle size and material that this one lists.

**Layouts.** `at` is where the middle of the object's footprint goes, in millimeters from the middle of the bed; `rotate` is in degrees, counterclockwise from above. The layout used is the one for the largest `bed` that fits yours. If there is none, OrcaSlicer arranges the objects, on several plates if necessary. Objects print the way up that the model has them. A plate can have a `name`, `print_sequence`, `spiral_mode` and `skirt_start_angle`; OrcaSlicer has few settings per plate.

Only `true` and `false` are booleans in these files. `on`, `off`, `yes` and `no` are ordinary text, and writing the same key twice is an error.

## local.yaml

```yaml
filament: grey-pla                # also decides the material
# filament: {use: black-petg, preset: "My PETG @AD5M 0.4"}
printer: ad5m
objects:
  tensioner:
    settings: {wall_loops: 6}     # also 'defines' and 'count'
plate_settings: {skirt_loops: 0}
```

## Supports

Tag them in the design:

```openscad
use <buildprint.scad>

post();
supported() arm();                // a part of the model that gets supports where it overhangs
support_enforcer() rim_pads();    // a marker, never printed: supports only inside this shape
support_blocker() slot();         // a marker, never printed: no supports inside this shape
```

`buildprint --write-scad` gives you `buildprint.scad`. Keep it next to the design, so that the design opens without buildprint. In a project with NeoSCAD's `scad.toml`, it can be a dependency instead, loaded with `use <buildprint/buildprint.scad>`:

```
neoscad add buildprint --git https://github.com/scottstephens/buildprint --rev COMMIT --include-root scad
```

There can be any number of tags, also in files that the design uses, but not inside `hull()` or the like.

`supported()` and `support_enforcer()` turn supports on for the object, and limit them to what is tagged. `settings` can still turn them off. OrcaSlicer makes the actual supports. A marker has to overlap the surface, so let it straddle it by half a millimeter or so.

For an `.stl`, write a small `.scad` with `import("part.stl");` and the tags.

## Several materials

Name the materials, and tag what is made of them with the same names. The second argument is only a color for the preview.

```openscad
use <buildprint.scad>

module label() material("label", "white") translate([0, 0, 2]) linear_extrude(1) text("YARN");

material("body", "black") difference() { plate(); label(); }
label();
```

```yaml
# print.yaml
nozzle: 0.4
materials:                        # instead of 'material'
  body: [PETG, PLA]
  label: {type: [PETG, PLA], color: white}    # a suggestion, for a filament without a color
objects:
  sign:
    source: sign.scad
    settings: {wall_loops: 3}
  stand: {source: stand.stl, material: label} # all one material, so no tags needed

# local.yaml
filaments: {body: black-petg, label: white-petg}
```

- Where tags are nested, the outer one counts, so a tagged shape can also cut a pocket. Different materials must not overlap.
- In a design with tags, everything has to be tagged. A design without any is made of its object's `material`, or of the first one.
- `when: {material: PLA}` is about the object's own material, or the first one. `when: {material: {label: PLA}}` is about a particular one.
- There is one process preset for the whole print: the one for the first material.
- Materials that use the same filament need no filament change. More than one filament needs `multi_filament: true` in your config.
- When including a print, `{from: ../sign, materials: {main: body}}` says which of its materials is which of yours, and `{from: ../clamp, material: body}` does so for a print with only one.

## How it works

1. OrcaSlicer's command line loads your presets, from a temporary copy, and exports a project that holds every setting, inherited ones included. That behavior isn't documented; it was worked out with OrcaSlicer 2.5.5.
2. The models are exported with NeoSCAD or OpenSCAD, once per material. Support tags are found in a `.csg` export.
3. The settings, objects, support regions and plates are written into a new project based on the one from step 1. Your printer's network address is left out.
4. OrcaSlicer slices the project, and what it read is compared with what was written. OrcaSlicer replaces values it doesn't accept without failing, and this catches it.

`src/buildprint/orca_settings.json` lists which settings are for the process, filament and printer, and which work per object. It comes from OrcaSlicer 2.5.5's source code.

Not supported: painted supports or seams, settings for one part of an object, and excluded areas of the bed.

## Development

```
uv run pytest                # everything
uv run pytest -m "not orca"  # only the tests that don't need OrcaSlicer
```

The OrcaSlicer tests use your config's default printer, which needs a 0.4 mm nozzle, and the first material in its `processes`. They are skipped if you have no config.
