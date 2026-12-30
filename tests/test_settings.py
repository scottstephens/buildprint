import pytest

from buildprint.errors import BuildError
from buildprint.printfile import LOCAL, Condition, Entry
from buildprint.settings import resolve

BASE = {"wall_loops": "3", "sparse_infill_density": "15%", "enable_support": "0", "skirt_loops": "1",
        "initial_layer_speed": ["30", "50"], "nozzle_temperature": ["240"], "seam_position": "aligned"}


def run(*specs, overrides={}, per_object=True):
    """Each spec is a table from print.yaml, or (table, origin)."""
    entries = [Entry(*((s, Condition(), "print.yaml") if isinstance(s, dict) else (s[0], Condition(), s[1]))) for s in specs]
    return resolve(entries, BASE, overrides, "x", per_object)


@pytest.mark.parametrize("specs, expected", [
    ([{"wall_loops": 2}], "2"), ([{"wall_loops": {"min": 2}}], "3"), ([{"wall_loops": {"min": 5}}], "5"),
    ([{"sparse_infill_density": {"min": "20%"}}], "20%"), ([{"sparse_infill_density": {"min": "9%"}}], "15%"),
    ([{"enable_support": True}], "1"),
    ([{"wall_loops": 4}, {"wall_loops": 2}], "2"),
    ([{"wall_loops": 4}, {"wall_loops": {"min": 2}}], "4"),
    ([{"wall_loops": 2}, {"wall_loops": {"min": 4}}], "4"),
    ([{"wall_loops": {"min": 6}}, {"wall_loops": 2}], "2"),
    ([{"wall_loops": 9}, {"wall_loops": None}, {"wall_loops": {"min": 4}}], "4"),
])
def test_values(specs, expected):
    assert list(run(*specs).values.values()) == [expected]


def test_a_setting_with_several_values():
    base = {**BASE, "wall_loops": ["3", "5"]}
    entry = lambda v: [Entry({"wall_loops": v}, Condition(), "p")]
    assert resolve(entry(2), base, {}, "x", True).values == {"wall_loops": ["2", "2"]}
    assert resolve(entry({"min": 4}), base, {}, "x", True).values == {"wall_loops": ["4", "5"]}


def test_null_goes_back_to_the_preset():
    r = run({"wall_loops": 9}, {"wall_loops": None})
    assert r.values == {} and r.report == []


@pytest.mark.parametrize("spec, message, per_object", [
    ({"wall_loop": 2}, "Did you mean wall_loops", True),
    ({"nozzle_temperature": 200}, "filament setting", True),
    ({"curr_bed_type": "x"}, "your config", False),
    ({"skirt_loops": 2}, "plate_settings", True),
    ({"wall_loops": 2}, "objects that need it", False),
    ({"seam_position": {"min": 3}}, "needs a number", True),
    ({"sparse_infill_density": {"min": 20}}, "cannot compare", True),
    ({"wall_loops": {"max": 3}}, "single value", True),
    ({"wall_loops": [1]}, "single value", True),
])
def test_rejected(spec, message, per_object):
    with pytest.raises(BuildError, match=message):
        run(spec, per_object=per_object)


def test_going_below_the_designs_minimum():
    least = {"wall_loops": {"min": 4}}
    for r in (run(least, overrides={"wall_loops": "2"}), run(least, ({"wall_loops": 2}, LOCAL))):
        assert r.values == {"wall_loops": "2"} and len(r.warnings) == 1 and "minimum of 4" in r.warnings[0]
    assert not run(least, overrides={"wall_loops": "6"}).warnings
    assert not run(least, {"wall_loops": 2}).warnings  # the design's own exception


def test_report_says_where_a_value_came_from():
    assert run({"wall_loops": {"min": 5}}).report == ["wall_loops: 5 (print.yaml; preset has 3)"]
