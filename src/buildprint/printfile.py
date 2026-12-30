"""print.yaml, what a design needs from its print, and local.yaml, the user's choices for it."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import yamlio
from .config import color
from .errors import BuildError, suggest

PRINT, LOCAL = "print.yaml", "local.yaml"
TOP = {"nozzle", "material", "materials", "include", "objects", "plate_settings", "layouts", "tested_with"}
OBJECT = {"source", "material", "defines", "settings", "count"}
PLATE = {"name", "place", "print_sequence", "spiral_mode", "skirt_start_angle"}  # Orca allows few settings per plate
NAME = re.compile(r"[A-Za-z0-9_-]+")
ONLY = ""  # the role of the material in a print that has just one


@dataclass(frozen=True)
class Material:
    """A material the design calls for: the types it may be, the first being the default."""

    types: tuple[str, ...]
    color: str | None = None


@dataclass(frozen=True)
class Condition:
    nozzles: tuple[float, ...] = ()  # any of these; empty for any at all
    materials: tuple[tuple[str | None, tuple[str, ...]], ...] = ()  # by role; None is the object's own

    def holds(self, nozzle: float, own: str, chosen: Mapping[str, str]) -> bool:
        """`chosen` holds the material type used for each role."""
        return (not self.nozzles or any(abs(nozzle - n) < 1e-6 for n in self.nozzles)) and all(
            chosen[own if role is None else role] in types for role, types in self.materials)


@dataclass(frozen=True)
class Entry:
    """Values that apply if the condition holds."""

    values: dict
    when: Condition
    origin: str  # the file it's from, for messages


@dataclass(frozen=True)
class PrintObject:
    name: str
    source: Path
    own: str  # the role of its material, or of its main one
    whole: bool  # all of it is that material, whatever its tags say
    roles: dict[str, str]  # the print's roles, by the names the design's tags use
    settings: tuple[Entry, ...] = ()
    defines: tuple[Entry, ...] = ()
    count: int = 1


@dataclass(frozen=True)
class Placement:
    object: str
    x: float  # of the middle of the object's footprint, from the middle of the bed
    y: float
    rotate: float = 0.0  # degrees counterclockwise, seen from above


@dataclass(frozen=True)
class Plate:
    place: tuple[Placement, ...]
    name: str = ""
    settings: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Layout:
    bed: tuple[float, float]
    plates: tuple[Plate, ...]


@dataclass(frozen=True)
class Pick:
    """A filament from the user's config, and which of its presets if that was said."""

    filament: str
    preset: str | None = None


@dataclass(frozen=True)
class Print:
    path: Path  # of its print.yaml
    nozzles: tuple[float, ...]
    materials: dict[str, Material]
    objects: dict[str, PrintObject]
    plate_settings: tuple[Entry, ...]
    layouts: tuple[Layout, ...]
    tested_with: dict
    printer: str | None = None
    picks: dict[str, Pick] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.path.parent.name

    def layout_for(self, width: float, depth: float) -> Layout | None:
        """The layout made for the largest bed that this bed is at least as big as."""
        fits = [l for l in self.layouts if l.bed[0] <= width + 0.01 and l.bed[1] <= depth + 0.01]
        return max(fits, key=lambda l: l.bed[0] * l.bed[1], default=None)


def matching(entries: Iterable[Entry], nozzle: float, own: str, chosen: Mapping[str, str]) -> list[Entry]:
    return [e for e in entries if e.when.holds(nozzle, own, chosen)]


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BuildError(f"{where} should be a number")
    return float(value)


def _pair(value: Any, where: str) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) != 2:
        raise BuildError(f"{where} should be two numbers, like [220, 220]")
    return _number(value[0], where), _number(value[1], where)


def _list(value: Any, where: str) -> list:
    """One value, or a list of them, as a list."""
    values = value if isinstance(value, list) else [value]
    if not values:
        raise BuildError(f"{where} is empty")
    return values


def _types(value: Any, where: str) -> tuple[str, ...]:
    return tuple(yamlio.text(v, where) for v in _list(value, where))


def _name(value: Any, where: str) -> str:
    if not NAME.fullmatch(str(value)):
        raise BuildError(f"{where}: use only letters, digits, '-' and '_' in names")
    return str(value)


def _role(value: Any, materials: Mapping[str, Material], where: str) -> str:
    if ONLY in materials:
        raise BuildError(f"{where}: '{value}' has no meaning here, because this print has one, unnamed material")
    if value not in materials:
        raise BuildError(f"{where}: there is no '{value}' in materials.{suggest(value, materials)}")
    return value


def _materials(data: dict, where: str) -> dict[str, Material]:
    if ("material" in data) == ("materials" in data):
        raise BuildError(f"{where}: it needs either 'material' or, for a print with several, 'materials'")
    if "material" in data:
        return {ONLY: Material(_types(data["material"], f"{where}: material"))}
    out = {}
    for role, entry in yamlio.table(data["materials"], f"{where}: materials").items():
        at = f"{where}: materials.{role}"
        if not isinstance(entry, dict):
            entry = {"type": entry}
        yamlio.table(entry, at, {"type", "color"}, {"type"})
        tint = color(entry["color"], f"{at}.color") if entry.get("color") is not None else None
        out[_name(role, at)] = Material(_types(entry["type"], at), tint)
    if not out:
        raise BuildError(f"{where}: materials is empty")
    return out


def _condition(value: Any, where: str, nozzles: tuple[float, ...], materials: Mapping[str, Material], own: str | None) -> Condition:
    yamlio.table(value, where, {"nozzle", "material"})
    sizes = ()
    if value.get("nozzle") is not None:
        sizes = tuple(_number(v, f"{where}.nozzle") for v in _list(value["nozzle"], f"{where}.nozzle"))
        for size in sizes:
            if size not in nozzles:
                raise BuildError(f"{where}: this print isn't for a {size:g} mm nozzle, so that never matches")
    tests = []
    if value.get("material") is not None:
        wanted = value["material"]
        if isinstance(wanted, dict):
            tests = [(_role(role, materials, where), _types(types, f"{where}.material.{role}")) for role, types in wanted.items()]
        elif own is None and ONLY not in materials:
            raise BuildError(f"{where}: say which material is meant, like {{material: {{{next(iter(materials))}: ...}}}}")
        else:
            tests = [(None, _types(wanted, f"{where}.material"))]
        for role, types in tests:
            allowed = materials[(own or ONLY) if role is None else role].types
            for kind in types:
                if kind not in allowed:
                    raise BuildError(f"{where}: that material is never {kind} in this print, so it never matches.{suggest(kind, allowed)}")
    return Condition(sizes, tuple(tests))


def _entries(value: Any, where: str, origin: str, nozzles, materials, own: str | None) -> tuple[Entry, ...]:
    """A table of values, or a list of them in which each can have a 'when'."""
    out = []
    items = value if isinstance(value, list) else [value]
    for i, item in enumerate(items, 1):
        at = f"{where} entry {i}" if isinstance(value, list) else where
        values = dict(yamlio.table(item, at))
        when = values.pop("when", None)
        out.append(Entry(values, _condition(when if when is not None else {}, f"{at}: when", nozzles, materials, own), origin))
    return tuple(out)


def _object(name: str, entry: dict, was: PrintObject | None, folder: Path, where: str, origin: str, nozzles, materials) -> PrintObject:
    """An object, or what an included one becomes with `entry` on top."""
    source = was.source if was else None
    if entry.get("source") is not None:
        source = (folder / yamlio.text(entry["source"], f"{where}.source")).resolve()
        if source.suffix.lower() not in (".scad", ".stl"):
            raise BuildError(f"{where}: {source.name} is not a .scad or .stl file")
        if not source.is_file():
            raise BuildError(f"{where}: {source} does not exist")
    if source is None:
        raise BuildError(f"{where}: 'source' is missing")
    own, whole = (was.own, was.whole) if was else (next(iter(materials)), ONLY in materials)
    roles = was.roles if was else {role: role for role in materials}
    if entry.get("material") is not None:
        own, whole = _role(entry["material"], materials, f"{where}.material"), True
    if was and own != was.own:  # 'material: X' in the included conditions meant its old material
        for old in (*was.settings, *was.defines):
            for role, types in old.when.materials:
                if role is None and not set(types) & set(materials[own].types):
                    raise BuildError(f"{where}: it has settings for {', '.join(types)}, which {own} never is")
    parts = {}
    for key in ("settings", "defines"):
        parts[key] = getattr(was, key) if was else ()
        if key in entry:
            parts[key] = () if entry[key] is None else parts[key] + _entries(entry[key], f"{where}.{key}", origin, nozzles, materials, own)
    if source.suffix.lower() == ".stl" and any(e.values for e in parts["defines"]):
        raise BuildError(f"{where}: 'defines' only apply to .scad files")
    count = entry.get("count", was.count if was else 1)
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise BuildError(f"{where}.count should be a whole number, 1 or more")
    return PrintObject(name, source, own, whole, roles, parts["settings"], parts["defines"], count)


def _adopt(other: Print, mapping: dict[str, str], nozzles, materials, where: str) -> dict[str, PrintObject]:
    """An included print's objects, with this print's roles in place of theirs."""
    if missing := [n for n in nozzles if n not in other.nozzles]:
        raise BuildError(f"{where}: that print isn't for a {missing[0]:g} mm nozzle, and this one is")
    renamed = {}
    for role, material in other.materials.items():
        if role in mapping:
            target = mapping[role]
        elif role in materials:
            target = role
        elif role == ONLY or ONLY in materials:
            target = next(iter(materials))
        else:
            raise BuildError(f"{where}: its material '{role}' isn't in this print. Say which one it is, like {{from: ..., materials: {{{role}: {next(iter(materials))}}}}}")
        if missing := [t for t in materials[target].types if t not in material.types]:
            raise BuildError(f"{where}: that print isn't for {missing[0]}, and this one is")
        renamed[role] = target

    def entries(old: tuple[Entry, ...]) -> tuple[Entry, ...]:
        rename = lambda c: Condition(c.nozzles, tuple((None if r is None else renamed[r], t) for r, t in c.materials))
        return tuple(replace(e, when=rename(e.when)) for e in old)

    return {
        name: replace(o, own=renamed[o.own], roles={tag: renamed[r] for tag, r in o.roles.items()}, settings=entries(o.settings), defines=entries(o.defines))
        for name, o in other.objects.items()
    }


def _plate(entry: dict, objects: Mapping, where: str) -> Plate:
    if not isinstance(entry.get("place"), list) or not entry["place"]:
        raise BuildError(f"{where}: place should be a list")
    places = []
    for item in entry["place"]:
        yamlio.table(item, where, {"object", "at", "rotate"}, {"object", "at"})
        if item["object"] not in objects:
            raise BuildError(f"{where}: there is no object '{item['object']}'.{suggest(item['object'], objects)}")
        places.append(Placement(item["object"], *_pair(item["at"], f"{where}: at"), _number(item.get("rotate", 0), f"{where}: rotate")))
    settings = {}
    if (order := entry.get("print_sequence")) is not None:
        if order not in ("by layer", "by object"):
            raise BuildError(f"{where}: print_sequence should be 'by layer' or 'by object'")
        settings["print_sequence"] = order
    if (spiral := entry.get("spiral_mode")) is not None:
        if not isinstance(spiral, bool):
            raise BuildError(f"{where}: spiral_mode should be true or false")
        settings["spiral_mode"] = "true" if spiral else "false"
    if (angle := entry.get("skirt_start_angle")) is not None:
        if not -180 <= _number(angle, f"{where}: skirt_start_angle") <= 180:
            raise BuildError(f"{where}: skirt_start_angle should be from -180 to 180")
        settings["skirt_start_angle"] = f"{angle:g}"
    name = entry.get("name")
    return Plate(tuple(places), "" if name is None else yamlio.text(name, f"{where}: name"), settings)


def _layouts(value: Any, objects: Mapping, where: str) -> tuple[Layout, ...]:
    if not isinstance(value, list):
        raise BuildError(f"{where}: layouts should be a list")
    out = []
    for i, entry in enumerate(value, 1):
        at = f"{where}: layout {i}"
        yamlio.table(entry, at, {"bed", "plates", *PLATE}, {"bed"})
        if "plates" in entry:
            if extra := PLATE & entry.keys():
                raise BuildError(f"{at}: with 'plates', put '{sorted(extra)[0]}' in one of them")
            if not isinstance(entry["plates"], list) or not entry["plates"]:
                raise BuildError(f"{at}: plates should be a list")
            plates = [_plate(yamlio.table(p, f"{at}, plate {n}", PLATE, {"place"}), objects, f"{at}, plate {n}") for n, p in enumerate(entry["plates"], 1)]
        else:
            plates = [_plate(entry, objects, at)]
        out.append(Layout(_pair(entry["bed"], f"{at}: bed"), tuple(plates)))
    return tuple(out)


def _locate(path: Path) -> Path:
    path = path.resolve()
    if path.is_dir():
        if not (path / PRINT).is_file():
            raise BuildError(f"there is no {PRINT} in {path}")
        return path / PRINT
    if path.name != PRINT:
        raise BuildError(f"{path} is not a {PRINT}, or a folder with one")
    if not path.is_file():
        raise BuildError(f"{path} does not exist")
    return path


def _read(path: Path, seen: tuple[Path, ...] = ()) -> Print:
    if path in seen:
        raise BuildError(f"these prints include each other: {' -> '.join(p.parent.name for p in (*seen, path))}")
    where = f"{path.parent.name}/{path.name}"
    data = yamlio.table(yamlio.load(path), where, TOP, {"nozzle"})
    nozzles = tuple(_number(v, f"{where}: nozzle") for v in _list(data["nozzle"], f"{where}: nozzle"))
    materials = _materials(data, where)

    objects: dict[str, PrintObject] = {}
    for item in _list(data["include"], f"{where}: include") if data.get("include") else ():
        item = yamlio.table({"from": item} if isinstance(item, str) else item, f"{where}: include", {"from", "material", "materials"}, {"from"})
        at = f"{where}: include {item['from']}"
        other = _read(_locate(path.parent / yamlio.text(item["from"], at)), (*seen, path))
        mapping = {}
        if item.get("material") is not None:
            if ONLY not in other.materials:
                raise BuildError(f"{at}: that print has several materials, so use 'materials' to match them up")
            mapping[ONLY] = _role(item["material"], materials, at)
        for theirs, ours in yamlio.table(item.get("materials") or {}, f"{at}: materials").items():
            mapping[_role(theirs, other.materials, at)] = _role(ours, materials, at)
        for name, obj in _adopt(other, mapping, nozzles, materials, at).items():
            if name in objects:
                raise BuildError(f"{at}: another include already has an object '{name}'")
            objects[name] = obj

    for name, entry in yamlio.table(data.get("objects") or {}, f"{where}: objects").items():
        at = f"{where}: objects.{name}"
        name = _name(name, at)
        if entry is None:
            if name not in objects:
                raise BuildError(f"{at} is empty")
            del objects[name]
            continue
        objects[name] = _object(name, yamlio.table(entry, at, OBJECT), objects.get(name), path.parent, at, where, nozzles, materials)
    if not objects:
        raise BuildError(f"{where}: it has no objects")
    return Print(
        path, nozzles, materials, objects,
        _entries(data.get("plate_settings") or [], f"{where}: plate_settings", where, nozzles, materials, None),
        _layouts(data.get("layouts") or [], objects, where),
        yamlio.table(data.get("tested_with") or {}, f"{where}: tested_with", {"orca", "scad"}),
    )


def _pick(value: Any, where: str) -> Pick:
    if isinstance(value, dict):
        yamlio.table(value, where, {"use", "preset"}, {"use"})
        preset = value.get("preset")
        return Pick(yamlio.text(value["use"], f"{where}.use"), None if preset is None else yamlio.text(preset, f"{where}.preset"))
    return Pick(yamlio.text(value, where))


def _with_local(design: Print, path: Path) -> Print:
    where = f"{path.parent.name}/{path.name}"
    data = yamlio.table(yamlio.load(path), where, {"printer", "filament", "filaments", "objects", "plate_settings"})
    picks = {}
    if data.get("filament") is not None:
        if ONLY not in design.materials:
            raise BuildError(f"{where}: this print has several materials, so use 'filaments': {', '.join(design.materials)}")
        picks[ONLY] = _pick(data["filament"], f"{where}: filament")
    for role, value in yamlio.table(data.get("filaments") or {}, f"{where}: filaments").items():
        if ONLY in design.materials:
            raise BuildError(f"{where}: this print has one material, so use 'filament' instead of 'filaments'")
        picks[_role(role, design.materials, f"{where}: filaments")] = _pick(value, f"{where}: filaments.{role}")
    objects = dict(design.objects)
    for name, entry in yamlio.table(data.get("objects") or {}, f"{where}: objects").items():
        at = f"{where}: objects.{name}"
        if name not in objects:
            raise BuildError(f"{at}: this print has no object '{name}'.{suggest(name, objects)}")
        yamlio.table(entry, at, {"settings", "defines", "count"})
        objects[name] = _object(name, entry, objects[name], path.parent, at, LOCAL, design.nozzles, design.materials)
    extra = _entries(data.get("plate_settings") or [], f"{where}: plate_settings", LOCAL, design.nozzles, design.materials, None)
    printer = data.get("printer")
    return replace(design, objects=objects, plate_settings=design.plate_settings + extra, picks=picks,
                   printer=None if printer is None else yamlio.text(printer, f"{where}: printer"))


def load(path: Path) -> Print:
    """The print in a folder, with its local.yaml if there is one."""
    path = _locate(path)
    design = _read(path)
    local = path.with_name(LOCAL)
    return _with_local(design, local) if local.is_file() else design


def find(folder: Path) -> list[Path]:
    """The print in this folder or, if it has none, all those below it."""
    if (folder / PRINT).is_file():
        return [folder]
    found = [p.parent for p in folder.rglob(PRINT) if not any(part.startswith(".") for part in p.relative_to(folder).parts)]
    return sorted(found)
