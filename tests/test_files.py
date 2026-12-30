"""Reading print.yaml, local.yaml and the config."""

import textwrap
from pathlib import Path

import pytest

from buildprint import config, printfile, yamlio
from buildprint.errors import BuildError
from buildprint.printfile import ONLY, Pick, Placement, matching

EXAMPLES = Path(__file__).parent.parent / "examples"
BASE = """
nozzle: [0.4, 0.6]
material: [PETG, PLA]
objects:
  a:
    source: a.scad
    settings:
      - wall_loops: {min: 3}
      - {when: {material: PLA}, wall_loops: 5}
      - {when: {material: PLA, nozzle: 0.6}, wall_loops: 2}
    defines: {size: 2}
"""
MULTI = """
nozzle: 0.4
materials: {body: [PETG, PLA], label: {type: PLA, color: white}}
"""


@pytest.fixture
def put(tmp_path):
    def write(name, text):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")
        (path.parent / "a.scad").write_text("cube(1);")
        (path.parent / "a.stl").write_text("x")
        return path

    write("base/print.yaml", BASE)
    return write


def values(entries, nozzle=0.4, own=ONLY, **chosen):
    return [e.values for e in matching(entries, nozzle, own, chosen or {ONLY: "PETG"})]


def test_yaml_has_no_surprises(put):
    data = yamlio.load(put("x.yaml", "a: on\nb: no\nc: true\nd: 12:30\ne: 40%\nf: 010\ng: 3\nh: 0.2\ni: normal(manual)\nj: 2024-01-01"))
    assert data == {"a": "on", "b": "no", "c": True, "d": "12:30", "e": "40%", "f": "010", "g": 3, "h": 0.2, "i": "normal(manual)", "j": "2024-01-01"}


@pytest.mark.parametrize("text, message", [("a: 1\na: 2", "twice"), ("- 1", "top level"), ("a: [", "not valid"), ("? [1, 2]\n: 3", "plain names")])
def test_bad_yaml(put, text, message):
    with pytest.raises(BuildError, match=message):
        yamlio.load(put("x.yaml", text))


def test_a_folder_or_its_print_file(put, tmp_path):
    one, two = printfile.load(tmp_path / "base"), printfile.load(tmp_path / "base/print.yaml")
    assert one == two and one.name == "base" and one.nozzles == (0.4, 0.6)
    assert one.materials[ONLY].types == ("PETG", "PLA")
    for bad in (tmp_path, tmp_path / "base/a.scad", tmp_path / "none"):
        with pytest.raises(BuildError):
            printfile.load(bad)


def test_conditions(put, tmp_path):
    entries = printfile.load(tmp_path / "base").objects["a"].settings
    first = {"wall_loops": {"min": 3}}
    assert values(entries) == values(entries, 0.6) == [first]
    assert values(entries, **{ONLY: "PLA"}) == [first, {"wall_loops": 5}]
    assert values(entries, 0.6, **{ONLY: "PLA"}) == [first, {"wall_loops": 5}, {"wall_loops": 2}]


def test_conditions_on_several_materials(put):
    a = printfile.load(put("m/print.yaml", MULTI + """
objects:
  a:
    source: a.scad
    settings:
      - {when: {material: PETG}, wall_loops: 1}
      - {when: {material: {label: PLA, body: [PETG, PLA]}}, wall_loops: 2}
      - {when: {material: {body: PLA}}, wall_loops: 3}
""").parent).objects["a"]
    assert a.own == "body" and not a.whole
    assert values(a.settings, own=a.own, body="PETG", label="PLA") == [{"wall_loops": 1}, {"wall_loops": 2}]
    assert values(a.settings, own=a.own, body="PLA", label="PLA") == [{"wall_loops": 2}, {"wall_loops": 3}]


@pytest.mark.parametrize("bed, plates", [((170, 300), None), ((180, 180), 1), ((220, 220), 1), ((250, 250), 2), ((400, 400), 2)])
def test_layouts(put, bed, plates):
    design = printfile.load(put("l/print.yaml", BASE + """
layouts:
  - {bed: [180, 180], place: [{object: a, at: [5, 0]}], print_sequence: by object}
  - bed: [250, 250]
    plates:
      - {name: one, place: [{object: a, at: [0, 0]}]}
      - {place: [{object: a, at: [50, 0], rotate: 45}], spiral_mode: true}
""").parent)
    layout = design.layout_for(*bed)
    assert (len(layout.plates) if layout else None) == plates
    if plates == 1:
        assert layout.plates[0].place == (Placement("a", 5, 0),) and layout.plates[0].settings == {"print_sequence": "by object"}
    if plates == 2:
        assert layout.plates[0].name == "one" and layout.plates[1].settings == {"spiral_mode": "true"}


def test_include(put, tmp_path):
    design = printfile.load(put("two/print.yaml", """
        nozzle: 0.4
        material: PLA
        include: [../base]
        objects:
          a: {settings: {brim_type: outer_only}, defines: {size: null}, count: 2}
          b: {source: a.stl}
    """).parent)
    a = design.objects["a"]
    assert a.source == (tmp_path / "base/a.scad").resolve() and a.count == 2
    assert values(a.settings, **{ONLY: "PLA"}) == [{"wall_loops": {"min": 3}}, {"wall_loops": 5}, {"brim_type": "outer_only"}]
    assert [e.values for e in a.defines] == [{"size": 2}, {"size": None}]
    assert list(design.objects) == ["a", "b"]


def test_include_drops_and_resets(put):
    text = "nozzle: 0.4\nmaterial: PLA\ninclude: ../base\nobjects: "
    assert printfile.load(put("r/print.yaml", text + "{a: {settings: null}}").parent).objects["a"].settings == ()
    assert list(printfile.load(put("r/print.yaml", text + "{a: null, b: {source: a.scad}}").parent).objects) == ["b"]


def test_include_matches_materials_up(put):
    put("sign/print.yaml", "nozzle: 0.4\nmaterials: {main: [PLA, PETG], text: PLA}\nobjects: {s: {source: a.scad, settings: [{when: {material: {text: PLA}}, wall_loops: 9}]}}")
    design = printfile.load(put("all/print.yaml", MULTI + """
include:
  - {from: ../base, material: label}
  - {from: ../sign, materials: {main: body, text: label}}
""").parent)
    a, s = design.objects["a"], design.objects["s"]
    assert (a.own, a.whole) == ("label", True)
    assert (s.own, s.whole, s.roles) == ("body", False, {"main": "body", "text": "label"})
    assert values(s.settings, own="body", body="PETG", label="PLA") == [{"wall_loops": 9}]
    # in a print with one material, everything is that
    one = printfile.load(put("one/print.yaml", "nozzle: 0.4\nmaterial: PLA\ninclude: ../sign").parent).objects["s"]
    assert one.own == ONLY and set(one.roles.values()) == {ONLY}


@pytest.mark.parametrize("text, message", [
    ("nozzle: 0.8\nmaterial: PLA\ninclude: ../base", "0.8 mm nozzle"),
    ("nozzle: 0.4\nmaterial: [PLA, ABS]\ninclude: ../base", "isn't for ABS"),
    ("nozzle: 0.4\nmaterial: PLA\ninclude: [../base, ../base]", "already has an object 'a'"),
    ("nozzle: 0.4\nmaterial: PLA\ninclude: ../bad", "include each other"),
    ("nozzle: 0.4\nmaterial: PLA\ninclude: ../nowhere", "does not exist|is not a print.yaml"),
    ("nozzle: 0.4\nmaterials: {x: PLA}\ninclude: ../multi", "Say which one it is"),
])
def test_bad_includes(put, text, message):
    put("multi/print.yaml", MULTI + "objects: {m: {source: a.scad}}")
    with pytest.raises(BuildError, match=message):
        printfile.load(put("bad/print.yaml", text).parent)


@pytest.mark.parametrize("extra, message", [
    ("setings: {}", "Did you mean"),
    ("objects: {b: {sorce: a.scad}}", "Did you mean source"),
    ("objects: {b: {source: missing.scad}}", "does not exist"),
    ("objects: {b: {settings: {}}}", "'source' is missing"),
    ("objects: {'a b': {source: a.scad}}", "letters, digits"),
    ("objects: {b: {source: a.scad, count: 0}}", "whole number"),
    ("objects: {b: {source: a.scad, material: body}}", "one, unnamed material"),
    ("objects: {b: {source: a.stl, defines: {x: 1}}}", "only apply to .scad"),
    ("objects: {b: {source: a.scad, support_enforcer: {source: a.stl}}}", "unknown entry 'support_enforcer'"),
    ("objects: {b: {source: a.scad, settings: [{when: {nozzle: 0.5}, x: 1}]}}", "never matches"),
    ("objects: {b: {source: a.scad, settings: [{when: {material: PTEG}, x: 1}]}}", "Did you mean PETG"),
    ("objects: {b: {source: a.scad, settings: [{when: {bed: 1}, x: 1}]}}", "unknown entry 'bed'"),
    ("layouts: [{bed: [1, 1], place: [{object: aa, at: [0, 0]}]}]", "Did you mean a"),
    ("layouts: [{bed: 200, place: [{object: a, at: [0, 0]}]}]", "two numbers"),
    ("layouts: [{bed: [1, 1]}]", "place should be a list"),
    ("layouts: [{bed: [1, 1], plates: [{place: []}]}]", "place should be a list"),
    ("layouts: [{bed: [1, 1], name: x, plates: [{place: [{object: a, at: [0, 0]}]}]}]", "put 'name' in one"),
    ("layouts: [{bed: [1, 1], place: [{object: a, at: [0, 0]}], print_sequence: random}]", "by object"),
    ("materials: {x: PLA}", "either 'material' or"),
])
def test_bad_prints(put, extra, message):
    base = BASE if not extra.startswith("objects") else "nozzle: [0.4, 0.6]\nmaterial: [PETG, PLA]\n"
    with pytest.raises(BuildError, match=message):
        printfile.load(put("v/print.yaml", f"{base}\n{extra}\n").parent)


def test_local(put, tmp_path):
    put("base/local.yaml", """
        printer: big
        filament: {use: grey, preset: P}
        plate_settings: {skirt_loops: 0}
        objects: {a: {count: 3, settings: {wall_loops: 9}}}
    """)
    design = printfile.load(tmp_path / "base")
    assert design.printer == "big" and design.picks == {ONLY: Pick("grey", "P")}
    assert design.objects["a"].count == 3
    assert (design.objects["a"].settings[-1].values, design.objects["a"].settings[-1].origin) == ({"wall_loops": 9}, "local.yaml")
    assert design.plate_settings[0].values == {"skirt_loops": 0}
    # it is the user's choice for that print, not for others that include it
    other = printfile.load(put("o/print.yaml", "nozzle: 0.4\nmaterial: PLA\ninclude: ../base").parent)
    assert other.printer is None and other.objects["a"].count == 1 and len(other.objects["a"].settings) == 3


def test_local_with_several_materials(put):
    folder = put("m/print.yaml", MULTI + "objects: {a: {source: a.scad}}").parent
    put("m/local.yaml", "filaments: {body: black, label: {use: white, preset: W}}")
    assert printfile.load(folder).picks == {"body": Pick("black"), "label": Pick("white", "W")}
    for text, message in (("filament: x", "use 'filaments'"), ("filaments: {bdy: x}", "Did you mean body")):
        put("m/local.yaml", text)
        with pytest.raises(BuildError, match=message):
            printfile.load(folder)


@pytest.mark.parametrize("text, message", [
    ("filaments: {a: b}", "use 'filament'"), ("objects: {b: {}}", "no object 'b'"), ("objects: {a: {source: x.scad}}", "unknown entry 'source'"),
    ("layouts: []", "unknown entry"), ("filament: {preset: x}", "'use' is missing"),
])
def test_bad_local(put, tmp_path, text, message):
    put("base/local.yaml", text)
    with pytest.raises(BuildError, match=message):
        printfile.load(tmp_path / "base")


def test_find(put, tmp_path):
    put("z/print.yaml", BASE)
    put(".hidden/print.yaml", BASE)
    assert printfile.find(tmp_path) == [tmp_path / "base", tmp_path / "z"]
    assert printfile.find(tmp_path / "z") == [tmp_path / "z"]


@pytest.mark.parametrize("name", ["hook", "sign", "set"])
def test_examples_load(name):
    assert printfile.load(EXAMPLES / name).objects


CONFIG = """
default_printer: one
filaments:
  black: {material: PETG, color: black, presets: [G1, G2]}
  white: {material: PETG, color: "#ffffff", presets: G1}
  grey: {material: PLA, presets: [L]}
default_filaments: {PETG: black}
printers:
  one: {preset: P1, plate: Smooth, plates: {PETG: Rough}, processes: {PLA: Q, PETG: R}}
  two: {preset: P2, plate: Smooth, processes: {PLA: Q2}, multi_filament: true}
"""


def test_config(put):
    c = config.load(put("c.yaml", CONFIG))
    assert c.printer(None).name == "one" and c.printer("two").multi_filament
    assert c.printer(None).plates == {"PETG": "Rough"}
    assert c.default_filament("PETG").name == "black" and c.default_filament("PLA").name == "grey"
    assert c.filament("white").color == "#FFFFFF" and c.filament("white").presets == ("G1",)
    for call, message in ((lambda: c.printer("three"), "no printer 'three'"), (lambda: c.filament("x"), "no filament 'x'"), (lambda: c.default_filament("ABS"), "no ABS filament")):
        with pytest.raises(BuildError, match=message):
            call()
    with pytest.raises(BuildError, match="several PETG filaments"):
        config.load(put("c.yaml", CONFIG.replace("default_filaments: {PETG: black}", ""))).default_filament("PETG")


@pytest.mark.parametrize("old, new, message", [
    ("{PETG: black}", "{PETG: blak}", "Did you mean black"), ("{PETG: black}", "{PETG: grey}", "'grey' is PLA"),
    ("color: black", "color: blackish", "RRGGBB"), ("presets: [L]", "presets: []", "is empty"),
    ("multi_filament: true", "multi_filament: 1", "true or false"), ("default_printer: one", "default_printer: x", "not one of"),
])
def test_bad_config(put, old, new, message):
    with pytest.raises(BuildError, match=message):
        config.load(put("c.yaml", CONFIG.replace(old, new)))


def test_missing_config_shows_an_example(tmp_path):
    with pytest.raises(BuildError, match="default_printer: my-printer"):
        config.load(tmp_path / "none.yaml")


def test_the_example_config_is_valid(put):
    assert config.load(put("c.yaml", config.EXAMPLE)).default_filament("PLA").name == "black-pla"
