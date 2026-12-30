"""The user's own config: printers, filaments, and the Orca presets that go with them."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import yamlio
from .errors import BuildError, suggest

EXAMPLE = """\
default_printer: my-printer

filaments:
  black-pla:
    material: PLA
    color: "#000000"
    presets: ["name of your PLA filament preset"]

default_filaments: {PLA: black-pla}

printers:
  my-printer:
    preset: "name of your printer preset in OrcaSlicer"
    plate: Textured PEI Plate
    processes: {PLA: "name of your process preset for PLA"}
"""

_COLORS = {
    "black": "#000000", "white": "#FFFFFF", "gray": "#808080", "grey": "#808080", "silver": "#C0C0C0", "red": "#FF0000",
    "green": "#008000", "blue": "#0000FF", "yellow": "#FFFF00", "orange": "#FFA500", "purple": "#800080", "pink": "#FFC0CB",
    "brown": "#A52A2A", "beige": "#F5F5DC", "cyan": "#00FFFF", "magenta": "#FF00FF",
}


def color(value: object, where: str) -> str:
    text = str(value).strip()
    if found := _COLORS.get(text.lower()):
        return found
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", text):
        return text.upper()
    raise BuildError(f'{where}: write a color as "#RRGGBB", or as one of: {", ".join(_COLORS)}')


@dataclass(frozen=True)
class Filament:
    """One the user owns, with the presets they have for it: one or more per printer."""

    name: str
    material: str
    color: str | None
    presets: tuple[str, ...]


@dataclass(frozen=True)
class Printer:
    name: str
    preset: str
    plate: str
    plates: dict[str, str]  # other plates, by material
    processes: dict[str, str]  # process presets, by material
    multi_filament: bool


@dataclass(frozen=True)
class Config:
    path: Path
    default_printer: str
    printers: dict[str, Printer]
    filaments: dict[str, Filament]
    default_filaments: dict[str, str]
    orca_executable: str | None
    orca_data_dir: Path | None
    scad_executable: str | None

    def printer(self, name: str | None) -> Printer:
        name = name or self.default_printer
        if name not in self.printers:
            raise BuildError(f"{self.path} has no printer '{name}'. It has: {', '.join(self.printers)}")
        return self.printers[name]

    def filament(self, name: str) -> Filament:
        if name not in self.filaments:
            raise BuildError(f"{self.path} has no filament '{name}'. It has: {', '.join(self.filaments)}")
        return self.filaments[name]

    def default_filament(self, material: str) -> Filament:
        if material in self.default_filaments:
            return self.filaments[self.default_filaments[material]]
        found = [f for f in self.filaments.values() if f.material == material]
        if len(found) == 1:
            return found[0]
        if found:
            raise BuildError(
                f"you have several {material} filaments: {', '.join(f.name for f in found)}. Name one in the print's "
                f"local.yaml, or under default_filaments in {self.path}"
            )
        raise BuildError(f"this print uses {material}, but {self.path} has no {material} filament")


def default_path() -> Path:
    if env := os.environ.get("BUILDPRINT_CONFIG"):
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "buildprint" / "config.yaml"


def _names(value: object, where: str) -> dict[str, str]:
    return {str(k): yamlio.text(v, f"{where}.{k}") for k, v in yamlio.table(value, where).items()}


def load(path: Path | None = None) -> Config:
    path = path or default_path()
    if not path.exists():
        raise BuildError(f"there is no config at {path}. Create it with your own presets, like this:\n\n{EXAMPLE}")
    where = str(path)
    data = yamlio.table(
        yamlio.load(path), where, {"default_printer", "printers", "filaments", "default_filaments", "orca", "scad"}, {"printers", "filaments"}
    )

    filaments = {}
    for name, entry in yamlio.table(data["filaments"], f"{where}: filaments").items():
        at = f"{where}: filaments.{name}"
        yamlio.table(entry, at, {"material", "color", "presets"}, {"material", "presets"})
        presets = entry["presets"] if isinstance(entry["presets"], list) else [entry["presets"]]
        if not presets:
            raise BuildError(f"{at}.presets is empty")
        filaments[str(name)] = Filament(
            str(name), yamlio.text(entry["material"], f"{at}.material"),
            color(entry["color"], f"{at}.color") if entry.get("color") is not None else None,
            tuple(yamlio.text(p, f"{at}.presets") for p in presets),
        )
    defaults = _names(data.get("default_filaments") or {}, f"{where}: default_filaments")
    for material, name in defaults.items():
        if name not in filaments:
            raise BuildError(f"{where}: default_filaments.{material}: there is no filament '{name}'.{suggest(name, filaments)}")
        if filaments[name].material != material:
            raise BuildError(f"{where}: default_filaments.{material}: '{name}' is {filaments[name].material}")

    printers = {}
    for name, entry in yamlio.table(data["printers"], f"{where}: printers").items():
        at = f"{where}: printers.{name}"
        yamlio.table(entry, at, {"preset", "plate", "plates", "processes", "multi_filament"}, {"preset", "plate", "processes"})
        multi = entry.get("multi_filament", False)
        if not isinstance(multi, bool):
            raise BuildError(f"{at}.multi_filament should be true or false")
        printers[str(name)] = Printer(
            str(name), yamlio.text(entry["preset"], f"{at}.preset"), yamlio.text(entry["plate"], f"{at}.plate"),
            _names(entry.get("plates") or {}, f"{at}.plates"), _names(entry["processes"], f"{at}.processes"), multi,
        )
    if not printers:
        raise BuildError(f"{where}: printers is empty")
    default = data.get("default_printer")
    if default is None:
        if len(printers) > 1:
            raise BuildError(f"{where}: with several printers, 'default_printer' has to name one")
        default = next(iter(printers))
    elif default not in printers:
        raise BuildError(f"{where}: default_printer '{default}' is not one of the printers.{suggest(default, printers)}")

    orca = yamlio.table(data.get("orca") or {}, f"{where}: orca", {"executable", "data_dir"})
    scad = yamlio.table(data.get("scad") or {}, f"{where}: scad", {"executable"})
    data_dir = orca.get("data_dir")
    return Config(
        path, default, printers, filaments, defaults, orca.get("executable"),
        Path(os.path.expandvars(data_dir)).expanduser() if data_dir else None, scad.get("executable"),
    )
