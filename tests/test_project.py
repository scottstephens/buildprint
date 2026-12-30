import struct

import pytest

from buildprint import orca, project, scad
from buildprint.errors import BuildError
from buildprint.mesh import Mesh, read_stl
from buildprint.printfile import Placement, Plate

TETRA = Mesh([(10, 10, 0), (30, 10, 0), (10, 20, 0), (10, 10, 8)], [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)])


def test_stl_binary_and_text(tmp_path):
    corners = [[TETRA.vertices[i] for i in t] for t in TETRA.triangles]
    binary = b"solid misleading".ljust(80) + struct.pack("<I", 4) + b"".join(struct.pack("<12fH", 0, 0, 0, *sum(map(tuple, t), ()), 0) for t in corners)
    text = "solid x\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join("vertex %g %g %g\n" % v for v in t) + "endloop\nendfacet\n" for t in corners)
    for name, data in (("b.stl", binary), ("t.stl", text.encode())):
        (tmp_path / name).write_bytes(data)
        mesh = read_stl(tmp_path / name)
        assert len(mesh.triangles) == 4 and sorted(mesh.vertices) == sorted(TETRA.vertices)
    (tmp_path / "bad.stl").write_bytes(b"nothing")
    with pytest.raises(BuildError):
        read_stl(tmp_path / "bad.stl")


def test_the_tag_library_is_the_one_in_the_examples():
    text = scad.LIBRARY.read_text()
    for name in ("hook", "sign"):
        assert (scad.LIBRARY.parents[1] / "examples" / name / "buildprint.scad").read_text() == text


def test_scad_literals():
    assert scad.literal(["a\"b", 1, 2.5, True]) == '["a\\"b", 1, 2.5, true]'


def test_bed_with_its_origin_in_a_corner():
    assert project.bed({"printable_area": ["0x0", "200x0", "200x180", "0x180"]}) == (100, 90, 200, 180)


def test_project_settings():
    base = {"a": "1", "b": "2", "print_host": "secret", "curr_bed_type": "x", "different_settings_to_system": ["z", "f", "p"]}
    out = project.project_settings(base, {"a": "1", "b": "3"}, "Plate")
    assert out == {"a": "1", "b": "3", "curr_bed_type": "Plate", "different_settings_to_system": ["b;z", "f", "p"]}
    assert base["b"] == "2"


@pytest.mark.parametrize("place, out", [((90, 0, 0), False), ((91, 0, 0), True), ((90, 0, 90), False), ((94, 0, 90), False), ((96, 0, 90), True)])
def test_outside(place, out):
    part = project.Part("t", [project.Body("t", TETRA)], {}, {})  # 20 x 10, away from the origin
    assert project.outside(part, Placement("t", *place), 200, 200) == out


def test_an_unknown_file_is_not_ours(tmp_path):
    (tmp_path / "x.3mf").write_bytes(b"not a zip")
    assert not project.is_generated(tmp_path / "x.3mf")


def test_inheritance_check_accepts_a_renamed_parent():
    presets = [orca.Preset(None, "mine", "Old name"), orca.Preset(None, "whole", "")]
    assert orca.inheritance_followed(presets, ["New name", ""])
    assert not orca.inheritance_followed(presets, ["", ""])
    assert not orca.inheritance_followed(presets, [])


def test_plates_lie_on_orcas_grid():
    at = lambda n: [project.plate_origin(i, n, 100, 200) for i in range(n)]
    assert at(1) == [(0, 0)]
    assert at(2) == [(0, 0), (120, 0)]
    assert at(3) == [(0, 0), (120, 0), (0, -240)]
    assert at(5)[3:] == [(0, -240), (120, -240)]


def filament(name, inherits="", **data):
    return orca.Preset(None, name, inherits, data)


def test_which_printers_a_filament_is_for(monkeypatch):
    mine = {"parent": filament("parent", compatible_printers=["P"])}

    def find(self, kind, name):
        if name not in mine:
            raise BuildError("no")
        return mine[name]

    monkeypatch.setattr(orca.Orca, "find_preset", find)
    o, printer = orca.Orca.__new__(orca.Orca), orca.Preset(None, "P copy", "P")
    assert o.fits(filament("f", compatible_printers=["P copy"]), printer) is True
    assert o.fits(filament("f", compatible_printers=["P"]), printer) is True  # as Orca does: the printer's parent
    assert o.fits(filament("f", compatible_printers=["Q"]), printer) is False
    assert o.fits(filament("f"), printer) is True
    assert o.fits(filament("f", "built in"), printer) is None
    assert o.fits(filament("f", "parent"), orca.Preset(None, "Q", "")) is False
    assert o.fits(filament("f", compatible_printers_condition="x==1"), printer) is None


def test_picking_a_filament_preset(monkeypatch):
    from buildprint.config import Filament

    mine = {"here": ["P"], "here too": ["P"], "there": ["Q"]}
    monkeypatch.setattr(orca.Orca, "find_preset", lambda self, kind, name: filament(name, compatible_printers=mine[name]))
    o, printer = orca.Orca.__new__(orca.Orca), orca.Preset(None, "P", "")
    pick = lambda presets, wanted=None: o.pick_filament(Filament("f", "PLA", None, presets), wanted, printer)
    assert pick(("there", "here"))[0].name == "here"
    with pytest.raises(BuildError, match="several presets of f(.|\n)*here too"):
        pick(("there", "here", "here too"))
    assert pick(("here", "here too"), "here too")[0].name == "here too"
    with pytest.raises(BuildError, match="none of the presets"):
        pick(("there",))
    chosen, remark = pick(("here", "there"), "there")
    assert chosen.name == "there" and "isn't meant for" in remark
    with pytest.raises(BuildError, match="Did you mean here"):
        pick(("here",), "hre")


CSG = """group() {
  difference() {
    multmatrix([[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]) { color([0.125, 0.25, 0.375, 1]) { cube(size = [1, 1, 1], center = false); } }
    color([0.125, 0.25, 0.375, 1]) { sphere(r = 9); }
    color([0.125, 0.25, 0.5, 1]) { text(text = "a(\\"){", size = 3); }
  }
  %color([0.125, 0.25, 0.5, 1]) { sphere(r = 8); }
  cylinder(h = 3);
  color([0.125, 0.25, 0.625, 1]) { sphere(r = 7); }
}
"""


def test_finding_support_tags():
    found = scad.tagged(CSG)
    enforcer = found["support_enforcer"]
    assert enforcer.startswith("multmatrix(") and "cube(" in enforcer and 'text(text = "a(\\"){"' in enforcer
    assert "sphere(r = 9)" not in enforcer  # it only cuts
    assert "sphere(r = 8)" not in enforcer and "cylinder" not in enforcer
    assert found["support_blocker"] == "sphere(r = 7);"
    assert scad.tagged("cube(1);") == {}


def test_support_tags_where_they_cannot_work():
    with pytest.raises(BuildError, match="inside hull"):
        scad.tagged("hull() { color([0.125, 0.25, 0.375, 1]) { cube(1); } cube(2); }")
    with pytest.raises(BuildError, match="cannot follow"):
        scad.tagged("cube(1); ???")
