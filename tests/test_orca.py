"""Whole builds, with the OrcaSlicer, OpenSCAD and default printer of this computer."""

import math
import re
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from buildprint import config, printfile, project, scad
from buildprint.build import build
from buildprint.errors import BuildError

EXAMPLES = Path(__file__).parent.parent / "examples"
pytestmark = [pytest.mark.orca, pytest.mark.skipif(not config.default_path().exists(), reason="no buildprint config")]

FILES = {
    # an arm along each axis: two supported (one of them with a hole), one blocked, one untagged
    "arms.scad": """
        use <buildprint.scad>
        module arm() translate([5, -4, 20]) cube([25, 8, 4]);
        cylinder(d = 14, h = 24, $fn = 40);
        supported() arm();
        rotate(90) difference() { supported() arm(); translate([20, 0, 0]) cylinder(d = 3, h = 50, $fn = 20); }
        rotate(180) arm();
        rotate(270) { supported() arm(); support_blocker() translate([4, -6, 0]) cube([40, 12, 30]); }
    """,
    "floating.scad": "use <buildprint.scad>\ncube([20, 20, 5]); support_enforcer() translate([0, 0, 50]) cube(5);",
    "slab.scad": "cube([150, 150, 1]);",
    "box.scad": "size = 10; cube([size, 10, 5]);",
    "wrapped.scad": 'use <buildprint.scad>\nsupported() import("part.stl");',
    "loose.scad": 'use <buildprint.scad>\nmaterial("body") cube(5); translate([9, 0, 0]) cube(5);',
    "stranger.scad": 'use <buildprint.scad>\nmaterial("bdy") cube(5);',
    "empty.scad": "",
    "no_library.scad": "use <nowhere.scad>\ncube(5);",
    "no_module.scad": "cube(5); stud();",
    "odd.scad": "cube(5); echo(nothing);",
}
ONE = "nozzle: %N\nmaterial: %M\n"
TWO = "nozzle: %N\nmaterials: {body: %M, label: {type: %M, color: white}}\n"
HOOK = ONE + "include: ../hook\n"

VARIANTS = {  # a folder with an example, or print.yaml's text; then arguments for build()
    "hook": (None, {}),
    "sign": (None, {}),
    "set": (None, {}),
    "auto": (HOOK + "objects: {hook: {count: 2}}", {}),
    "overflow": (ONE + "objects: {slab: {source: slab.scad, count: 2}}", {}),
    "other_bed": (HOOK + "layouts: [{bed: [9000, 9000], place: [{object: hook, at: [0, 0]}]}]", {}),
    "override": (HOOK, {"overrides": ["wall_loops=2", "hook.seam_position=back", "skirt_loops=0"]}),
    "arms": (ONE + "objects: {arms: {source: arms.scad}}\nlayouts: [{bed: [100, 100], place: [{object: arms, at: [0, 0]}]}]", {}),
    "no_supports": (HOOK + "objects: {hook: {settings: {enable_support: false}}}", {}),
    "wrapped_stl": (ONE + "objects: {w: {source: wrapped.scad}}", {}),
    "floating": (ONE + "objects: {f: {source: floating.scad}}", {}),
    "conditions": (ONE + "objects: {b: {source: box.scad, defines: [{size: 20}, {when: {nozzle: %N, material: %M}, size: 40}], settings: [{wall_loops: 7}, {when: {material: %M}, wall_loops: null}]}}", {}),
    "plates": (ONE + """
objects: {b: {source: box.scad}, s: {source: slab.scad}}
layouts:
  - bed: [150, 150]
    plates:
      - {name: "first & last", print_sequence: by object, place: [{object: b, at: [-65, 5]}, {object: b, at: [65, 5]}]}
      - {place: [{object: s, at: [0, 0]}]}
      - {place: [{object: b, at: [10, 20], rotate: 90}], skirt_start_angle: 45}
""", {}),
    "two_filaments": (None, {"filaments": ["label=other"], "multi": True}),
    "whole_object": (TWO + "objects: {b: {source: box.scad, material: label}}", {"filaments": ["label=other"], "multi": True}),
    "bad_plate_value": (HOOK + "plate_settings: {print_sequence: sideways}", {}),
    "bad_object_value": (HOOK + "objects: {hook: {settings: {support_type: nonsense}}}", {}),
    "overlap": (HOOK + "layouts: [{bed: [100, 100], place: [{object: hook, at: [0, 0]}, {object: hook, at: [5, 0]}]}]", {}),
    "off_bed": (HOOK + "layouts: [{bed: [100, 100], plates: [{place: [{object: hook, at: [0, 0]}]}, {place: [{object: hook, at: [100, 0]}]}]}]", {}),
    "empty": (ONE + "objects: {e: {source: empty.scad}}", {}),
    "no_library": (ONE + "objects: {n: {source: no_library.scad}}", {}),
    "no_module": (ONE + "objects: {n: {source: no_module.scad}}", {}),
    "odd": (ONE + "objects: {n: {source: odd.scad}}", {}),
    "nozzle": ("nozzle: 0.9\nmaterial: %M\nobjects: {b: {source: box.scad}}", {}),
    "one_filament_printer": (TWO + "objects: {b: {source: box.scad}}", {"filaments": ["label=other"]}),
    "loose": (TWO + "objects: {l: {source: loose.scad}}", {"filaments": ["label=other"], "multi": True}),
    "stranger": (TWO + "objects: {s: {source: stranger.scad}}", {"filaments": ["label=other"], "multi": True}),
}


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    """Every variant's (project or error, output, warnings), built a few at a time."""
    settings = config.load()
    printer = settings.printer(None)
    material = next(iter(printer.processes))
    mine = settings.default_filament(material)
    # the same filament under another name, to have a second one that prints at the same temperature
    settings = replace(settings, filaments={**settings.filaments, "other": replace(mine, name="other", color="#123456")}, default_filaments={**settings.default_filaments, material: mine.name})
    able = replace(settings, printers={**settings.printers, printer.name: replace(printer, multi_filament=True)})
    root = tmp_path_factory.mktemp("prints")
    nozzle = "0.4"
    fill = lambda text: text.replace("[PETG, PLA]", material).replace("%M", material).replace("%N", nozzle)

    for example in ("hook", "sign", "set"):
        shutil.copytree(EXAMPLES / example, root / example, ignore=shutil.ignore_patterns("*.3mf"))
        path = root / example / "print.yaml"
        path.write_text(fill(path.read_text()))
    for name, (text, _) in VARIANTS.items():
        folder = root / name
        folder.mkdir(exist_ok=True)
        if text:
            (folder / "print.yaml").write_text(fill(text))
            for file, code in FILES.items():
                if file in text:
                    (folder / file).write_text(code)
    scad.export(root / "arms/arms.scad", {}, root / "wrapped_stl/part.stl", scad.find(settings.scad_executable))
    shutil.copytree(root / "sign", root / "two_filaments", dirs_exist_ok=True)

    def run(item):
        name, (_, how) = item
        how = dict(how)
        said, warned = [], []
        chosen = able if how.pop("multi", False) else settings
        try:
            out = build(printfile.load(root / name), chosen, say=said.append, warn=warned.append, **how)
        except BuildError as e:
            out = e
        return name, (out, said, warned)

    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(run, VARIANTS.items()))


def good(results, name, warnings=False):
    out, _, warned = results[name]
    assert isinstance(out, Path), out
    assert bool(warned) == warnings, warned
    return out


def places(path):
    return [[(p.object, round(p.x, 2), round(p.y, 2), round(p.rotate, 2)) for p in plate.place] for plate in project.read_layout(path)]


def test_hook(results):
    out = good(results, "hook")
    assert out.name == "hook.3mf" and project.is_generated(out)
    assert sorted(places(out)[0]) == [("hook", -25, 0, 0), ("hook", 25, 0, 30)]
    hook = project.read_objects(out)["hook"]
    assert [kind for kind, _ in hook["parts"]] == ["normal_part", "support_enforcer"]
    assert hook["settings"]["enable_support"] == "1" and hook["settings"]["support_type"].endswith("(manual)")
    assert hook["settings"]["sparse_infill_density"] == "30%" and int(hook["settings"]["wall_loops"]) >= 4
    assert "print_host" not in project.read_settings(out)
    assert any(re.fullmatch(r"sliced without errors: .+ g", line) for line in results["hook"][1]), results["hook"][1]


def test_include_and_plates(results):
    out = good(results, "set")
    assert places(out) == [[("hook", 0, 20, 0)], [("sign", 0, 0, 90)]]
    assert [p["settings"]["plater_name"] for p in project.read_plates(out)] == ["hooks", "sign"]
    hook = project.read_objects(out)["hook"]["settings"]
    assert hook["brim_type"] == "outer_only" and hook["sparse_infill_density"] == "30%"


def test_plates(results):
    out = good(results, "plates")
    plates = project.read_plates(out)
    assert [p["objects"] for p in plates] == [Counter(b=2), Counter(s=1), Counter(b=1)]
    assert plates[0]["settings"]["print_sequence"] == "by object" and plates[0]["settings"]["plater_name"] == "first & last"
    assert places(out)[2] == [("b", 10, 20, 90)]
    assert sum("sliced without errors" in line for line in results["plates"][1]) == 3


def test_automatic_layout(results):
    [[(_, x1, y1, _), (_, x2, y2, _)]] = places(good(results, "auto"))
    assert math.dist((x1, y1), (x2, y2)) > 32  # the head's width


def test_automatic_layout_uses_more_plates_when_needed(results):
    width = min(project.bed(project.read_settings(good(results, "overflow")))[2:])
    if width < 300:
        assert [len(p) for p in places(results["overflow"][0])] == [1, 1]


def test_layout_for_another_bed(results):
    assert len(places(good(results, "other_bed", warnings=True))) == 1
    assert "no layout fits" in results["other_bed"][2][0]


def test_overrides(results):
    out = good(results, "override", warnings=True)
    settings = project.read_objects(out)["hook"]["settings"]
    assert settings["wall_loops"] == "2" and settings["seam_position"] == "back"
    assert project.read_settings(out)["skirt_loops"] == "0"
    assert "minimum of 4" in results["override"][2][0]


def supports_by_arm(path, tmp_path):
    """Millimeters of filament in supports towards each axis."""
    from buildprint.orca import Orca, default_data_dir, find

    settings = config.load()
    orca = Orca(find(settings.orca_executable), settings.orca_data_dir or default_data_dir(), tmp_path)
    out, _ = orca.run("--slice", "0", str(path), purpose="slicing")
    cx, cy, _, _ = project.bed(project.read_settings(path))
    kind, x, y, total = "", 0.0, 0.0, Counter()
    for line in (out / "plate_1.gcode").read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(";TYPE:"):
            kind = line[6:]
        elif re.match(r"G[123] ", line):
            at = {k: float(v) for k, v in re.findall(r" ([XYE])(-?[\d.]+)", line)}
            x0, y0, x, y = x, y, at.get("X", x), at.get("Y", y)
            if kind.startswith("Support") and at.keys() & {"X", "Y"} and at.get("E", 0) > 0:
                u, v = (x0 + x) / 2 - cx, (y0 + y) / 2 - cy
                total[("+x" if u > 0 else "-x") if abs(u) > abs(v) else ("+y" if v > 0 else "-y")] += at["E"]
    return total


def test_supports_go_where_they_are_tagged(results, tmp_path):
    total = supports_by_arm(good(results, "arms"), tmp_path)
    assert total["+x"] > 100 and total["+y"] > 100, total
    assert total["-x"] < 20 and total["-y"] < 20, total  # untagged, and blocked


def test_settings_can_turn_tagged_supports_off(results):
    assert project.read_objects(good(results, "no_supports"))["hook"]["settings"]["enable_support"] == "0"


def test_an_stl_wrapped_to_tag_it(results):
    parts = project.read_objects(good(results, "wrapped_stl"))["w"]["parts"]
    assert [kind for kind, _ in parts] == ["normal_part", "support_enforcer"]


def test_a_tag_that_touches_nothing(results):
    good(results, "floating", warnings=True)
    assert "made no supports" in results["floating"][2][0]


def test_openscad_warnings_are_shown(results):
    good(results, "odd", warnings=True)
    assert "nothing" in results["odd"][2][0]


def test_conditions(results):
    out = good(results, "conditions")
    assert "wall_loops" not in project.read_objects(out)["b"]["settings"]
    import zipfile

    text = zipfile.ZipFile(out).read("3D/Objects/b.model").decode()
    xs = [float(x) for x in re.findall(r'<vertex x="([^"]+)"', text)]
    assert max(xs) - min(xs) == 40


def test_materials_that_share_a_filament_need_no_change(results):
    out = good(results, "sign")
    assert len(project.read_objects(out)["sign"]["parts"]) == 1
    assert len(project.read_settings(out)["filament_settings_id"]) == 1


def test_two_filaments(results):
    out = good(results, "two_filaments")
    assert project.read_objects(out)["sign"]["parts"] == [("normal_part", "1"), ("normal_part", "2")]
    assert project.read_settings(out)["filament_colour"][1] == "#123456"
    assert project.read_objects(good(results, "whole_object"))["b"]["settings"]["extruder"] == "2"


@pytest.mark.parametrize("name, message", [
    ("bad_plate_value", "print_sequence: sideways became"), ("bad_object_value", "support_type: nonsense became"),
    ("overlap", "overlap"), ("off_bed", "on plate 2 reaches over the edge"), ("empty", "exporting empty.scad"), ("nozzle", "0.9 mm nozzle"),
    ("no_library", "nowhere.scad"), ("no_module", "'stud'"),
    ("one_filament_printer", "multi_filament: true"), ("loose", "not inside any material()"), ("stranger", "Did you mean body"),
])
def test_errors(results, name, message):
    out, _, _ = results[name]
    assert isinstance(out, BuildError) and message in str(out), out


def test_only_replaces_its_own_files(results, tmp_path):
    foreign = tmp_path / "mine.3mf"
    foreign.write_bytes(b"precious")
    with pytest.raises(BuildError, match="not made by buildprint"):
        build(printfile.load(results["hook"][0].parent), config.load(), output=foreign)
    assert foreign.read_bytes() == b"precious"


def test_built_in_presets_are_refused(tmp_path):
    from buildprint.orca import Orca, default_data_dir

    with pytest.raises(BuildError, match="save a copy"):
        Orca("orca-slicer", config.load().orca_data_dir or default_data_dir(), tmp_path).find_preset("process", "No such preset")
