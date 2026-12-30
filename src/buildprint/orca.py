"""Running OrcaSlicer's command line on a temporary copy of the user's presets."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .config import Filament
from .errors import BuildError, suggest

_CUBE_CORNERS = [(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)]
_CUBE_FACES = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]


def find(configured: str | None) -> str:
    if configured:
        if found := shutil.which(os.path.expandvars(configured)):
            return found
        raise BuildError(f"cannot find orca.executable '{configured}' from your config")
    candidates = ["orca-slicer", "OrcaSlicer"]
    if sys.platform == "win32":
        candidates += [
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps\orca-slicer.exe"),
            os.path.expandvars(r"%ProgramFiles%\OrcaSlicer\orca-slicer.exe"),
        ]
    elif sys.platform == "darwin":
        candidates.append("/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer")
    for name in candidates:
        if found := shutil.which(name):
            return found
    raise BuildError("cannot find OrcaSlicer. Install it, or set orca.executable in your config")


def default_data_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "OrcaSlicer"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/OrcaSlicer"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "OrcaSlicer"


@dataclass(frozen=True)
class Preset:
    path: Path
    name: str
    inherits: str
    data: dict = field(default_factory=dict)


class Orca:
    def __init__(self, executable: str, data_dir: Path, work: Path):
        """Copies the presets into `work`, so that Orca cannot change the real ones."""
        if not (data_dir / "user").is_dir():
            raise BuildError(f"there are no OrcaSlicer presets in {data_dir}. Set orca.data_dir in your config")
        self.executable = executable
        self.work = work
        self.data = work / "orca"
        for part in ("system", "user"):
            if (data_dir / part).is_dir():
                shutil.copytree(data_dir / part, self.data / part)
        self._runs = 0

    def find_preset(self, kind: str, name: str) -> Preset:
        found = []
        names = set()
        for path in sorted(self.data.glob(f"user/*/{kind}/**/*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("name"):
                names.add(data["name"])
                if data["name"] == name:
                    found.append(Preset(path, name, data.get("inherits") or "", data))
        label = "printer" if kind == "machine" else kind
        if not found:
            # Orca's command line quietly gives factory defaults for its built-in presets
            listing = "".join(f"\n  {n}" for n in sorted(names)) or " none"
            raise BuildError(
                f"you have no {label} preset of your own named '{name}'.{suggest(name, names)}\n"
                f"Built-in presets cannot be used directly: save a copy in Orca first. Yours are:{listing}"
            )
        if len(found) > 1:
            raise BuildError(f"several Orca accounts on this computer have a {label} preset named '{name}'")
        return found[0]

    def run(self, *args: str, purpose: str) -> tuple[Path, str]:
        """Run Orca, exporting a project. Returns the folder it wrote to and what it printed."""
        self._runs += 1
        out = self.work / f"run{self._runs}"
        out.mkdir()
        command = [self.executable, "--debug", "2", "--datadir", str(self.data), "--outputdir", str(out), "--export-3mf", "out.3mf", *args]
        try:
            done = subprocess.run(command, cwd=self.work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise BuildError(f"{purpose}: {e}") from e
        log = (done.stdout + done.stderr).strip()
        if done.returncode or not (out / "out.3mf").is_file():
            raise BuildError(f"{purpose} failed (OrcaSlicer exit code {done.returncode}):\n{log or 'it gave no reason'}")
        return out, log

    def fits(self, filament: Preset, printer: Preset) -> bool | None:
        """Whether Orca considers a filament preset suitable for a printer. None if that is up to
        a built-in preset it inherits from, which can't be read, or to an expression."""
        while True:
            names = filament.data.get("compatible_printers")
            names = names if isinstance(names, list) else [n for n in str(names or "").split(";") if n]
            if names:
                return printer.name in names or bool(printer.inherits) and printer.inherits in names
            if filament.data.get("compatible_printers_condition"):
                return None
            if "compatible_printers" in filament.data or not filament.inherits:
                return True
            try:
                filament = self.find_preset("filament", filament.inherits)
            except BuildError:
                return None

    def pick_filament(self, filament: Filament, wanted: str | None, printer: Preset) -> tuple[Preset, str | None]:
        """The one of a filament's presets to use with a printer, and a remark if there's a doubt."""
        listed = "".join(f"\n  {p}" for p in filament.presets)
        if wanted:
            if wanted not in filament.presets:
                raise BuildError(f"{filament.name} has no preset '{wanted}' in your config.{suggest(wanted, filament.presets)} It has:{listed}")
            preset = self.find_preset("filament", wanted)
            fits = self.fits(preset, printer)
            return preset, f"'{wanted}' isn't meant for the printer '{printer.name}', according to Orca" if fits is False else None
        found = {name: self.find_preset("filament", name) for name in filament.presets}
        fits = {name: self.fits(preset, printer) for name, preset in found.items()}
        left = [name for name in filament.presets if fits[name] is not False]
        if not left:
            raise BuildError(f"none of the presets of {filament.name} is for the printer '{printer.name}':{listed}")
        if len(left) > 1:
            raise BuildError(
                f"several presets of {filament.name} could be for the printer '{printer.name}':" + "".join(f"\n  {n}" for n in left)
                + f'\nSay which in local.yaml, like {{use: {filament.name}, preset: "{left[0]}"}}'
            )
        return found[left[0]], None

    def resolve(self, printer: Preset, process: Preset, filaments: list[Preset]) -> Path:
        """A project holding every setting of the presets, inherited ones included."""
        cube = self.work / "cube.stl"
        cube.write_text("solid cube\n" + "".join(
            "facet normal 0 0 0\nouter loop\n" + "".join("vertex %d %d %d\n" % _CUBE_CORNERS[i] for i in face) + "endloop\nendfacet\n"
            for face in _CUBE_FACES) + "endsolid cube\n")
        out, _ = self.run(
            "--load-settings", f"{printer.path};{process.path}", "--load-filaments", ";".join(str(f.path) for f in filaments), cube.name,
            purpose="reading your presets",
        )
        from .project import read_settings

        project = out / "out.3mf"
        got = read_settings(project)
        as_list = lambda v: v if isinstance(v, list) else [v]
        for key, presets in (("printer_settings_id", [printer]), ("print_settings_id", [process]), ("filament_settings_id", filaments)):
            if as_list(got.get(key)) != [p.name for p in presets]:
                raise BuildError(f"OrcaSlicer loaded {got.get(key)} instead of the presets {[p.name for p in presets]}")
        if not inheritance_followed([process, *filaments, printer], got.get("inherits_group") or []):
            raise BuildError(f"OrcaSlicer did not follow what your presets inherit from (it reports {got.get('inherits_group')})")
        return project


def inheritance_followed(presets: list[Preset], groups: list[str]) -> bool:
    """Whether Orca found a parent for each preset that has one. The names can differ: Orca
    follows a built-in preset that has been renamed, and reports its new name."""
    return len(groups) == len(presets) and all(bool(p.inherits) == bool(g) for p, g in zip(presets, groups))


def summary(gcode: str) -> dict:
    """What the G-code says about itself."""
    time = re.search(r"^; estimated printing time \(normal mode\) = (.+)$", gcode, re.M)
    grams = re.search(r"^; (?:total )?filament used \[g\] = ([\d.]+)", gcode, re.M)
    return {
        "time": time[1].strip() if time else None,
        "grams": grams[1] if grams else None,
        "features": set(re.findall(r"^;TYPE:(.+?)\s*$", gcode, re.M)),
    }
